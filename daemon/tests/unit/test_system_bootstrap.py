import multiprocessing as mp
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import BootstrapResult
from aios_daemon.system.bootstrap import bootstrap, read_template, restart_required


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_bootstrap_creates_structure_with_modes(tmp_path: Path) -> None:
    home = tmp_path / ".aios"
    r = bootstrap(home)
    assert sorted(Path(f).name for f in r.created_files) == ["config.yaml", "routing_policy.yaml"]
    assert r.skipped_files == [] and r.mode == "normal" and not r.restart_required
    assert mode(home) == 0o700 and mode(home / "worktrees") == 0o700
    assert mode(home / "config.yaml") == 0o600 and mode(home / "routing_policy.yaml") == 0o600
    assert (home / "config.yaml").read_bytes() == read_template("config.yaml")
    load_app_config(home / "config.yaml")


def test_bootstrap_never_overwrites_and_tightens(tmp_path: Path) -> None:
    home = tmp_path / ".aios"
    home.mkdir()
    home.chmod(0o755)
    (home / "config.yaml").write_text("mine")
    r = bootstrap(home)
    assert [Path(f).name for f in r.created_files] == ["routing_policy.yaml"]
    assert [Path(f).name for f in r.skipped_files] == ["config.yaml"]
    assert (home / "config.yaml").read_text() == "mine"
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
