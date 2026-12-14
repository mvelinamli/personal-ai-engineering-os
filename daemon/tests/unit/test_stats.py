"""Saf istatistik motoru (ADR-007 D8, A adımı). Beklenen değerler fikstür kurallarından elle
hesaplanmıştır (``tests/fixtures/lab_synthetic.py`` başlığı)."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from aios_daemon.contracts.config import POLICY_REVISION_UNKNOWN
from aios_daemon.contracts.lab import (
    CircuitEvent,
    LabStatsSnapshot,
    StatsInput,
    StatsParams,
    StatsSlice,
    TaskOutcome,
)
from aios_daemon.contracts.run import TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.lab import stats
from aios_daemon.lab.stats import (
    compute,
    mcnemar_exact,
    outcome_first_pass,
    percentile_nearest_rank,
    policy_revision_label,
    rate,
    wilson,
)
from tests.fixtures import lab_synthetic as syn


@pytest.fixture(scope="module")
def snap() -> LabStatsSnapshot:
    return compute(syn.synthetic_input())


def _slice(snap: LabStatsSnapshot, **key: str | None) -> StatsSlice:
    hits = [s for s in snap.slices if all(getattr(s, f) == v for f, v in key.items())]
    assert len(hits) == 1, hits
    return hits[0]


# --- temel istatistik -----------------------------------------------------------------------


def test_wilson_reference_values() -> None:
    z = StatsParams().z
    lo, hi = wilson(5, 10, z)
    assert lo == pytest.approx(0.2366, abs=1e-4)
    assert hi == pytest.approx(0.7634, abs=1e-4)
    lo, hi = wilson(0, 10, z)
    assert lo == 0.0
    assert hi == pytest.approx(3.8416 / 13.8416, abs=1e-9)
    assert wilson(10, 10, z)[1] == 1.0
    with pytest.raises(ValueError):
        wilson(0, 0, z)
    # z tek kaynaktan: StatsParams.z değişirse aralık değişir.
    wide = rate(5, 10, StatsParams(z=2.58))
    assert wide.ci_low is not None and wide.ci_low < 0.2366 - 0.03


def test_rate_insufficient_below_display_threshold() -> None:
    params = StatsParams()
    assert rate(9, 9, params).insufficient_data is True
    r = rate(9, 10, params)
    assert (r.insufficient_data, r.value) == (False, 0.9)
    empty = rate(0, 0, params)
    assert empty.value is None and empty.ci_low is None and empty.insufficient_data
    custom = rate(4, 5, StatsParams(min_samples_display=5, min_samples_advise=5))
    assert custom.insufficient_data is False


@pytest.mark.parametrize(
    ("b", "c", "p"),
    [
        (8, 1, 20 / 512),  # 2·(C(9,0)+C(9,1))/2^9
        (1, 8, 20 / 512),  # simetrik
        (0, 0, 1.0),
        (1, 1, 1.0),  # 2·(3/4) → kırpılır
        (5, 0, 2 / 32),
        (10, 2, 2 * (1 + 12 + 66) / 4096),
    ],
)
def test_mcnemar_exact(b: int, c: int, p: float) -> None:
    assert mcnemar_exact(b, c) == pytest.approx(p, abs=1e-15)


def test_percentile_nearest_rank() -> None:
    assert percentile_nearest_rank([], 0.9) is None
    assert percentile_nearest_rank([5], 0.9) == 5.0
    assert percentile_nearest_rank(list(range(1, 11)), 0.9) == 9.0
    assert percentile_nearest_rank([3, 1, 2], 0.5) == 2.0


def test_policy_revision_label() -> None:
    assert policy_revision_label(POLICY_REVISION_UNKNOWN) == "bilinmiyor"
    assert policy_revision_label(None) == "tüm revizyonlar"
    assert policy_revision_label("r7") == "r7"


# --- dilimler (FPY, başarı, retry, scope, schema, token, süre) ------------------------------


def test_slice_claude_feature_worker(snap: LabStatsSnapshot) -> None:
    s = _slice(snap, task_category="feature", role="worker", provider="claude")
    # i = 0..14: 15 görev + 2. denemeler (0, 4, 8, 12, 9) = 20 çağrı.
    assert (s.calls, s.profile_name, s.project_lang) == (20, "default", "python")
    assert s.success is not None and (s.success.k, s.success.n) == (14, 15)  # 9 eskale
    # 1. denemede onaylanan 10 görev − staging düşen {1, 2, 6, 7} = 6.
    assert s.fpy is not None and (s.fpy.k, s.fpy.n) == (6, 15)
    assert s.retry_amplification == pytest.approx(18 / 14)
    assert s.scope_discipline is not None and (s.scope_discipline.k, s.scope_discipline.n) == (
        18,
        20,
    )
    assert s.schema_reliability is not None and s.schema_reliability.value == 1.0
    assert (s.tokens_known, s.tokens_unknown) == (20, 0)
    assert s.avg_tokens_in == 1000.0 and s.median_tokens_out == 200.0
    assert s.avg_prompt_chars == 4000.0
    assert s.insufficient_data is False


def test_slice_codex_tokens_unknown_not_fabricated(snap: LabStatsSnapshot) -> None:
    s = _slice(snap, task_category="feature", role="worker", provider="codex")
    # 15..19: 15, 16 (×2), 17, 18, 19 (×2) = 7 bilinmeyen; ortalama yalnız bilinenlerden.
    assert (s.calls, s.tokens_known, s.tokens_unknown) == (21, 14, 7)
    assert s.avg_tokens_in == 1000.0
    assert s.fpy is not None and (s.fpy.k, s.fpy.n) == (9, 15)
    assert s.success is not None and (s.success.k, s.success.n) == (13, 15)
    assert s.scope_discipline is not None and s.scope_discipline.k == 20  # i = 20


def test_slice_legacy_first_pass_fallback_and_small_sample(snap: LabStatsSnapshot) -> None:
    s = _slice(snap, project_lang="typescript", role="worker")
    # i = 40..49, 48 hiç denenmedi → 9 görev; 47 first_pass=None → attempts==1 ∧ APPROVED.
    assert s.fpy is not None and (s.fpy.k, s.fpy.n) == (6, 9)
    assert s.fpy.insufficient_data is True  # 9 < 10: yetersiz örnek, değer yine var
    assert s.fpy.value == pytest.approx(6 / 9)
    assert s.insufficient_data is False  # çağrı sayısı 12 ≥ 10


def test_never_attempted_task_creates_no_slice(snap: LabStatsSnapshot) -> None:
    assert all(s.calls > 0 or s.fpy is not None for s in snap.slices)
    assert not any(s.role is None for s in snap.slices)


def test_verifier_schema_reliability_and_duration(snap: LabStatsSnapshot) -> None:
    v = _slice(snap, task_category="feature", role="verifier", provider="claude")
    # codex işçileri (15..29) denetimi: 18 satır; 20 iki denemede de schema_valid=False.
    assert v.calls == 18
    assert v.schema_reliability is not None and v.schema_reliability.k == 16
    assert v.scope_discipline is None and v.fpy is None  # yalnız işçi / görev metriği
    assert (v.avg_duration_ms, v.median_duration_ms, v.p90_duration_ms) == (500.0, 500.0, 500.0)
    w = _slice(snap, task_category="feature", role="worker", provider="claude")
    assert w.p90_duration_ms == 6000.0 and w.median_duration_ms == 3500.0


def test_outcome_without_worker_telemetry_falls_back_to_task_slice() -> None:
    inp = syn.synthetic_input()
    lonely = syn.outcome(3).model_copy(update={"run_id": "run-x"})
    snap = compute(inp.model_copy(update={"outcomes": [lonely]}))
    s = _slice(snap, role=None)
    assert (s.calls, s.provider, s.model_name, s.profile_name) == (0, None, None, "default")
    assert s.fpy is not None and (s.fpy.k, s.fpy.n) == (1, 1)
    assert s.insufficient_data is True


def test_outcome_attributed_to_last_first_attempt_worker() -> None:
    """Yedeğe geçişte 1. deneme sonucunu üreten son işçi çağrısının dilimi sayılır."""
    inp = syn.synthetic_input()
    tel = [t for t in inp.telemetry if t.run_id == "run-03"]
    w = next(t for t in tel if t.role == "worker")
    fallback = w.model_copy(
        update={
            "event_id": "e-03-1-worker-fb",
            "provider": "gemini",
            "model_family": "google",
            "model_name": "gemini-pro",
            "started_at": w.started_at + timedelta(minutes=1),
        }
    )
    snap = compute(StatsInput(telemetry=[*tel, fallback], outcomes=[syn.outcome(3)]))
    g = _slice(snap, provider="gemini")
    c = _slice(snap, provider="claude", role="worker")
    assert g.fpy is not None and g.fpy.n == 1
    assert c.fpy is None


def test_outcome_first_pass_definition() -> None:
    o = syn.outcome(1)  # skip kademesi, 1. denemede geçti ama staging'de düştü
    assert o.first_pass is True and outcome_first_pass(o) is False
    assert outcome_first_pass(syn.outcome(3)) is True
    assert outcome_first_pass(syn.outcome(9)) is False  # eskale
    legacy_fail = TaskOutcome.model_validate(
        syn.outcome(3).model_dump() | {"first_pass": None, "attempts": 2}
    )
    assert outcome_first_pass(legacy_fail) is False


def test_shadow_lane_telemetry_ignored() -> None:
    inp = syn.synthetic_input()
    w = inp.telemetry[0]
    shadow = w.model_validate(
        w.model_dump() | {"event_id": "s1", "lane": "shadow", "experiment_id": "xa-00"}
    )
    base = compute(inp)
    with_shadow = compute(inp.model_copy(update={"telemetry": [*inp.telemetry, shadow]}))
    assert with_shadow.slices == base.slices
    assert with_shadow.snapshot_hash == base.snapshot_hash


# --- çapraz aile ------------------------------------------------------------------------------


def test_cross_family_catch_rate(snap: LabStatsSnapshot) -> None:
    rows = {(r.worker_family, r.verifier_family): r.catch_rate for r in snap.cross_family}
    assert list(rows) == [("anthropic", "openai"), ("openai", "anthropic")]
    # codex işçileri: 12 (1. deneme, skip 16/21/26 hariç) + 6 (2. deneme) denetim; bloklayan
    # 1. deneme 19, 20, 24, 28, 29 + 2. deneme 19, 29 = 7.
    oa = rows[("openai", "anthropic")]
    assert (oa.k, oa.n) == (7, 18)


# --- gölge liderlik tablosu (McNemar, parity, kademe uyuşmazlığı) ---------------------------


def test_shadow_leaderboard_group_a(snap: LabStatsSnapshot) -> None:
    row = next(
        r
        for r in snap.shadow
        if r.primary_model == "claude-sonnet" and r.task_category == "feature"
    )
    # 5 tamamlanmamış deney (error/preempted/dropped/skipped_quota) sayılmaz.
    assert row.n == 20
    assert (row.discordant_candidate, row.discordant_primary, row.both_failed) == (8, 1, 2)
    assert row.mcnemar_p == pytest.approx(20 / 512)
    assert (row.parity.k, row.candidate_fpy.k, row.primary_fpy.k) == (19, 17, 10)
    assert row.parity.ci_low is not None and row.parity.ci_low < 0.95 < (row.parity.ci_high or 0)
    assert row.median_token_ratio == pytest.approx(0.875)
    assert row.insufficient_data is False


def test_shadow_candidate_tier_source_pairs_are_matched(snap: LabStatsSnapshot) -> None:
    """Birincil kapıda düştüğünde (tier_source="candidate") b yapısal olarak sıfırlanmaz."""
    exps = [
        e for e in syn.experiments() if e.status == "completed" and e.task_category == "feature"
    ]
    cand_src = [e for e in exps if e.tier_source == "candidate"]
    assert len(cand_src) == 5  # A grubu: birincil düştü ∧ çift j → 0, 2, 4, 6, 18
    only = compute(StatsInput(experiments=cand_src))
    row = next(r for r in only.shadow if r.task_category == "feature")
    assert row.discordant_candidate == len(
        [e for e in cand_src if e.candidate_first_pass and not e.primary_first_pass]
    )
    assert row.discordant_candidate > 0


def test_shadow_small_group_insufficient(snap: LabStatsSnapshot) -> None:
    row = next(r for r in snap.shadow if r.primary_model == "gpt-5" and r.task_category == "bugfix")
    assert row.n == 6 and row.insufficient_data is True
    assert row.mcnemar_p == 1.0
    assert row.parity.insufficient_data is True


def test_shadow_total_rows_per_pair(snap: LabStatsSnapshot) -> None:
    totals = [r for r in snap.shadow if r.task_category is None]
    assert [(r.primary_model, r.n) for r in totals] == [("claude-sonnet", 20), ("gpt-5", 6)]
    # Sıra: kategori dilimleri önce, toplam (None) en sonda — anahtar başına deterministik.
    keys = [(r.primary_model, r.task_category) for r in snap.shadow]
    assert keys == [
        ("claude-sonnet", "feature"),
        ("claude-sonnet", None),
        ("gpt-5", "bugfix"),
        ("gpt-5", None),
    ]


def test_tier_mismatch_counted_not_excluded(snap: LabStatsSnapshot) -> None:
    exps = syn.experiments()
    counts = {(r.primary_model, r.task_category): r.tier_mismatch for r in snap.shadow}
    assert counts == {
        ("claude-sonnet", "feature"): 3,
        ("claude-sonnet", None): 3,
        ("gpt-5", "bugfix"): 0,
        ("gpt-5", None): 0,
    }
    # Uyuşmazlıklı deneyler eşleştirmeden çıkarılmaz: tam tabloda n = 20, onlarsız 17.
    full = next(r for r in snap.shadow if r.task_category == "feature")
    assert full.n == 20
    without = compute(StatsInput(experiments=[e for e in exps if not e.tier_mismatch]))
    row = next(r for r in without.shadow if r.task_category == "feature")
    assert (row.n, row.tier_mismatch) == (17, 0)


def test_token_ratio_sample_count(snap: LabStatsSnapshot) -> None:
    a = next(r for r in snap.shadow if r.task_category == "feature")
    assert a.token_ratio_n == 18  # j = 0, 1 aday token bilinmiyor


def test_shadow_token_ratio_none_when_unknown() -> None:
    exps = [
        e.model_copy(update={"candidate_tokens_in": None})
        for e in syn.experiments()
        if e.status == "completed"
    ]
    snap = compute(StatsInput(experiments=exps))
    assert all(r.median_token_ratio is None and r.token_ratio_n == 0 for r in snap.shadow)


# --- eskalasyon, kademe kaçırma, devre --------------------------------------------------------


def test_escalation_reasons(snap: LabStatsSnapshot) -> None:
    assert snap.escalation_reasons == {"blocked": 1, "max_attempts": 3, "no_progress": 1}
    assert list(snap.escalation_reasons) == sorted(snap.escalation_reasons)


def test_escalation_by_category(snap: LabStatsSnapshot) -> None:
    rows = {e.task_category: (e.attempted, e.by_reason) for e in snap.escalation_by_category}
    # bugfix: i = 30..49, 48 hiç denenmedi → 19 payda.
    assert rows == {
        "bugfix": (19, {"blocked": 1, "no_progress": 1}),
        "feature": (30, {"max_attempts": 3}),
    }


def test_escalation_never_attempted_excluded() -> None:
    o = syn.outcome(9).model_copy(update={"attempts": 0})
    snap = compute(StatsInput(outcomes=[o]))
    assert snap.escalation_reasons == {} and snap.escalation_by_category == []


def test_tier_miss(snap: LabStatsSnapshot) -> None:
    assert list(snap.tier_miss) == ["skip", "light"]
    skip, light = snap.tier_miss["skip"], snap.tier_miss["light"]
    assert (skip.k, skip.n, light.k, light.n) == (2, 10, 2, 10)
    assert skip.value == pytest.approx(0.2)


def test_tier_miss_by_category(snap: LabStatsSnapshot) -> None:
    got = [(r.tier, r.task_category, r.miss.k, r.miss.n) for r in snap.tier_miss_by_category]
    # skip: 1, 6, 11, 16, 21, 26 (feature; düşen 1, 6) + 31, 36, 41, 46; light: +1 kaydırma.
    assert got == [
        ("skip", "bugfix", 0, 4),
        ("skip", "feature", 2, 6),
        ("light", "bugfix", 0, 4),
        ("light", "feature", 2, 6),
    ]
    # Toplamla aynı tanım (tek metrik tanımı).
    for tier in ("skip", "light"):
        rows = [r.miss for r in snap.tier_miss_by_category if r.tier == tier]
        assert sum(r.k for r in rows) == snap.tier_miss[tier].k
        assert sum(r.n for r in rows) == snap.tier_miss[tier].n


def test_tier_miss_denominator_only_reached_staging() -> None:
    o = syn.outcome(1)
    escalated = o.model_copy(
        update={"run_id": "x", "final_state": TaskState.ESCALATED, "staging_failed": False}
    )
    snap = compute(StatsInput(outcomes=[o, escalated]))
    assert (snap.tier_miss["skip"].k, snap.tier_miss["skip"].n) == (1, 1)
    assert snap.tier_miss["light"].n == 0 and snap.tier_miss["light"].value is None
    [by_cat] = snap.tier_miss_by_category
    assert (by_cat.tier, by_cat.miss.k, by_cat.miss.n) == ("skip", 1, 1)


def test_circuit_summary(snap: LabStatsSnapshot) -> None:
    by = {c.provider: c for c in snap.circuit}
    assert list(by) == ["codex", "gemini"]
    assert (by["codex"].opened, by["codex"].by_reason, by["codex"].open_seconds) == (
        2,
        {"quota_limit": 2},
        900.0,
    )
    assert (by["gemini"].opened, by["gemini"].open_seconds) == (1, 0.0)


def test_circuit_still_open_reports_open_since_not_wall_clock(snap: LabStatsSnapshot) -> None:
    """Açık kalan aralık süreye katılmaz; açılış anı açık alan (snapshot saatten bağımsız)."""
    by = {c.provider: c for c in snap.circuit}
    assert by["gemini"].open_since == syn.CIRCUIT_T0 + timedelta(seconds=2000)
    assert by["codex"].open_since is None


def test_circuit_events_order_independent() -> None:
    inp = syn.synthetic_input()
    rev: list[CircuitEvent] = list(reversed(inp.circuit_events))
    assert compute(inp.model_copy(update={"circuit_events": rev})).circuit == compute(inp).circuit


# --- üst veri, determinizm, saflık ------------------------------------------------------------


def test_metadata_and_skipped_rows_passthrough() -> None:
    inp = syn.synthetic_input(skipped_rows=3, window_days=7)
    snap = compute(inp)
    assert (snap.project, snap.window_days, snap.skipped_rows) == ("demo", 7, 3)
    assert snap.params == StatsParams()
    unknown = compute(StatsInput(policy_revision=POLICY_REVISION_UNKNOWN))
    assert unknown.policy_revision == POLICY_REVISION_UNKNOWN
    assert policy_revision_label(unknown.policy_revision) == "bilinmiyor"


def test_params_threshold_changes_flags() -> None:
    params = StatsParams(min_samples_display=5, min_samples_advise=20)
    snap = compute(syn.synthetic_input(), params)
    row = next(r for r in snap.shadow if r.primary_model == "gpt-5")
    assert row.insufficient_data is False
    assert snap.params == params


def test_deterministic_and_hash() -> None:
    a = compute(syn.synthetic_input())
    b = compute(syn.synthetic_input())
    assert a.model_dump_json() == b.model_dump_json()
    assert len(a.snapshot_hash) == 64
    assert a.snapshot_hash == stats.snapshot_hash(a)
    # Girdi sırası sonucu değiştirmez (dilim/liderlik sıralı).
    inp = syn.synthetic_input()
    shuffled = inp.model_copy(
        update={
            "telemetry": list(reversed(inp.telemetry)),
            "outcomes": list(reversed(inp.outcomes)),
            "experiments": list(reversed(inp.experiments)),
        }
    )
    assert compute(shuffled).model_dump_json() == a.model_dump_json()
    # Farklı girdi → farklı özet.
    assert compute(syn.synthetic_input(skipped_rows=1)).snapshot_hash != a.snapshot_hash


def test_empty_input() -> None:
    snap = compute(StatsInput())
    assert snap.slices == [] and snap.shadow == [] and snap.circuit == []
    assert snap.cross_family == [] and snap.escalation_reasons == {}
    assert snap.full_verify == [] and snap.provider_calls == [] and snap.tier_miss_by_category == []
    assert snap.architect_timeout.n == 0 and snap.architect_timeout.insufficient_data
    assert all(r.n == 0 and r.insufficient_data for r in snap.tier_miss.values())
    assert len(snap.snapshot_hash) == 64


def test_fixture_has_fifty_runs() -> None:
    inp = syn.synthetic_input()
    assert len({o.run_id for o in inp.outcomes}) == syn.N_RUNS == 50
    assert len({t.run_id for t in inp.telemetry}) == 49  # 48 hiç denenmedi


# --- danışman toplamları (D8 tek tanım; D9 R2–R4) --------------------------------------------

T1 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def _row(eid: str, **kw: Any) -> ExecutionTelemetry:
    base: dict[str, Any] = {
        "event_id": eid,
        "run_id": "r",
        "task_id": "t1",
        "project_name": "p",
        "project_lang": "python",
        "role": "worker",
        "profile_name": "default",
        "task_category": "feature",
        "attempt": 1,
        "provider": "claude",
        "model_family": "anthropic",
        "model_name": "claude-sonnet",
        "started_at": T1,
        "duration_ms": 700,
        "prompt_chars": 10,
        "tokens_in": 100,
        "tokens_out": 20,
        "process_exit_code": 0,
        "schema_valid": True,
    }
    base.update(kw)
    return ExecutionTelemetry.model_validate(base)


def _verifier(eid: str, started_at: datetime, blocking: int) -> ExecutionTelemetry:
    return _row(
        eid,
        role="verifier",
        profile_name="verifier",
        verify_tier="full",
        blocking_findings=blocking,
        started_at=started_at,
    )


def test_provider_calls_and_failure_tags(snap: LabStatsSnapshot) -> None:
    rows = {(r.profile_name, r.provider): r for r in snap.provider_calls}
    # Dilim sayılarıyla aynı: default/claude 20 çağrı (scope 4, 8), default/codex 21 (scope 20).
    assert (rows[("default", "claude")].calls, rows[("default", "claude")].failure_tags) == (
        20,
        {"scope_violation": 2},
    )
    assert rows[("default", "codex")].failure_tags == {"scope_violation": 1}
    assert rows[("default", "codex")].calls == 21
    assert all("none" not in r.failure_tags for r in snap.provider_calls)


def test_architect_timeout_rate() -> None:
    rows = [
        _row(f"a{i}", profile_name="architect_wide_context", role="planner", failure_tag=tag)
        for i, tag in enumerate(["timeout", "timeout", "none", "quota_limit"])
    ]
    snap = compute(StatsInput(telemetry=[*rows, _row("w", failure_tag="timeout")]))
    assert (snap.architect_timeout.k, snap.architect_timeout.n) == (2, 4)
    arch = next(r for r in snap.provider_calls if r.profile_name == "architect_wide_context")
    assert arch.failure_tags == {"quota_limit": 1, "timeout": 2}


def test_full_verify_streak_with_naive_aware_mix() -> None:
    """Naive (UTC kabul) ve farklı ofsetli aware zamanlar UTC'de sıralanır."""
    plus2 = timezone(timedelta(hours=2))
    plus1 = timezone(timedelta(hours=1))
    rows = [
        _verifier("v1", datetime(2026, 12, 2, 11, 0, tzinfo=plus2), 0),  # 09:00Z
        _verifier("v2", datetime(2026, 12, 2, 10, 0), 1),  # naive → 10:00Z
        _verifier("v3", datetime(2026, 12, 2, 12, 0, tzinfo=plus1), 0),  # 11:00Z
    ]
    [fv] = compute(StatsInput(telemetry=rows)).full_verify
    assert (fv.task_category, fv.full_verifications, fv.recent_n) == ("feature", 3, 3)
    assert (fv.recent_blocking, fv.zero_streak, fv.recent_window) == (1, 1, 20)
    assert compute(StatsInput(telemetry=list(reversed(rows)))).full_verify == [fv]


