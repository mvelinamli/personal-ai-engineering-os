"""lab/advisor: kural tabanlı danışman R1–R4 (ADR-007 D9) — tetiklenen/tetiklenmeyen, n<20 süzgeci,
yasak alanlar asla mutasyon değil, belirlenimcilik."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from aios_daemon.config.loader import load_routing_policy
from aios_daemon.contracts.config import ModelRef, Profile, RoutingPolicy
from aios_daemon.contracts.lab import (
    AdvisorParams,
    AdvisorReport,
    LabStatsSnapshot,
    Rate,
    ShadowLeaderboardRow,
    StatsInput,
    StatsParams,
    StatsSlice,
    TaskOutcome,
)
from aios_daemon.contracts.run import EscalationReason, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.lab import policy_patch
from aios_daemon.lab.advisor import advise, effective_min_samples, report_id_for

TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"
POLICY = load_routing_policy(TEMPLATES / "routing.yaml")
T0 = datetime(2026, 12, 1, tzinfo=UTC)
FORBIDDEN = (
    "verification.max_attempts",
    "verification.require_cross_family",
    "verification.block_on_severities",
    "lab_experiments",
)


def rate(k: int, n: int) -> Rate:
    return Rate(k=k, n=n, value=(k / n) if n else None)


def row(
    *,
    cat: str = "docs",
    cand: str = "opus",
    prim: str = "sonnet",
    n: int = 20,
    cand_k: int = 16,
    prim_k: int = 8,
    p: float | None = 0.01,
    parity: float = 0.8,
    ratio: float | None = None,
) -> ShadowLeaderboardRow:
    return ShadowLeaderboardRow(
        candidate_provider="claude_cli",
        candidate_model=cand,
        primary_provider="claude_cli",
        primary_model=prim,
        task_category=cat,
        n=n,
        parity=Rate(k=round(parity * n), n=n, value=parity),
        candidate_fpy=rate(cand_k, n),
        primary_fpy=rate(prim_k, n),
        mcnemar_p=p,
        median_token_ratio=ratio,
    )


def snap(**kw: Any) -> LabStatsSnapshot:
    return LabStatsSnapshot(window_days=30, snapshot_hash="abc123", **kw)


def tel(i: int, **kw: Any) -> ExecutionTelemetry:
    base: dict[str, Any] = {
        "event_id": f"e{i}",
        "run_id": "r1",
        "task_id": f"t{i}",
        "project_name": "p",
        "project_lang": "python",
        "role": "worker",
        "task_category": "feature",
        "attempt": 1,
        "provider": "claude_cli",
        "model_family": "anthropic",
        "model_name": "claude-sonnet-5-5",
        "started_at": T0 + timedelta(minutes=i),
        "duration_ms": 1000,
        "prompt_chars": 100,
        "process_exit_code": 0,
        "schema_valid": True,
    }
    base.update(kw)
    return ExecutionTelemetry(**base)


def outcome(i: int, **kw: Any) -> TaskOutcome:
    base: dict[str, Any] = {
        "run_id": "r1",
        "task_id": f"t{i}",
        "project_name": "p",
        "project_lang": "python",
        "task_category": "test",
        "assigned_profile": "coder_standard",
        "final_state": TaskState.APPROVED,
        "attempts": 1,
        "finished_at": T0 + timedelta(minutes=i),
    }
    base.update(kw)
    return TaskOutcome(**base)


def assert_never_forbidden(report: AdvisorReport) -> None:
    for m in report.mutations:
        assert not any(m.yaml_path == f or m.yaml_path.startswith(f + ".") for f in FORBIDDEN)
        policy_patch.check_allowed(POLICY.model_dump(mode="json"), m.yaml_path)
        for attr in ("rule_id", "supporting_metric", "risk", "rollback_hint", "expected_impact"):
            assert getattr(m, attr)
        assert m.based_on_policy_revision == POLICY.policy_revision
        assert m.window == "son 30 gün"


# --- R1 / R1b -----------------------------------------------------------------------------------


def test_r1_routes_to_existing_profile_with_candidate_primary() -> None:
    report = advise(snap(shadow=[row()]), POLICY)
    assert_never_forbidden(report)
    [m] = report.mutations
    assert (m.rule_id, m.yaml_path, m.group_id) == ("R1", "routing_rules.by_category.docs", None)
    assert (m.old_value, m.new_value) == ('"coder_light"', '"coder_reasoning"')
    assert "McNemar p=0.010" in m.supporting_metric and "16/20" in m.supporting_metric


def test_r1_new_lab_profile_is_atomic_group() -> None:
    report = advise(snap(shadow=[row(cand="haiku")]), POLICY)
    assert_never_forbidden(report)
    prof, route = report.mutations
    assert prof.group_id is not None and prof.group_id == route.group_id
    assert (prof.yaml_path, prof.old_value) == ("profiles.lab_docs_haiku", None)
    assert json.loads(prof.new_value) == {
        "primary": {"provider": "claude_cli", "model": "haiku"},
        "fallback": [],
    }
    assert (route.yaml_path, route.new_value) == (
        "routing_rules.by_category.docs",
        '"lab_docs_haiku"',
    )
    # Grup birlikte uygulanınca geçerli politika.
    new = policy_patch.apply(POLICY.model_dump(mode="json"), report.mutations)
    assert policy_patch.validate(new).routing_rules.by_category["docs"] == "lab_docs_haiku"


def test_r1_new_profile_copies_fallback_chain_without_candidate() -> None:
    policy = POLICY.model_copy(deep=True)
    policy.profiles["coder_light"] = Profile(
        primary=ModelRef(provider="claude_cli", model="sonnet"),
        fallback=[
            ModelRef(provider="claude_cli", model="haiku"),
            ModelRef(provider="claude_cli", model="fable"),
        ],
    )
    report = advise(snap(shadow=[row(cand="fable")]), policy)
    prof = report.mutations[0]
    assert json.loads(prof.new_value)["fallback"] == [{"provider": "claude_cli", "model": "haiku"}]


def test_r1_not_triggered_below_min_samples_even_with_great_stats() -> None:
    report = advise(snap(shadow=[row(n=19, cand_k=19, prim_k=0, p=0.0001)]), POLICY)
    assert report.mutations == []
    assert report.insufficient_data_slices == 1


def test_r1_min_samples_cannot_be_lowered_below_config() -> None:
    weak = AdvisorParams(min_samples_advise=5)
    assert effective_min_samples(snap(), POLICY, weak) == 20
    assert advise(snap(shadow=[row(n=10, cand_k=10, prim_k=0)]), POLICY, weak).mutations == []
    strict = POLICY.model_copy(deep=True)
    strict.lab_experiments.min_samples_display = 10
    strict.lab_experiments.min_samples_advise = 30
    assert advise(snap(shadow=[row(n=25, cand_k=22, prim_k=5)]), strict).mutations == []
    high = snap(shadow=[row(n=25, cand_k=22, prim_k=5)], params=StatsParams(min_samples_advise=40))
    assert advise(high, POLICY).mutations == []


def test_r1_thresholds_p_and_gain() -> None:
    assert advise(snap(shadow=[row(p=0.10)]), POLICY).mutations == []
    assert advise(snap(shadow=[row(cand_k=10, prim_k=8)]), POLICY).mutations == []  # +0.10
    assert advise(snap(shadow=[row(p=None)]), POLICY).mutations == []
    [m] = advise(snap(shadow=[row(cand_k=11, prim_k=8)]), POLICY).mutations  # +0.15
    assert m.rule_id == "R1"


def test_r1_skips_stale_experiment_against_old_primary() -> None:
    # coder_light'ın birincili sonnet; deney haiku birincile karşı yapılmış (politika değişmiş).
    assert advise(snap(shadow=[row(prim="haiku")]), POLICY).mutations == []


def test_r1b_equal_quality_cheaper() -> None:
    r = row(cand="opus", cand_k=12, prim_k=12, p=1.0, parity=0.95, ratio=0.6)
    [m] = advise(snap(shadow=[r]), POLICY).mutations
    assert m.rule_id == "R1b" and "kota tasarrufu" in m.expected_impact
    assert advise(snap(shadow=[row(p=1.0, parity=0.95, ratio=0.8)]), POLICY).mutations == []
    assert advise(snap(shadow=[row(p=1.0, parity=0.85, ratio=0.5)]), POLICY).mutations == []
    assert advise(snap(shadow=[row(p=1.0, parity=0.95, ratio=None)]), POLICY).mutations == []


def test_r1_one_suggestion_per_category() -> None:
    rows = [row(cand="opus"), row(cand="fable", cand_k=18)]
    report = advise(snap(shadow=rows), POLICY)
    assert [m.yaml_path for m in report.mutations].count("routing_rules.by_category.docs") == 1


# --- R2 ----------------------------------------------------------------------------------------


def _full_verifier_rows(
    n: int, cat: str = "feature", blocking: int = 0
) -> list[ExecutionTelemetry]:
    return [
        tel(
            i,
            role="verifier",
            task_category=cat,
            verify_tier="full",
            blocking_findings=blocking if i == n - 1 else 0,
        )
        for i in range(n)
    ]


def test_r2_quiet_full_category_added_to_light() -> None:
    inp = StatsInput(telemetry=_full_verifier_rows(20))
    report = advise(snap(), POLICY, inp=inp)
    assert_never_forbidden(report)
    [m] = report.mutations
    assert m.yaml_path == "verification.light_categories" and m.rule_id == "R2"
    assert json.loads(m.new_value) == ["test", "refactor", "docs", "chore", "feature"]
    assert "denetim seyrekleşir" in m.risk


def test_r2_quiet_not_triggered() -> None:
    assert advise(snap(), POLICY, inp=StatsInput(telemetry=_full_verifier_rows(19))).mutations == []
    noisy = StatsInput(telemetry=_full_verifier_rows(20, blocking=1))
    assert advise(snap(), POLICY, inp=noisy).mutations == []
    # Zaten light'taki kategori önerilmez; inp yoksa kural çalışmaz.
    already = StatsInput(telemetry=_full_verifier_rows(20, cat="test"))
    assert advise(snap(), POLICY, inp=already).mutations == []
    assert advise(snap(), POLICY).mutations == []


def test_r2_miss_rate_halves_threshold_and_removes_category() -> None:
    outs = [
        outcome(i, first_verify_tier="light", staging_failed=i < 3, task_category="test")
        for i in range(20)
    ]
    report = advise(snap(), POLICY, inp=StatsInput(outcomes=outs))
    assert_never_forbidden(report)
    by_path = {m.yaml_path: m for m in report.mutations}
    assert by_path["verification.light_max_changed_lines"].new_value == "60"
    assert json.loads(by_path["verification.light_categories"].new_value) == [
        "refactor",
        "docs",
        "chore",
    ]
    assert "3/20" in by_path["verification.light_max_changed_lines"].supporting_metric


def test_r2_miss_rate_at_threshold_or_small_n_no_change() -> None:
    ok = [outcome(i, first_verify_tier="light", staging_failed=i < 2) for i in range(20)]  # %10
    assert advise(snap(), POLICY, inp=StatsInput(outcomes=ok)).mutations == []
    small = [outcome(i, first_verify_tier="light", staging_failed=True) for i in range(19)]
    assert advise(snap(), POLICY, inp=StatsInput(outcomes=small)).mutations == []


def test_r2_miss_from_snapshot_tier_miss_without_raw_input() -> None:
    report = advise(snap(tier_miss={"skip": rate(5, 20)}), POLICY)
    [m] = report.mutations
    assert (m.yaml_path, m.old_value, m.new_value) == (
        "verification.skip_max_changed_lines",
        "40",
        "20",
    )


def test_r2_zero_miss_raises_threshold_with_ceiling() -> None:
    outs = [outcome(i, first_verify_tier="skip") for i in range(40)]
    outs += [outcome(100 + i, first_verify_tier="light") for i in range(40)]
    report = advise(snap(), POLICY, inp=StatsInput(outcomes=outs))
    by_path = {m.yaml_path: m.new_value for m in report.mutations}
    assert by_path == {
        "verification.skip_max_changed_lines": "60",
        "verification.light_max_changed_lines": "180",
    }
    near = POLICY.model_copy(deep=True)
    near.verification.light_max_changed_lines = 300
    near.verification.skip_max_changed_lines = 120
    report2 = advise(snap(), near, inp=StatsInput(outcomes=outs))
    assert {m.yaml_path: m.new_value for m in report2.mutations} == {
        "verification.light_max_changed_lines": "400"
    }
    few = [outcome(i, first_verify_tier="skip") for i in range(39)]
    assert advise(snap(), POLICY, inp=StatsInput(outcomes=few)).mutations == []


# --- R3 ----------------------------------------------------------------------------------------


def _mixed_policy() -> RoutingPolicy:
    policy = POLICY.model_copy(deep=True)
    policy.profiles["coder_mixed"] = Profile(
        primary=ModelRef(provider="claude_cli", model="sonnet"),
        fallback=[
            ModelRef(provider="codex_cli", model="default"),
            ModelRef(provider="claude_cli", model="haiku"),
        ],
    )
    return policy


def _r3_rows(prim_fail: int, prim_n: int, fb_fail: int, fb_n: int) -> list[ExecutionTelemetry]:
    rows = [
        tel(i, profile_name="coder_mixed", failure_tag="timeout" if i < prim_fail else "none")
        for i in range(prim_n)
    ]
    rows += [
        tel(
            1000 + i,
            profile_name="coder_mixed",
            provider="codex_cli",
            failure_tag="quota_limit" if i < fb_fail else "none",
        )
        for i in range(fb_n)
    ]
    return rows


def test_r3_swaps_primary_and_first_fallback_as_group() -> None:
    report = advise(snap(), _mixed_policy(), inp=StatsInput(telemetry=_r3_rows(7, 20, 0, 10)))
    prim, fb = report.mutations
    assert prim.rule_id == fb.rule_id == "R3"
    assert prim.group_id is not None and prim.group_id == fb.group_id
    assert json.loads(prim.new_value) == {"provider": "codex_cli", "model": "default"}
    assert json.loads(fb.new_value) == [
        {"provider": "claude_cli", "model": "sonnet"},
        {"provider": "claude_cli", "model": "haiku"},
    ]
    assert "7/20" in prim.supporting_metric


def test_r3_not_triggered() -> None:
    policy = _mixed_policy()
    for rows in (
        _r3_rows(6, 20, 0, 10),  # %30 → eşik aşılmadı
        _r3_rows(7, 19, 0, 10),  # n < 20
        _r3_rows(7, 20, 1, 10),  # yedek %10
        _r3_rows(7, 20, 0, 9),  # yedekte az veri
    ):
        assert advise(snap(), policy, inp=StatsInput(telemetry=rows)).mutations == []


# --- R4 ----------------------------------------------------------------------------------------


def test_r4_warnings_never_mutate() -> None:
    slices = [
        StatsSlice(
            role="worker",
            provider="google_cli",
            model_name="gemini",
            task_category="docs",
            calls=20,
            schema_reliability=rate(15, 20),
            tokens_known=5,
            tokens_unknown=15,
        ),
        StatsSlice(role="worker", provider="claude_cli", calls=20, schema_reliability=rate(16, 20)),
    ]
    outs = [
        outcome(
            i,
            task_category="feature",
            final_state=TaskState.ESCALATED if i < 7 else TaskState.APPROVED,
            escalation_reason=EscalationReason.MAX_ATTEMPTS if i < 7 else None,
        )
        for i in range(20)
    ]
    arch = [
        tel(
            500 + i,
            profile_name="architect_wide_context",
            role="planner",
            failure_tag="timeout" if i < 5 else "none",
        )
        for i in range(20)
    ]
    report = advise(snap(slices=slices), POLICY, inp=StatsInput(outcomes=outs, telemetry=arch))
    assert report.mutations == []
    msgs = [w.message for w in report.warnings]
    assert all(w.rule_id == "R4" for w in report.warnings)
    assert any("şema güvenilirliği" in m and "google_cli" in m for m in msgs)
    assert not any("claude_cli/None" in m for m in msgs)  # %80 eşikte uyarı yok
    assert any("token ölçümü" in m and "google_cli" in m for m in msgs)
    assert any("max_attempts" in m and "danışman değiştirmez" in m for m in msgs)
    assert any("architect_wide_context" in m for m in msgs)


def test_r4_below_min_samples_no_warning() -> None:
    s = StatsSlice(role="worker", provider="x", calls=19, schema_reliability=rate(1, 19))
    assert advise(snap(slices=[s]), POLICY).warnings == []


# --- rapor ---------------------------------------------------------------------------------------


def test_report_is_deterministic_and_id_from_snapshot_and_revision() -> None:
    inp = StatsInput(telemetry=_full_verifier_rows(20))
    s = snap(shadow=[row(cand="haiku")])
    a = advise(s, POLICY, inp=inp)
    b = advise(s, POLICY, inp=inp)
    assert a == b and a.model_dump_json() == b.model_dump_json()
    expected = hashlib.sha256(b"abc123default-v1").hexdigest()[:16]
    assert a.report_id == expected == report_id_for("abc123", "default-v1")
    assert len({m.mutation_id for m in a.mutations}) == len(a.mutations)
    assert a.executive_summary.startswith("2 öneri (3 değişiklik")
    assert a.context_suggestions == []


def test_empty_report_summary() -> None:
    report = advise(snap(), POLICY)
    assert report.mutations == [] and report.warnings == []
    assert report.executive_summary.startswith("Uygulanabilir öneri yok.")


def test_every_mutation_applies_individually_or_as_group() -> None:
    inp = StatsInput(
        telemetry=_full_verifier_rows(20),
        outcomes=[outcome(i, first_verify_tier="skip", staging_failed=i < 4) for i in range(20)],
    )
    report = advise(snap(shadow=[row(cand="haiku"), row(cat="test", cand="opus")]), POLICY, inp=inp)
    assert_never_forbidden(report)
    doc = POLICY.model_dump(mode="json")
    units: dict[str, list[Any]] = {}
    for m in report.mutations:
        units.setdefault(m.group_id or m.mutation_id, []).append(m)
    assert len(units) >= 4
    for unit in units.values():
        policy_patch.validate(policy_patch.apply(doc, unit))
