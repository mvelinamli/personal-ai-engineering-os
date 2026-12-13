"""Sıralı entegrasyon (Invariant 5) ve ana dala güvenli birleştirme.

Onaylanan görev dalları taban commit'inden açılan geçici bir entegrasyon worktree'sine sırayla
cherry-pick edilir. Son birleşik hâl üzerinde tüm kapının yeniden koşulması çekirdeğin işidir
(`core/gate_runner`, Faz 3); bu modül yalnızca git tarafını yönetir.
"""

import os
from collections.abc import Sequence
from pathlib import Path

from pydantic import Field

from aios_daemon.contracts.workspace import (
    IntegrationResult,
    MergeResult,
    StagingApplyResult,
    WorktreeInfo,
)
from aios_daemon.workspace.git import git, git_out
from aios_daemon.workspace.worktree import (
    INTEGRATION_TASK_ID,
    STAGING_TASK_ID,
    WorktreeManager,
)


class IntegrationOutcome(IntegrationResult):
    """`IntegrationResult` + savunma işareti (sözleşme dışı, çekirdek `isinstance` ile okur).

    `skipped_empty`: dalında taban dışı commit olduğu hâlde hiçbiri uygulanmayan (hepsi boş
    cherry-pick olarak atlanan) görevler. Sessiz iş kaybı şüphesi → orchestrator uyarı yayınlar.
    """

    skipped_empty: list[str] = Field(default_factory=list[str])


async def integrate(
    mgr: WorktreeManager, run_id: str, base_commit: str, ordered: Sequence[WorktreeInfo]
) -> tuple[IntegrationResult, WorktreeInfo]:
    integ = await mgr.create(run_id, INTEGRATION_TASK_ID, base_commit)
    cwd = Path(integ.path)
    applied: list[str] = []
    skipped_empty: list[str] = []
    excluded = [f"^{base_commit}"]
    for wt in ordered:
        # Bağımlı görev önceki dal(lar)ın üstünden açılmış ya da onların commit'lerini cherry-pick
        # ile almış olabilir (elmas bağımlılık → yeni SHA). Yalnızca aynı SHA `^dal` ile elenir.
        # `--cherry-pick` (patch-id) KULLANILMAZ: boşluk/girinti ve satır numarasını yok sayar,
        # girintisi farklı ama gerçekten çakışan commit'i sessizce eler (ADR-002 §4). Kopya commit
        # zaten boş cherry-pick olur ve aşağıdaki `--skip` yoluyla güvenle atlanır.
        commits = (
            await git_out(
                cwd,
                "rev-list",
                "--reverse",
                "--right-only",
                "--no-merges",
                f"HEAD...{wt.branch}",
                *excluded,
            )
        ).split()
        excluded.append(f"^{wt.branch}")
        if not commits:
            continue
        skips = 0
        res = await git(cwd, "cherry-pick", *commits, check=False)
        while not res.ok:
            conflicts = (await git_out(cwd, "diff", "--name-only", "--diff-filter=U")).split()
            if not conflicts and await _empty_pick_in_progress(cwd):
                # Patch-id'si farklı ama etkisi zaten uygulanmış commit: boş kalır, güvenle atlanır.
                skips += 1
                res = await git(cwd, "cherry-pick", "--skip", check=False)
                continue
            await git(cwd, "cherry-pick", "--abort", check=False)
            return IntegrationOutcome(
                status="conflict",
                branch=integ.branch,
                worktree_path=integ.path,
                applied_tasks=applied,
                conflict_task=wt.task_id,
                conflict_files=sorted(conflicts),
                skipped_empty=skipped_empty,
            ), integ
        if skips >= len(commits):
            skipped_empty.append(wt.task_id)
            continue
        applied.append(wt.task_id)
    head = await git_out(cwd, "rev-parse", "HEAD")
    return IntegrationOutcome(
        status="ok",
        branch=integ.branch,
        worktree_path=integ.path,
        head_commit=head,
        applied_tasks=applied,
        skipped_empty=skipped_empty,
    ), integ


# --- staging (ADR-005 D1–D3) -------------------------------------------------------------------


class StagingError(RuntimeError):
    """Staging uygulaması içerik çakışması dışı bir nedenle yapılamadı (ff'de ebeveyn uyuşmazlığı,
    beklenmeyen cherry-pick hatası). Staging HEAD'i `staging_head`'de bırakılır."""


