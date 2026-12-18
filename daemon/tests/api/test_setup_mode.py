"""Kurulum modu ve süreç içi geçiş (ADR-009 D8). HOME=tmp_path; ağ/LLM yok."""

import asyncio
import contextlib
import json
import shutil
import stat
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api.app import acquire_instance_lock, create_app
from aios_daemon.api.runtime import AppRuntime, SetupTransitionError
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import BootstrapResult, DoctorReport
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
    assert token.read_text(encoding="utf-8") == setup.runtime.token
    if sys.platform != "win32":  # POSIX kip bitleri (ADR-014)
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
    assert (setup.aios / "daemon.token").read_text(encoding="utf-8") == setup.runtime.token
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
        .read_text(encoding="utf-8")
        .replace("port: 7337", "port: 9911", 1)
    )
    (setup.aios / "config.yaml").write_text(text, encoding="utf-8")
    r = setup.client.post("/api/system/bootstrap", headers=setup.auth)
    body = r.json()
    assert r.status_code == 200
    assert body["restart_required"] is True and body["mode"] == "setup"
    assert setup.runtime.full is None
    assert setup.client.get("/api/health").json()["mode"] == "setup"
    assert setup.client.get("/api/projects", headers=setup.auth).json()["code"] == "setup_required"


def test_transition_failure_stays_in_setup_with_setup_failed(setup: Setup) -> None:
    setup.aios.mkdir(mode=0o700, exist_ok=True)
    (setup.aios / "config.yaml").write_text("version: 1\nproviders: {broken", encoding="utf-8")
    r = setup.client.post("/api/system/bootstrap", headers=setup.auth)
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "setup" and any("could not leave setup mode" in h for h in body["hints"])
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
        (aios / "routing_policy.yaml").write_text(json.dumps({"not": "a policy"}), encoding="utf-8")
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


# --- M1: CORS (ön uçuş) -----------------------------------------------------------------------


def _preflight(setup: Setup, path: str, origin: str, headers: str = "authorization"):  # type: ignore[no-untyped-def]
    return setup.client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": headers,
        },
    )


def test_cors_preflight_allowed_origin_passes_in_setup_mode(setup: Setup) -> None:
    # Ön uçuş token taşımaz; hem sistem ucu hem catch-all 503 yolu için CORS'ta cevaplanır.
    for path in ("/api/system/bootstrap", "/api/system/doctor", "/api/projects"):
        r = _preflight(setup, path, ALLOWED_ORIGIN, "authorization, content-type")
        assert r.status_code == 200, (path, r.text)
        assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
        assert "POST" in r.headers["access-control-allow-methods"]
        assert "authorization" in r.headers["access-control-allow-headers"].lower()


def test_cors_preflight_denied_origin_in_setup_mode(setup: Setup) -> None:
    r = _preflight(setup, "/api/system/bootstrap", "http://evil.example")
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers


def test_cors_headers_on_health_and_503_in_setup_mode(setup: Setup) -> None:
    h = setup.client.get("/api/health", headers={"Origin": ALLOWED_ORIGIN})
    assert h.status_code == 200
    assert h.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    r = setup.client.get("/api/projects", headers={**setup.auth, "Origin": ALLOWED_ORIGIN})
    assert r.status_code == 503 and r.json()["code"] == "setup_required"
    assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


# --- m2: kurulum modu tek örnek ----------------------------------------------------------------


def test_setup_mode_refuses_start_when_daemon_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    runtime = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=_factory(tmp_path),
        doctor_factory=fake_doctor,
    )
    fd = acquire_instance_lock(tmp_path / ".aios")  # "çalışan daemon"
    try:
        token = tmp_path / ".aios" / "daemon.token"
        token.write_text("diger-daemon-tokeni", encoding="utf-8")
        sent: list[dict[str, object]] = []

        async def drive() -> None:
            queue: list[dict[str, object]] = [{"type": "lifespan.startup"}]

            async def receive() -> dict[str, object]:
                return queue.pop(0)

            async def send(message: dict[str, object]) -> None:
                sent.append(message)

            await runtime({"type": "lifespan"}, receive, send)  # type: ignore[arg-type]

        asyncio.run(drive())
        assert [m["type"] for m in sent] == ["lifespan.startup.failed"]
        assert "already running" in str(sent[0]["message"])
        assert token.read_text(encoding="utf-8") == "diger-daemon-tokeni"  # ezilmedi
    finally:
        import os

        os.close(fd)


