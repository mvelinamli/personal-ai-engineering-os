"""Token-optimize kontrol döngüsünün saf karar mantığı (ARCHITECTURE.md §5.B–C).

İşçi → [K0 precheck] → [K1 autofix] → [K2 gate] → [K3 sıkıştırma] → [K4 kademe] → denetleyici
→ [K5/K6 yeniden deneme kararı]. Buradaki her fonksiyon deterministiktir: I/O yok, LLM yok.
"""

from collections.abc import Sequence

from aios_daemon.contracts.blackboard import (
    ReviewFinding,
    TaskContract,
    VerifierVerdict,
    WorkerReport,
)
from aios_daemon.contracts.control import (
    DiffStats,
    FailureDigest,
    FailureSource,
    FixPacket,
    LoopDecision,
    VerificationPlan,
    VerificationPolicy,
    VerifyTier,
)
from aios_daemon.core.failure_digest import fingerprint
from aios_daemon.workspace.globs import matches_any

_TIER_RANK: dict[VerifyTier, int] = {"skip": 0, "light": 1, "full": 2}
_ESCALATE_NOW: frozenset[FailureSource] = frozenset({"blocked", "no_progress", "infra"})


# --- K0: Precheck ---------------------------------------------------------------------------


def precheck(
    report: WorkerReport,
    diff: DiffStats,
    scope_violations: Sequence[str],
    previous_diff_hash: str | None,
) -> FailureDigest | None:
    """Kapıyı ve denetleyiciyi çalıştırmaya değer mi? `None` → devam (autofix + gate)."""
    if report.status != "completed":
        return FailureDigest(
            source="blocked",
            fingerprint=fingerprint("blocked", [report.status]),
            summary=f"Worker '{report.status}': {report.block_reason or report.summary}"[:1500],
        )
    if not diff.files:
        return FailureDigest(
            source="report",
            fingerprint=fingerprint("report", ["empty_diff"]),
            summary="Worker reported 'completed' but there are no changes in the worktree.",
        )
    if previous_diff_hash is not None and diff.diff_hash == previous_diff_hash:
        return FailureDigest(
            source="no_progress",
            fingerprint=fingerprint("no_progress", [diff.diff_hash]),
            summary="The fix attempt produced exactly the same diff as the previous attempt.",
        )
    if scope_violations:
        files = sorted(set(scope_violations))
        return FailureDigest(
            source="scope",
            fingerprint=fingerprint("scope", files),
            summary="Files outside allowed_paths / protected files were modified:\n"
            + "\n".join(files),
            focus_files=files,
        )
    return None


# --- K4: Kademeli denetim ---------------------------------------------------------------------


def _base_tier(
    contract: TaskContract,
    diff: DiffStats,
    policy: VerificationPolicy,
    critical_paths: Sequence[str],
) -> tuple[VerifyTier, str]:
    critical = [p for p in diff.paths if matches_any(p, critical_paths, case_insensitive=True)]
    if critical:
        return "full", f"critical path: {', '.join(critical[:3])}"
    if diff.paths and all(p.lower().endswith(tuple(policy.doc_extensions)) for p in diff.paths):
        return "skip", "documentation files only"
    lines = diff.changed_lines
    if contract.task_category in policy.skip_categories and lines <= policy.skip_max_changed_lines:
        return (
            "skip",
            f"{contract.task_category} + {lines} lines <= {policy.skip_max_changed_lines}",
        )
    if (
        contract.task_category in policy.light_categories
        and lines <= policy.light_max_changed_lines
    ):
        return (
            "light",
            f"{contract.task_category} + {lines} lines <= {policy.light_max_changed_lines}",
        )
    return "full", f"{contract.task_category} + {lines} lines"


def choose_verification(
    contract: TaskContract,
    diff: DiffStats,
    policy: VerificationPolicy,
    critical_paths: Sequence[str] = (),
    prior_plan: VerificationPlan | None = None,
    has_prior_findings: bool = False,
) -> VerificationPlan:
    """Kapıyı geçen diff için denetim kademesi. Yeniden denemede kademe asla düşmez."""
    tier, reason = _base_tier(contract, diff, policy, critical_paths)
    if prior_plan is not None and _TIER_RANK[prior_plan.tier] > _TIER_RANK[tier]:
        tier, reason = prior_plan.tier, f"previous tier kept ({reason})"
    return VerificationPlan(
        tier=tier,
        reason=reason,
        delta_mode=has_prior_findings and tier != "skip",
        max_findings=policy.max_findings,
        diff_char_budget=policy.diff_char_budget,
    )


