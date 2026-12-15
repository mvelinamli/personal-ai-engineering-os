"""Kurulum modu ve süreç içi geçiş (ADR-009 D8). HOME=tmp_path; ağ/LLM yok."""

import json
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api.app import create_app
from aios_daemon.api.runtime import AppRuntime
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import DoctorReport
from tests.api.conftest import ALLOWED_ORIGIN, BASE_URL, empty_env, slow_mock_pool


async def fake_doctor() -> DoctorReport:
    return DoctorReport(overall_status="ready", checks=[])


class Setup:
    def __init__(self, tmp_path: Path, runtime: AppRuntime, client: TestClient) -> None:
        self.tmp_path = tmp_path
        self.runtime = runtime
        self.client = client
        self.aios = tmp_path / ".aios"

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.runtime.token}"}


def _factory(tmp_path: Path, calls: list[str] | None = None):  # type: ignore[no-untyped-def]
    def make(settings: DaemonSettings, token: str) -> FastAPI:
        if calls is not None:
            calls.append(token)
        return create_app(
            settings,
            config_path=tmp_path / ".aios" / "config.yaml",
            token=token,
            pool_factory=slow_mock_pool,
            env_factory=empty_env,
            health_checks_factory=lambda cfg, env: {},
            aios_home=tmp_path / ".aios",
            home=tmp_path / "home",
            doctor_factory=fake_doctor,
        )

    return make


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Setup]:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "home").mkdir()
    runtime = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=_factory(tmp_path),
        doctor_factory=fake_doctor,
    )
    with TestClient(runtime, base_url=BASE_URL) as client:
        yield Setup(tmp_path, runtime, client)


def test_health_reports_setup_mode_and_token_file_is_private(setup: Setup) -> None:
    r = setup.client.get("/api/health")
    assert r.json() == {"status": "ok", "mode": "setup"}
    token = setup.aios / "daemon.token"
    assert token.read_text() == setup.runtime.token
    assert stat.S_IMODE(token.stat().st_mode) == 0o600
    assert stat.S_IMODE(setup.aios.stat().st_mode) == 0o700


def test_other_http_endpoints_503_setup_required(setup: Setup) -> None:
    for method, path in [
        ("get", "/api/projects"),
        ("get", "/api/runs"),
        ("post", "/api/sessions"),
        ("post", "/api/projects/init"),
        ("get", "/nope"),
    ]:
        r = getattr(setup.client, method)(path, headers=setup.auth)
        assert r.status_code == 503, path
        assert r.json()["code"] == "setup_required"


def test_guard_still_applies_in_setup_mode(setup: Setup) -> None:
    assert setup.client.get("/api/projects").status_code == 401
    assert setup.client.get("/api/system/doctor").status_code == 401
    assert setup.client.post("/api/system/bootstrap").status_code == 401
    bad_origin = {**setup.auth, "Origin": "http://evil.example"}
    assert setup.client.get("/api/system/doctor", headers=bad_origin).status_code == 403
    r = setup.client.get("/api/health", headers={"Host": "evil.example"})
    assert r.status_code == 400
    ok_origin = {**setup.auth, "Origin": ALLOWED_ORIGIN}
    assert setup.client.get("/api/system/doctor", headers=ok_origin).status_code == 200


def test_websocket_closed_in_setup_mode(setup: Setup) -> None:
    url = f"/api/ws?token={setup.runtime.token}"
    with pytest.raises(WebSocketDisconnect), setup.client.websocket_connect(url):
        pass
    # token'sız: koruma
    with pytest.raises(WebSocketDisconnect), setup.client.websocket_connect("/api/ws"):
        pass


def test_doctor_available_in_setup_mode(setup: Setup) -> None:
    r = setup.client.get("/api/system/doctor", headers=setup.auth)
    assert r.status_code == 200 and r.json()["overall_status"] == "ready"


def test_bootstrap_transitions_in_process_to_normal_mode(setup: Setup) -> None:
    r = setup.client.post("/api/system/bootstrap", headers=setup.auth)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "normal" and not body["restart_required"]
    assert sorted(Path(f).name for f in body["created_files"]) == [
        "config.yaml",
        "routing_policy.yaml",
    ]
    assert setup.client.get("/api/health").json() == {"status": "ok", "mode": "normal"}
    # token değişmedi: UI'ın okuduğu aynı token tam uygulamada da geçerli
    assert (setup.aios / "daemon.token").read_text() == setup.runtime.token
    assert setup.client.get("/api/projects", headers=setup.auth).json() == []
    assert setup.client.get("/api/projects").status_code == 401
    # ikinci bootstrap: dosyalar atlanır, normal modda kalır
    again = setup.client.post("/api/system/bootstrap", headers=setup.auth).json()
    assert again["created_files"] == [] and again["mode"] == "normal"


