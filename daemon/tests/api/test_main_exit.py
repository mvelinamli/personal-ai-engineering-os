"""`python -m aios_daemon.api` çıkış kodları: zaten çalışan daemon → 3, diğer açılış hataları → 2.

Hiçbir test gerçek ~/.aios'a dokunmaz: yapılandırmadaki tüm yollar tmp_path altında, alt süreçte
HOME da tmp_path'e çevrilir.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

import pytest

from aios_daemon.api import __main__ as main_mod
from aios_daemon.api.app import acquire_instance_lock, release_instance_lock

_FAKE_TOKEN = "ZZ-fake-token-should-never-appear"


def _write_config(tmp_path: Path) -> tuple[Path, Path]:
    aios = tmp_path / "aios_home"
    aios.mkdir()
    cfg = {
        "version": 1,
        "daemon": {
            "host": "127.0.0.1",
            "port": 7337,
            "aios_home": str(aios),
            "worktree_root": str(aios / "worktrees"),
            "lab_db_path": str(aios / "lab.db"),
            "runs_db_path": str(aios / "runs.db"),
            "sessions_db_path": str(aios / "sessions.db"),
            "drafts_dir": str(aios / "drafts"),
            "token_path": str(aios / "daemon.token"),
            "routing_policy_path": str(aios / "routing_policy.yaml"),
        },
        "providers": {"claude": {"driver": "mock", "models": {"m": "mock"}}},
    }
    path = aios / "config.yaml"
    path.write_text(json.dumps(cfg))
    return path, aios


def test_second_daemon_exits_3_in_subprocess(tmp_path: Path) -> None:
    config, aios = _write_config(tmp_path)
    (aios / "daemon.token").write_text(_FAKE_TOKEN)
    fd = acquire_instance_lock(aios)  # "çalışan daemon" kilidi tutuyor
    try:
        env = {**os.environ, "HOME": str(tmp_path), "AIOS_HOME": str(aios)}
        proc = subprocess.run(
            [sys.executable, "-m", "aios_daemon.api", "--config", str(config)],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            start_new_session=True,
        )
    finally:
        release_instance_lock(fd)
    assert proc.returncode == 3, (proc.stdout, proc.stderr)
    assert "zaten çalışıyor" in proc.stderr
    assert len(proc.stderr.strip().splitlines()) == 1  # kısa
    assert _FAKE_TOKEN not in proc.stderr and _FAKE_TOKEN not in proc.stdout
    assert (aios / "daemon.token").read_text() == _FAKE_TOKEN  # dokunulmadı


def test_config_error_exits_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: [")
    assert main_mod.main(["--config", str(bad)]) == 2


def _uvicorn_startup_failure(*_: Any, **__: Any) -> NoReturn:
    sys.exit(3)  # uvicorn.run'ın açılış hatasındaki davranışı


def test_lifespan_race_exits_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Erken kontrol geçti, ardından başka bir örnek kilidi aldı; lifespan reddetti → 3."""
    config, aios = _write_config(tmp_path)
    held: list[int] = []
    real_create = main_mod.create_app

    def create_then_lose_race(*a: Any, **kw: Any) -> Any:
        app = real_create(*a, **kw)
        held.append(acquire_instance_lock(aios))
        return app

    monkeypatch.setattr(main_mod, "create_app", create_then_lose_race)
    monkeypatch.setattr(main_mod.uvicorn, "run", _uvicorn_startup_failure)
    try:
        assert main_mod.main(["--config", str(config)]) == 3
    finally:
        for fd in held:
            release_instance_lock(fd)
    assert "zaten çalışıyor" in capsys.readouterr().err


def test_other_uvicorn_startup_failure_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """uvicorn'un kendi 3'ü (port meşgul, lifespan yapılandırma hatası…) 'zaten çalışıyor'
    anlamına gelmesin: kilit boştaysa 2."""
    config, _ = _write_config(tmp_path)
    monkeypatch.setattr(main_mod.uvicorn, "run", _uvicorn_startup_failure)
    assert main_mod.main(["--config", str(config)]) == 2
