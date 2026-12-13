"""Sıralı entegrasyon (Invariant 5) ve ana dala güvenli birleştirme.

Onaylanan görev dalları taban commit'inden açılan geçici bir entegrasyon worktree'sine sırayla
cherry-pick edilir. Son birleşik hâl üzerinde tüm kapının yeniden koşulması çekirdeğin işidir
(`core/gate_runner`, Faz 3); bu modül yalnızca git tarafını yönetir.
"""

from collections.abc import Sequence
from pathlib import Path

from aios_daemon.contracts.workspace import IntegrationResult, MergeResult, WorktreeInfo
from aios_daemon.workspace.git import git, git_out
from aios_daemon.workspace.worktree import INTEGRATION_TASK_ID, WorktreeManager


async def integrate(
    mgr: WorktreeManager, run_id: str, base_commit: str, ordered: Sequence[WorktreeInfo]
) -> tuple[IntegrationResult, WorktreeInfo]:
    integ = await mgr.create(run_id, INTEGRATION_TASK_ID, base_commit)
    cwd = Path(integ.path)
    applied: list[str] = []
    excluded = [f"^{base_commit}"]
    for wt in ordered:
        # Bağımlı görev önceki görevin dalından açılmış olabilir: o commit'ler tekrar uygulanmaz.
        commits = (await git_out(mgr.repo, "rev-list", "--reverse", wt.branch, *excluded)).split()
        excluded.append(f"^{wt.branch}")
        if not commits:
            continue
        res = await git(cwd, "cherry-pick", *commits, check=False)
        if not res.ok:
            conflicts = (await git_out(cwd, "diff", "--name-only", "--diff-filter=U")).split()
            await git(cwd, "cherry-pick", "--abort", check=False)
            return IntegrationResult(
                status="conflict",
                branch=integ.branch,
                worktree_path=integ.path,
                applied_tasks=applied,
                conflict_task=wt.task_id,
                conflict_files=sorted(conflicts),
            ), integ
        applied.append(wt.task_id)
    head = await git_out(cwd, "rev-parse", "HEAD")
    return IntegrationResult(
        status="ok",
        branch=integ.branch,
        worktree_path=integ.path,
        head_commit=head,
        applied_tasks=applied,
    ), integ


async def merge_into_base(
    repo: Path, base_branch: str, expected_base: str, new_head: str
) -> MergeResult:
    """Yalnızca fast-forward. Taban dal koşu sırasında ilerlediyse `base_moved` döner."""
    tip = await git_out(repo, "rev-parse", "--verify", f"refs/heads/{base_branch}")
    if tip != expected_base:
        return MergeResult(
            status="base_moved",
            base_branch=base_branch,
            detail=f"{base_branch} {expected_base[:8]} → {tip[:8]} ilerledi",
        )
    current = (await git(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False)).stdout.strip()
    if current == base_branch:
        res = await git(repo, "merge", "--ff-only", "--quiet", new_head, check=False)
        if not res.ok:
            return MergeResult(
                status="worktree_dirty", base_branch=base_branch, detail=res.stderr.strip()[:500]
            )
    else:
        await git(repo, "update-ref", f"refs/heads/{base_branch}", new_head, expected_base)
    return MergeResult(status="merged", base_branch=base_branch, new_head=new_head)