def test_full_verify_recent_window_and_tie_break_by_event_id() -> None:
    rows = [_verifier(f"v{i:02d}", T1 + timedelta(minutes=i), 1 if i == 0 else 0) for i in range(5)]
    # Aynı started_at: event_id sırası ("x-a" blocking 1, "x-b" 0) → en yeni "x-b".
    tie = [
        _verifier("x-b", T1 + timedelta(hours=1), 0),
        _verifier("x-a", T1 + timedelta(hours=1), 3),
    ]
    params = StatsParams(recent_full_window=4)
    [fv] = compute(StatsInput(telemetry=rows + tie), params).full_verify
    assert (fv.full_verifications, fv.recent_n, fv.recent_window) == (7, 4, 4)
    assert (fv.recent_blocking, fv.zero_streak) == (3, 1)
    # Bilinmeyen bulgu sayısı ve full dışı kademe sayılmaz.
    other = [
        _row("n1", role="verifier", verify_tier="full", blocking_findings=None),
        _row("l1", role="verifier", verify_tier="light", blocking_findings=2),
    ]
    assert compute(StatsInput(telemetry=other)).full_verify == []


def test_first_worker_tie_break_by_event_id() -> None:
    """Aynı started_at'te 1. deneme işçisi event_id sırasıyla sonuncudur (deterministik)."""
    a = _row("w-a", provider="codex", model_name="gpt-5", run_id="run-03")
    b = _row("w-b", provider="gemini", model_name="gemini-pro", run_id="run-03")
    out = syn.outcome(3)
    for tel in ([a, b], [b, a]):
        snap = compute(StatsInput(telemetry=tel, outcomes=[out]))
        owner = next(s for s in snap.slices if s.fpy is not None)
        assert owner.provider == "gemini"


def test_tokens_out_only_unknown_and_single_sample_p90() -> None:
    snap = compute(StatsInput(telemetry=[_row("w1", tokens_out=None)]))
    [s] = snap.slices
    assert (s.tokens_known, s.tokens_unknown) == (0, 1)
    assert s.avg_tokens_in is None and s.avg_tokens_out is None
    assert (s.median_duration_ms, s.p90_duration_ms) == (700.0, 700.0)


def test_empty_provider_goes_to_unknown_slice() -> None:
    """Sıkıştırıcı istisnası / "uygun aday yok" satırı (provider="") ayrı bir boş dilim açmaz."""
    rows = [
        _row("c1", role="compressor", provider="", model_name="", failure_tag="timeout"),
        _row("w1"),
    ]
    snap = compute(StatsInput(telemetry=rows))
    assert not any(s.provider == "" for s in snap.slices)
    unk = next(s for s in snap.slices if s.role == "compressor")
    assert (unk.provider, unk.model_name, unk.calls) == ("bilinmiyor", "bilinmiyor", 1)
    assert {r.provider for r in snap.provider_calls} == {"bilinmiyor", "claude"}
