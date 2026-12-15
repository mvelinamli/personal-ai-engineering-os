"""Faz 7 B0 sözleşmeleri (ADR-007): gölge deney, örnekleme, istatistik, danışman, revizyon."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import (
    POLICY_REVISION_UNKNOWN,
    SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT,
    LabExperiments,
    ModelRef,
    RoutingPolicy,
)
from aios_daemon.contracts.control import VerificationPolicy
from aios_daemon.contracts.lab import (
    SHADOW_REASON_DAILY_CAP,
    SHADOW_REASON_INTERRUPTED,
    PolicyApplyRequest,
    PolicyRevision,
    PrimaryFirstAttempt,
    Rate,
    ResolvedVerifier,
    SampleDecision,
    ShadowExperimentRecord,
    ShadowJob,
    ShadowLeaderboardRow,
    StatsParams,
    TaskOutcome,
    compare_first_pass,
    is_first_pass,
    shadow_stub_record,
)
from aios_daemon.contracts.run import TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry

T0 = datetime(2026, 12, 14, tzinfo=UTC)
SONNET = ModelRef(provider="claude_cli", model="sonnet")
OPUS = ModelRef(provider="claude_cli", model="opus")
HAIKU = ModelRef(provider="claude_cli", model="haiku")


@pytest.mark.parametrize(
    ("precheck", "gate", "tier", "blocking", "expected"),
    [
        (True, True, "skip", None, True),  # skip: yalnız kapı
        (True, True, "light", 0, True),
        (True, True, "full", 1, False),  # blocker/major bulgu
        (True, True, "full", None, False),  # denetçi sonucu yok (çağrı hatası) → geçmedi
        (True, False, "skip", None, False),
        (True, None, None, None, False),
        (False, True, "skip", None, False),
    ],
)
def test_is_first_pass_definition(
    precheck: bool, gate: bool | None, tier: Any, blocking: int | None, expected: bool
) -> None:
    got = is_first_pass(
        precheck_passed=precheck, gate_passed=gate, verify_tier=tier, blocking_findings=blocking
    )
    assert got is expected


def test_compare_first_pass_table() -> None:
    assert compare_first_pass(primary=False, candidate=True) == "candidate"
    assert compare_first_pass(primary=True, candidate=False) == "primary"
    assert compare_first_pass(primary=True, candidate=True) == "tie"
    assert compare_first_pass(primary=False, candidate=False) == "tie"


def _record(**kw: Any) -> ShadowExperimentRecord:
    base: dict[str, Any] = {
        "experiment_id": "x1",
        "run_id": "r1",
        "task_id": "W1",
        "project_name": "demo",
        "project_lang": "python",
        "task_category": "test",
        "status": "completed",
        "verify_tier": "full",
        "tier_source": "primary",
        "candidate_tier_would_be": "full",
        "verifier_provider": "claude_cli",
        "verifier_model": "sonnet",
        "primary_provider": "claude_cli",
        "primary_model": "sonnet",
        "primary_family": "anthropic",
        "primary_first_pass": True,
        "primary_gate_passed": True,
        "candidate_provider": "claude_cli",
        "candidate_model": "opus",
        "candidate_family": "anthropic",
        "candidate_first_pass": True,
        "candidate_precheck_passed": True,
        "candidate_gate_passed": True,
        "candidate_blocking_findings": 0,
        "llm_calls": 2,
        "winner": "tie",
        "created_at": T0,
    }
    base.update(kw)
    return ShadowExperimentRecord.model_validate(base)


def test_shadow_record_consistency_rules() -> None:
    assert _record().winner == "tie"
    assert SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT == 2
    with pytest.raises(ValidationError, match="less than or equal to 2"):
        _record(llm_calls=3)
    with pytest.raises(ValidationError, match="verifier-less"):
        _record(verify_tier="skip", candidate_blocking_findings=None, llm_calls=2)
    with pytest.raises(ValidationError, match="is_first_pass"):
        _record(candidate_blocking_findings=1)  # major bulgu varken first_pass=True olamaz
    with pytest.raises(ValidationError, match="winner"):
        _record(winner="candidate")
    with pytest.raises(ValidationError, match="no blind judge"):
        _record(blind_winner="candidate")
    with pytest.raises(ValidationError, match="has no winner"):
        _record(status="preempted")  # winner tie kalmış
    pre = _record(status="preempted", winner="none", candidate_first_pass=None, llm_calls=1)
    assert pre.winner == "none"
    with pytest.raises(ValidationError, match="llm_calls=0"):
        _record(status="skipped_quota", winner="none", candidate_first_pass=None, llm_calls=1)
    quota = _record(status="skipped_quota", winner="none", candidate_first_pass=None, llm_calls=0)
    assert quota.llm_calls == 0
    with pytest.raises(ValidationError, match="is recorded"):
        _record(candidate_tier_would_be=None)
    with pytest.raises(ValidationError, match="given together"):
        _record(tier_source=None)
    with pytest.raises(ValidationError, match="requires the candidate result"):
        _record(candidate_first_pass=None)
    with pytest.raises(ValidationError, match="Extra inputs"):
        _record(judge_rationale="içerik saklanmaz")


def test_skip_tier_record_has_single_call() -> None:
    rec = _record(
        verify_tier="skip",
        candidate_tier_would_be="skip",
        verifier_provider=None,
        verifier_model=None,
        candidate_blocking_findings=None,
        llm_calls=1,
    )
    assert rec.candidate_first_pass is True
    assert rec.tier_mismatch is False


def test_tier_mismatch_flag() -> None:
    """Aday kendi diff'iyle başka kademe alırdı → deney işaretlenir (istatistik A adımı)."""
    rec = _record(candidate_tier_would_be="light")
    assert rec.tier_mismatch is True
    assert "tier_mismatch" not in rec.model_dump()  # sütun değil, türetilmiş


