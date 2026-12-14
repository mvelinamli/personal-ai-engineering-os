"""Sentetik lab.db girdisi (ADR-007 A adımı): 50 koşu × 1 görev, gölge deneyleri, devre olayları.

Rastgelelik yok: her satır indeksten kurallarla türetilir; ``tests/unit/test_stats.py`` beklenen
değerleri bu kurallardan elle hesaplar (aşağıdaki açıklamalar).

Görevler (i = 0..49, ``run-<i>``/``t1``):
* kategori: i < 30 ``feature`` (profil ``default``), aksi ``bugfix`` (profil ``careful``);
  dil: i < 40 ``python``, aksi ``typescript``.
* işçi: 15 ≤ i < 30 ``codex/gpt-5`` (openai), aksi ``claude/claude-sonnet`` (anthropic).
  Denetçi: işçi anthropic ise ``codex/gpt-5``, aksi ``claude/claude-opus``.
* i = 48: SKIPPED, ``attempts=0`` (hiç denenmedi; telemetri yok).
* ESCALATED: i ∈ {9, 19, 29, 39, 49}, ``attempts=2``; neden 9/19/29 ``max_attempts``,
  39 ``no_progress``, 49 ``blocked``.
* APPROVED diğerleri: ``attempts = 2 if i % 4 == 0 else 1``; ``first_pass = attempts == 1``
  (i = 47: ``first_pass=None`` — eski kayıt).
* 1. deneme kademesi: i % 5 == 1 ``skip``, i % 5 == 2 ``light``, aksi ``full``.
* ``staging_failed``: i ∈ {1, 6} (skip), {2, 7} (light).
* telemetri: her deneme bir işçi satırı (``attempt`` = deneme); kademe ``skip`` olmayan her
  deneme bir denetçi satırı (2. deneme hep ``full``). 1. denemesi başarısız görevde 1. deneme
  denetçisi ``blocking_findings=1``, aksi 0. Kademe ``skip`` iken başarısız 1. deneme kapıda düşer.
  ``scope_violation``: i ∈ {4, 8, 20} 1. deneme işçisi. Denetçi ``schema_valid=False``: i ∈ {10,
  20}. İşçi token bilinmiyor: 15 ≤ i < 20. İşçi süresi ``1000·(i % 7 + 1)``, denetçi 500 ms.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from aios_daemon.contracts.control import VerifyTier
from aios_daemon.contracts.lab import (
    CircuitEvent,
    ShadowExperimentRecord,
    StatsInput,
    TaskOutcome,
    compare_first_pass,
    is_first_pass,
)
from aios_daemon.contracts.run import EscalationReason, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
N_RUNS = 50
ESCALATED = {
    9: EscalationReason.MAX_ATTEMPTS,
    19: EscalationReason.MAX_ATTEMPTS,
    29: EscalationReason.MAX_ATTEMPTS,
    39: EscalationReason.NO_PROGRESS,
    49: EscalationReason.BLOCKED,
}
SKIPPED = 48
STAGING_FAILED = {1, 2, 6, 7}
SCOPE_VIOLATION = {4, 8, 20}
VERIFIER_SCHEMA_INVALID = {10, 20}
TOKENS_UNKNOWN = range(15, 20)

CLAUDE_SONNET = ("claude", "anthropic", "claude-sonnet")
CLAUDE_OPUS = ("claude", "anthropic", "claude-opus")
CODEX = ("codex", "openai", "gpt-5")


def category(i: int) -> str:
    return "feature" if i < 30 else "bugfix"


def lang(i: int) -> str:
    return "python" if i < 40 else "typescript"


def profile(i: int) -> str:
    return "default" if i < 30 else "careful"


def worker(i: int) -> tuple[str, str, str]:
    return CODEX if 15 <= i < 30 else CLAUDE_SONNET


def verifier(i: int) -> tuple[str, str, str]:
    return CODEX if worker(i)[1] == "anthropic" else CLAUDE_OPUS


def attempts(i: int) -> int:
    if i == SKIPPED:
        return 0
    if i in ESCALATED:
        return 2
    return 2 if i % 4 == 0 else 1


def first_tier(i: int) -> VerifyTier:
    return "skip" if i % 5 == 1 else ("light" if i % 5 == 2 else "full")


def final_state(i: int) -> TaskState:
    if i == SKIPPED:
        return TaskState.SKIPPED
    return TaskState.ESCALATED if i in ESCALATED else TaskState.APPROVED


def outcome(i: int) -> TaskOutcome:
    fp: bool | None = attempts(i) == 1
    if i == SKIPPED:
        fp = None
    if i == 47:
        fp = None
    return TaskOutcome(
        run_id=f"run-{i:02d}",
        task_id="t1",
        project_name="demo",
        project_lang=lang(i),
        task_category=category(i),  # pyright: ignore[reportArgumentType]
        assigned_profile=profile(i),
        policy_revision="r1",
        final_state=final_state(i),
        attempts=attempts(i),
        escalation_reason=ESCALATED.get(i),
        first_verify_tier=None if i == SKIPPED else first_tier(i),
        staging_failed=i in STAGING_FAILED,
        first_pass=fp,
        finished_at=T0 + timedelta(hours=i, minutes=30),
    )


def _tel(i: int, attempt: int, role: str, **kw: Any) -> ExecutionTelemetry:
    provider, family, model = worker(i) if role == "worker" else verifier(i)
    base: dict[str, Any] = {
        "event_id": f"e-{i:02d}-{attempt}-{role}",
        "run_id": f"run-{i:02d}",
        "task_id": "t1",
        "project_name": "demo",
        "project_lang": lang(i),
        "role": role,
        "profile_name": profile(i) if role == "worker" else "verifier",
        "task_category": category(i),
        "attempt": attempt,
        "provider": provider,
        "model_family": family,
        "model_name": model,
        "started_at": T0
        + timedelta(hours=i, minutes=attempt * 10 + (5 if role != "worker" else 0)),
        "duration_ms": 1000 * (i % 7 + 1) if role == "worker" else 500,
        "prompt_chars": 4000 if role == "worker" else 2000,
        "tokens_in": 1000,
        "tokens_out": 200,
        "process_exit_code": 0,
        "schema_valid": True,
        "policy_revision": "r1",
    }
    base.update(kw)
    return ExecutionTelemetry.model_validate(base)


def telemetry(i: int) -> list[ExecutionTelemetry]:
    rows: list[ExecutionTelemetry] = []
    n = attempts(i)
    first_failed = n == 2
    for a in range(1, n + 1):
        tier = first_tier(i) if a == 1 else "full"
        failed = (first_failed and a == 1) or (i in ESCALATED)
        gate_ok = not (failed and tier == "skip")
        unknown = i in TOKENS_UNKNOWN
        rows.append(
            _tel(
                i,
                a,
                "worker",
                gate_passed=gate_ok,
                verify_tier=tier if gate_ok else None,
                failure_tag="scope_violation" if (a == 1 and i in SCOPE_VIOLATION) else "none",
                tokens_in=None if unknown else 1000,
                tokens_out=None if unknown else 200,
            )
        )
        if gate_ok and tier != "skip":
            rows.append(
                _tel(
                    i,
                    a,
                    "verifier",
                    verify_tier=tier,
                    verifier_approved=not failed,
                    blocking_findings=1 if failed else 0,
                    minor_findings=0,
                    subject_family=worker(i)[1],
                    schema_valid=i not in VERIFIER_SCHEMA_INVALID,
                )
            )
    return rows


# --- gölge deneyleri --------------------------------------------------------------------------

# (primary_first_pass, candidate_first_pass) çiftleri.
# A grubu: aday claude-opus ↔ birincil claude-sonnet, feature; n=20: b=8, c=1, ikisi de geçti 9,
#   ikisi de düştü 2 → parity 19/20, aday FPY 17/20, birincil FPY 10/20, McNemar p = 20/512.
GROUP_A = [(False, True)] * 8 + [(True, False)] + [(True, True)] * 9 + [(False, False)] * 2
# B grubu: aday claude-opus ↔ birincil codex/gpt-5, bugfix; n=6: b=1, c=1 → p=1.0 (yetersiz).
GROUP_B = [(False, True), (True, False)] + [(True, True)] * 3 + [(False, False)]
# A grubunda kademe uyuşmazlığı (tier_source="primary", verify_tier full, aday kendi diff'inde
# light alırdı) işaretli deney indeksleri: birincil kapıyı geçmiş (çift indeksi tek) satırlar.
TIER_MISMATCH_A = {9, 10, 11}


def experiment(
    eid: str,
    j: int,
    pair: tuple[bool, bool],
    *,
    cat: str,
    primary: tuple[str, str, str],
    mismatch: bool = False,
    status: str = "completed",
) -> ShadowExperimentRecord:
    pfp, cfp = pair
    # Birincil düştüyse çift j'de kapıda düşer (tier_source="candidate"), tek j'de denetçide.
    primary_gate = pfp or j % 2 == 1
    tier_source = "primary" if primary_gate else "candidate"
    verify_tier: VerifyTier = "full" if primary_gate else "light"
    would_be: VerifyTier = verify_tier
    if mismatch:
        assert tier_source == "primary"
        would_be = "light"
    cand_blocking = 0 if cfp else 2
    assert (
        is_first_pass(
            precheck_passed=True,
            gate_passed=True,
            verify_tier=verify_tier,
            blocking_findings=cand_blocking,
        )
        == cfp
    )
    completed = status == "completed"
    data: dict[str, Any] = {
        "experiment_id": eid,
        "run_id": f"run-{j:02d}",
        "task_id": "t1",
        "project_name": "demo",
        "project_lang": "python",
        "task_category": cat,
        "policy_revision": "r1",
        "status": status,
        "primary_provider": primary[0],
        "primary_family": primary[1],
        "primary_model": primary[2],
        "primary_first_pass": pfp,
        "primary_gate_passed": primary_gate,
        "primary_blocking_findings": (0 if pfp else 1) if primary_gate else None,
        "primary_tokens_in": 1000,
        "primary_tokens_out": 200,
        "candidate_provider": CLAUDE_OPUS[0],
        "candidate_family": CLAUDE_OPUS[1],
        "candidate_model": CLAUDE_OPUS[2],
        "created_at": T0 + timedelta(days=3, minutes=j),
    }
    if completed:
        data |= {
            "verify_tier": verify_tier,
            "tier_source": tier_source,
            "candidate_tier_would_be": would_be,
            "verifier_provider": "codex",
            "verifier_model": "gpt-5",
            "candidate_first_pass": cfp,
            "candidate_precheck_passed": True,
            "candidate_gate_passed": True,
            "candidate_blocking_findings": cand_blocking,
            "candidate_minor_findings": 0,
            # j 0–1 token bilinmiyor; çift j: 900/1200 = 0.75, tek j: 1200/1200 = 1.0.
            "candidate_tokens_in": None if j < 2 else (600 if j % 2 == 0 else 900),
            "candidate_tokens_out": 300,
            "llm_calls": 2,
            "winner": compare_first_pass(pfp, cfp),
            "finished_at": T0 + timedelta(days=3, minutes=j, seconds=30),
        }
    elif status in ("error", "preempted"):
        data |= {"status_reason": "interrupted", "llm_calls": 1}
    else:
        data |= {"status_reason": "daily_cap", "llm_calls": 0}
    return ShadowExperimentRecord.model_validate(data)


def experiments() -> list[ShadowExperimentRecord]:
    out = [
        experiment(
            f"xa-{j:02d}",
            j,
            pair,
            cat="feature",
            primary=CLAUDE_SONNET,
            mismatch=j in TIER_MISMATCH_A,
        )
        for j, pair in enumerate(GROUP_A)
    ]
    out += [
        experiment(f"xb-{j:02d}", 30 + j, pair, cat="bugfix", primary=CODEX)
        for j, pair in enumerate(GROUP_B)
    ]
    # İstatistiğe girmeyen tamamlanmamış deneyler (A grubu anahtarında).
    for j, status in enumerate(("error", "error", "preempted", "dropped", "skipped_quota")):
        out.append(
            experiment(
                f"xz-{j:02d}",
                40 + j,
                (True, True),
                cat="feature",
                primary=CLAUDE_SONNET,
                status=status,
            )
        )
    return out


# --- devre olayları ---------------------------------------------------------------------------
# codex: kapalı→açık (quota) T0, açık→yarı açık +600 s, yarı açık→açık (quota) +700 s,
#   açık→kapalı +1000 s → 2 açılış, açıkta 600 + 300 = 900 s.
# gemini: kapalı→açık (auth) +2000 s, kapanmadı → süreye girmez, `open_since` = +2000 s.
CIRCUIT_T0 = T0 + timedelta(days=5)


def circuit_events() -> list[CircuitEvent]:
    def ev(i: int, provider: str, frm: str, to: str, reason: str, sec: int) -> CircuitEvent:
        return CircuitEvent.model_validate(
            {
                "id": i,
                "provider": provider,
                "from_state": frm,
                "to_state": to,
                "reason": reason,
                "at": CIRCUIT_T0 + timedelta(seconds=sec),
            }
        )

    return [
        ev(1, "codex", "closed", "open", "quota_limit", 0),
        ev(2, "codex", "open", "half_open", "quota_limit", 600),
        ev(3, "codex", "half_open", "open", "quota_limit", 700),
        ev(4, "codex", "open", "closed", "none", 1000),
        ev(5, "gemini", "closed", "open", "auth_error", 2000),
    ]


def synthetic_input(*, skipped_rows: int = 0, window_days: int | None = 30) -> StatsInput:
    tel: list[ExecutionTelemetry] = []
    for i in range(N_RUNS):
        tel += telemetry(i)
    return StatsInput(
        project="demo",
        window_days=window_days,
        policy_revision=None,
        skipped_rows=skipped_rows,
        telemetry=tel,
        outcomes=[outcome(i) for i in range(N_RUNS)],
        experiments=experiments(),
        circuit_events=circuit_events(),
    )
