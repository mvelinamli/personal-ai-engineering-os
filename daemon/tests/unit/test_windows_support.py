"""ADR-014: Windows dalları. Çoğu `monkeypatch` ile (sys.platform/`is_windows`) macOS/Linux'ta da
koşar; `skipif(not win32)` olanlar yalnız gerçek Windows'ta (CI) çalışır."""

import asyncio
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.api import project_files
from aios_daemon.config.env_resolver import resolve_login_env
from aios_daemon.osutil import filelock, fsperm, proc
from aios_daemon.system import providers

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="yalnız Windows")


@pytest.fixture
def as_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")


# --- osutil.proc -------------------------------------------------------------------------------


def test_group_kwargs_unix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert proc.group_popen_kwargs() == {"start_new_session": True}


def test_group_kwargs_windows(as_windows: None) -> None:
    kw = proc.group_popen_kwargs()
    assert kw == {"creationflags": proc.CREATE_NEW_PROCESS_GROUP | proc.CREATE_NO_WINDOW}
    assert "start_new_session" not in kw


def test_kill_tree_windows_uses_taskkill(as_windows: None, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    kills: list[tuple[int, int]] = []

    def fake_run(argv: list[str], **kw: Any) -> None:
        calls.append(argv)
        assert kw["creationflags"] == proc.CREATE_NO_WINDOW

    monkeypatch.setattr(subprocess, "run", fake_run)

    def fake_kill(pid: int, sig: int) -> None:
        kills.append((pid, sig))

    monkeypatch.setattr(os, "kill", fake_kill)
    proc.kill_tree(4321)
    assert calls == [["taskkill", "/PID", "4321", "/T", "/F"]]
    assert kills and kills[0][0] == 4321


def test_kill_tree_windows_swallows_errors(
    as_windows: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a: Any, **k: Any) -> None:
        raise FileNotFoundError("taskkill")

    def gone(pid: int, sig: int) -> None:
        raise ProcessLookupError

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(os, "kill", gone)
    proc.kill_tree(1)  # istisna yükseltmemeli


@pytest.mark.skipif(sys.platform == "win32", reason="Unix killpg")
def test_kill_tree_unix_uses_killpg(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[int, int]] = []

    def fake_killpg(pgid: int, sig: int) -> None:
        seen.append((pgid, sig))

    monkeypatch.setattr(os, "killpg", fake_killpg)
    proc.kill_tree(99)
    assert seen and seen[0][0] == 99


def test_resolve_executable_unix_is_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert proc.resolve_executable("claude", {"PATH": "/x"}) == "claude"


def test_resolve_executable_windows_uses_which_with_env_path(
    as_windows: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_which(name: str, path: str | None = None) -> str | None:
        seen.update(name=name, path=path)
        return r"C:\npm\claude.cmd" if name == "claude" else None

    monkeypatch.setattr(proc.shutil, "which", fake_which)
    assert proc.resolve_executable("claude", {"Path": r"C:\npm"}) == r"C:\npm\claude.cmd"
    assert seen == {"name": "claude", "path": r"C:\npm"}
    assert proc.resolve_executable("yok", None) == "yok"  # bulunamazsa ad aynen


# --- osutil.fsperm / filelock ------------------------------------------------------------------


def test_chmod_private_is_noop_on_windows(
    as_windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    called: list[Any] = []

    def fake_chmod(*a: Any) -> None:
        called.append(a)

    monkeypatch.setattr(os, "chmod", fake_chmod)
    fsperm.chmod_private(tmp_path, 0o700)
    assert called == []
    assert fsperm.ensure_private_dir(tmp_path / "x") is None


def test_filelock_windows_branch_uses_msvcrt(
    as_windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log: list[tuple[int, int]] = []
    fake = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=0)

    def locking(fd: int, mode: int, n: int) -> None:
        log.append((mode, n))
        if mode == fake.LK_NBLCK and len([m for m, _ in log if m == fake.LK_NBLCK]) > 1:
            raise OSError("locked")

    fake.locking = locking  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    fd = os.open(tmp_path / "lock", os.O_RDWR | os.O_CREAT)
    try:
        assert filelock.try_lock(fd) is True
        assert filelock.try_lock(fd) is False  # ikinci deneme başkası tutuyor gibi
        filelock.unlock(fd)
        assert log[-1] == (fake.LK_UNLCK, 1)
        assert os.lseek(fd, 0, os.SEEK_CUR) == 0  # kilit sonrası konum başa döner
    finally:
        os.close(fd)


def test_filelock_pid_roundtrip(tmp_path: Path) -> None:
    fd = os.open(tmp_path / "pid", os.O_RDWR | os.O_CREAT)
    try:
        filelock.write_at_start(fd, b"123\n")
        assert filelock.read_at_start(fd).decode().strip() == "123"
    finally:
        os.close(fd)


@pytest.mark.skipif(sys.platform == "win32", reason="Unix flock")
def test_filelock_unix_exclusive(tmp_path: Path) -> None:
    a = os.open(tmp_path / "l", os.O_RDWR | os.O_CREAT)
    b = os.open(tmp_path / "l", os.O_RDWR)
    try:
        assert filelock.try_lock(a) is True
        assert filelock.try_lock(b) is False
        filelock.unlock(a)
        assert filelock.try_lock(b) is True
    finally:
        os.close(a)
        os.close(b)


@WINDOWS_ONLY
def test_filelock_real_windows_exclusive(tmp_path: Path) -> None:
    a = os.open(tmp_path / "l", os.O_RDWR | os.O_CREAT)
    b = os.open(tmp_path / "l", os.O_RDWR)
    try:
        assert filelock.try_lock(a) is True
        assert filelock.try_lock(b) is False
        filelock.unlock(a)
        assert filelock.try_lock(b) is True
    finally:
        os.close(a)
        os.close(b)


# --- config / system ---------------------------------------------------------------------------


def test_login_env_on_windows_returns_process_env(
    as_windows: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIOS_WIN_TEST", "1")
    env = asyncio.run(resolve_login_env("kullanilmaz", timeout=1))
    assert env.get("AIOS_WIN_TEST") == "1"


def test_provider_hints_and_bin_dirs_per_platform() -> None:
    win = providers.install_hints(True)
    nix = providers.install_hints(False)
    assert "curl" not in win["agy"] and "curl" in nix["agy"]
    assert win["claude"] == nix["claude"]
    assert "AppData/Roaming/npm" in providers.extra_bin_dirs(True)
    assert providers.extra_bin_dirs(False) == providers.EXTRA_BIN_DIRS


# --- api/project_files: Windows yol-tabanlı yürüyüş (Unix'te de sınanır) ---------------------


@pytest.fixture
def win_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_files, "is_windows", lambda: True)


def test_parse_rel_rejects_drive_and_trailing_dot_on_windows(win_files: None) -> None:
    for bad in ("C:evil", "src/a.txt:ads", "dir./x", "a /b"):
        with pytest.raises(project_files.ApiException) as ei:
            project_files.parse_rel(bad)
        assert ei.value.code == "invalid_path"
    assert project_files.parse_rel("src/a.py") == ("src", "a.py")


def test_path_walk_lists_and_reads_without_dir_fd(win_files: None, tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    # bayt kipi: metin kipi Windows'ta \n -> \r\n çevirir
    (tmp_path / "src" / "b.py").write_bytes(b"print(1)\n")
    (tmp_path / "a.txt").write_text("hi", encoding="utf-8")
    ref = project_files.open_path(tmp_path, ("src",), "dir")
    assert isinstance(ref, str)  # Windows'ta dizin tanıtıcısı = yol
    project_files.close_ref(ref)
    entries, total = project_files._list(tmp_path, ())  # pyright: ignore[reportPrivateUsage]
    assert {(e.name, e.kind) for e in entries} == {("src", "dir"), ("a.txt", "file")}
    assert total == 2
    f = project_files._read(tmp_path, ("src", "b.py"))  # pyright: ignore[reportPrivateUsage]
    assert f.content == "print(1)\n"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink ayrıcalığı gerekir")
def test_path_walk_rejects_symlink_components(win_files: None, tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "x.txt").write_text("x", encoding="utf-8")
    os.symlink(tmp_path / "real", tmp_path / "lnk")
    for kind, parts in (("dir", ("lnk",)), ("file", ("lnk", "x.txt"))):
        with pytest.raises(project_files.ApiException) as ei:
            project_files.close_ref(project_files.open_path(tmp_path, parts, kind))  # type: ignore[call-overload]
        assert ei.value.code == "symlink_rejected"
    entries, _ = project_files._list(tmp_path, ())  # pyright: ignore[reportPrivateUsage]
    assert [e.name for e in entries] == ["real"]  # symlink listelenmez


def test_is_link_detects_reparse_point() -> None:
    fake = types.SimpleNamespace(st_mode=0o040000, st_file_attributes=0x400)
    assert project_files._is_link(fake)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage]
    plain = types.SimpleNamespace(st_mode=0o040000, st_file_attributes=0x10)
    assert not project_files._is_link(plain)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage]


# --- gerçek Windows: alt süreç ağacı -----------------------------------------------------------


@WINDOWS_ONLY
def test_real_windows_run_timeout_kills_tree(tmp_path: Path) -> None:
    res = asyncio.run(
        proc.run(
            ["cmd", "/c", "ping -n 60 127.0.0.1 >nul"],
            tmp_path,
            timeout=2.0,
        )
    )
    assert res.timed_out


@WINDOWS_ONLY
def test_real_windows_run_captures_streams_separately(tmp_path: Path) -> None:
    res = asyncio.run(
        proc.run(
            [sys.executable, "-c", "import sys; print('o'); print('e', file=sys.stderr)"],
            tmp_path,
            timeout=20.0,
        )
    )
    assert res.ok and res.stdout.strip() == "o" and res.stderr.strip() == "e"


# --- parse_rel: Windows ad denetimleri (8.3 kısa ad, aygıt adları) -----------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "GIT~1/config",
        "a/NODEMO~1",
        "sub/PROGRA~2/x",
        "~1",
        "CON",
        "nul",
        "a/NUL.txt",
        "Com1",
        "lpt9.log",
        "AUX.tar.gz",
        "COM\u00b9",
    ],
)
def test_parse_rel_windows_rejects(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    from aios_daemon.api.errors import ApiException

    monkeypatch.setattr(project_files, "is_windows", lambda: True)
    with pytest.raises(ApiException):
        project_files.parse_rel(raw)


def test_parse_rel_windows_allows_normal_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_files, "is_windows", lambda: True)
    assert project_files.parse_rel("src/console.py") == ("src", "console.py")
    assert project_files.parse_rel("docs/com10.txt") == ("docs", "com10.txt")


def test_parse_rel_unix_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_files, "is_windows", lambda: False)
    assert project_files.parse_rel("GIT~1/NUL") == ("GIT~1", "NUL")