def test_candidate_tier_source_when_primary_failed_gate() -> None:
    """M1: birincil kapıda düştü (kademe yok) → aday kademesi kendi diff'inden; b > 0 mümkün."""
    rec = _record(
        primary_first_pass=False,
        primary_gate_passed=False,
        tier_source="candidate",
        verify_tier="light",
        candidate_tier_would_be="light",
        winner="candidate",
    )
    assert rec.candidate_first_pass is True and rec.winner == "candidate"
    # Aday da kapıda düştü → kademe kullanılmaz, tek çağrı.
    both_fail = _record(
        primary_first_pass=False,
        primary_gate_passed=False,
        tier_source=None,
        verify_tier=None,
        verifier_provider=None,
        verifier_model=None,
        candidate_tier_would_be=None,
        candidate_gate_passed=False,
        candidate_blocking_findings=None,
        candidate_first_pass=False,
        llm_calls=1,
        winner="tie",
    )
    assert both_fail.winner == "tie"
    with pytest.raises(ValidationError, match="only if the primary failed the gate"):
        _record(tier_source="candidate")  # birincil kapıyı geçmişti
    with pytest.raises(ValidationError, match="the candidate's tier"):
        _record(
            primary_first_pass=False,
            primary_gate_passed=False,
            tier_source="candidate",
            verify_tier="full",
            candidate_tier_would_be="light",
        )
    with pytest.raises(ValidationError, match="verifier-less"):
        _record(verify_tier=None, tier_source=None, llm_calls=2)


def _primary(**kw: Any) -> PrimaryFirstAttempt:
    base: dict[str, Any] = {
        "worker": SONNET,
        "model_family": "anthropic",
        "model_name": "claude-sonnet",
        "precheck_passed": True,
        "gate_passed": True,
        "verify_tier": "full",
        "verifier": HAIKU,
        "verifier_profile": "verifier_full",
        "blocking_findings": 2,
    }
    base.update(kw)
    return PrimaryFirstAttempt.model_validate(base)


def test_primary_first_attempt_verifier_iff_tier() -> None:
    assert _primary().first_pass is False
    assert _primary(verify_tier="skip", verifier=None, blocking_findings=None).first_pass is True
    with pytest.raises(ValidationError, match="verifier is given"):
        _primary(verify_tier="skip")
    with pytest.raises(ValidationError, match="verifier is given"):
        _primary(verifier=None)
    # Kapıda düşen 1. deneme: kademe yok (gölge kademeyi adaydan seçer, M1).
    failed = _primary(gate_passed=False, verify_tier=None, verifier=None, blocking_findings=None)
    assert failed.first_pass is False
    with pytest.raises(ValidationError, match="gate both passed"):
        _primary(gate_passed=False)
    with pytest.raises(ValidationError, match="gate both passed"):
        _primary(verify_tier=None, verifier=None)
    # Denetçi verildiyse profili de verilir (gölge aynı profil/modelle denetler).
    with pytest.raises(ValidationError, match="verifier_profile is required"):
        _primary(verifier_profile=None)
    with pytest.raises(ValidationError, match="verifier_profile is required"):
        _primary(verifier_profile="")


