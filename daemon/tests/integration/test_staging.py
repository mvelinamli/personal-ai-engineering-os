"""Faz 6B C: staging git işlemleri (ADR-005 D1–D4, D10) gerçek geçici git depolarında."""

import asyncio
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import ModuleType

import pytest

from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.integrator import (
    StagingError,
    apply_to_staging,
    carry_over,
    open_staging,
    reset_staging,
)
from aios_daemon.workspace.worktree import (
    DAEMON_OWNED,
    STAGING_TASK_ID,
    TreeSnapshotError,
    WorkCommitError,
    WorktreeManager,
    restore_tree_if_changed,
    snapshot_tree,
)

from .conftest import sh_git

HOOKS = ("post-checkout", "pre-commit", "prepare-commit-msg", "commit-msg", "post-commit")


def _head(path: str | Path) -> str:
    return sh_git(Path(path), "rev-parse", "HEAD")


def _status(path: str | Path) -> str:
    return sh_git(Path(path), "status", "--porcelain=v1", "--untracked-files=all")


def _has_cherry_pick_head(path: str | Path) -> bool:
    res = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD"],
        cwd=path,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return res.returncode == 0


async def _task_commit(
    mgr: WorktreeManager, run_id: str, task_id: str, base: str, files: dict[str, str]
) -> tuple[WorktreeInfo, str]:
    wt = await mgr.create(run_id, task_id, base)
    for rel, body in files.items():
        p = Path(wt.path) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    sha = await mgr.commit_work(wt, f"{task_id}: iş")
    assert sha is not None
    return wt, sha


def _install_hooks(repo: Path, marks: Path) -> None:
    hooks = repo / ".git" / "hooks"
    for name in HOOKS:
        h = hooks / name
        h.write_text(f"#!/bin/sh\necho {name} >> '{marks}'\n", encoding="utf-8")
        h.chmod(0o755)


def _marks(marks: Path) -> set[str]:
    return set(marks.read_text(encoding="utf-8").split()) if marks.exists() else set()


# --- açılış ve listeleme ---------------------------------------------------------------------


def test_open_staging_from_base_with_hooks_and_listed(
    repo: Path, mgr: WorktreeManager, tmp_path: Path
) -> None:
    marks = tmp_path / "marks"
    _install_hooks(repo, marks)

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        assert st.task_id == STAGING_TASK_ID == "_staging"
        assert st.branch == "aios/r1/_staging"
        assert Path(st.path) == mgr.root / "r1" / "_staging"
        assert st.base_commit == base and _head(st.path) == base
        assert "post-checkout" in _marks(marks)  # ADR-005 D1: kancalarla açılır

        listed = await mgr.list_managed()
        assert [(w.run_id, w.task_id, w.branch) for w in listed] == [
            ("r1", "_staging", "aios/r1/_staging")
        ]
        orphans = await mgr.find_orphans(set())
        assert [w.task_id for w in orphans] == ["_staging"]
        assert await mgr.find_orphans({"r1"}) == []

    asyncio.run(scenario())


# --- apply_to_staging ------------------------------------------------------------------------


