"""Saf istatistik motoru (ADR-007 D8, A adımı). Beklenen değerler fikstür kurallarından elle
hesaplanmıştır (``tests/fixtures/lab_synthetic.py`` başlığı)."""

from datetime import timedelta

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
from aios_daemon.lab import stats
from aios_daemon.lab.stats import (
    compute,
    mcnemar_exact,
    outcome_first_pass,
    percentile_nearest_rank,
    policy_revision_label,
    rate,
    tier_mismatch_counts,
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
    lo, hi = wilson(5, 10)
    assert lo == pytest.approx(0.2366, abs=1e-4)
    assert hi == pytest.approx(0.7634, abs=1e-4)
    lo, hi = wilson(0, 10)
    assert lo == 0.0
    assert hi == pytest.approx(3.8416 / 13.8416, abs=1e-9)
    assert wilson(10, 10)[1] == 1.0
    with pytest.raises(ValueError):
        wilson(0, 0)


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
    counts = tier_mismatch_counts(exps)
    assert counts[("claude", "claude-opus", "claude", "claude-sonnet", "feature")] == 3
    assert counts[("claude", "claude-opus", "claude", "claude-sonnet", None)] == 3
    assert counts[("claude", "claude-opus", "codex", "gpt-5", "bugfix")] == 0
    # Uyuşmazlıklı deneyler eşleştirmeden çıkarılmaz: tam tabloda n = 20, onlarsız 17.
    full = next(r for r in snap.shadow if r.task_category == "feature")
    assert full.n == 20
    without = compute(StatsInput(experiments=[e for e in exps if not e.tier_mismatch]))
    row = next(r for r in without.shadow if r.task_category == "feature")
    assert row.n == 17


def test_shadow_token_ratio_none_when_unknown() -> None:
    exps = [
        e.model_copy(update={"candidate_tokens_in": None})
        for e in syn.experiments()
        if e.status == "completed"
    ]
    snap = compute(StatsInput(experiments=exps))
    assert all(r.median_token_ratio is None for r in snap.shadow)


# --- eskalasyon, kademe kaçırma, devre --------------------------------------------------------


def test_escalation_reasons(snap: LabStatsSnapshot) -> None:
    assert snap.escalation_reasons == {"blocked": 1, "max_attempts": 3, "no_progress": 1}
    assert list(snap.escalation_reasons) == sorted(snap.escalation_reasons)


def test_tier_miss(snap: LabStatsSnapshot) -> None:
    assert list(snap.tier_miss) == ["skip", "light"]
    skip, light = snap.tier_miss["skip"], snap.tier_miss["light"]
    assert (skip.k, skip.n, light.k, light.n) == (2, 10, 2, 10)
    assert skip.value == pytest.approx(0.2)


def test_tier_miss_denominator_only_reached_staging() -> None:
    o = syn.outcome(1)
    escalated = o.model_copy(
        update={"run_id": "x", "final_state": TaskState.ESCALATED, "staging_failed": False}
    )
    snap = compute(StatsInput(outcomes=[o, escalated]))
    assert (snap.tier_miss["skip"].k, snap.tier_miss["skip"].n) == (1, 1)
    assert snap.tier_miss["light"].n == 0 and snap.tier_miss["light"].value is None


def test_circuit_summary(snap: LabStatsSnapshot) -> None:
    by = {c.provider: c for c in snap.circuit}
    assert list(by) == ["codex", "gemini"]
    assert (by["codex"].opened, by["codex"].by_reason, by["codex"].open_seconds) == (
        2,
        {"quota_limit": 2},
        900.0,
    )
    assert (by["gemini"].opened, by["gemini"].open_seconds) == (1, 0.0)


def test_circuit_open_interval_uses_injected_now() -> None:
    inp = syn.synthetic_input()
    now_ts = (syn.CIRCUIT_T0 + timedelta(seconds=2500)).timestamp()
    by = {c.provider: c for c in compute(inp, now_ts=now_ts).circuit}
    assert by["gemini"].open_seconds == 500.0
    assert by["codex"].open_seconds == 900.0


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
    assert all(r.n == 0 and r.insufficient_data for r in snap.tier_miss.values())
    assert len(snap.snapshot_hash) == 64


def test_fixture_has_fifty_runs() -> None:
    inp = syn.synthetic_input()
    assert len({o.run_id for o in inp.outcomes}) == syn.N_RUNS == 50
    assert len({t.run_id for t in inp.telemetry}) == 49  # 48 hiç denenmedi