CODEX = ModelRef(provider="codex_cli", model="gpt")
V_LIGHT = ResolvedVerifier(profile="verifier_light", model=HAIKU, model_family="anthropic")
V_FULL = ResolvedVerifier(profile="verifier_full", model=HAIKU, model_family="anthropic")


def _job(**kw: Any) -> ShadowJob:
    contract = TaskContract(
        task_id="W1",
        title="t",
        objective="o",
        context_files=[],
        allowed_paths=["tests/**"],
        acceptance_criteria=["ok"],
        task_category="test",
        assigned_profile="coder_standard",
    )
    base: dict[str, Any] = {
        "experiment_id": "x1",
        "run_id": "r1",
        "task_id": "W1",
        "project_name": "demo",
        "project_path": "/p",
        "project_lang": "python",
        "task_category": "test",
        "contract": contract,
        "base_commit": "abc",
        "pinned_ref": "refs/aios/lab/x1",
        "baseline_key": "abc:g",
        "policy_revision": "default-v1",
        "candidate": OPUS,
        "candidate_family": "anthropic",
        "primary": _primary(),
        "verification": VerificationPolicy(require_cross_family=False),
        "critical_paths": ["src/auth/**"],
        "tier_verifiers": {"full": V_FULL},
        "enqueued_at": T0,
    }
    base.update(kw)
    return ShadowJob.model_validate(base)


def test_shadow_job_candidate_must_differ() -> None:
    assert _job().candidate == OPUS
    with pytest.raises(ValidationError, match="same"):
        _job(candidate=SONNET)


def test_shadow_job_freezes_policy_snapshot() -> None:
    """M1: değerlendirme politikası kuyruğa girişte dondurulur (çalışma anı politikası yok)."""
    job = _job()
    assert job.verification.require_cross_family is False
    assert job.critical_paths == ["src/auth/**"] and job.required_verifier_tiers == ("full",)
    with pytest.raises(ValidationError, match="verification"):
        _job(verification=None)
    with pytest.raises(ValidationError, match="critical_paths"):
        _job(critical_paths=None)
    # Birincil kademesi var → en az o kademenin denetçisi ve birincilinkiyle aynı.
    with pytest.raises(ValidationError, match="tier_verifiers missing"):
        _job(tier_verifiers={"light": V_LIGHT})
    with pytest.raises(ValidationError, match="must match"):
        _job(tier_verifiers={"full": V_FULL.model_copy(update={"model": OPUS})})
    with pytest.raises(ValidationError, match="must match"):
        _job(tier_verifiers={"full": V_FULL.model_copy(update={"profile": "baska"})})
    # Birincil kapıda düştü (kademe yok) → iki kademe denetçisi de zorunlu.
    failed = _primary(gate_passed=False, verify_tier=None, verifier=None, blocking_findings=None)
    with pytest.raises(ValidationError, match="tier_verifiers missing"):
        _job(primary=failed)
    both = _job(primary=failed, tier_verifiers={"light": V_LIGHT, "full": V_FULL})
    assert both.required_verifier_tiers == ("light", "full")
    # skip kademesi → denetçi gerekmez.
    skip = _primary(verify_tier="skip", verifier=None, blocking_findings=None)
    assert _job(primary=skip, tier_verifiers={}).required_verifier_tiers == ()