def test_setup_mode_probe_does_not_hold_lock(setup: Setup) -> None:
    # Sınama kilidi bırakır: tam uygulama geçişte kendi kilidini alabilir.
    assert setup.client.post("/api/system/bootstrap", headers=setup.auth).json()["mode"] == "normal"


def test_main_setup_mode_exits_3_when_daemon_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import os

    from aios_daemon.api import __main__ as entry

    monkeypatch.setenv("HOME", str(tmp_path))
    fd = acquire_instance_lock(tmp_path / ".aios")
    try:
        code = entry.main(["--config", str(tmp_path / ".aios" / "config.yaml")])
    finally:
        os.close(fd)
    assert code == entry.EXIT_ALREADY_RUNNING
    assert "already running" in capsys.readouterr().err


# --- m4: geçiş korumaları ----------------------------------------------------------------------


def _runtime(
    tmp_path: Path,
    calls: list[str],
    *,
    hold: float = 0.0,
    lifespans: list[str] | None = None,
) -> AppRuntime:
    base = _factory(tmp_path, calls)

    def make(settings: DaemonSettings, token: str) -> FastAPI:
        app = base(settings, token)
        orig = app.router.lifespan_context

        @contextlib.asynccontextmanager
        async def counted(a: FastAPI):  # type: ignore[no-untyped-def]
            if lifespans is not None:
                lifespans.append("enter")
            async with orig(a):
                if hold:
                    await asyncio.sleep(hold)
                yield
            if lifespans is not None:
                lifespans.append("exit")

        app.router.lifespan_context = counted  # type: ignore[assignment]
        return app

    return AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=make,
        doctor_factory=fake_doctor,
    )


def _write_config(aios: Path, *, port: int | None = None) -> None:
    aios.mkdir(mode=0o700, exist_ok=True)
    templates = Path(__file__).parents[2] / "src/aios_daemon/system/templates"
    text = (templates / "config.yaml").read_text(encoding="utf-8")
    if port is not None:
        text = text.replace("port: 7337", f"port: {port}", 1)
    (aios / "config.yaml").write_text(text, encoding="utf-8")
    shutil.copy(templates / "routing_policy.yaml", aios / "routing_policy.yaml")


def test_activate_direct_respects_restart_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    calls: list[str] = []
    runtime = _runtime(tmp_path, calls)
    _write_config(tmp_path / ".aios", port=9911)
    with TestClient(runtime, base_url=BASE_URL) as client:
        assert client.portal is not None

        async def go() -> None:
            await runtime.activate()

        with pytest.raises(SetupTransitionError, match="restart the daemon"):
            client.portal.call(go)
        assert runtime.full is None and calls == []
        assert runtime.mode == "setup" and runtime.failure is not None


def test_concurrent_activate_creates_single_app_and_lifespan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "home").mkdir()
    calls: list[str] = []
    spans: list[str] = []
    runtime = _runtime(tmp_path, calls, hold=0.05, lifespans=spans)
    _write_config(tmp_path / ".aios")
    with TestClient(runtime, base_url=BASE_URL) as client:
        assert client.portal is not None

        async def go() -> None:
            await asyncio.gather(runtime.activate(), runtime.activate(), runtime.activate())

        client.portal.call(go)
        assert len(calls) == 1 and spans == ["enter"]
        assert runtime.mode == "normal"
    assert spans == ["enter", "exit"]


def test_transition_survives_request_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """İstemci kopar/istek iptal olur → geçiş asyncio.shield ile yine de tamamlanır."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "home").mkdir()
    calls: list[str] = []
    spans: list[str] = []
    runtime = _runtime(tmp_path, calls, hold=0.2, lifespans=spans)
    _write_config(tmp_path / ".aios")
    with TestClient(runtime, base_url=BASE_URL) as client:
        assert client.portal is not None

        async def go() -> bool:
            task = asyncio.ensure_future(runtime._after_bootstrap(BootstrapResult()))  # pyright: ignore[reportPrivateUsage]
            await asyncio.sleep(0.05)  # geçiş sürüyor (lifespan bekletiyor)
            assert runtime.full is None
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            for _ in range(100):
                if runtime.full is not None:
                    return True
                await asyncio.sleep(0.05)
            return False

        assert client.portal.call(go) is True
        assert runtime.mode == "normal" and len(calls) == 1
    assert spans == ["enter", "exit"]
