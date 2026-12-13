"""`~/.aios/worktrees/<proje>/<run>/<task>` yaşam döngüsü + adım bazlı checkpoint.

Checkpoint'ler dalı ilerletmez: çalışma ağacının anlık görüntüsü `commit-tree` ile ayrı bir
commit nesnesine yazılır ve `refs/aios/ckpt/<run>/<task>/a<deneme>` altında tutulur. Böylece
görev dalında yalnızca işçinin son commit'i kalır ve entegrasyon temiz cherry-pick olur.
"""

import asyncio
import hashlib
from pathlib import Path

from aios_daemon.contracts.control import DiffStats, FileChange
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.workspace.git import git, git_out

INTEGRATION_TASK_ID = "_integration"


class WorktreeManager:
    def __init__(self, repo: Path, worktree_root: Path, project_id: str) -> None:
        self.repo = repo.expanduser().resolve()
        self.root = (worktree_root.expanduser().resolve() / project_id).resolve()
        if self.root.is_relative_to(self.repo):
            raise ValueError(f"worktree kökü hedef reponun dışında olmalı: {self.root}")
        # Paylaşılan .git meta verisini değiştiren komutlar (worktree add/remove, dal silme) sıralı.
        self._meta_lock = asyncio.Lock()

    # --- yaşam döngüsü ------------------------------------------------------------------------

    async def resolve_commit(self, ref: str) -> str:
        return await git_out(self.repo, "rev-parse", "--verify", f"{ref}^{{commit}}")

    async def create(self, run_id: str, task_id: str, base_commit: str) -> WorktreeInfo:
        path = self.root / run_id / task_id
        branch = f"aios/{run_id}/{task_id}"
        base = await self.resolve_commit(base_commit)
        path.parent.mkdir(parents=True, exist_ok=True)
        async with self._meta_lock:
            await git(self.repo, "worktree", "add", "--quiet", "-b", branch, str(path), base)
        return WorktreeInfo(
            run_id=run_id, task_id=task_id, path=str(path), branch=branch, base_commit=base
        )

    async def remove(
        self, wt: WorktreeInfo, *, force: bool = False, delete_branch: bool = True
    ) -> None:
        """`force=False` iken kaydedilmemiş değişiklik varsa git reddeder (GitError)."""
        args = (
            ["worktree", "remove", wt.path]
            if not force
            else ["worktree", "remove", "--force", wt.path]
        )
        async with self._meta_lock:
            if Path(wt.path).exists():
                await git(self.repo, *args)
            await git(self.repo, "worktree", "prune")
            if delete_branch:
                await git(self.repo, "branch", "-D", wt.branch, check=False)

    async def cleanup_run(
        self, run_id: str, worktrees: list[WorktreeInfo], *, force: bool = False
    ) -> None:
        for wt in worktrees:
            await self.remove(wt, force=force)
        refs = await git_out(
            self.repo, "for-each-ref", "--format=%(refname)", f"refs/aios/ckpt/{run_id}/"
        )
        async with self._meta_lock:
            for ref in refs.splitlines():
                await git(self.repo, "update-ref", "-d", ref)
        run_dir = self.root / run_id
        if run_dir.exists() and not any(run_dir.iterdir()):
            run_dir.rmdir()

    async def list_managed(self) -> list[WorktreeInfo]:
        """Bu projenin kökü altındaki, git'in bildiği tüm worktree'ler."""
        out = await git_out(self.repo, "worktree", "list", "--porcelain")
        found: list[WorktreeInfo] = []
        path: Path | None = None
        head = ""
        for line in [*out.splitlines(), ""]:
            if line.startswith("worktree "):
                path, head = Path(line[9:]).resolve(), ""
            elif line.startswith("HEAD "):
                head = line[5:]
            elif line.startswith("branch ") and path is not None and path.is_relative_to(self.root):
                rel = path.relative_to(self.root).parts
                if len(rel) == 2:
                    found.append(
                        WorktreeInfo(
                            run_id=rel[0],
                            task_id=rel[1],
                            path=str(path),
                            branch=line[7:].removeprefix("refs/heads/"),
                            base_commit=head,
                        )
                    )
            elif line == "":
                path = None
        return found

    async def find_orphans(self, active_run_ids: set[str]) -> list[WorktreeInfo]:
        """Açılış çöp toplaması için: aktif olmayan koşulara ait worktree'ler."""
        async with self._meta_lock:
            await git(self.repo, "worktree", "prune")
        return [wt for wt in await self.list_managed() if wt.run_id not in active_run_ids]

    # --- checkpoint ---------------------------------------------------------------------------

    async def checkpoint(self, wt: WorktreeInfo, attempt: int) -> str:
        cwd = Path(wt.path)
        await git(cwd, "add", "-A")
        tree = await git_out(cwd, "write-tree")
        sha = await git_out(
            cwd,
            "commit-tree",
            tree,
            "-p",
            "HEAD",
            "-m",
            f"aios checkpoint {wt.run_id}/{wt.task_id} a{attempt}",
        )
        ref = f"refs/aios/ckpt/{wt.run_id}/{wt.task_id}/a{attempt}"
        await git(cwd, "update-ref", ref, sha)
        return ref

    async def restore(self, wt: WorktreeInfo, ref: str) -> None:
        """Çalışma ağacını checkpoint'e döndürür; HEAD ve gitignore'lu dosyalar korunur."""
        cwd = Path(wt.path)
        await git(cwd, "read-tree", "-u", "--reset", ref)
        await git(cwd, "clean", "-fdq")

    # --- diff ---------------------------------------------------------------------------------

    async def diff_stats(self, wt: WorktreeInfo, since: str | None = None) -> DiffStats:
        """Çalışma ağacının (izlenmeyen dosyalar dahil) `since` commit'ine göre farkı."""
        cwd = Path(wt.path)
        since = since or wt.base_commit
        await git(cwd, "add", "-A")
        numstat = (
            await git(cwd, "diff", "--cached", "--no-renames", "--numstat", "-z", since)
        ).stdout
        files: list[FileChange] = []
        for entry in numstat.split("\0"):
            if not entry:
                continue
            added, deleted, path = entry.split("\t", 2)
            files.append(
                FileChange(
                    path=path,
                    added=int(added) if added != "-" else 0,
                    deleted=int(deleted) if deleted != "-" else 0,
                )
            )
        patch = (await git(cwd, "diff", "--cached", "--no-renames", "--binary", since)).stdout
        return DiffStats(files=files, diff_hash=hashlib.sha1(patch.encode()).hexdigest())

    async def diff_text(self, wt: WorktreeInfo, since: str | None = None, context: int = 3) -> str:
        cwd = Path(wt.path)
        await git(cwd, "add", "-A")
        return (
            await git(
                cwd, "diff", "--cached", "--no-renames", f"-U{context}", since or wt.base_commit
            )
        ).stdout

    async def commit_work(self, wt: WorktreeInfo, message: str) -> str | None:
        """Onaylanan işi görev dalına tek commit olarak yazar. Değişiklik yoksa None."""
        cwd = Path(wt.path)
        await git(cwd, "add", "-A")
        if (await git(cwd, "diff", "--cached", "--quiet", check=False)).exit_code == 0:
            return None
        await git(cwd, "commit", "--quiet", "--no-verify", "-m", message)
        return await git_out(cwd, "rev-parse", "HEAD")