def test_shadow_job_cross_family_guarantee_is_frozen() -> None:
    """require_cross_family dondurulmuş politikada açıksa denetçi aday/birincil ailesinden ayrı."""
    cross = VerificationPolicy(require_cross_family=True)
    v_codex = ResolvedVerifier(profile="verifier_full", model=CODEX, model_family="openai")
    primary = _primary(verifier=CODEX)
    ok = _job(verification=cross, primary=primary, tier_verifiers={"full": v_codex})
    assert ok.tier_verifiers["full"].model_family == "openai"
    with pytest.raises(ValidationError, match="same family as the candidate"):
        _job(
            verification=cross,
            primary=primary,
            tier_verifiers={"full": v_codex},
            candidate=ModelRef(provider="codex_cli", model="o3"),
            candidate_family="openai",
        )
    with pytest.raises(ValidationError, match="same family as the primary worker"):
        _job(  # aday openai; Haiku denetçi ↔ Sonnet birincil ikisi de anthropic
            verification=cross,
            candidate=ModelRef(provider="codex_cli", model="o3"),
            candidate_family="openai",
        )


def test_shadow_stub_records_placeholder_and_dropped() -> None:
    """D3.1: yer tutucu (error/interrupted) ve daily_cap dropped satırı doğrulayıcıyı geçer."""
    job = _job(primary_final_state=TaskState.APPROVED, primary_attempts=1)
    ph = shadow_stub_record(job, status="error", status_reason=SHADOW_REASON_INTERRUPTED, at=T0)
    assert (ph.llm_calls, ph.winner, ph.verify_tier, ph.finished_at) == (0, "none", None, None)
    assert ph.primary_model == "sonnet" and ph.candidate_model == "opus"
    assert ph.primary_first_pass is False and ph.primary_final_state == TaskState.APPROVED
    assert (
        shadow_stub_record(
            job, status="error", status_reason=SHADOW_REASON_INTERRUPTED, at=T0, llm_calls=1
        ).llm_calls
        == 1
    )
    drop = shadow_stub_record(job, status="dropped", status_reason=SHADOW_REASON_DAILY_CAP, at=T0)
    assert drop.status == "dropped" and drop.llm_calls == 0
    with pytest.raises(ValidationError, match="llm_calls=0"):
        shadow_stub_record(
            job, status="dropped", status_reason=SHADOW_REASON_DAILY_CAP, at=T0, llm_calls=1
        )
    with pytest.raises(ValidationError, match="verifier-less"):
        shadow_stub_record(
            job, status="error", status_reason=SHADOW_REASON_INTERRUPTED, at=T0, llm_calls=2
        )


def test_shadow_record_call_count_rules() -> None:
    """MINOR 3: tamamlanan/denetlenen/düşürülen deneyde çağrı sayısı ve kademe kaynağı tutarlı."""
    with pytest.raises(ValidationError, match="at least one"):
        _record(verify_tier="skip", candidate_blocking_findings=None, llm_calls=0)
    with pytest.raises(ValidationError, match="makes 2 calls"):
        _record(llm_calls=1)  # light/full + aday kapıyı geçti → denetçi çağrıldı
    with pytest.raises(ValidationError, match="requires the verifier result"):
        _record(candidate_blocking_findings=None, candidate_first_pass=False, winner="primary")
    with pytest.raises(ValidationError, match="llm_calls=0"):
        _record(status="dropped", winner="none", candidate_first_pass=None, llm_calls=1)
    with pytest.raises(ValidationError, match="only if the primary gate passed"):
        _record(primary_gate_passed=None)
    # Gerçek senaryolar kırılmaz:
    # birincil skip → aday da skip, tek çağrı
    assert (
        _record(
            verify_tier="skip",
            candidate_tier_would_be="skip",
            verifier_provider=None,
            verifier_model=None,
            candidate_blocking_findings=None,
            llm_calls=1,
        ).winner
        == "tie"
    )
    # aday kapıda düştü (birincil kademesi var) → denetçi çağrılmaz, 1 çağrı
    assert (
        _record(
            candidate_gate_passed=False,
            candidate_tier_would_be=None,
            candidate_blocking_findings=None,
            candidate_first_pass=False,
            llm_calls=1,
            winner="primary",
        ).llm_calls
        == 1
    )
    # aday precheck'te düştü → kapı koşmaz, 1 çağrı
    assert (
        _record(
            candidate_precheck_passed=False,
            candidate_gate_passed=None,
            candidate_tier_would_be=None,
            candidate_blocking_findings=None,
            candidate_first_pass=False,
            llm_calls=1,
            winner="primary",
        ).candidate_first_pass
        is False
    )
    # preempted / error: 1–2 çağrı, sonuç yok
    for status, calls in (("preempted", 1), ("preempted", 2), ("error", 1), ("error", 2)):
        rec = _record(status=status, winner="none", candidate_first_pass=None, llm_calls=calls)
        assert rec.llm_calls == calls
    # iki taraf da kapıda düştü → kademe yok, 1 çağrı
    assert (
        _record(
            primary_first_pass=False,
            primary_gate_passed=False,
            tier_source=None,
            verify_tier=None,
            verifier_provider=None,
            verifier_model=None,
            candidate_tier_would_be=None,
            candidate_gate_passed=False,
            candidate_blocking_findings=None,
            candidate_first_pass=False,
            llm_calls=1,
            winner="tie",
        ).winner
        == "tie"
    )


