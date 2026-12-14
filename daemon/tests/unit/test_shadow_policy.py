"""Saf gölge örnekleme/değerlendirme kuralları (ADR-007 D1, D5, D6; lab/shadow_policy.py)."""

from datetime import UTC, datetime
from typing import Any

import pytest

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import (
    LabExperiments,
    ModelRef,
    Profile,
    RoutingPolicy,
    RoutingRules,
)
from aios_daemon.contracts.control import VerificationPolicy, VerifyTier
from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.lab import PrimaryFirstAttempt, ShadowJob
from aios_daemon.lab import shadow_policy as sp

SONNET = ModelRef(provider="claude", model="sonnet")
OPUS = ModelRef(provider="claude", model="opus")
HAIKU = ModelRef(provider="claude", model="haiku")
CODEX = ModelRef(provider="codex", model="m")
GPT_EDITOR = ModelRef(provider="codex", model="editor")
FAMILIES: dict[str, ModelFamily] = {"claude": "anthropic", "codex": "openai", "local": "local"}
SALT = "test-salt"


def _policy(
    *,
    enabled: bool = True,
    rate: float = 1.0,
    max_per_day: int = 3,
    candidates: list[ModelRef] | None = None,
    cross: bool = False,
    categories: list[Any] | None = None,
    verifier_chain: list[ModelRef] | None = None,
    drop_full: bool = False,
) -> RoutingPolicy:
    chain = verifier_chain if verifier_chain is not None else [CODEX]
    profiles = {
        "coder_standard": Profile(primary=SONNET),
        "verifier_light": Profile(candidates=list(chain)),
        "verifier_full": Profile(candidates=list(chain)),
    }
    if drop_full:
        del profiles["verifier_full"]
    lab: dict[str, Any] = {
        "shadow_enabled": enabled,
        "shadow_sample_rate": rate,
        "shadow_max_per_day": max_per_day,
        "candidates": candidates if candidates is not None else [OPUS],
    }
    if categories is not None:
        lab["shadow_categories"] = categories
    return RoutingPolicy(
        policy_revision="r1",
        profiles=profiles,
        routing_rules=RoutingRules(by_category={"test": "coder_standard"}),
        verification=VerificationPolicy(require_cross_family=cross),
        lab_experiments=LabExperiments(**lab),
    )


def _task(category: Any = "test", task_id: str = "T1") -> TaskContract:
    return TaskContract(
        task_id=task_id,
        title="t",
        objective="o",
        context_files=[],
        allowed_paths=["tests/**"],
        acceptance_criteria=["ok"],
        task_category=category,
        assigned_profile="coder_standard",
    )


def _primary(
    tier: VerifyTier | None = "light",
    *,
    precheck: bool = True,
    gate: bool | None = True,
    lines: int = 10,
    blocking: int | None = 0,
    verifier: ModelRef | None = CODEX,
) -> PrimaryFirstAttempt:
    needs = tier in ("light", "full")
    return PrimaryFirstAttempt(
        worker=SONNET,
        model_family="anthropic",
        model_name="claude-sonnet",
        precheck_passed=precheck,
        gate_passed=gate if precheck else None,
        verify_tier=tier,
        verifier=verifier if needs else None,
        verifier_profile=f"verifier_{tier}" if needs else None,
        blocking_findings=blocking if needs else None,
        lines_changed=lines,
    )


def _sample(policy: RoutingPolicy, primary: PrimaryFirstAttempt, **kw: Any) -> sp.SampleDecision:
    return sp.should_sample(
        policy,
        kw.get("task", _task()),
        primary,
        kw.get("today", 0),
        kw.get("salt", SALT),
        kw.get("families", FAMILIES),
        run_id=kw.get("run_id", "r1"),
    )


# --- should_sample: her ret nedeni ------------------------------------------------------------


def test_sampled_with_candidate() -> None:
    d = _sample(_policy(), _primary())
    assert d.sample and d.reason == "sampled" and d.candidate == OPUS


def test_disabled_first() -> None:
    # Kapalıyken diğer her koşul da ret olsa nedeni "disabled"dır (sıra D5).
    d = _sample(_policy(enabled=False, rate=0.0), _primary(precheck=False, tier=None), today=99)
    assert not d.sample and d.reason == "disabled" and d.candidate is None


def test_no_candidate_when_only_primary_model() -> None:
    assert _sample(_policy(candidates=[SONNET]), _primary()).reason == "no_candidate"
    assert _sample(_policy(candidates=[]), _primary()).reason == "no_candidate"


def test_no_candidate_when_provider_unknown() -> None:
    ghost = ModelRef(provider="ghost", model="x")
    assert _sample(_policy(candidates=[ghost]), _primary()).reason == "no_candidate"