def test_full_app_lifespan_shuts_down_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    runtime = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=_factory(tmp_path),
        doctor_factory=fake_doctor,
    )
    with TestClient(runtime, base_url=BASE_URL) as client:
        auth = {"Authorization": f"Bearer {runtime.token}"}
        assert client.post("/api/system/bootstrap", headers=auth).json()["mode"] == "normal"
        full = runtime.full
        assert full is not None and full.state.aios is not None
        assert (tmp_path / ".aios" / "daemon.token").exists()
    assert full.state.aios is None  # lifespan kapandı (hub/depolar/token adımları)
    assert not (tmp_path / ".aios" / "daemon.token").exists()
    assert runtime._host_task is None  # pyright: ignore[reportPrivateUsage]


def test_restart_required_when_loaded_config_differs(setup: Setup) -> None:
    setup.aios.mkdir(mode=0o700, exist_ok=True)
    text = (
        (Path(__file__).parents[2] / "src/aios_daemon/system/templates/config.yaml")
        .read_text()
        .replace("port: 7337", "port: 9911", 1)
    )
    (setup.aios / "config.yaml").write_text(text)
    r = setup.client.post("/api/system/bootstrap", headers=setup.auth)
    body = r.json()
    assert r.status_code == 200
    assert body["restart_required"] is True and body["mode"] == "setup"
    assert setup.runtime.full is None
    assert setup.client.get("/api/health").json()["mode"] == "setup"
    assert setup.client.get("/api/projects", headers=setup.auth).json()["code"] == "setup_required"


def test_transition_failure_stays_in_setup_with_setup_failed(setup: Setup) -> None:
    setup.aios.mkdir(mode=0o700, exist_ok=True)
    (setup.aios / "config.yaml").write_text("version: 1\nproviders: {broken")
    r = setup.client.post("/api/system/bootstrap", headers=setup.auth)
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "setup" and any("çıkılamadı" in h for h in body["hints"])
    assert setup.client.get("/api/health").json()["mode"] == "setup"
    r2 = setup.client.get("/api/projects", headers=setup.auth)
    assert r2.status_code == 503 and r2.json()["code"] == "setup_failed"
    assert str(setup.tmp_path) not in r2.text  # yol sızmaz
    # /api/system/* çalışmaya devam eder; config düzeltilince yeniden denenir
    assert setup.client.get("/api/system/doctor", headers=setup.auth).status_code == 200
    (setup.aios / "config.yaml").unlink()
    ok = setup.client.post("/api/system/bootstrap", headers=setup.auth).json()
    assert ok["mode"] == "normal"
    assert setup.client.get("/api/projects", headers=setup.auth).status_code == 200


def test_factory_exception_is_setup_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    def boom(settings: DaemonSettings, token: str) -> FastAPI:
        raise RuntimeError("kurulamadı /Users/x/secret/path")

    runtime = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=boom,
        doctor_factory=fake_doctor,
    )
    with TestClient(runtime, base_url=BASE_URL) as client:
        auth = {"Authorization": f"Bearer {runtime.token}"}
        assert client.post("/api/system/bootstrap", headers=auth).json()["mode"] == "setup"
        r = client.get("/api/projects", headers=auth)
        assert r.status_code == 503 and r.json()["code"] == "setup_failed"
        assert "/Users/x/secret" not in r.text and "RuntimeError" in r.text


def test_lifespan_startup_failure_in_full_app_is_setup_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tam uygulamanın lifespan'ı patlarsa (ör. routing_policy bozuk) kurulum modunda kalınır."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "home").mkdir()
    runtime = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=_factory(tmp_path),
        doctor_factory=fake_doctor,
    )
    with TestClient(runtime, base_url=BASE_URL) as client:
        auth = {"Authorization": f"Bearer {runtime.token}"}
        aios = tmp_path / ".aios"
        aios.mkdir(mode=0o700, exist_ok=True)
        (aios / "routing_policy.yaml").write_text(json.dumps({"not": "a policy"}))
        body = client.post("/api/system/bootstrap", headers=auth).json()
        assert body["mode"] == "setup"
        assert client.get("/api/projects", headers=auth).json()["code"] == "setup_failed"
        assert runtime.full is None
        # kilit bırakıldı: düzeltince yeniden denenebilir
        (aios / "routing_policy.yaml").unlink()
        assert client.post("/api/system/bootstrap", headers=auth).json()["mode"] == "normal"


def test_unsafe_home_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / ".aios").symlink_to(real)
    runtime = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=_factory(tmp_path),
        doctor_factory=fake_doctor,
    )
    # sembolik bağ üzerinde token da yazılmamalı değil: yalnız bootstrap 409 verir
    with TestClient(runtime, base_url=BASE_URL) as client:
        auth = {"Authorization": f"Bearer {runtime.token}"}
        r = client.post("/api/system/bootstrap", headers=auth)
        assert r.status_code == 409 and r.json()["code"] == "unsafe_home"
        assert not (real / "config.yaml").exists()