def test_completed_record_tier_presence_rules() -> None:
    """MINOR 1: completed dalında kademe varlığı / kaynağı / precheck→kapı tutarlılığı."""
    # Aday kapıyı geçti ama kademe yok → reddedilir (birincil skip ise verify_tier="skip").
    with pytest.raises(ValidationError, match="is evaluated at a tier"):
        _record(
            primary_first_pass=False,
            primary_gate_passed=False,
            tier_source=None,
            verify_tier=None,
            verifier_provider=None,
            verifier_model=None,
            candidate_tier_would_be="light",
            candidate_blocking_findings=None,
            llm_calls=1,
            winner="candidate",
        )
    # Birincil skip: kademe "skip" ile temsil edilir (None değil) → geçerli.
    skip = _record(
        verify_tier="skip",
        candidate_tier_would_be="light",
        verifier_provider=None,
        verifier_model=None,
        candidate_blocking_findings=None,
        llm_calls=1,
    )
    assert skip.verify_tier == "skip" and skip.tier_mismatch is True
    # Birincil kapıyı geçti ∧ kademe var ⇒ tier_source="primary" (candidate reddedilir).
    with pytest.raises(ValidationError, match="only if the primary failed the gate"):
        _record(tier_source="candidate", verify_tier="full", candidate_tier_would_be="full")
    with pytest.raises(ValidationError, match="given together"):
        _record(tier_source=None)
    # Aday precheck'te düştü ⇒ kapı koşmaz.
    for gate in (True, False):
        with pytest.raises(ValidationError, match="gate does not run"):
            _record(
                candidate_precheck_passed=False,
                candidate_gate_passed=gate,
                candidate_tier_would_be=None,
                candidate_blocking_findings=None,
                candidate_first_pass=False,
                llm_calls=1,
                winner="primary",
            )
    # Gerçek senaryolar: aday kapıda düştü (birincil kademesi korunur), birincil kapıda düştü +
    # aday kapıyı geçti (aday kaynaklı skip), preempted kısmi sonuç.
    assert (
        _record(
            candidate_gate_passed=False,
            candidate_tier_would_be=None,
            candidate_blocking_findings=None,
            candidate_first_pass=False,
            llm_calls=1,
            winner="primary",
        ).verify_tier
        == "full"
    )
    cand_skip = _record(
        primary_first_pass=False,
        primary_gate_passed=False,
        tier_source="candidate",
        verify_tier="skip",
        candidate_tier_would_be="skip",
        verifier_provider=None,
        verifier_model=None,
        candidate_blocking_findings=None,
        llm_calls=1,
        winner="candidate",
    )
    assert cand_skip.candidate_first_pass is True
    partial = _record(
        status="preempted",
        winner="none",
        candidate_first_pass=None,
        candidate_gate_passed=None,  # kapı sırasında önalım
        candidate_tier_would_be=None,
        candidate_blocking_findings=None,
        llm_calls=1,
    )
    assert partial.status == "preempted" and partial.verify_tier == "full"


