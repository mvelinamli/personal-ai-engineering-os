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
from aios_daemon.api.app import (
    DaemonAlreadyRunning,
    acquire_instance_lock,
    release_instance_lock,
)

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
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path, aios


def test_second_daemon_exits_3_in_subprocess(tmp_path: Path) -> None:
    config, aios = _write_config(tmp_path)
    (aios / "daemon.token").write_text(_FAKE_TOKEN, encoding="utf-8")
    fd = acquire_instance_lock(aios)  # "çalışan daemon" kilidi tutuyor
    try:
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
            "AIOS_HOME": str(aios),
        }
        proc = subprocess.run(
            [sys.executable, "-m", "aios_daemon.api", "--config", str(config)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=env,
            start_new_session=True,
        )
    finally:
        release_instance_lock(fd)
    assert proc.returncode == 3, (proc.stdout, proc.stderr)
    assert "already running" in proc.stderr
    assert len(proc.stderr.strip().splitlines()) == 1  # kısa
    assert _FAKE_TOKEN not in proc.stderr and _FAKE_TOKEN not in proc.stdout
    assert (aios / "daemon.token").read_text(encoding="utf-8") == _FAKE_TOKEN  # dokunulmadı


def test_config_error_exits_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: [", encoding="utf-8")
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
    assert "already running" in capsys.readouterr().err


def test_other_uvicorn_startup_failure_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """uvicorn'un kendi 3'ü (port meşgul, lifespan yapılandırma hatası…) 'zaten çalışıyor'
    anlamına gelmesin: kilit boştaysa 2."""
    config, _ = _write_config(tmp_path)
    monkeypatch.setattr(main_mod.uvicorn, "run", _uvicorn_startup_failure)
    assert main_mod.main(["--config", str(config)]) == 2


def test_missing_config_starts_setup_mode_not_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """config.yaml yok → çıkış 2 değil, kurulum modu uygulaması (ADR-009 D8)."""
    from fastapi.testclient import TestClient

    from aios_daemon.api.runtime import AppRuntime

    monkeypatch.setenv("HOME", str(tmp_path))
    served: dict[str, Any] = {}

    def fake_run(app: Any, **kw: Any) -> None:
        served.update(app=app, **kw)
        with TestClient(app, base_url="http://127.0.0.1:7337") as client:
            served["health"] = client.get("/api/health").json()

    monkeypatch.setattr(main_mod.uvicorn, "run", fake_run)
    assert main_mod.main(["--config", str(tmp_path / ".aios" / "config.yaml")]) == 0
    assert isinstance(served["app"], AppRuntime)
    assert served["host"] == "127.0.0.1" and served["port"] == 7337
    assert served["health"] == {"status": "ok", "mode": "setup"}
    assert "setup mode" in capsys.readouterr().err
    assert not (tmp_path / ".aios" / "daemon.token").exists()  # kapanışta silindi


def test_setup_mode_uvicorn_startup_failure_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(main_mod.uvicorn, "run", _uvicorn_startup_failure)
    assert main_mod.main(["--config", str(tmp_path / "yok" / "config.yaml")]) == 2


def test_existing_but_broken_config_is_not_setup_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    called: list[object] = []

    def fake_run(*a: Any, **k: Any) -> None:
        called.append(a)

    monkeypatch.setattr(main_mod.uvicorn, "run", fake_run)
    bad = tmp_path / "config.yaml"
    bad.write_text("version: [", encoding="utf-8")
    assert main_mod.main(["--config", str(bad)]) == 2
    assert called == []


def test_lock_pid_cleared_on_release_and_never_blocks(tmp_path: Path) -> None:
    aios = tmp_path / ".aios"
    fd = acquire_instance_lock(aios)
    lock = aios / "daemon.lock"
    assert lock.read_text(encoding="utf-8").strip() == str(
        os.getpid()
    )  # kilit alındıktan sonra yazılır
    release_instance_lock(fd)
    assert lock.read_text(encoding="utf-8") == ""  # bırakınca pid kalmaz (sonda/probe izi yok)
    fd2 = acquire_instance_lock(aios)  # ikinci kez sorunsuz
    release_instance_lock(fd2)


def test_stale_pid_without_lock_does_not_block_and_is_overwritten(tmp_path: Path) -> None:
    aios = tmp_path / ".aios"
    aios.mkdir(mode=0o700)
    (aios / "daemon.lock").write_text("99999\n", encoding="utf-8")  # çökmüş süreçten kalan pid
    fd = acquire_instance_lock(aios)  # OS kilidi serbest → engellemez
    try:
        assert (aios / "daemon.lock").read_text(encoding="utf-8").strip() == str(os.getpid())
        with pytest.raises(DaemonAlreadyRunning) as ei:
            acquire_instance_lock(aios)
        assert f"pid {os.getpid()}" in str(ei.value)
    finally:
        release_instance_lock(fd)