def test_ff_when_staging_head_is_task_base(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        res = await apply_to_staging(st, base, base, c1)
        assert res.status == "ff" and res.head == c1 and res.conflict_files == []
        assert _head(st.path) == c1
        assert (Path(st.path) / "src" / "a.py").read_text(encoding="utf-8") == "A = 10\n"
        assert _status(st.path) == ""

    asyncio.run(scenario())


def test_ff_parent_mismatch_is_explicit_error(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", c1, {"src/b.py": "B = 20\n"})
        # c2'nin ebeveyni c1; görev tabanı base iddia ediliyor → ff yapılamaz.
        with pytest.raises(StagingError, match="parent"):
            await apply_to_staging(st, base, base, c2)
        assert _head(st.path) == base and _status(st.path) == ""

    asyncio.run(scenario())


def test_pick_after_staging_advanced(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/c.py": "C = 3\n"})
        r1 = await apply_to_staging(st, base, base, c1)
        assert r1.status == "ff"
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "picked" and r2.head not in (c1, c2)
        assert _head(st.path) == r2.head
        assert sh_git(Path(st.path), "rev-parse", f"{r2.head}^") == c1
        p = Path(st.path)
        assert (p / "src" / "a.py").read_text(encoding="utf-8") == "A = 10\n"
        assert (p / "src" / "c.py").read_text(encoding="utf-8") == "C = 3\n"
        assert _status(st.path) == "" and not _has_cherry_pick_head(st.path)
        # Committer daemon kimliği (commit_work ile aynı), yazar korunur.
        assert sh_git(p, "log", "-1", "--format=%cn <%ce>") == "aios <aios@localhost>"
        assert sh_git(p, "log", "-1", "--format=%s") == "W2: iş"

    asyncio.run(scenario())


def test_conflict_leaves_staging_unchanged_and_clean(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "A = 99\n"})
        r1 = await apply_to_staging(st, base, base, c1)
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "conflict" and r2.head == c1
        assert r2.conflict_files == ["src/a.py"]
        assert _head(st.path) == c1
        assert not _has_cherry_pick_head(st.path)
        assert _status(st.path) == ""
        assert (Path(st.path) / "src" / "a.py").read_text(encoding="utf-8") == "A = 10\n"

    asyncio.run(scenario())


def test_commit_none_is_empty(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        res = await apply_to_staging(st, base, base, None)
        assert res.status == "empty" and res.head == base
        assert _head(st.path) == base

    asyncio.run(scenario())


def test_empty_pick_is_skipped(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "A = 10\n"})
        r1 = await apply_to_staging(st, base, base, c1)
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "empty" and r2.head == c1
        assert _head(st.path) == c1
        assert not _has_cherry_pick_head(st.path) and _status(st.path) == ""

    asyncio.run(scenario())


def test_dirty_staging_cleaned_before_apply_keeps_ignored(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/c.py": "C = 3\n"})
        p = Path(st.path)
        # Kapı yan ürünleri: izlenen değişiklik, izlenmeyen dosya/dizin, gitignore'lu bağımlılık.
        (p / "src" / "a.py").write_text("bozuk(\n", encoding="utf-8")
        (p / "junk.txt").write_text("x\n", encoding="utf-8")
        (p / "out").mkdir()
        (p / "out" / "gen.py").write_text("y\n", encoding="utf-8")
        (p / "node_modules").mkdir()
        (p / "node_modules" / "keep.js").write_text("//\n", encoding="utf-8")
        res = await apply_to_staging(st, base, base, c1)
        assert res.status == "ff"
        assert (p / "src" / "a.py").read_text(encoding="utf-8") == "def a():\n    return 1\n"
        assert not (p / "junk.txt").exists() and not (p / "out").exists()
        assert (p / "node_modules" / "keep.js").exists()  # `-fd`, `-fdx` değil
        assert _status(st.path) == ""

    asyncio.run(scenario())


def test_reset_staging_after_unverified_pick(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/c.py": "C = 3\n"})
        await apply_to_staging(st, base, base, c1)
        picked = await apply_to_staging(st, c1, base, c2)
        assert picked.status == "picked"
        (Path(st.path) / "gate.log").write_text("kırmızı\n", encoding="utf-8")
        await reset_staging(st, c1)  # kırmızı kapı → doğrulanmış HEAD'e dönüş
        assert _head(st.path) == c1 and _status(st.path) == ""

    asyncio.run(scenario())


def test_cherry_pick_hooks_run_in_git_but_not_in_staging(
    repo: Path, mgr: WorktreeManager, tmp_path: Path
) -> None:
    """Sabitleme: git cherry-pick commit kancalarını çalıştırır; `apply_to_staging` çalıştırmaz."""
    marks = tmp_path / "marks"

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/c.py": "C = 3\n"})
        _, c3 = await _task_commit(mgr, "r1", "W3", base, {"src/d.py": "D = 4\n"})
        await apply_to_staging(st, base, base, c1)
        _install_hooks(repo, marks)

        # Ham git: kancalar çalışır (davranış değişirse bu test haber verir).
        probe = await mgr.create("r1", "probe", c1)
        sh_git(Path(probe.path), "cherry-pick", c3)
        fired = _marks(marks)
        assert {"prepare-commit-msg", "post-commit"} <= fired
        marks.unlink()

        res = await apply_to_staging(st, c1, base, c2)
        assert res.status == "picked"
        assert _marks(marks) == set()

    asyncio.run(scenario())


# --- remove_daemon_owned ---------------------------------------------------------------------


def test_remove_daemon_owned_forces_staging(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        (Path(st.path) / "src" / "a.py").write_text("kirli\n", encoding="utf-8")
        with pytest.raises(GitError):
            await mgr.remove(st)  # force'suz git reddeder
        await mgr.remove_daemon_owned(st)
        assert not Path(st.path).exists()
        assert sh_git(repo, "branch", "--list", "aios/r1/_staging") == ""
        assert await mgr.list_managed() == []

    asyncio.run(scenario())


def test_remove_daemon_owned_rejects_task_worktree(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "W1", base)
        (Path(wt.path) / "src" / "a.py").write_text("işçi işi\n", encoding="utf-8")
        with pytest.raises(ValueError, match="daemon-owned"):
            await mgr.remove_daemon_owned(wt)
        assert (Path(wt.path) / "src" / "a.py").read_text(encoding="utf-8") == "işçi işi\n"
        with pytest.raises(GitError):
            await mgr.remove(wt)  # görev worktree'si force'suz → reddedilir, iş korunur
        assert Path(wt.path).exists()

    asyncio.run(scenario())


def test_remove_daemon_owned_validates_path(mgr: WorktreeManager, tmp_path: Path) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        bad = [
            st.model_copy(update={"path": str(tmp_path / "elsewhere" / "_staging")}),
            st.model_copy(update={"path": str(mgr.root / "r2" / "_staging")}),
            st.model_copy(update={"run_id": "..", "path": str(mgr.root / ".." / "_staging")}),
            st.model_copy(update={"branch": "main"}),
        ]
        for info in bad:
            with pytest.raises(ValueError):
                await mgr.remove_daemon_owned(info)
        assert Path(st.path).exists()
        await mgr.remove_daemon_owned(st)
        assert not Path(st.path).exists()

    asyncio.run(scenario())


def test_daemon_owned_set() -> None:
    assert frozenset({"_staging", "_baseline"}) == DAEMON_OWNED


# --- snapshot / restore ----------------------------------------------------------------------


def test_restore_reverts_gate_changes_keeps_worker_files(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        p = Path(wt.path)
        head = _head(p)
        # İşçi işi: izlenen değişiklik + yeni (izlenmeyen) dosyalar.
        (p / "src" / "a.py").write_text("A = 10\n", encoding="utf-8")
        (p / "src" / "new.py").write_text("N = 1\n", encoding="utf-8")
        (p / "src" / "keep.py").write_text("K = 1\n", encoding="utf-8")
        index_before = sh_git(p, "ls-files", "--stage")
        snap = await snapshot_tree(p)
        assert sh_git(p, "ls-files", "--stage") == index_before  # gerçek indeks değişmedi
        assert _head(p) == head

        # Kapı: izlenen dosyayı biçimler, işçinin yeni dosyasını değiştirir, bir dosya siler,
        # yan ürün bırakır, gitignore'lu önbellek yazar.
        (p / "src" / "a.py").write_text("A = 10  # biçimlendi\n", encoding="utf-8")
        (p / "src" / "new.py").write_text("N = 2\n", encoding="utf-8")
        (p / "src" / "b.py").unlink()
        (p / "gate.out").write_text("z\n", encoding="utf-8")
        (p / "node_modules").mkdir()
        (p / "node_modules" / "cache.js").write_text("//\n", encoding="utf-8")

        changed = await restore_tree_if_changed(p, snap)
        assert changed == ["gate.out", "src/a.py", "src/b.py", "src/new.py"]
        assert (p / "src" / "a.py").read_text(encoding="utf-8") == "A = 10\n"
        assert (p / "src" / "new.py").read_text(encoding="utf-8") == "N = 1\n"
        assert (p / "src" / "keep.py").read_text(encoding="utf-8") == "K = 1\n"
        assert (p / "src" / "b.py").exists()
        assert not (p / "gate.out").exists()
        assert (p / "node_modules" / "cache.js").exists()
        assert _head(p) == head
        assert await snapshot_tree(p) == snap

        # commit_work'ün yazdığı içerik kapının girdisine eşit.
        sha = await mgr.commit_work(wt, "W1")
        assert sha is not None
        assert sh_git(p, "rev-parse", f"{sha}^{{tree}}") == snap

    asyncio.run(scenario())


def test_restore_unchanged_returns_empty(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        p = Path(wt.path)
        (p / "src" / "new.py").write_text("N = 1\n", encoding="utf-8")
        snap = await snapshot_tree(p)
        (p / "node_modules").mkdir()
        (p / "node_modules" / "x.js").write_text(
            "//\n", encoding="utf-8"
        )  # gitignore'lu: fark sayılmaz
        index_before = sh_git(p, "ls-files", "--stage")
        assert await restore_tree_if_changed(p, snap) == []
        assert sh_git(p, "ls-files", "--stage") == index_before
        assert (p / "src" / "new.py").read_text(encoding="utf-8") == "N = 1\n"

    asyncio.run(scenario())


def test_restore_limits_paths(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        p = Path(wt.path)
        snap = await snapshot_tree(p)
        for i in range(8):
            (p / f"g{i}.txt").write_text("x\n", encoding="utf-8")
        changed = await restore_tree_if_changed(p, snap)
        assert changed == [f"g{i}.txt" for i in range(5)]
        assert not any((p / f"g{i}.txt").exists() for i in range(8))

    asyncio.run(scenario())


def test_snapshot_failure_is_typed(tmp_path: Path) -> None:
    async def scenario() -> None:
        plain = tmp_path / "not-a-repo"
        plain.mkdir()
        with pytest.raises(TreeSnapshotError):
            await snapshot_tree(plain)
        with pytest.raises(TreeSnapshotError):
            await restore_tree_if_changed(plain, "0" * 40)

    asyncio.run(scenario())


# --- düzeltme turu: commit_work tek commit + ebeveyn değişmezi (M1) ---------------------------


async def _worker_commit(wt: WorktreeInfo, files: dict[str, str], msg: str = "işçi") -> str:
    """İşçinin worktree'de kendi başına attığı commit (daemon'un haberi yok)."""
    p = Path(wt.path)
    for rel, body in files.items():
        (p / rel).parent.mkdir(parents=True, exist_ok=True)
        (p / rel).write_text(body, encoding="utf-8")
    sh_git(p, "add", "-A")
    sh_git(p, "commit", "-q", "-m", msg)
    return _head(p)


def test_commit_work_squashes_worker_commits_onto_base(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "W1", base)
        await _worker_commit(wt, {"src/w1.py": "W1 = 1\n"})
        await _worker_commit(wt, {"src/w2.py": "W2 = 2\n"})
        (Path(wt.path) / "src" / "a.py").write_text(
            "A = 10\n", encoding="utf-8"
        )  # commit'lenmemiş iş
        sha = await mgr.commit_work(wt, "W1: iş")
        assert sha is not None
        p = Path(wt.path)
        assert sh_git(p, "rev-list", "--parents", "-n", "1", sha).split()[1:] == [base]
        assert sh_git(p, "rev-list", "--count", f"{base}..HEAD") == "1"
        changed = sh_git(p, "diff", "--name-only", base, sha).splitlines()
        assert sorted(changed) == ["src/a.py", "src/w1.py", "src/w2.py"]
        assert _status(p) == ""

    asyncio.run(scenario())


def test_commit_work_worker_commit_only_and_cancelling(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        # Yalnız işçi commit'i, commit'lenmemiş iş yok → yine taban üzerine tek commit.
        wt = await mgr.create("r1", "W1", base)
        await _worker_commit(wt, {"src/w.py": "W = 1\n"})
        sha = await mgr.commit_work(wt, "W1")
        assert sha is not None and sh_git(Path(wt.path), "rev-parse", f"{sha}^") == base
        # Birbirini götüren işçi commit'leri → None ve dal tabana döner.
        wt2 = await mgr.create("r1", "W2", base)
        await _worker_commit(wt2, {"src/x.py": "X\n"})
        sh_git(Path(wt2.path), "rm", "-q", "src/x.py")
        sh_git(Path(wt2.path), "commit", "-q", "-m", "geri")
        assert await mgr.commit_work(wt2, "W2") is None
        assert _head(wt2.path) == base

    asyncio.run(scenario())


def test_worker_commit_lands_fully_on_ff_and_pick(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        wt1 = await mgr.create("r1", "W1", base)
        await _worker_commit(wt1, {"src/w1.py": "W1 = 1\n"})
        (Path(wt1.path) / "src" / "a.py").write_text("A = 10\n", encoding="utf-8")
        c1 = await mgr.commit_work(wt1, "W1")
        wt2 = await mgr.create("r1", "W2", base)
        await _worker_commit(wt2, {"src/w2.py": "W2 = 2\n"})
        (Path(wt2.path) / "src" / "b.py").write_text("B = 20\n", encoding="utf-8")
        c2 = await mgr.commit_work(wt2, "W2")
        assert c1 is not None and c2 is not None
        r1 = await apply_to_staging(st, base, base, c1)
        assert r1.status == "ff" and r1.head == c1
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "picked"
        p = Path(st.path)
        for rel, body in {
            "src/w1.py": "W1 = 1\n",
            "src/a.py": "A = 10\n",
            "src/w2.py": "W2 = 2\n",
            "src/b.py": "B = 20\n",
        }.items():
            assert (p / rel).read_text(encoding="utf-8") == body, rel
        assert _status(p) == ""

    asyncio.run(scenario())


def test_commit_work_rejects_head_off_base(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        # Görev c1'den açıldı; işçi dalı base'e reset'leyip yeni commit attı (taban değişti).
        wt = await mgr.create("r1", "W2", c1)
        p = Path(wt.path)
        sh_git(p, "reset", "-q", "--hard", base)
        moved = await _worker_commit(wt, {"src/z.py": "Z\n"})
        (p / "src" / "b.py").write_text("B = 1\n", encoding="utf-8")
        with pytest.raises(WorkCommitError, match="descend"):
            await mgr.commit_work(wt, "W2")
        assert _head(p) == moved  # sessiz ezme yok, dal olduğu gibi
        assert (p / "src" / "b.py").read_text(encoding="utf-8") == "B = 1\n"
        # Ayrık HEAD / başka dal → açık hata.
        wt3 = await mgr.create("r1", "W3", base)
        sh_git(Path(wt3.path), "checkout", "-q", "--detach")
        with pytest.raises(WorkCommitError, match="task branch"):
            await mgr.commit_work(wt3, "W3")

    asyncio.run(scenario())


def test_pick_parent_mismatch_is_explicit_error(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/c.py": "C = 3\n"})
        _, c3 = await _task_commit(mgr, "r1", "W3", c2, {"src/d.py": "D = 4\n"})
        r1 = await apply_to_staging(st, base, base, c1)
        # c3'ün ebeveyni c2; görev tabanı base iddia ediliyor → pick yolunda da StagingError.
        with pytest.raises(StagingError, match="parent"):
            await apply_to_staging(st, r1.head, base, c3)
        assert _head(st.path) == r1.head and _status(st.path) == ""
        assert not (Path(st.path) / "src" / "c.py").exists()

    asyncio.run(scenario())


def test_merge_commit_rejected_on_both_paths(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        wt = await mgr.create("r1", "W1", base)
        p = Path(wt.path)
        sh_git(p, "checkout", "-q", "-b", "side")
        await _worker_commit(wt, {"s.txt": "s\n"})
        sh_git(p, "checkout", "-q", wt.branch)
        await _worker_commit(wt, {"t.txt": "t\n"})
        sh_git(p, "merge", "-q", "--no-edit", "side")
        merge = _head(p)
        with pytest.raises(StagingError, match="parent"):
            await apply_to_staging(st, base, base, merge)  # ff yolu
        assert _head(st.path) == base
        _, c1 = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "A = 10\n"})
        r1 = await apply_to_staging(st, base, base, c1)
        with pytest.raises(StagingError, match="parent"):
            await apply_to_staging(st, r1.head, base, merge)  # pick yolu
        assert _head(st.path) == c1 and _status(st.path) == ""
        assert not _has_cherry_pick_head(st.path)

    asyncio.run(scenario())


# --- düzeltme turu: StagingError sarmalama (n5) ----------------------------------------------


def test_apply_preflight_errors_are_staging_error(mgr: WorktreeManager, tmp_path: Path) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(st, "0" * 40, base, None)  # reset_staging hatası
        assert isinstance(ei.value.__cause__, GitError)
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(st, base, "yok-boyle-ref", base)  # rev-parse hatası
        assert isinstance(ei.value.__cause__, GitError)
        gone = st.model_copy(update={"path": str(tmp_path / "yok")})
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(gone, base, base, None)
        assert isinstance(ei.value.__cause__, OSError)

    asyncio.run(scenario())


# --- düzeltme turu: conflict_files (m1) ------------------------------------------------------

_ODD = {"my file.txt": "x\n", "ü.txt": "u\n", "del.txt": "d\n"}


def _seed_odd_files(repo: Path) -> None:
    for rel, body in _ODD.items():
        (repo / rel).write_text(body, encoding="utf-8")
    (repo / "bin.dat").write_bytes(b"\0\1\2" * 10)
    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "tuhaf adlar")


def test_conflict_files_spaces_unicode_binary_modify_delete(
    repo: Path, mgr: WorktreeManager
) -> None:
    _seed_odd_files(repo)

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        wt1 = await mgr.create("r1", "W1", base)
        p1 = Path(wt1.path)
        (p1 / "my file.txt").write_text("y\n", encoding="utf-8")
        (p1 / "ü.txt").write_text("v\n", encoding="utf-8")
        (p1 / "del.txt").write_text("d2\n", encoding="utf-8")
        (p1 / "bin.dat").write_bytes(b"\0\x09")
        c1 = await mgr.commit_work(wt1, "W1")
        wt2 = await mgr.create("r1", "W2", base)
        p2 = Path(wt2.path)
        (p2 / "my file.txt").write_text("z\n", encoding="utf-8")
        (p2 / "ü.txt").write_text("w\n", encoding="utf-8")
        (p2 / "del.txt").unlink()  # modify/delete
        (p2 / "bin.dat").write_bytes(b"\0\7")
        c2 = await mgr.commit_work(wt2, "W2")
        assert c1 is not None and c2 is not None
        r1 = await apply_to_staging(st, base, base, c1)
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "conflict"
        assert r2.conflict_files == sorted(["bin.dat", "del.txt", "my file.txt", "ü.txt"])
        assert _status(st.path) == "" and not _has_cherry_pick_head(st.path)

        # D9 taşıma yolu da aynı yardımcıyı kullanır: W2'nin commit'i W1'in indiği taban üzerine.
        wt3 = await mgr.create("r1", "W2b", r1.head)
        assert await carry_over(wt3, c2) == sorted(["bin.dat", "del.txt", "my file.txt", "ü.txt"])
        assert _status(wt3.path) == "" and not _has_cherry_pick_head(wt3.path)

    asyncio.run(scenario())


# --- düzeltme turu: remove_daemon_owned birebir eşleşme (m2) ---------------------------------


def test_remove_daemon_owned_rejects_case_variant_run_id(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        bad = st.model_copy(
            update={
                "run_id": "R1",
                "path": str(mgr.root / "R1" / "_staging"),
                "branch": "aios/R1/_staging",
            }
        )
        with pytest.raises(ValueError, match="run_id"):
            await mgr.remove_daemon_owned(bad)
        assert Path(st.path).exists()
        assert sh_git(repo, "branch", "--list", "aios/r1/_staging") != ""

    asyncio.run(scenario())


def test_remove_daemon_owned_requires_exact_registration(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        # Git'te kayıtlı olmayan ama diskte var olan dizin → reddedilir, dokunulmaz.
        stray = mgr.root / "r9" / "_staging"
        stray.mkdir(parents=True)
        (stray / "f").write_text("x", encoding="utf-8")
        info = WorktreeInfo(
            run_id="r9",
            task_id="_staging",
            path=str(stray),
            branch="aios/r9/_staging",
            base_commit=base,
        )
        with pytest.raises(ValueError, match="registered"):
            await mgr.remove_daemon_owned(info)
        assert (stray / "f").exists()
        # Kayıtlı ama başka dalda → reddedilir.
        st = await open_staging(mgr, "r1", base)
        sh_git(Path(st.path), "checkout", "-q", "-b", "baska")
        with pytest.raises(ValueError, match="expected branch"):
            await mgr.remove_daemon_owned(st)
        assert Path(st.path).exists()
        sh_git(Path(st.path), "checkout", "-q", st.branch)
        # Yarım kalmış kaldırma: ağaç gitti, dal kaldı → yalnız dal silinir; tekrar → no-op.
        await mgr.remove(st, delete_branch=False)
        assert sh_git(repo, "branch", "--list", st.branch) != ""
        await mgr.remove_daemon_owned(st)
        assert sh_git(repo, "branch", "--list", st.branch) == ""
        await mgr.remove_daemon_owned(st)

    asyncio.run(scenario())


# --- D adımı: D9 taşıma (`carry_over`) ---------------------------------------------------------


def test_carry_over_clean_keeps_changes_uncommitted(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "a = 9\n"})
        _, other = await _task_commit(mgr, "r1", "W2", base, {"src/b.py": "b = 8\n"})
        wt = await mgr.create("r1", "W1b", other)  # yeni taban: başka görev inmiş
        assert await carry_over(wt, c1) == []
        assert _head(wt.path) == other  # HEAD değişmez, commit yok
        assert Path(wt.path, "src/a.py").read_text(encoding="utf-8") == "a = 9\n"
        assert not _has_cherry_pick_head(wt.path)
        sha = await mgr.commit_work(wt, "W1 yeniden")
        assert sha is not None
        assert sh_git(Path(wt.path), "rev-parse", f"{sha}^") == other

    asyncio.run(scenario())


def test_carry_over_restores_tree_when_conflict_listing_fails(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nit-2: `_conflict_files` hata atsa da cherry-pick geri alınır, ağaç HEAD'e döner."""
    import aios_daemon.workspace.integrator as integrator_mod

    async def boom(cwd: Path) -> list[str]:
        raise RuntimeError("çakışma listesi alınamadı")

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "a = 9\n"})
        _, other = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "a = 7\n"})
        wt = await mgr.create("r1", "W1b", other)  # aynı dosya → cherry-pick çakışır
        monkeypatch.setattr(integrator_mod, "_conflict_files", boom)
        with pytest.raises(RuntimeError, match="çakışma listesi"):
            await carry_over(wt, c1)
        assert _head(wt.path) == other
        assert _status(wt.path) == "" and not _has_cherry_pick_head(wt.path)
        assert Path(wt.path, "src/a.py").read_text(encoding="utf-8") == "a = 7\n"

    asyncio.run(scenario())


def test_keep_commit_stores_ref_under_checkpoint_namespace(
    repo: Path, mgr: WorktreeManager
) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "x = 1\n"})
        ref = await mgr.keep_commit(wt, "staged-a1", c1)
        assert ref == "refs/aios/ckpt/r1/W1/staged-a1"
        await mgr.remove(wt)
        assert sh_git(repo, "rev-parse", ref) == c1  # dal silindi, commit erişilebilir
        await mgr.cleanup_run("r1", [])
        assert sh_git(repo, "for-each-ref", "refs/aios/") == ""

    asyncio.run(scenario())


# --- Faz 6C D: ADR-006 "Ek / devralınanlar" 1–2 ------------------------------------------------


async def _conflicting_staging(mgr: WorktreeManager) -> tuple[WorktreeInfo, str, str, str]:
    """Staging c1'de; c2 aynı dosyayı değiştirir → cherry-pick çakışır. (st, base, c1, c2)."""
    base = await mgr.resolve_commit("main")
    st = await open_staging(mgr, "r1", base)
    _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
    _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "A = 99\n"})
    r1 = await apply_to_staging(st, base, base, c1)
    assert r1.head == c1
    return st, base, c1, c2


def _assert_staging_clean_at(st: WorktreeInfo, head: str) -> None:
    assert _head(st.path) == head
    assert not _has_cherry_pick_head(st.path)
    assert _status(st.path) == ""
    assert (Path(st.path) / "src" / "a.py").read_text(encoding="utf-8") == "A = 10\n"


@pytest.mark.parametrize("target", ["_conflict_files", "_empty_pick_in_progress"])
def test_apply_rolls_back_when_classification_fails(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Ek 1: sınıflandırma OSError atsa da `--abort` + `reset_staging` çalışır."""
    import aios_daemon.workspace.integrator as integrator_mod

    async def boom(cwd: Path) -> object:
        raise OSError(f"{target} patladı")

    async def no_conflicts(cwd: Path) -> list[str]:
        return []

    async def scenario() -> None:
        st, base, c1, c2 = await _conflicting_staging(mgr)
        if target == "_empty_pick_in_progress":
            # Çakışma listesi boş dönsün ki ikinci sınıflandırma adımına gelinsin.
            monkeypatch.setattr(integrator_mod, "_conflict_files", no_conflicts)
        monkeypatch.setattr(integrator_mod, target, boom)
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(st, c1, base, c2)
        assert isinstance(ei.value.__cause__, OSError)
        assert "patladı" in str(ei.value.__cause__)
        _assert_staging_clean_at(st, c1)

    asyncio.run(scenario())


def test_apply_cleanup_failure_does_not_mask_primary(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ek 2: asıl hata varken geri alma da başarısızsa asıl hata yükselir, temizlik notu eklenir."""
    import aios_daemon.workspace.integrator as integrator_mod

    real_reset = integrator_mod.reset_staging

    async def boom(cwd: Path) -> list[str]:
        raise RuntimeError("asıl hata")

    async def scenario() -> None:
        st, base, c1, c2 = await _conflicting_staging(mgr)
        calls = 0

        async def flaky_reset(staging: WorktreeInfo, head: str) -> None:
            nonlocal calls
            calls += 1
            if calls > 1:  # ön temizlik gerçek, geri alma başarısız
                raise OSError("geri alma patladı")
            await real_reset(staging, head)

        monkeypatch.setattr(integrator_mod, "_conflict_files", boom)
        monkeypatch.setattr(integrator_mod, "reset_staging", flaky_reset)
        with pytest.raises(RuntimeError, match="asıl hata") as ei:
            await apply_to_staging(st, c1, base, c2)
        assert calls == 2
        notes = getattr(ei.value, "__notes__", [])
        assert any("geri alma patladı" in n for n in notes)
        monkeypatch.setattr(integrator_mod, "reset_staging", real_reset)
        await real_reset(st, c1)
        _assert_staging_clean_at(st, c1)

    asyncio.run(scenario())


def test_apply_cleanup_failure_without_primary_raises(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asıl hata yokken (gerçek çakışma) geri alma hatası olduğu gibi yükselir (StagingError)."""
    import aios_daemon.workspace.integrator as integrator_mod

    real_reset = integrator_mod.reset_staging

    async def scenario() -> None:
        st, base, c1, c2 = await _conflicting_staging(mgr)
        calls = 0

        async def flaky_reset(staging: WorktreeInfo, head: str) -> None:
            nonlocal calls
            calls += 1
            if calls > 1:
                raise OSError("geri alma patladı")
            await real_reset(staging, head)

        monkeypatch.setattr(integrator_mod, "reset_staging", flaky_reset)
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(st, c1, base, c2)
        assert isinstance(ei.value.__cause__, OSError)
        assert "geri alma patladı" in str(ei.value.__cause__)

    asyncio.run(scenario())


def test_carry_over_cleanup_failure_does_not_mask_primary(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ek 2 (carry_over): `reset --hard` de başarısızsa asıl hata yükselir, not eklenir."""
    import aios_daemon.workspace.integrator as integrator_mod

    real_git = integrator_mod.git

    async def boom(cwd: Path) -> list[str]:
        raise RuntimeError("çakışma listesi alınamadı")

    async def failing_reset_git(cwd: Path, *args: str, check: bool = True) -> object:
        if args[:1] == ("reset",):
            raise OSError("reset patladı")
        return await real_git(cwd, *args, check=check)

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "a = 9\n"})
        _, other = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "a = 7\n"})
        wt = await mgr.create("r1", "W1b", other)
        monkeypatch.setattr(integrator_mod, "_conflict_files", boom)
        monkeypatch.setattr(integrator_mod, "git", failing_reset_git)
        with pytest.raises(RuntimeError, match="çakışma listesi") as ei:
            await carry_over(wt, c1)
        notes = getattr(ei.value, "__notes__", [])
        assert any("reset patladı" in n for n in notes)
        # --abort yine çalıştı (ilk adım): yarım cherry-pick kalmadı.
        assert not _has_cherry_pick_head(wt.path)

    asyncio.run(scenario())


def test_carry_over_cleanup_failure_without_primary_raises(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asıl hata yokken (gerçek çakışma) temizlik hatası olduğu gibi yükselir."""
    import aios_daemon.workspace.integrator as integrator_mod

    real_git = integrator_mod.git

    async def failing_reset_git(cwd: Path, *args: str, check: bool = True) -> object:
        if args[:1] == ("reset",):
            raise OSError("reset patladı")
        return await real_git(cwd, *args, check=check)

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "a = 9\n"})
        _, other = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "a = 7\n"})
        wt = await mgr.create("r1", "W1b", other)
        monkeypatch.setattr(integrator_mod, "git", failing_reset_git)
        with pytest.raises(OSError, match="reset patladı"):
            await carry_over(wt, c1)

    asyncio.run(scenario())


# --- Faz 6C G: `_cleanup` adımları birbirinden bağımsız ------------------------------------------


def _recording_git(
    integrator_mod: ModuleType,
    calls: list[tuple[str, ...]],
    fail: Callable[[tuple[str, ...]], bool],
) -> Callable[..., Awaitable[object]]:
    real_git: Callable[..., Awaitable[object]] = integrator_mod.git

    async def fake(cwd: Path, *args: str, check: bool = True) -> object:
        calls.append(args)
        if fail(args):
            raise OSError(f"{' '.join(args[:2])} patladı")
        return await real_git(cwd, *args, check=check)

    return fake


@pytest.mark.parametrize("with_primary", [False, True])
def test_carry_over_clean_runs_even_if_reset_fails(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch, with_primary: bool
) -> None:
    """`reset --hard` başarısızken `clean -fdq` yine çalışır (her adım ayrı try)."""
    import aios_daemon.workspace.integrator as integrator_mod

    calls: list[tuple[str, ...]] = []

    async def boom(cwd: Path) -> list[str]:
        raise RuntimeError("asıl hata")

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "a = 9\n"})
        _, other = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "a = 7\n"})
        wt = await mgr.create("r1", "W1b", other)
        monkeypatch.setattr(
            integrator_mod, "git", _recording_git(integrator_mod, calls, lambda a: a[0] == "reset")
        )
        if with_primary:
            monkeypatch.setattr(integrator_mod, "_conflict_files", boom)
            with pytest.raises(RuntimeError, match="asıl hata") as ei:
                await carry_over(wt, c1)
            assert any("reset --quiet patladı" in n for n in getattr(ei.value, "__notes__", []))
        else:
            with pytest.raises(OSError, match="reset --quiet patladı"):
                await carry_over(wt, c1)
        names = [a[0] for a in calls]
        assert names.index("reset") < names.index("clean")  # reset hatasından sonra clean çalıştı
        assert not _has_cherry_pick_head(wt.path)

    asyncio.run(scenario())


def test_cleanup_collects_all_errors_first_raised_rest_noted() -> None:
    """Asıl hata yokken ilk temizlik hatası yükselir, sonrakiler not olur; tüm adımlar çalışır."""
    from aios_daemon.workspace.integrator import _cleanup  # pyright: ignore[reportPrivateUsage]

    ran: list[str] = []

    def step(name: str, fail: bool) -> Callable[[], Awaitable[object]]:
        async def run() -> None:
            ran.append(name)
            if fail:
                raise OSError(f"{name} patladı")

        return run

    async def scenario() -> None:
        with pytest.raises(OSError, match="a patladı") as ei:
            await _cleanup(None, step("a", True), step("b", False), step("c", True))
        assert ran == ["a", "b", "c"]
        assert any("c patladı" in n for n in getattr(ei.value, "__notes__", []))
        primary = RuntimeError("asıl")
        ran.clear()
        await _cleanup(primary, step("a", True), step("b", True))  # yutulur
        assert ran == ["a", "b"]
        assert sum("patladı" in n for n in primary.__notes__) == 2

    asyncio.run(scenario())


def test_apply_reset_staging_runs_even_if_abort_raises(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Geri almada `cherry-pick --abort` OSError atsa da `reset_staging` yine çalışır."""
    import aios_daemon.workspace.integrator as integrator_mod

    calls: list[tuple[str, ...]] = []
    failed: list[bool] = []

    def first_abort(args: tuple[str, ...]) -> bool:
        if args[:2] == ("cherry-pick", "--abort") and not failed:
            failed.append(True)
            return True
        return False

    async def scenario() -> None:
        st, base, c1, c2 = await _conflicting_staging(mgr)
        monkeypatch.setattr(
            integrator_mod, "git", _recording_git(integrator_mod, calls, first_abort)
        )
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(st, c1, base, c2)
        assert isinstance(ei.value.__cause__, OSError)
        assert "--abort patladı" in str(ei.value.__cause__)
        assert failed == [True]
        _assert_staging_clean_at(st, c1)  # reset_staging çalıştı (kendi --abort'u ile)

    asyncio.run(scenario())


def test_apply_rolls_back_when_cherry_pick_skip_fails(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Boş pick'te `cherry-pick --skip` başarısızsa geri alma (`--abort` + `reset_staging`)
    çalışır; staging yarım cherry-pick'te kalmaz."""
    import aios_daemon.workspace.integrator as integrator_mod

    calls: list[tuple[str, ...]] = []

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", base, {"src/a.py": "A = 10\n"})
        r1 = await apply_to_staging(st, base, base, c1)
        monkeypatch.setattr(
            integrator_mod,
            "git",
            _recording_git(integrator_mod, calls, lambda a: a[:2] == ("cherry-pick", "--skip")),
        )
        with pytest.raises(StagingError) as ei:
            await apply_to_staging(st, r1.head, base, c2)
        assert "--skip patladı" in str(ei.value.__cause__)
        assert ("cherry-pick", "--abort") in [a[:2] for a in calls]
        _assert_staging_clean_at(st, c1)

    asyncio.run(scenario())