def test_shadow_stub_record_tier_params() -> None:
    """MINOR 2: denetçiden önceki yer tutucu kademe alanlarını stub taşır (elle validate yok)."""
    job = _job()
    kw: dict[str, Any] = {"status": "error", "status_reason": SHADOW_REASON_INTERRUPTED, "at": T0}
    ph = shadow_stub_record(
        job,
        **kw,
        llm_calls=2,
        verify_tier="full",
        tier_source="primary",
        verifier=HAIKU,
        candidate_precheck_passed=True,
        candidate_gate_passed=True,
        candidate_tier_would_be="light",
    )
    assert (ph.verify_tier, ph.tier_source, ph.verifier_model, ph.llm_calls) == (
        "full",
        "primary",
        "haiku",
        2,
    )
    failed = _primary(gate_passed=False, verify_tier=None, verifier=None, blocking_findings=None)
    cjob = _job(primary=failed, tier_verifiers={"light": V_LIGHT, "full": V_FULL})
    cph = shadow_stub_record(
        cjob,
        **kw,
        llm_calls=2,
        verify_tier="light",
        tier_source="candidate",
        verifier=V_LIGHT.model,
        candidate_precheck_passed=True,
        candidate_gate_passed=True,
        candidate_tier_would_be="light",
    )
    assert cph.tier_source == "candidate"
    with pytest.raises(ValidationError, match="the candidate's tier"):
        shadow_stub_record(
            cjob,
            **kw,
            llm_calls=2,
            verify_tier="full",
            tier_source="candidate",
            candidate_precheck_passed=True,
            candidate_gate_passed=True,
            candidate_tier_would_be="light",
        )
    with pytest.raises(ValidationError, match="only if the candidate gate passed"):
        shadow_stub_record(job, **kw, llm_calls=1, candidate_tier_would_be="light")


def test_unknown_revision_marker_is_reserved() -> None:
    """NIT 1: POLICY_REVISION_UNKNOWN gerçek revizyon adı olamaz."""
    with pytest.raises(ValidationError, match="reserved"):
        RoutingPolicy.model_validate(
            {
                "policy_revision": POLICY_REVISION_UNKNOWN,
                "profiles": {},
                "routing_rules": {"by_category": {}},
            }
        )
    base: dict[str, Any] = {
        "revision": POLICY_REVISION_UNKNOWN,
        "applied_at": T0,
        "source": "rollback",
        "file_sha256": "a" * 64,
    }
    with pytest.raises(ValidationError, match="reserved"):
        PolicyRevision.model_validate(base)
    with pytest.raises(ValidationError, match="reserved"):
        PolicyRevision.model_validate(
            {**base, "revision": "lab-v2", "parent_revision": POLICY_REVISION_UNKNOWN}
        )


def test_sample_decision_consistency() -> None:
    assert SampleDecision(sample=True, reason="sampled", candidate=OPUS).sample
    assert not SampleDecision(sample=False, reason="daily_cap").sample
    with pytest.raises(ValidationError):
        SampleDecision(sample=True, reason="rate", candidate=OPUS)
    with pytest.raises(ValidationError):
        SampleDecision(sample=True, reason="sampled")
    assert SampleDecision(sample=False, reason="cross_family").reason == "cross_family"


def test_rate_bounds() -> None:
    assert Rate(k=0, n=0).value is None
    with pytest.raises(ValidationError):
        Rate(k=3, n=2)
    with pytest.raises(ValidationError):
        Rate(k=0, n=0, value=0.0)


def test_leaderboard_row_counts_bounded_by_n() -> None:
    r = Rate(k=1, n=2, value=0.5)
    base: dict[str, Any] = {
        "candidate_provider": "c",
        "candidate_model": "m",
        "primary_provider": "p",
        "primary_model": "n",
        "n": 2,
        "parity": r,
        "candidate_fpy": r,
        "primary_fpy": r,
    }
    row = ShadowLeaderboardRow.model_validate(base)
    assert (row.tier_mismatch, row.token_ratio_n) == (0, 0)
    assert ShadowLeaderboardRow.model_validate(base | {"tier_mismatch": 2, "token_ratio_n": 2})
    for bad in ({"tier_mismatch": 3}, {"token_ratio_n": 3}, {"tier_mismatch": -1}):
        with pytest.raises(ValidationError):
            ShadowLeaderboardRow.model_validate(base | bad)
    assert StatsParams().recent_full_window == 20
    with pytest.raises(ValidationError):
        StatsParams(recent_full_window=0)