def test_no_candidate_when_verifier_unresolvable() -> None:
    # Birincil kapıda düştü → iki kademe denetçisi gerekir; verifier_full profili yok.
    primary = _primary(tier=None, gate=False)
    assert _sample(_policy(drop_full=True), primary).reason == "no_candidate"


def test_cross_family_eliminates_same_family_candidate() -> None:
    # Birincil light denetçisi codex (openai); aday da openai → elenir, aday kalmaz.
    policy = _policy(cross=True, candidates=[GPT_EDITOR])
    d = _sample(policy, _primary("light"))
    assert d.reason == "cross_family" and not d.sample


def test_cross_family_keeps_other_family_candidates() -> None:
    policy = _policy(cross=True, candidates=[GPT_EDITOR, OPUS])
    d = _sample(policy, _primary("light"))
    assert d.sample and d.candidate == OPUS


def test_cross_family_not_applied_when_require_false() -> None:
    d = _sample(_policy(cross=False, candidates=[GPT_EDITOR]), _primary("light"))
    assert d.sample and d.candidate == GPT_EDITOR


def test_cross_family_not_applied_for_skip_tier() -> None:
    d = _sample(_policy(cross=True, candidates=[GPT_EDITOR]), _primary("skip"))
    assert d.sample and d.candidate == GPT_EDITOR


def test_cross_family_with_gate_failed_primary_uses_resolved_verifiers() -> None:
    # Kademe yok: verifier_* zinciri [claude, codex]; birincil ailesi (anthropic) dışlanır →
    # denetçi codex (openai); openai aday elenir.
    policy = _policy(cross=True, candidates=[GPT_EDITOR], verifier_chain=[OPUS, CODEX])
    d = _sample(policy, _primary(tier=None, gate=False))
    assert d.reason == "cross_family"


def test_category_filter() -> None:
    d = _sample(_policy(categories=["docs"]), _primary())
    assert d.reason == "category"
    assert _sample(_policy(), _primary(), task=_task("feature")).reason == "category"


def test_too_large() -> None:
    d = _sample(_policy(), _primary(lines=201))
    assert d.reason == "too_large"
    assert _sample(_policy(), _primary(lines=200)).sample


def test_precheck_failed() -> None:
    d = _sample(_policy(), _primary(tier=None, precheck=False))
    assert d.reason == "precheck_failed"


def test_daily_cap_counts_started_and_queued() -> None:
    assert _sample(_policy(max_per_day=3), _primary(), today=3).reason == "daily_cap"
    assert _sample(_policy(max_per_day=3), _primary(), today=2).sample
    assert _sample(_policy(max_per_day=0), _primary(), today=0).reason == "daily_cap"


def test_rate_zero_never_samples() -> None:
    assert _sample(_policy(rate=0.0), _primary()).reason == "rate"


def test_order_cross_family_before_category() -> None:
    policy = _policy(cross=True, candidates=[GPT_EDITOR], categories=["docs"])
    assert _sample(policy, _primary("light")).reason == "cross_family"


# --- belirlenimcilik --------------------------------------------------------------------------


def test_sample_fraction_deterministic_and_salted() -> None:
    a = sp.sample_fraction("s", "r1", "T1")
    assert a == sp.sample_fraction("s", "r1", "T1")
    assert 0.0 <= a < 1.0
    assert a != sp.sample_fraction("s2", "r1", "T1")
    assert a != sp.sample_fraction("s", "r1", "T2")


def test_same_inputs_same_decision() -> None:
    policy = _policy(rate=0.5, candidates=[OPUS, HAIKU])
    first = [_sample(policy, _primary(), task=_task(task_id=f"T{i}")) for i in range(50)]
    again = [_sample(policy, _primary(), task=_task(task_id=f"T{i}")) for i in range(50)]
    assert first == again
    assert {d.reason for d in first} == {"sampled", "rate"}


def test_rate_converges() -> None:
    n = 4000
    hits = sum(sp.sample_fraction(SALT, "run", f"T{i}") < 0.3 for i in range(n))
    assert abs(hits / n - 0.3) < 0.03


def test_pick_candidate_rotates_deterministically() -> None:
    pool = [OPUS, HAIKU]
    picks = [sp.pick_candidate(pool, SALT, "r", f"T{i}") for i in range(200)]
    assert picks == [sp.pick_candidate(pool, SALT, "r", f"T{i}") for i in range(200)]
    assert {p.model for p in picks} == {"opus", "haiku"}
    with pytest.raises(ValueError):
        sp.pick_candidate([], SALT, "r", "T1")


# --- denetçi çözümü ---------------------------------------------------------------------------