async def open_staging(mgr: WorktreeManager, run_id: str, base_commit: str) -> WorktreeInfo:
    """Koşunun kalıcı staging worktree'si: dal `aios/<run_id>/_staging`, `base_commit`'ten.

    Görev worktree'leri gibi depo kancalarıyla açılır (ADR-005 D1; `temporary()` yolu değil)."""
    return await mgr.create(run_id, STAGING_TASK_ID, base_commit)


async def reset_staging(staging: WorktreeInfo, head: str) -> None:
    """Staging'i `head`'e döndürür: `reset --hard` + `clean -fd` (gitignore'lu dosyalar korunur).

    Yarım kalmış cherry-pick durumu (CHERRY_PICK_HEAD) da temizlenir."""
    cwd = Path(staging.path)
    if (await git(cwd, "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD", check=False)).ok:
        await git(cwd, "cherry-pick", "--abort", check=False)
    await git(cwd, "reset", "--quiet", "--hard", head)
    await git(cwd, "clean", "-fdq")


async def apply_to_staging(
    staging: WorktreeInfo, staging_head: str, task_base: str, commit: str | None
) -> StagingApplyResult:
    """Onaylı görev commit'ini staging'e uygular (ADR-005 D3).

    Önce staging `staging_head`'e temizlenir (kapı yan ürünleri; daemon'a ait ağaç). Ardından:
    `commit is None` → `empty`; `staging_head == task_base` → `ff` (`commit`'in tek ebeveyni
    `task_base` olmalı, değilse `StagingError`); aksi hâlde tek commit cherry-pick → `picked`,
    boş pick → `empty` (atlanır), içerik çakışması → `cherry-pick --abort` + `conflict`
    (HEAD `staging_head`'de, ağaç temiz, CHERRY_PICK_HEAD yok). `head` her durumda staging'in
    uygulamadan sonraki HEAD'idir."""
    cwd = Path(staging.path)
    await reset_staging(staging, staging_head)
    head = await git_out(cwd, "rev-parse", "--verify", "HEAD^{commit}")
    if commit is None:
        return StagingApplyResult(status="empty", head=head)
    sha = await git_out(cwd, "rev-parse", "--verify", f"{commit}^{{commit}}")
    base = await git_out(cwd, "rev-parse", "--verify", f"{task_base}^{{commit}}")
    if head == base:
        parents = (await git_out(cwd, "rev-list", "--parents", "-n", "1", sha)).split()[1:]
        if parents != [base]:
            raise StagingError(
                f"ff yapılamaz: {sha[:12]} commit'inin ebeveyni görev tabanı {base[:12]} değil"
            )
        # `merge --ff-only` `post-merge` kancasını çalıştırırdı; `reset --hard` kanca çalıştırmaz.
        await git(cwd, "reset", "--quiet", "--hard", sha)
        return StagingApplyResult(status="ff", head=sha)
    # cherry-pick `prepare-commit-msg` ve `post-commit` kancalarını çalıştırır (git 2.51'de
    # testle sabit: tests/integration/test_staging.py). Yalnız bu çağrıda kapatılır: görev
    # commit'i zaten `--no-verify` ile yazıldı; staging commit'i ve ağacı kanca çıktısıyla
    # değişmez (ADR-005 yükümlülük 5). rerere kullanıcı ayarı çakışmayı sessizce çözemez.
    res = await git(
        cwd,
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "rerere.enabled=false",
        "cherry-pick",
        sha,
        check=False,
    )
    if res.ok:
        return StagingApplyResult(
            status="picked", head=await git_out(cwd, "rev-parse", "--verify", "HEAD^{commit}")
        )
    conflicts = sorted((await git_out(cwd, "diff", "--name-only", "--diff-filter=U")).split())
    if not conflicts and await _empty_pick_in_progress(cwd):
        await git(cwd, "cherry-pick", "--skip")
        return StagingApplyResult(status="empty", head=head)
    await git(cwd, "cherry-pick", "--abort", check=False)
    await reset_staging(staging, head)
    if conflicts:
        return StagingApplyResult(status="conflict", head=head, conflict_files=conflicts)
    raise StagingError(f"cherry-pick başarısız: {res.stderr.strip()[:500]}")


async def _empty_pick_in_progress(cwd: Path) -> bool:
    """Yarım cherry-pick çakışmasız ve indeks HEAD ile aynı mı (boş commit)?"""
    pending = await git(cwd, "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD", check=False)
    if not pending.ok:
        return False
    staged = await git(cwd, "diff", "--cached", "--quiet", "HEAD", check=False)
    unstaged = await git(cwd, "diff", "--quiet", check=False)
    return staged.exit_code == 0 and unstaged.exit_code == 0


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