def test_policy_revision_report_only_for_advisor() -> None:
    base: dict[str, Any] = {
        "revision": "lab-v1",
        "applied_at": T0,
        "source": "advisor",
        "report_id": "r",
        "file_sha256": "a" * 64,
    }
    assert PolicyRevision.model_validate(base).report_id == "r"
    with pytest.raises(ValidationError):
        PolicyRevision.model_validate({**base, "report_id": None})
    with pytest.raises(ValidationError):
        PolicyRevision.model_validate({**base, "source": "rollback"})
    with pytest.raises(ValidationError):
        PolicyRevision.model_validate({**base, "file_sha256": "kısa"})
    with pytest.raises(ValidationError):
        PolicyRevision.model_validate({**base, "file_sha256": "A" * 64})  # yalnız küçük hex
    with pytest.raises(ValidationError):
        PolicyApplyRequest(report_id="r", mutation_ids=[], base_revision="x", base_sha256="a" * 64)


def test_policy_apply_request_single_mutation_or_group() -> None:
    """K5 a: tek mutasyon ya da tek grup; grup üyeliği policy_manager'da (V) denetlenir."""
    kw: dict[str, Any] = {"report_id": "r", "base_revision": "x", "base_sha256": "a" * 64}
    assert PolicyApplyRequest(mutation_ids=["m1"], **kw).group_id is None
    assert PolicyApplyRequest(mutation_ids=["m1", "m2"], group_id="g1", **kw).group_id == "g1"
    with pytest.raises(ValidationError, match="exactly one"):
        PolicyApplyRequest(mutation_ids=["m1", "m2"], **kw)
    with pytest.raises(ValidationError, match="must not repeat"):
        PolicyApplyRequest(mutation_ids=["m1", "m1"], group_id="g1", **kw)


def test_task_outcome_terminal_and_stats_params() -> None:
    base: dict[str, Any] = {
        "run_id": "r",
        "task_id": "W1",
        "project_name": "p",
        "project_lang": "python",
        "task_category": "test",
        "assigned_profile": "coder_standard",
        "final_state": TaskState.APPROVED,
        "attempts": 1,
        "finished_at": T0,
    }
    assert TaskOutcome.model_validate(base).final_state == TaskState.APPROVED
    with pytest.raises(ValidationError, match="terminal"):
        TaskOutcome.model_validate({**base, "final_state": TaskState.WORKING})
    with pytest.raises(ValidationError):
        TaskOutcome.model_validate({**base, "task_category": "yok"})
    with pytest.raises(ValidationError, match="min_samples_advise"):
        StatsParams(min_samples_display=30, min_samples_advise=20)


def test_lab_experiments_defaults_and_bounds() -> None:
    lab = LabExperiments()
    assert (lab.shadow_enabled, lab.shadow_sample_rate, lab.shadow_max_per_day) == (False, 0.0, 3)
    assert lab.shadow_categories == ["test", "refactor", "docs", "chore"]
    assert (lab.shadow_max_changed_lines, lab.min_samples_display, lab.min_samples_advise) == (
        200,
        10,
        20,
    )
    with pytest.raises(ValidationError):
        LabExperiments(shadow_max_per_day=51)
    with pytest.raises(ValidationError):
        LabExperiments(min_samples_display=30, min_samples_advise=20)
    with pytest.raises(ValidationError):
        LabExperiments(shadow_categories=["yok"])  # pyright: ignore[reportArgumentType]


def _tel(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "event_id": "e",
        "run_id": "r",
        "project_name": "p",
        "project_lang": "python",
        "role": "worker",
        "task_category": "test",
        "attempt": 1,
        "provider": "claude_cli",
        "model_family": "anthropic",
        "model_name": "m",
        "started_at": T0,
        "duration_ms": 1,
        "prompt_chars": 1,
        "process_exit_code": 0,
        "schema_valid": True,
    }
    base.update(kw)
    return base


def test_telemetry_faz7_defaults_and_lane_rule() -> None:
    t = ExecutionTelemetry.model_validate(_tel())
    assert (t.lane, t.policy_revision, t.experiment_id) == ("primary", None, None)
    assert (t.blocking_findings, t.minor_findings, t.subject_family) == (None, None, None)
    s = ExecutionTelemetry.model_validate(_tel(lane="shadow", experiment_id="x1"))
    assert s.lane == "shadow"
    with pytest.raises(ValidationError, match="experiment_id"):
        ExecutionTelemetry.model_validate(_tel(lane="shadow"))
    with pytest.raises(ValidationError, match="experiment_id"):
        ExecutionTelemetry.model_validate(_tel(experiment_id="x1"))
    with pytest.raises(ValidationError):
        ExecutionTelemetry.model_validate(_tel(blocking_findings=-1))