def test_resolve_verifiers_skip_light_and_none() -> None:
    policy = _policy(verifier_chain=[OPUS, CODEX], cross=True)
    assert sp.resolve_tier_verifiers(policy, _primary("skip"), FAMILIES) == {}
    light = sp.resolve_tier_verifiers(policy, _primary("light"), FAMILIES)
    assert light is not None and set(light) == {"light"}
    assert light["light"].model == CODEX and light["light"].profile == "verifier_light"
    both = sp.resolve_tier_verifiers(policy, _primary(tier=None, gate=False), FAMILIES)
    assert both is not None and set(both) == {"light", "full"}
    # Çapraz aile: birincil işçi ailesi (anthropic) dışlanır → zincirdeki ikinci model.
    assert all(v.model == CODEX and v.model_family == "openai" for v in both.values())


def test_resolve_verifiers_without_cross_family_takes_chain_head() -> None:
    policy = _policy(verifier_chain=[OPUS, CODEX], cross=False)
    both = sp.resolve_tier_verifiers(policy, _primary(tier=None, gate=False), FAMILIES)
    assert both is not None and both["full"].model == OPUS


def test_resolve_verifiers_unknown_family_is_none() -> None:
    assert sp.resolve_tier_verifiers(_policy(), _primary("light"), {"claude": "anthropic"}) is None


# --- değerlendirme kademesi (D6) --------------------------------------------------------------


def _job(primary: PrimaryFirstAttempt) -> ShadowJob:
    policy = _policy()
    verifiers = sp.resolve_tier_verifiers(policy, primary, FAMILIES)
    assert verifiers is not None
    return ShadowJob(
        experiment_id="x1",
        run_id="r1",
        task_id="T1",
        project_name="demo",
        project_path="/p",
        project_lang="python",
        task_category="test",
        contract=_task(),
        base_commit="abc",
        pinned_ref="refs/aios/lab/x1",
        baseline_key="abc:g",
        candidate=OPUS,
        candidate_family="anthropic",
        primary=primary,
        verification=policy.verification,
        critical_paths=[],
        tier_verifiers=verifiers,
        enqueued_at=datetime(2026, 12, 14, tzinfo=UTC),
    )


def test_eval_primary_tier_kept_when_candidate_fails_gate() -> None:
    job = _job(_primary("light"))
    for gate in (False, None):  # kapıda düştü / kapıya ulaşmadı
        ev = sp.evaluation_tier(job, candidate_gate_passed=gate, candidate_tier=None)
        assert (ev.verify_tier, ev.tier_source, ev.candidate_tier_would_be) == (
            "light",
            "primary",
            None,
        )
        assert ev.verifier is not None and ev.verifier.model == CODEX


def test_eval_primary_tier_with_mismatch_recorded() -> None:
    ev = sp.evaluation_tier(
        _job(_primary("light")), candidate_gate_passed=True, candidate_tier="full"
    )
    assert (ev.verify_tier, ev.tier_source, ev.candidate_tier_would_be) == (
        "light",
        "primary",
        "full",
    )


def test_eval_candidate_source_when_primary_failed_gate() -> None:
    job = _job(_primary(tier=None, gate=False))
    ev = sp.evaluation_tier(job, candidate_gate_passed=True, candidate_tier="full")
    assert (ev.verify_tier, ev.tier_source, ev.candidate_tier_would_be) == (
        "full",
        "candidate",
        "full",
    )
    assert ev.verifier is not None and ev.verifier.profile == "verifier_full"
    none = sp.evaluation_tier(job, candidate_gate_passed=False, candidate_tier=None)
    assert (none.verify_tier, none.tier_source, none.verifier) == (None, None, None)


def test_eval_skip_primary_has_no_verifier() -> None:
    ev = sp.evaluation_tier(
        _job(_primary("skip")), candidate_gate_passed=True, candidate_tier="light"
    )
    assert (ev.verify_tier, ev.tier_source, ev.candidate_tier_would_be) == (
        "skip",
        "primary",
        "light",
    )
    assert ev.verifier is None and not ev.needs_verifier


def test_eval_requires_candidate_tier_when_gate_passed() -> None:
    with pytest.raises(ValueError):
        sp.evaluation_tier(_job(_primary("light")), candidate_gate_passed=True, candidate_tier=None)


@pytest.mark.parametrize(
    ("precheck", "gate", "tier", "blocking", "expected"),
    [
        (True, True, "skip", None, True),
        (True, True, "light", 0, True),
        (True, True, "light", 1, False),
        (True, True, "full", None, False),  # denetçi sonucu yok → geçmedi
        (True, False, "light", 0, False),
        (False, None, None, None, False),
    ],
)
def test_candidate_first_pass_same_definition(
    precheck: bool, gate: bool | None, tier: VerifyTier | None, blocking: int | None, expected: bool
) -> None:
    got = sp.candidate_first_pass(
        precheck_passed=precheck, gate_passed=gate, verify_tier=tier, blocking_findings=blocking
    )
    assert got is expected


def test_compare_quality_only() -> None:
    assert sp.compare(False, True) == "candidate"
    assert sp.compare(True, False) == "primary"
    assert sp.compare(True, True) == "tie" and sp.compare(False, False) == "tie"