def clip_diff(diff_text: str, budget: int) -> str:
    """Unified diff'i dosya sınırlarından keserek bütçeye sığdırır; atılan dosyaları listeler."""
    if len(diff_text) <= budget:
        return diff_text
    chunks = ["diff --git" + c for c in diff_text.split("diff --git") if c]
    kept: list[str] = []
    omitted: list[str] = []
    used = 0
    for c in chunks:
        if used + len(c) <= budget:
            kept.append(c)
            used += len(c)
        else:
            header = c.splitlines()[0]
            omitted.append(header.rsplit(" b/", 1)[-1] if " b/" in header else header)
    note = ""
    if omitted:
        note = (
            f"\n# [aios] {len(omitted)} file diff(s) omitted due to the budget; "
            "read the file read-only if needed: " + ", ".join(omitted)
        )
    return "".join(kept) + note


# --- Denetleyici kararı → döngü kararı --------------------------------------------------------


def blocking_findings(verdict: VerifierVerdict, policy: VerificationPolicy) -> list[ReviewFinding]:
    blocking = [f for f in verdict.findings if f.severity in policy.block_on_severities]
    order = {s: i for i, s in enumerate(policy.block_on_severities)}
    return sorted(blocking, key=lambda f: order[f.severity])[: policy.max_findings]


def decide_after_verdict(verdict: VerifierVerdict, policy: VerificationPolicy) -> LoopDecision:
    """Yalnızca blocker/major bulgular döngüyü yeniden başlatır; minor/nit merge ekranına gider."""
    blocking = blocking_findings(verdict, policy)
    if not blocking:
        return LoopDecision(action="approve", reason=f"no blocking findings ({verdict.verdict})")
    lines = [
        f"[{f.severity}] {f.file_path}:{f.line_hint or '?'} {f.issue} → {f.suggested_fix}"
        for f in blocking
    ]
    keys = {f"{f.file_path}:{f.severity}:{' '.join(f.issue.lower().split()[:8])}" for f in blocking}
    return LoopDecision(
        action="retry",
        reason=f"{len(blocking)} blocking finding(s)",
        failure=FailureDigest(
            source="verifier",
            fingerprint=fingerprint("verifier", keys),
            summary="\n".join(lines)[:1500],
            focus_files=sorted({f.file_path for f in blocking}),
        ),
    )


# --- K5/K6: Yeniden deneme ------------------------------------------------------------------


def decide_after_failure(
    failure: FailureDigest,
    attempt: int,
    max_attempts: int,
    previous_failure: FailureDigest | None = None,
) -> LoopDecision:
    """Taze düzeltme işçisi mi, insan mı? Anlamsız denemelere token harcanmaz."""
    if failure.source in _ESCALATE_NOW:
        return LoopDecision(
            action="escalate", reason=f"{failure.source}: no model tokens spent", failure=failure
        )
    if previous_failure is not None and previous_failure.fingerprint == failure.fingerprint:
        return LoopDecision(
            action="escalate", reason="same failure fingerprint repeated", failure=failure
        )
    if attempt >= max_attempts:
        return LoopDecision(
            action="escalate",
            reason=f"attempt cap reached ({attempt}/{max_attempts})",
            failure=failure,
        )
    return LoopDecision(
        action="retry", reason=f"attempt {attempt + 1}/{max_attempts}", failure=failure
    )


def build_fix_packet(
    contract: TaskContract,
    attempt: int,
    failure: FailureDigest,
    checkpoint_ref: str,
    verdict: VerifierVerdict | None = None,
    policy: VerificationPolicy | None = None,
) -> FixPacket:
    findings = blocking_findings(verdict, policy or VerificationPolicy()) if verdict else []
    return FixPacket(
        contract=contract,
        attempt=attempt,
        failure=failure,
        blocking_findings=findings,
        checkpoint_ref=checkpoint_ref,
    )


def worker_invoke_failure(error_kind: str, detail: str = "") -> FailureDigest:
    """Sürücü düzeyi hata (InvokeResult.error_kind) → FailureDigest.

    auth_error altyapıdır (insan gerekir); schema_error/timeout/quota_limit/crash
    sonraki denemenin yedek profile geçmesini ister.
    """
    if error_kind == "auth_error":
        return FailureDigest(
            source="infra",
            fingerprint=fingerprint("infra", [error_kind]),
            summary=f"Provider authentication error. {detail}"[:1500],
        )
    return FailureDigest(
        source="report",
        fingerprint=fingerprint("report", [error_kind]),
        summary=f"Worker call failed: {error_kind}. {detail}"[:1500],
        switch_to_fallback=True,
    )
