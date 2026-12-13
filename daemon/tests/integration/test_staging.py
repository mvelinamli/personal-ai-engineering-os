"""Faz 6B C: staging git işlemleri (ADR-005 D1–D4, D10) gerçek geçici git depolarında."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.integrator import (
    StagingError,
    apply_to_staging,
    open_staging,
    reset_staging,
)
from aios_daemon.workspace.worktree import (
    DAEMON_OWNED,
    STAGING_TASK_ID,
    TreeSnapshotError,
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
        text=True,
    )
    return res.returncode == 0


async def _task_commit(
    mgr: WorktreeManager, run_id: str, task_id: str, base: str, files: dict[str, str]
) -> tuple[WorktreeInfo, str]:
    wt = await mgr.create(run_id, task_id, base)
    for rel, body in files.items():
        p = Path(wt.path) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    sha = await mgr.commit_work(wt, f"{task_id}: iş")
    assert sha is not None
    return wt, sha


def _install_hooks(repo: Path, marks: Path) -> None:
    hooks = repo / ".git" / "hooks"
    for name in HOOKS:
        h = hooks / name
        h.write_text(f"#!/bin/sh\necho {name} >> '{marks}'\n")
        h.chmod(0o755)


def _marks(marks: Path) -> set[str]:
    return set(marks.read_text().split()) if marks.exists() else set()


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
        assert (Path(st.path) / "src" / "a.py").read_text() == "A = 10\n"
        assert _status(st.path) == ""

    asyncio.run(scenario())


def test_ff_parent_mismatch_is_explicit_error(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        _, c1 = await _task_commit(mgr, "r1", "W1", base, {"src/a.py": "A = 10\n"})
        _, c2 = await _task_commit(mgr, "r1", "W2", c1, {"src/b.py": "B = 20\n"})
        # c2'nin ebeveyni c1; görev tabanı base iddia ediliyor → ff yapılamaz.
        with pytest.raises(StagingError, match="ebeveyn"):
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
        assert (p / "src" / "a.py").read_text() == "A = 10\n"
        assert (p / "src" / "c.py").read_text() == "C = 3\n"
        assert _status(st.path) == "" and not _has_cherry_pick_head(st.path)
        # Committer daemon kimliği (commit_work/integrate ile aynı), yazar korunur.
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
        assert (Path(st.path) / "src" / "a.py").read_text() == "A = 10\n"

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
        (p / "src" / "a.py").write_text("bozuk(\n")
        (p / "junk.txt").write_text("x\n")
        (p / "out").mkdir()
        (p / "out" / "gen.py").write_text("y\n")
        (p / "node_modules").mkdir()
        (p / "node_modules" / "keep.js").write_text("//\n")
        res = await apply_to_staging(st, base, base, c1)
        assert res.status == "ff"
        assert (p / "src" / "a.py").read_text() == "def a():\n    return 1\n"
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
        (Path(st.path) / "gate.log").write_text("kırmızı\n")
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
        (Path(st.path) / "src" / "a.py").write_text("kirli\n")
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
        (Path(wt.path) / "src" / "a.py").write_text("işçi işi\n")
        with pytest.raises(ValueError, match="daemon'a ait"):
            await mgr.remove_daemon_owned(wt)
        assert (Path(wt.path) / "src" / "a.py").read_text() == "işçi işi\n"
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
        (p / "src" / "a.py").write_text("A = 10\n")
        (p / "src" / "new.py").write_text("N = 1\n")
        (p / "src" / "keep.py").write_text("K = 1\n")
        index_before = sh_git(p, "ls-files", "--stage")
        snap = await snapshot_tree(p)
        assert sh_git(p, "ls-files", "--stage") == index_before  # gerçek indeks değişmedi
        assert _head(p) == head

        # Kapı: izlenen dosyayı biçimler, işçinin yeni dosyasını değiştirir, bir dosya siler,
        # yan ürün bırakır, gitignore'lu önbellek yazar.
        (p / "src" / "a.py").write_text("A = 10  # biçimlendi\n")
        (p / "src" / "new.py").write_text("N = 2\n")
        (p / "src" / "b.py").unlink()
        (p / "gate.out").write_text("z\n")
        (p / "node_modules").mkdir()
        (p / "node_modules" / "cache.js").write_text("//\n")

        changed = await restore_tree_if_changed(p, snap)
        assert changed == ["gate.out", "src/a.py", "src/b.py", "src/new.py"]
        assert (p / "src" / "a.py").read_text() == "A = 10\n"
        assert (p / "src" / "new.py").read_text() == "N = 1\n"
        assert (p / "src" / "keep.py").read_text() == "K = 1\n"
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
        (p / "src" / "new.py").write_text("N = 1\n")
        snap = await snapshot_tree(p)
        (p / "node_modules").mkdir()
        (p / "node_modules" / "x.js").write_text("//\n")  # gitignore'lu: fark sayılmaz
        index_before = sh_git(p, "ls-files", "--stage")
        assert await restore_tree_if_changed(p, snap) == []
        assert sh_git(p, "ls-files", "--stage") == index_before
        assert (p / "src" / "new.py").read_text() == "N = 1\n"

    asyncio.run(scenario())


def test_restore_limits_paths(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        p = Path(wt.path)
        snap = await snapshot_tree(p)
        for i in range(8):
            (p / f"g{i}.txt").write_text("x\n")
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
