import multiprocessing as mp
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import BootstrapResult
from aios_daemon.system.bootstrap import bootstrap, read_template, restart_required


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_bootstrap_creates_structure_with_modes(tmp_path: Path) -> None:
    home = tmp_path / ".aios"
    r = bootstrap(home)
    assert sorted(Path(f).name for f in r.created_files) == ["config.yaml", "routing_policy.yaml"]
    assert r.skipped_files == [] and r.mode == "normal" and not r.restart_required
    assert mode(home) == 0o700 and mode(home / "worktrees") == 0o700
    assert mode(home / "config.yaml") == 0o600 and mode(home / "routing_policy.yaml") == 0o600
    assert (home / "config.yaml").read_bytes() == read_template("config.yaml")
    load_app_config(home / "config.yaml")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_bootstrap_never_overwrites_and_tightens(tmp_path: Path) -> None:
    home = tmp_path / ".aios"
    home.mkdir()
    home.chmod(0o755)
    (home / "config.yaml").write_text("mine", encoding="utf-8")
    r = bootstrap(home)
    assert [Path(f).name for f in r.created_files] == ["routing_policy.yaml"]
    assert [Path(f).name for f in r.skipped_files] == ["config.yaml"]
    assert (home / "config.yaml").read_text(encoding="utf-8") == "mine"
    assert mode(home) == 0o700
    again = bootstrap(home)
    assert again.created_files == [] and len(again.skipped_files) == 2


def test_bootstrap_default_home_uses_HOME(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    bootstrap()
    assert (tmp_path / ".aios" / "config.yaml").is_file()


def test_bootstrap_symlink_home_warns(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / ".aios"
    link.symlink_to(real)
    r = bootstrap(link)
    assert r.hints  # sıkılaştırma yapılmadı uyarısı


def test_restart_required_covers_fields() -> None:
    base = DaemonSettings()
    assert not restart_required(base, DaemonSettings())
    for change in (
        {"host": "localhost"},
        {"port": 9000},
        {"token_path": "/x/t"},
        {"aios_home": "/x"},
    ):
        assert restart_required(base, DaemonSettings.model_validate(change))


def test_bootstrap_restart_required_when_running_differs(tmp_path: Path) -> None:
    home = tmp_path / ".aios"
    ok = bootstrap(home, running=DaemonSettings())
    assert not ok.restart_required and ok.mode == "normal"
    r = bootstrap(tmp_path / "h2", running=DaemonSettings.model_validate({"port": 9999}))
    assert r.restart_required and r.mode == "setup" and r.hints


def test_threads_one_creator_per_file(tmp_path: Path) -> None:
    home = tmp_path / ".aios"
    with ThreadPoolExecutor(6) as ex:
        results = [f.result() for f in [ex.submit(bootstrap, home) for _ in range(6)]]
    for name in ("config.yaml", "routing_policy.yaml"):
        target = str(home / name)
        assert sum(target in r.created_files for r in results) == 1
        assert sum(target in r.skipped_files for r in results) == 5
    assert (home / "config.yaml").read_bytes() == read_template("config.yaml")


def _proc(home: str, q: "mp.Queue[str]") -> None:
    q.put(bootstrap(Path(home)).model_dump_json())


def test_two_processes_no_overwrite(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    q: mp.Queue[str] = ctx.Queue()
    home = tmp_path / ".aios"
    procs = [ctx.Process(target=_proc, args=(str(home), q)) for _ in range(2)]
    for p in procs:
        p.start()
    results = [BootstrapResult.model_validate_json(q.get(timeout=60)) for _ in procs]
    for p in procs:
        p.join(timeout=60)
    for name in ("config.yaml", "routing_policy.yaml"):
        target = str(home / name)
        assert sum(target in r.created_files for r in results) == 1
        assert sum(target in r.skipped_files for r in results) == 1
    assert (home / "config.yaml").read_bytes() == read_template("config.yaml")
    assert sorted(x.name for x in home.iterdir()) == [
        "config.yaml",
        "routing_policy.yaml",
        "worktrees",
    ]


def test_bootstrap_symlink_root_writes_nothing(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / ".aios"
    link.symlink_to(real)
    r = bootstrap(link)
    assert r.hints and r.created_files == [] and r.skipped_files == []
    assert list(real.iterdir()) == []


def test_bootstrap_root_is_file_writes_nothing(tmp_path: Path) -> None:
    f = tmp_path / ".aios"
    f.write_text("x", encoding="utf-8")
    r = bootstrap(f)
    assert r.hints and r.created_files == [] and f.read_text(encoding="utf-8") == "x"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_bootstrap_foreign_owner_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / ".aios"
    home.mkdir()
    monkeypatch.setattr("os.getuid", lambda: home.stat().st_uid + 1)
    r = bootstrap(home)
    assert r.hints and r.created_files == [] and list(home.iterdir()) == []


def test_bootstrap_uncreatable_dir_gives_hint(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    r = bootstrap(blocker / "sub" / ".aios")
    assert r.hints and r.created_files == []


def test_bootstrap_write_oserror_becomes_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a: object, **k: object) -> bool:
        raise PermissionError(13, "izin yok")

    monkeypatch.setattr("aios_daemon.system.bootstrap.write_private_new", boom)
    r = bootstrap(tmp_path / ".aios")
    assert r.created_files == [] and len(r.hints) == 2


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_bootstrap_unreadable_root_gives_hint_not_exception(tmp_path: Path) -> None:
    import os

    if sys.platform != "win32" and os.getuid() == 0:
        pytest.skip("root izin denetimini aşar")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        r = bootstrap(locked / ".aios")
    finally:
        locked.chmod(0o700)
    assert r.blocked and r.created_files == []
    assert "could not be checked" in r.hints[0] and "root" in r.hints[0]
    assert not (locked / ".aios").exists()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_bootstrap_foreign_owner_hint_mentions_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    home = tmp_path / ".aios"
    home.mkdir()
    monkeypatch.setattr(os, "getuid", lambda: os.stat(home).st_uid + 1)
    r = bootstrap(home)
    assert r.blocked and "belongs to another user" in r.hints[0]
    assert "do not run aios as root or as a different user" in r.hints[0]
    assert r.created_files == []
