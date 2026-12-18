"""Faz 1 kapısı: geçici git reposunda paralel worktree → staging → birleştirme → temizlik."""

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from aios_daemon.osutil.proc import run
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.integrator import apply_to_staging, merge_into_base, open_staging
from aios_daemon.workspace.scope_guard import find_violations
from aios_daemon.workspace.worktree import WorktreeManager, ro_env

from .conftest import sh_git


def test_parallel_worktrees_stage_merge_and_cleanup(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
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

        c1 = await mgr.commit_work(w1, "W1: a döndürür 10")
        c2 = await mgr.commit_work(w2, "W2: c eklendi")
        assert c1 is not None and c2 is not None
        r1 = await apply_to_staging(st, base, base, c1)
        assert r1.status == "ff" and r1.head == c1
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "picked"
        merged = await merge_into_base(repo, "main", base, r2.head)
        assert merged.status == "merged"

        assert (repo / "src" / "a.py").read_text(encoding="utf-8").endswith("return 10\n")
        assert (repo / "src" / "c.py").exists()
        assert sh_git(repo, "status", "--porcelain") == ""

        await mgr.remove_daemon_owned(st)
        await mgr.cleanup_run("r1", [w1, w2])
        assert await mgr.list_managed() == []
        assert not (mgr.root / "r1").exists()
        assert not mgr.root.exists()  # boş proje dizini de kaldırıldı
        assert mgr.root.parent.exists()  # worktree kökü yerinde
        assert sh_git(repo, "branch", "--list", "aios/*") == ""
        assert sh_git(repo, "for-each-ref", "refs/aios/") == ""

    asyncio.run(scenario())


def test_checkpoint_restore_keeps_head_and_ignored_files(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        wt = await mgr.create("r1", "W1", "main")
        p = Path(wt.path)
        (p / "src" / "a.py").write_text("def a():\n    return 5\n", encoding="utf-8")
        ckpt = await mgr.checkpoint(wt, attempt=1)
        head_before = sh_git(p, "rev-parse", "HEAD")

        (p / "src" / "a.py").write_text("bozuk(\n", encoding="utf-8")
        (p / "src" / "yeni.py").write_text("x = 1\n", encoding="utf-8")
        (p / "src" / "b.py").unlink()
        (p / "node_modules").mkdir()
        (p / "node_modules" / "keep.js").write_text("//\n", encoding="utf-8")

        await mgr.restore(wt, ckpt)
        assert (p / "src" / "a.py").read_text(encoding="utf-8").endswith("return 5\n")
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
        target.write_text("def a():\n    return 7\n", encoding="utf-8")
        first = await mgr.diff_stats(wt)
        await mgr.restore(wt, ckpt)
        target.write_text("def a():\n    return 7\n", encoding="utf-8")
        again = await mgr.diff_stats(wt)
        target.write_text("def a():\n    return 8\n", encoding="utf-8")
        different = await mgr.diff_stats(wt)
        assert first.diff_hash == again.diff_hash != different.diff_hash
        delta = await mgr.diff_stats(wt, since=ckpt)
        assert delta.paths == ["src/a.py"]

    asyncio.run(scenario())


def test_conflict_is_reported_and_aborted(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 'w1'\n", encoding="utf-8")
        Path(w2.path, "src", "a.py").write_text("def a():\n    return 'w2'\n", encoding="utf-8")
        c1 = await mgr.commit_work(w1, "w1")
        c2 = await mgr.commit_work(w2, "w2")
        r1 = await apply_to_staging(st, base, base, c1)
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "conflict" and r2.head == r1.head
        assert r2.conflict_files == ["src/a.py"]
        assert sh_git(Path(st.path), "status", "--porcelain") == ""
        assert sh_git(repo, "rev-parse", "main") == base  # ana dala dokunulmadı

    asyncio.run(scenario())


def test_dependent_task_from_staging_head_fast_forwards(mgr: WorktreeManager) -> None:
    """ADR-005 D2: bağımlı görev atasının indiği staging HEAD'inden açılır; dalında yalnız kendi
    commit'i vardır ve staging hâlâ o HEAD'deyse ff ile iner (ata yeniden uygulanmaz)."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        w1 = await mgr.create("r1", "W1", base)
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 11\n", encoding="utf-8")
        c1 = await mgr.commit_work(w1, "w1")
        r1 = await apply_to_staging(st, base, base, c1)
        w2 = await mgr.create("r1", "W2", r1.head)  # W2, W1'e bağımlı
        Path(w2.path, "src", "a.py").write_text("def a():\n    return 12\n", encoding="utf-8")
        c2 = await mgr.commit_work(w2, "w2")
        assert sh_git(Path(w2.path), "rev-list", "--count", f"{r1.head}..HEAD") == "1"
        r2 = await apply_to_staging(st, r1.head, r1.head, c2)
        assert r2.status == "ff" and r2.head == c2
        log = sh_git(Path(st.path), "log", "--format=%s", f"{base}..HEAD").splitlines()
        assert log == ["w2", "w1"]

    asyncio.run(scenario())


def test_diamond_dependency_lands_each_task_once(mgr: WorktreeManager) -> None:
    """W3 hem W1'e hem W2'ye bağlı: ikisi staging'e indikten sonra W3 staging HEAD'inden açılır
    (cherry-pick ile kopya commit yok), tek commit'iyle ff iner; her görev bir kez uygulanır."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 11\n", encoding="utf-8")
        Path(w2.path, "src", "b.py").write_text("def b():\n    return 22\n", encoding="utf-8")
        c1 = await mgr.commit_work(w1, "w1")
        c2 = await mgr.commit_work(w2, "w2")
        r1 = await apply_to_staging(st, base, base, c1)
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert (r1.status, r2.status) == ("ff", "picked")
        w3 = await mgr.create("r1", "W3", r2.head)
        Path(w3.path, "src", "c.py").write_text("def c():\n    return 33\n", encoding="utf-8")
        c3 = await mgr.commit_work(w3, "w3")
        r3 = await apply_to_staging(st, r2.head, r2.head, c3)
        assert r3.status == "ff"
        log = sh_git(Path(st.path), "log", "--format=%s", f"{base}..HEAD").splitlines()
        assert log == ["w3", "w2", "w1"]  # her görev yalnız bir kez
        assert Path(st.path, "src", "c.py").exists()

    asyncio.run(scenario())


def test_indented_same_patch_id_is_conflict_not_silent_skip(mgr: WorktreeManager) -> None:
    """Patch-id aynı (girinti farkı) ama içerik çakışır: sessiz atlama değil `conflict`."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        st = await open_staging(mgr, "r1", base)
        w1, w2 = await asyncio.gather(mgr.create("r1", "W1", base), mgr.create("r1", "W2", base))
        Path(w1.path, "src", "a.py").write_text("def a():\n    return 1\nx = 1\n", encoding="utf-8")
        Path(w2.path, "src", "a.py").write_text(
            "def a():\n    return 1\n    x = 1\n", encoding="utf-8"
        )
        c1 = await mgr.commit_work(w1, "w1")
        c2 = await mgr.commit_work(w2, "w2")
        r1 = await apply_to_staging(st, base, base, c1)
        r2 = await apply_to_staging(st, r1.head, base, c2)
        assert r2.status == "conflict" and r2.conflict_files == ["src/a.py"]
        assert r2.head == r1.head

    asyncio.run(scenario())


def test_merge_refuses_when_base_moved(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1 = await mgr.create("r1", "W1", base)
        Path(w1.path, "src", "b.py").write_text("def b():\n    return 20\n", encoding="utf-8")
        head = await mgr.commit_work(w1, "w1")
        (repo / "README.md").write_text("# kullanıcı commit'i\n", encoding="utf-8")
        sh_git(repo, "commit", "-qam", "user")
        assert head is not None
        merged = await merge_into_base(repo, "main", base, head)
        assert merged.status == "base_moved"

    asyncio.run(scenario())


def test_merge_when_base_not_checked_out_uses_cas(repo: Path, mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        sh_git(repo, "switch", "-q", "-c", "feature")
        base = await mgr.resolve_commit("main")
        w1 = await mgr.create("r1", "W1", base)
        Path(w1.path, "src", "b.py").write_text("def b():\n    return 21\n", encoding="utf-8")
        head = await mgr.commit_work(w1, "w1")
        assert head is not None
        merged = await merge_into_base(repo, "main", base, head)
        assert merged.status == "merged"
        assert sh_git(repo, "rev-parse", "main") == head
        assert sh_git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "feature"

    asyncio.run(scenario())


def test_orphans_and_safe_remove(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        a = await mgr.create("r-old", "W1", "main")
        await mgr.create("r-live", "W1", "main")
        orphans = await mgr.find_orphans(active_run_ids={"r-live"})
        assert [(o.run_id, o.task_id) for o in orphans] == [("r-old", "W1")]

        Path(a.path, "src", "kirli.py").write_text("x = 1\n", encoding="utf-8")
        with pytest.raises(RuntimeError):
            await mgr.remove(a)  # kaydedilmemiş iş: force olmadan reddedilir
        await mgr.remove(a, force=True)
        assert not Path(a.path).exists()

    asyncio.run(scenario())


def test_worktree_root_inside_repo_rejected(repo: Path) -> None:
    with pytest.raises(ValueError):
        WorktreeManager(repo, repo / ".aios" / "worktrees", "demo")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX `sh -c` + arka plan alt süreci; Windows: Job Object testleri",
)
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


def _index_fingerprint(wt_path: str) -> tuple[bytes, int]:
    index = Path(sh_git(Path(wt_path), "rev-parse", "--git-path", "index"))
    if not index.is_absolute():
        index = Path(wt_path) / index
    return index.read_bytes(), index.stat().st_mtime_ns


def test_read_only_diff_leaves_index_untouched_and_includes_untracked(
    mgr: WorktreeManager,
) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        (root / "src" / "a.py").write_text("def a():\n    return 42\n", encoding="utf-8")
        (root / "yeni.txt").write_text("bir\niki\n", encoding="utf-8")
        (root / "blob.bin").write_bytes(b"\0\1\2")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "x.js").write_text("ignored\n", encoding="utf-8")
        before = _index_fingerprint(wt.path)
        objects_before = sh_git(root, "count-objects")

        ro = await mgr.read_only_diff(wt, 1 << 20)

        assert _index_fingerprint(wt.path) == before
        assert sh_git(root, "diff", "--cached", "--name-only") == ""
        assert sh_git(root, "count-objects") == objects_before  # obje yazılmadı
        assert ro.truncated is False
        assert "+    return 42" in ro.text
        assert "+++ b/yeni.txt" in ro.text and "+iki" in ro.text
        assert "node_modules" not in ro.text
        by_path = {f.path: (f.added, f.deleted) for f in ro.files}
        assert by_path == {"blob.bin": (0, 0), "src/a.py": (1, 1), "yeni.txt": (2, 0)}
        # Çekirdeğin add -A tabanlı ölçümüyle aynı dosya/satır sayıları.
        core = await mgr.diff_stats(wt)
        assert {f.path: (f.added, f.deleted) for f in core.files} == by_path

    asyncio.run(scenario())


def test_read_only_diff_truncates_while_streaming(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        Path(wt.path, "big.txt").write_text("satır\n" * 50_000, encoding="utf-8")
        ro = await mgr.read_only_diff(wt, 100)
        assert ro.truncated is True
        assert len(ro.text.encode()) <= 100
        assert ro.files[0].added == 50_000

    asyncio.run(scenario())


def test_read_only_diff_does_not_race_with_core_add(mgr: WorktreeManager) -> None:
    """Eskiden API'nin `add -A`'sı çekirdeğinkiyle index.lock'ta çakışıyordu (GitError)."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        for i in range(20):
            (root / f"f{i}.txt").write_text(f"{i}\n" * 50, encoding="utf-8")

        async def core_side() -> None:
            for i in range(30):
                (root / "src" / "a.py").write_text(f"def a():\n    return {i}\n", encoding="utf-8")
                await mgr.checkpoint(wt, attempt=i + 1)  # add -A; çakışırsa GitError

        async def api_side() -> None:
            for _ in range(30):
                ro = await mgr.read_only_diff(wt, 1 << 20)
                assert "f19.txt" in ro.text

        await asyncio.gather(core_side(), api_side())

    asyncio.run(scenario())


def test_read_only_diff_never_touches_real_index(mgr: WorktreeManager) -> None:
    """Kök neden (CI'da aralıklı index.lock hatası): porselen `git diff <commit>`,
    `--no-optional-locks` ile bile indeksi tazelemek için `<gitdir>/index.lock` alır ve gerçek
    indeksi yeniden yazar. Stat'ı eskimiş indekste (dosyalara `touch`) diff gerçek indeksin
    inode'unu/mtime'ını DEĞİŞTİRMEMELİ; çıktı doğru kalmalı. Zamanlamadan bağımsızdır."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        await mgr.checkpoint(wt, attempt=1)  # indeksi yaz
        idx = Path(
            (await run(("git", "rev-parse", "--git-path", "index"), cwd=root)).stdout.strip()
        )
        idx = idx if idx.is_absolute() else root / idx
        (root / "src" / "a.py").write_text("def a():\n    return 42\n", encoding="utf-8")
        for p in root.rglob("*"):  # stat eskit: içerik aynı, mtime farklı
            if p.is_file() and ".git" not in p.parts:
                os.utime(p, (time.time() + 5, time.time() + 5))
        before = (idx.stat().st_ino, idx.stat().st_mtime_ns)
        ro = await mgr.read_only_diff(wt, 1 << 20)
        assert "return 42" in ro.text
        assert (idx.stat().st_ino, idx.stat().st_mtime_ns) == before
        assert not idx.with_name("index.lock").exists()

    asyncio.run(scenario())


def test_read_only_diff_untracked_symlinks(mgr: WorktreeManager) -> None:
    """Dizine giden symlink `--no-index` ile hata verirdi ve yutulurdu: artık git biçiminde
    (mode 120000, içerik = hedef yolu) gösterilir."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        (root / "alt").mkdir()
        (root / "alt" / "x.txt").write_text("x\n", encoding="utf-8")
        (root / "dir_link").symlink_to("alt", target_is_directory=True)
        (root / "file_link").symlink_to("alt/x.txt")
        (root / "dangling").symlink_to("yok/burada")

        ro = await mgr.read_only_diff(wt, 1 << 20)

        for name, target in (
            ("dir_link", "alt"),
            ("file_link", "alt/x.txt"),
            ("dangling", "yok/burada"),
        ):
            block = f"diff --git a/{name} b/{name}\nnew file mode 120000\n"
            assert block in ro.text
            assert f"+++ b/{name}\n@@ -0,0 +1 @@\n+{target}\n" in ro.text
        by_path = {f.path: f.added for f in ro.files}
        assert by_path["dir_link"] == 1 and by_path["file_link"] == 1
        # git'in kendi gösterimiyle aynı (izlenen symlink için `git diff`).
        sh_git(root, "add", "file_link")
        native = sh_git(root, "diff", "--cached", "--no-color", "--", "file_link")
        assert "new file mode 120000" in native and "+alt/x.txt" in native

    asyncio.run(scenario())


def test_cleanup_keeps_non_empty_project_dir(mgr: WorktreeManager) -> None:
    """Başka koşunun worktree'si duruyorsa proje dizini silinmez (yalnız boşsa rmdir)."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        w1 = await mgr.create("r1", "T1", base)
        w2 = await mgr.create("r2", "T1", base)
        await mgr.cleanup_run("r1", [w1])
        assert not (mgr.root / "r1").exists()
        assert Path(w2.path).is_dir()
        await mgr.cleanup_run("r2", [w2])
        assert not mgr.root.exists()

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri yok sayar")
def test_read_only_diff_survives_unreadable_untracked_file(mgr: WorktreeManager) -> None:
    """000 izinli izlenmeyen dosya bütün diff'i düşürmez: 0 satır + not satırı."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        (root / "src" / "a.py").write_text("def a():\n    return 7\n", encoding="utf-8")
        (root / "gizli.txt").write_text("sir\n", encoding="utf-8")
        (root / "acik.txt").write_text("bir\n", encoding="utf-8")
        os.chmod(root / "gizli.txt", 0)
        try:
            ro = await mgr.read_only_diff(wt, 1 << 20)
        finally:
            os.chmod(root / "gizli.txt", 0o644)
        by_path = {f.path: f.added for f in ro.files}
        assert by_path == {"acik.txt": 1, "gizli.txt": 0, "src/a.py": 1}
        assert "+    return 7" in ro.text and "+bir" in ro.text
        assert "+++ b/gizli.txt\n\\ aios: file unreadable" in ro.text
        assert "sir" not in ro.text

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri yok sayar")
def test_read_only_diff_survives_unreadable_tracked_file(mgr: WorktreeManager) -> None:
    """Okunamayan (000) izlenen dosya tüm diff'i düşürmez: o dosya "okunamadı", diğerleri tam."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        (root / "src" / "a.py").write_text("def a():\n    return 7\n", encoding="utf-8")
        (root / "src" / "b.py").write_text("def b():\n    return 8\n", encoding="utf-8")
        (root / "yeni.txt").write_text("bir\n", encoding="utf-8")
        os.chmod(root / "src" / "b.py", 0)
        try:
            ro = await mgr.read_only_diff(wt, 1 << 20)
        finally:
            os.chmod(root / "src" / "b.py", 0o644)
        by_path = {f.path: f.added for f in ro.files}
        assert by_path == {"src/a.py": 1, "src/b.py": 0, "yeni.txt": 1}
        assert "+    return 7" in ro.text and "+bir" in ro.text
        assert "diff --git a/src/b.py b/src/b.py\n\\ aios: file unreadable" in ro.text
        assert "return 8" not in ro.text
        assert not ro.truncated

    asyncio.run(scenario())


def test_untracked_stat_marks_os_errors_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.workspace.worktree import _untracked_stat  # pyright: ignore[reportPrivateUsage]

    f = tmp_path / "x.txt"
    f.write_text("a\nb", encoding="utf-8")
    ok = _untracked_stat(f)
    assert ok is not None and ok.added == 2 and not ok.unreadable
    assert _untracked_stat(tmp_path / "yok") is None

    def boom(*_a: object, **_k: object) -> object:
        raise OSError(5, "EIO")

    monkeypatch.setattr(Path, "open", boom)
    st = _untracked_stat(f)
    assert st is not None and st.unreadable and st.added == 0


def test_read_only_diff_raises_on_real_no_index_error(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--no-index` exit 1 + `error:` stderr → GitError (yutulmaz)."""
    from aios_daemon.osutil.proc import ProcResult
    from aios_daemon.workspace import worktree as worktree_mod
    from aios_daemon.workspace.git import GitError

    real = worktree_mod.run

    async def fake(args: tuple[str, ...], **kwargs: object) -> ProcResult:
        if "--no-index" in args:
            return ProcResult(args, 1, "", "error: could not access 'x'", 1)
        return await real(args, **kwargs)  # type: ignore[arg-type]

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        Path(wt.path, "yeni.txt").write_text("a\n", encoding="utf-8")
        monkeypatch.setattr(worktree_mod, "run", fake)
        with pytest.raises(GitError):
            await mgr.read_only_diff(wt, 1 << 20)

    asyncio.run(scenario())


async def _unreadable_scenario(mgr: WorktreeManager, setup: Callable[[Path], Callable[[], None]]):
    base = await mgr.resolve_commit("main")
    wt = await mgr.create("r1", "T1", base)
    root = Path(wt.path)
    (root / "src" / "a.py").write_text("def a():\n    return 7\n", encoding="utf-8")
    undo = setup(root)
    try:
        return await mgr.read_only_diff(wt, 1 << 20)
    finally:
        undo()


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri yok sayar")
def test_unchanged_unreadable_tracked_file_note_is_soft(mgr: WorktreeManager) -> None:
    def setup(root: Path) -> Callable[[], None]:
        os.chmod(root / "src" / "b.py", 0)  # içeriği değişmedi
        return lambda: os.chmod(root / "src" / "b.py", 0o644)

    ro = asyncio.run(_unreadable_scenario(mgr, setup))
    assert "file unreadable; it may have changed" in ro.text
    assert {f.path: f.added for f in ro.files}["src/b.py"] == 0
    assert "+    return 7" in ro.text


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri yok sayar")
def test_tracked_files_in_unreadable_directory_detected(mgr: WorktreeManager) -> None:
    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        (root / "yeni.txt").write_text("bir\n", encoding="utf-8")
        os.chmod(root / "src", 0)
        try:
            ro = await mgr.read_only_diff(wt, 1 << 20)
        finally:
            os.chmod(root / "src", 0o755)
        paths = {f.path for f in ro.files}
        assert {"src/a.py", "src/b.py", "yeni.txt"} <= paths
        assert "+bir" in ro.text
        assert "diff --git a/src/b.py b/src/b.py\n\\ aios: file unreadable" in ro.text

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri yok sayar")
def test_many_unreadable_files_give_clear_error_not_argv_failure(mgr: WorktreeManager) -> None:
    n = 600  # _MAX_ARGV_EXCLUDES (500) üstü

    def setup(root: Path) -> Callable[[], None]:
        d = root / "bulk"
        d.mkdir()
        names = [d / ("f" * 60 + f"{i}.txt") for i in range(n)]
        for p in names:
            p.write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "bulk"],
            cwd=root,
            check=True,
            capture_output=True,
        )
        for p in names:
            os.chmod(p, 0)
        (root / "src" / "a.py").write_text("def a():\n    return 9\n", encoding="utf-8")

        def undo() -> None:
            for p in names:
                os.chmod(p, 0o644)

        return undo

    with pytest.raises(GitError, match="limit"):
        asyncio.run(_unreadable_scenario(mgr, setup))


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri yok sayar")
def test_pathspec_env_vars_do_not_affect_read_only_diff(
    mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS"):
        monkeypatch.setenv(var, "1")
    monkeypatch.setenv("GIT_ICASE_PATHSPECS", "1")

    def setup(root: Path) -> Callable[[], None]:
        os.chmod(root / "src" / "b.py", 0)
        return lambda: os.chmod(root / "src" / "b.py", 0o644)

    ro = asyncio.run(_unreadable_scenario(mgr, setup))
    by_path = {f.path: f.added for f in ro.files}
    assert by_path == {"src/a.py": 1, "src/b.py": 0}
    assert "+    return 7" in ro.text


def test_read_only_diff_sees_same_size_edit_in_fresh_worktree(mgr: WorktreeManager) -> None:
    """Regresyon (deterministik): özel indeks kopyası "şimdi" mtime'lı olursa git, girdi
    mtime'ı kopya mtime'ından eski olduğu için girdiyi güvenir (racy değil) ve aynı boyutlu,
    mtime'ı girdiyle aynı düzenlemeyi (`return 1` -> `return 7`) kaçırır. Gerçek indeksin mtime'ı
    girdi mtime'ına eşitlenince girdi racy olur; kopya mtime'ı korunursa git içeriği yeniden okur.
    ctime/inode karşılaştırması test dışı bırakılır (`core.trustctime=false`)."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        wt = await mgr.create("r1", "T1", base)
        root = Path(wt.path)
        p = root / "src" / "a.py"
        before = p.read_text()
        assert "return 1" in before
        t_ns = (os.stat(p).st_mtime_ns // 1_000_000_000) * 1_000_000_000 - 10_000_000_000
        # Girdinin kayıtlı mtime'ı tam saniye (nsec=0) ve geçmişte olsun: indeksi yeniden yaz.
        os.utime(p, ns=(t_ns, t_ns))
        sh_git(root, "config", "core.trustctime", "false")
        sh_git(root, "update-index", "--refresh")
        idx = Path(sh_git(root, "rev-parse", "--git-path", "index"))
        if not idx.is_absolute():
            idx = root / idx
        p.write_text(before.replace("return 1", "return 7"))  # aynı boyut
        os.utime(p, ns=(t_ns, t_ns))  # girdinin kayıtlı mtime'ı ile birebir aynı
        os.utime(idx, ns=(t_ns, t_ns))  # gerçek indeks mtime'ı = girdi mtime'ı => racy
        ro = await mgr.read_only_diff(wt, 1 << 20)
        assert {f.path: f.added for f in ro.files}.get("src/a.py") == 1
        assert "+    return 7" in ro.text

    asyncio.run(scenario())


def test_private_index_copy_preserves_mtime(tmp_path: Path) -> None:
    from aios_daemon.workspace import worktree as wt_mod

    src = tmp_path / "index"
    src.write_bytes(b"DIRC")
    os.utime(src, ns=(1_600_000_000_123_456_789, 1_600_000_001_987_654_321))
    tmp = wt_mod._copy_index(src)  # pyright: ignore[reportPrivateUsage]
    assert tmp is not None
    try:
        assert os.stat(tmp).st_mtime_ns == os.stat(src).st_mtime_ns
    finally:
        os.unlink(tmp)


def test_ro_env_strips_pathspec_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", "1")
    monkeypatch.setenv("GIT_ICASE_PATHSPECS", "1")
    env = ro_env()
    assert not any(k.endswith("PATHSPECS") for k in env) and "PATH" in env


def _real_add_then_gate(
    monkeypatch: pytest.MonkeyPatch, started: asyncio.Event, gate: asyncio.Event
) -> None:
    """`git worktree add`'i gerçekçi biçimde taklit eder: ağaç `locked initializing` olarak
    açılır, `gate` açılana dek (git'in yarım kalmış açılışı) beklenir, sonra kilit kalkar. Beklerken
    iptal gelirse süreç SIGKILL'lenmiş gibi kilitli yarım ağaç bırakılır."""
    from aios_daemon.workspace import worktree as wmod

    real_git = wmod.git

    async def fake_git(cwd: Path, *args: str, **kw: object):  # type: ignore[no-untyped-def]
        if "worktree" in args and "add" in args:
            i = args.index("add")
            locked = (*args[: i + 1], "--lock", "--reason", "initializing", *args[i + 1 :])
            res = await real_git(cwd, *locked, **kw)  # type: ignore[arg-type]
            started.set()
            await gate.wait()  # iptal burada gelirse kilitli yarım ağaç kalır (SIGKILL)
            path = args[-2]
            await real_git(cwd, "worktree", "unlock", path)
            return res
        return await real_git(cwd, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(wmod, "git", fake_git)


def test_create_cancelled_mid_add_leaves_no_worktree_or_branch(
    repo: Path, mgr: WorktreeManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regresyon (test_abort kırılganlığı): `git worktree add` sürerken iptal gelirse yarım,
    kilitli `_staging` ağacı ve dalı sızmamalı; iptal yine de yayılmalı."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        started, gate = asyncio.Event(), asyncio.Event()
        _real_add_then_gate(monkeypatch, started, gate)
        task = asyncio.ensure_future(mgr.create("aabbccddeeff", "_staging", base))
        await started.wait()
        task.cancel()
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert sh_git(repo, "branch", "--list", "aios/*") == ""
    assert "_staging" not in sh_git(repo, "worktree", "list", "--porcelain")


def test_remove_daemon_owned_removes_locked_initializing_worktree(
    repo: Path, mgr: WorktreeManager
) -> None:
    """Kilitli yarım ağaç (öldürülmüş açılış artığı) `remove_daemon_owned` ile kaldırılır."""

    async def scenario() -> None:
        base = await mgr.resolve_commit("main")
        info = await mgr.create("aabbccddeeff", "_staging", base)
        sh_git(repo, "worktree", "lock", "--reason", "initializing", info.path)
        await mgr.remove_daemon_owned(info)

    asyncio.run(scenario())
    assert sh_git(repo, "branch", "--list", "aios/*") == ""
    assert "_staging" not in sh_git(repo, "worktree", "list", "--porcelain")
