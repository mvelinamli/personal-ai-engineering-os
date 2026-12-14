"""Saf prompt üreticiler (I/O yok). Model metinleri İngilizce ve token-tutumludur."""

from aios_daemon.contracts.blackboard import TaskContract, VerifierVerdict
from aios_daemon.contracts.control import FixPacket, VerifyTier
from aios_daemon.contracts.run import TriageResult

TRIAGE_SYSTEM = (
    "You are a triage agent. Classify the request. Do not use tools. "
    "Reply with ONE JSON object matching the given schema and nothing else."
)
PLANNER_SYSTEM = (
    "You are a planning agent. Split the request into the smallest set of independent, "
    "file-scoped tasks. Inspect the repo read-only if needed. "
    "Reply with ONE JSON object matching the given schema and nothing else."
)
WORKER_SYSTEM = (
    "You are a coding worker. Edit only files inside the task scope. Never run tests, "
    "linters or builds: a deterministic gate runs them after you. "
    "Finish by replying with ONE WorkerReport JSON object matching the given schema."
)
VERIFIER_SYSTEM = (
    "You are a strict, read-only code reviewer. You have not seen the author's reasoning; "
    "judge the diff against the acceptance criteria only. Never modify files. "
    "Reply with ONE VerifierVerdict JSON object matching the given schema and nothing else."
)


def triage_prompt(request: str) -> str:
    return (
        f"Request:\n{request.strip()}\n\n"
        "Decide category, complexity and whether a single-file fast path suffices "
        "(fast_path_eligible). Give estimated_files and a short rationale (<=400 chars)."
    )


REPO_MAP_CLIP_MARKER = "\n... [repo map clipped to budget]"


def clip_repo_map(text: str, budget_chars: int) -> str:
    """Repo haritasını sert bütçeye kırpar: sonuç her zaman `len <= budget_chars`.

    Dilimleyici bütçeyi zaten garanti eder (ADR-004 §5); bu ikinci, savunmacı sınırdır.
    """
    if len(text) <= budget_chars:
        return text
    if budget_chars <= len(REPO_MAP_CLIP_MARKER):
        return text[: max(budget_chars, 0)]
    return text[: budget_chars - len(REPO_MAP_CLIP_MARKER)] + REPO_MAP_CLIP_MARKER


def planner_prompt(
    request: str,
    triage: TriageResult,
    repo_summary: str,
    *,
    repo_map: str | None = None,
) -> str:
    """`repo_map` (mimar çağrısı, ADR-006 D10) verilirse dosya listesinin yerine geçer."""
    if repo_map is not None:
        context = (
            "Repo map (AST slice: full files, then signatures, then one-line summaries; "
            f"clipped to a fixed budget, read files yourself if needed):\n{repo_map.strip()}"
        )
    else:
        context = f"Repo summary:\n{repo_summary.strip()}"
    return (
        f"Request:\n{request.strip()}\n\n"
        f"Triage: category={triage.category}, complexity={triage.complexity}, "
        f"estimated_files={triage.estimated_files}.\n\n"
        f"{context}\n\n"
        "Produce a PlanProposal. Each task needs a unique task_id (it becomes a git branch and "
        "directory name: must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$, so it must not start "
        "with '_', which is reserved for the daemon), objective, context_files, "
        "allowed_paths (the only files it may touch), testable acceptance_criteria, "
        "depends_on for ordering, and assigned_profile. Tasks must not overlap in "
        "allowed_paths unless ordered by depends_on."
    )


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items) if items else "- (none)"


def worker_prompt(task: TaskContract, fix: FixPacket | None = None) -> str:
    parts = [
        f"Task {task.task_id}: {task.title}",
        f"Objective: {task.objective}",
        f"Allowed paths (touch nothing else):\n{_bullets(task.allowed_paths)}",
        f"Context files (read first):\n{_bullets(task.context_files)}",
        f"Acceptance criteria:\n{_bullets(task.acceptance_criteria)}",
    ]
    attempt = 1
    if fix is not None:
        attempt = fix.attempt
        parts.append(
            f"This is a FIX attempt ({fix.attempt}). Previous attempt failed "
            f"[{fix.failure.source}]:\n{fix.failure.summary}"
        )
        if fix.failure.focus_files:
            parts.append(f"Focus files:\n{_bullets(fix.failure.focus_files)}")
        if fix.blocking_findings:
            lines = [
                f"- [{f.severity}] {f.file_path}"
                + (f":{f.line_hint}" if f.line_hint is not None else "")
                + f" {f.issue} (fix: {f.suggested_fix})"
                for f in fix.blocking_findings
            ]
            parts.append("Reviewer findings to resolve:\n" + "\n".join(lines))
    parts.append(
        "Rules: modify only allowed paths; do not run tests or linters; if impossible, set "
        'status="blocked" with block_reason. '
        f'End with a WorkerReport JSON (task_id="{task.task_id}", attempt={attempt}).'
    )
    return "\n\n".join(parts)


def verifier_prompt(
    task: TaskContract,
    diff_text: str,
    gate_summary: str,
    *,
    tier: VerifyTier,
    delta_of: VerifierVerdict | None = None,
) -> str:
    parts = [
        f"Task {task.task_id}: {task.title}\nObjective: {task.objective}",
        f"Acceptance criteria:\n{_bullets(task.acceptance_criteria)}",
        f"Deterministic gate: {gate_summary.strip() or 'all passed'}",
    ]
    if delta_of is not None:
        prior = [
            f"- [{f.severity}] {f.file_path}: {f.issue}"
            for f in delta_of.findings
            if f.severity in ("blocker", "major")
        ]
        parts.append(
            "DELTA review: the diff below contains only changes since the last review. "
            "Check solely whether these earlier findings are resolved and whether the "
            "new changes introduce new blocker/major issues:\n" + "\n".join(prior or ["- (none)"])
        )
    depth = (
        "Quick review: correctness and acceptance criteria only."
        if tier == "light"
        else "Full review: correctness, edge cases, security, scope and criteria."
    )
    parts.append(f"{depth}\nDiff:\n{diff_text}")
    parts.append(
        f'Return a VerifierVerdict (task_id="{task.task_id}"). Report blocker/major findings '
        "only when real; put style remarks as minor/nit."
    )
    return "\n\n".join(parts)
