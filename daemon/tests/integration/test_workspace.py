"""Faz 1 kapısı: geçici git reposunda paralel worktree → entegrasyon → birleştirme → temizlik."""

import asyncio
import time
from pathlib import Path

import pytest

from aios_daemon.osutil.proc import run
from aios_daemon.workspace.integrator import integrate, merge_into_base
from aios_daemon.workspace.scope_guard import find_violations
from aios_daemon.workspace.worktree import WorktreeManager

from .conftest import sh_git


def test_parallel_worktrees_integrate_merge_and_cleanup(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        for wt in (w1, w2):
            assert not Path(wt.path).is_relative_to(repo)
            await mgr.checkpoint(wt, attempt=1)

        async def work(wt_path: str, name: str, body: str) -> None:
            await asyncio.to_thread(Path(wt_path, "src", name).write_text, body)

        await asyncio.gather(
            work(w1.path, "a.py", "def a():\n    return 10\n"),
            work(w2.path, "c.py", "def c():\n    return 3\n"),
        )
        d1, d2 = await asyncio.gather(mgr.diff_stats(w1), mgr.diff_stats(w2))
        assert d1.paths == ["src/a.py"] and d1.changed_lines == 2
        assert d2.paths == ["src/c.py"] and d2.files[0].added == 2
        assert find_violations(d1.paths, ["src/**"], [".env*"]) == []

        assert await mgr.commit_work(w1, "W1: a döndürür 10") is not None
        assert await mgr.commit_work(w2, "W2: c eklendi") is not None

        result, integ = await integrate(mgr, "r1", base, [w1, w2])
        assert result.status == "ok" and result.applied_tasks == ["W1", "W2"]
        assert result.head_commit is not None
        merged = await merge_into_base(repo, "main", base, result.head_commit)
        assert merged.status == "merged"

        assert (repo / "src" / "a.py").read_text().endswith("return 10\n")
        assert (repo / "src" / "c.py").exists()
        assert sh_git(repo, "status", "--porcelain") == ""

        await mgr.cleanup_run("r1", [w1, w2, integ])
        assert await mgr.list_managed() == []
        assert not (mgr.root / "r1").exists()
        assert sh_git(repo, "branch", "--list", "aios/*") == ""
        assert sh_git(repo, "for-each-ref", "refs/aios/") == ""

    asyncio.run(scenario())


def test_checkpoint_restore_keeps_head_and_ignored_files(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        p = Path(wt.path)
        (p / "src" / "a.py").write_text("def a():\n    return 5\n")
        ckpt = await mgr.checkpoint(wt, attempt=1)
        head_before = sh_git(p, "rev-parse", "HEAD")

        (p / "src" / "a.py").write_text("bozuk(\n")
        (p / "src" / "yeni.py").write_text("x = 1\n")
        (p / "src" / "b.py").unlink()
        (p / "node_modules").mkdir()
        (p / "node_modules" / "keep.js").write_text("//\n")

        await mgr.restore(wt, ckpt)
        assert (p / "src" / "a.py").read_text().endswith("return 5\n")
        assert not (p / "src" / "yeni.py").exists()
        assert (p / "src" / "b.py").exists()
        assert (p / "node_modules" / "keep.js").exists()
        assert sh_git(p, "rev-parse", "HEAD") == head_before

    asyncio.run(scenario())


def test_diff_hash_detects_no_progress(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        target = Path(wt.path, "src", "a.py")
        ckpt = await mgr.checkpoint(wt, 1)
        target.write_text("def a():\n    return 7\n")
        first = await mgr.diff_stats(wt)
        await mgr.restore(wt, ckpt)
        target.write_text("def a():\n    return 7\n")
        again = await mgr.diff_stats(wt)
        target.write_text("def a():\n    return 8\n")
        different = await mgr.diff_stats(wt)
        assert first.diff_hash == again.diff_hash != different.diff_hash
        delta = await mgr.diff_stats(wt, since=ckpt)
        assert delta.paths == ["src/a.py"]

    asyncio.run(scenario())


def test_conflict_is_reported_and_aborted(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 'w1'\n")
        Path(w2.path, "src", "a.py").write_text("def a():\n    return 'w2'\n")
        await mgr.commit_work(w1, "w1")
        await mgr.commit_work(w2, "w2")
        result, integ = await integrate(mgr, "r1", base, [w1, w2])
        assert result.status == "conflict"
        assert result.applied_tasks == ["W1"] and result.conflict_task == "W2"
        assert result.conflict_files == ["src/a.py"]
        assert sh_git(Path(integ.path), "status", "--porcelain") == ""
        assert sh_git(repo, "rev-parse", "main") == base  # ana dala dokunulmadı

    asyncio.run(scenario())


def test_dependent_task_branch_is_not_reapplied(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1 = await mgr.create("r1", "W1", base)
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 11\n")
        w1_head = await mgr.commit_work(w1, "w1")
        assert w1_head is not None
        w2 = await mgr.create("r1", "W2", w1_head)  # W2, W1'e bağımlı
        Path(w2.path, "src", "a.py").write_text("def a():\n    return 12\n")
        await mgr.commit_work(w2, "w2")
        result, _ = await integrate(mgr, "r1", base, [w1, w2])
        assert result.status == "ok" and result.applied_tasks == ["W1", "W2"]

    asyncio.run(scenario())


def test_diamond_dependency_cherry_picked_branch_integrates(mgr: WorktreeManager) -> None:
    """W3 hem W1'e (dal tabanı) hem W2'ye (cherry-pick → yeni SHA) bağlı: sahte çakışma yok."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 11\n")
        Path(w2.path, "src", "b.py").write_text("def b():\n    return 22\n")
        w1_head = await mgr.commit_work(w1, "w1")
        w2_head = await mgr.commit_work(w2, "w2")
        assert w1_head is not None and w2_head is not None
        w3 = await mgr.create("r1", "W3", w1_head)
        sh_git(Path(w3.path), "cherry-pick", "--allow-empty", w2_head)
        assert sh_git(Path(w3.path), "rev-parse", "HEAD") != w2_head  # yeni SHA
        Path(w3.path, "src", "c.py").write_text("def c():\n    return 33\n")
        await mgr.commit_work(w3, "w3")
        result, integ = await integrate(mgr, "r1", base, [w1, w2, w3])
        assert result.status == "ok", result
        assert result.applied_tasks == ["W1", "W2", "W3"]
        log = sh_git(Path(integ.path), "log", "--format=%s", f"{base}..HEAD").splitlines()
        assert log == ["w3", "w2", "w1"]  # W2 yalnız bir kez uygulandı
        assert Path(integ.path, "src", "c.py").exists()

    asyncio.run(scenario())


def test_indented_same_patch_id_is_conflict_not_silent_skip(mgr: WorktreeManager) -> None:
    """Patch-id aynı (girinti farkı) ama içerik çakışır: sessiz atlama değil `conflict`."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 1\nx = 1\n")
        Path(w2.path, "src", "a.py").write_text("def a():\n    return 1\n    x = 1\n")
        await mgr.commit_work(w1, "w1")
        await mgr.commit_work(w2, "w2")
        # cherry-pick kopyası farklı SHA alsın (commit zamanı değişsin): gerçek koşudaki durum
        await asyncio.sleep(1.1)
        result, _ = await integrate(mgr, "r1", base, [w1, w2])
        assert result.status == "conflict"
        assert result.applied_tasks == ["W1"] and result.conflict_task == "W2"

    asyncio.run(scenario())


def test_merge_refuses_when_base_moved(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1 = await mgr.create("r1", "W1", base)
        Path(w1.path, "src", "b.py").write_text("def b():\n    return 20\n")
        await mgr.commit_work(w1, "w1")
        result, _ = await integrate(mgr, "r1", base, [w1])
        (repo / "README.md").write_text("# kullanıcı commit'i\n")
        sh_git(repo, "commit", "-qam", "user")
        assert result.head_commit is not None
        merged = await merge_into_base(repo, "main", base, result.head_commit)
        assert merged.status == "base_moved"

    asyncio.run(scenario())


def test_merge_when_base_not_checked_out_uses_cas(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        sh_git(repo, "switch", "-q", "-c", "feature")
        base = await mgr.resolve_commit("main")
        w1 = await mgr.create("r1", "W1", base)
        Path(w1.path, "src", "b.py").write_text("def b():\n    return 21\n")
        await mgr.commit_work(w1, "w1")
        result, _ = await integrate(mgr, "r1", base, [w1])
        assert result.head_commit is not None
        merged = await merge_into_base(repo, "main", base, result.head_commit)
        assert merged.status == "merged"
        assert sh_git(repo, "rev-parse", "main") == result.head_commit
        assert sh_git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "feature"

    asyncio.run(scenario())


def test_orphans_and_safe_remove(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        a = await mgr.create("r-old", "W1", "main")
        await mgr.create("r-live", "W1", "main")
        orphans = await mgr.find_orphans(active_run_ids={"r-live"})
        assert [(o.run_id, o.task_id) for o in orphans] == [("r-old", "W1")]

        Path(a.path, "src", "kirli.py").write_text("x = 1\n")
        with pytest.raises(RuntimeError):
            await mgr.remove(a)  # kaydedilmemiş iş: force olmadan reddedilir
        await mgr.remove(a, force=True)
        assert not Path(a.path).exists()

    asyncio.run(scenario())


def test_worktree_root_inside_repo_rejected(repo: Path) -> None:
    with pytest.raises(ValueError):
        WorktreeManager(repo, repo / ".aios" / "worktrees", "demo")


def test_timeout_kills_whole_process_group(tmp_path: Path) -> None:
    marker = tmp_path / "child-alive"

    async def scenario() -> None:
        started = time.monotonic()
        res = await run(
            ["sh", "-c", f"(sleep 1; touch {marker}) & sleep 5"], cwd=tmp_path, timeout=0.3
        )
        assert res.exit_code is None and time.monotonic() - started < 2
        await asyncio.sleep(1.2)
        assert not marker.exists()  # arka plandaki torun süreç de öldürüldü

    asyncio.run(scenario())


def test_stdout_and_stderr_are_separate(tmp_path: Path) -> None:
    res = asyncio.run(run(["sh", "-c", "echo out; echo err >&2"], cwd=tmp_path))
    assert res.stdout == "out\n" and res.stderr == "err\n" and res.ok
