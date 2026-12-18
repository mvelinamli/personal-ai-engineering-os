import json
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api.security import (
    InsecureBindError,
    allowed_hosts,
    bearer_token,
    ensure_loopback,
    token_matches,
    write_token,
)
from aios_daemon.config.loader import ConfigError
from tests.api.conftest import ALLOWED_ORIGIN, BASE_URL, PORT, Daemon, build_app, make_settings

# --- health / token -----------------------------------------------------------------------------


def test_health_without_token_leaks_nothing(daemon: Daemon) -> None:
    r = daemon.client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "mode": "normal"}


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer yanlis"}, {"Authorization": "Basic abc"}],
)
def test_missing_or_wrong_token_is_401(daemon: Daemon, headers: dict[str, str]) -> None:
    r = daemon.client.get("/api/projects", headers=headers)
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"
    assert r.headers["www-authenticate"] == "Bearer"


def test_valid_token_is_accepted(daemon: Daemon) -> None:
    r = daemon.client.get("/api/projects", headers=daemon.auth)
    assert r.status_code == 200
    assert r.json() == []


def test_unknown_route_requires_token_then_404_api_error(daemon: Daemon) -> None:
    assert daemon.client.get("/api/yok").status_code == 401
    r = daemon.client.get("/api/yok", headers=daemon.auth)
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_token_file_is_0600_and_matches(daemon: Daemon) -> None:
    path = Path(daemon.state.settings.token_path)
    if sys.platform != "win32":  # Windows'ta POSIX kip bitleri anlamsız (ADR-014)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text(encoding="utf-8") == daemon.token
    assert len(daemon.token) >= 40
    assert not list(path.parent.glob(".daemon.token.*.tmp"))


def test_token_regenerated_each_start_and_removed_on_shutdown(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    token_path = Path(settings.token_path)
    tokens: list[str] = []
    for _ in range(2):
        app = build_app(tmp_path, settings)
        with TestClient(app, base_url=BASE_URL):
            tokens.append(token_path.read_text(encoding="utf-8"))
        assert not token_path.exists()
    assert tokens[0] != tokens[1]


def test_write_token_overwrites_atomically(tmp_path: Path) -> None:
    p = tmp_path / "d" / "t"
    write_token(p, "a")
    p.chmod(0o644)
    write_token(p, "b")
    assert p.read_text(encoding="utf-8") == "b"
    if sys.platform != "win32":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_helpers() -> None:
    assert bearer_token("Bearer abc") == "abc"
    assert bearer_token("bearer abc") == "abc"
    assert bearer_token("Basic abc") is None
    assert bearer_token(None) is None
    assert token_matches("abc", "abc")
    assert not token_matches("abc", "abd")
    assert not token_matches("abc", None)
    assert not token_matches("abc", "")


# --- Host / Origin / CORS -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["evil.example", "127.0.0.1", f"127.0.0.1:{PORT + 1}", f"attacker.com:{PORT}"]
)
def test_wrong_host_header_rejected(daemon: Daemon, host: str) -> None:
    r = daemon.client.get("/api/projects", headers={**daemon.auth, "Host": host})
    assert r.status_code == 400
    assert r.json()["code"] == "bad_host"
    # health da Host denetiminden geçer (DNS rebinding)
    assert daemon.client.get("/api/health", headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("host", [f"localhost:{PORT}", f"127.0.0.1:{PORT}"])
def test_allowed_host_headers(daemon: Daemon, host: str) -> None:
    r = daemon.client.get("/api/projects", headers={**daemon.auth, "Host": host})
    assert r.status_code == 200


def test_foreign_origin_rejected_even_with_token(daemon: Daemon) -> None:
    r = daemon.client.get("/api/projects", headers={**daemon.auth, "Origin": "http://evil.example"})
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden_origin"
    assert "access-control-allow-origin" not in r.headers


def test_allowed_origin_gets_cors_headers(daemon: Daemon) -> None:
    r = daemon.client.get("/api/projects", headers={**daemon.auth, "Origin": ALLOWED_ORIGIN})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_no_origin_with_token_is_accepted(daemon: Daemon) -> None:
    assert daemon.client.get("/api/projects", headers=daemon.auth).status_code == 200


def _preflight(daemon: Daemon, origin: str) -> dict[str, str]:
    r = daemon.client.options(
        "/api/projects",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    return {"status": str(r.status_code), **r.headers}


def test_cors_preflight_only_for_allowed_origins(daemon: Daemon) -> None:
    ok = _preflight(daemon, ALLOWED_ORIGIN)
    assert ok["status"] == "200"
    assert ok["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert "authorization" in ok["access-control-allow-headers"].lower()
    for origin in ("http://evil.example", "tauri://evil", "http://localhost:3000"):
        bad = _preflight(daemon, origin)
        assert bad["status"] != "200"
        assert "access-control-allow-origin" not in bad


def test_tauri_origin_allowed(daemon: Daemon) -> None:
    r = daemon.client.get("/api/projects", headers={**daemon.auth, "Origin": "tauri://localhost"})
    assert r.status_code == 200


# --- WebSocket ----------------------------------------------------------------------------------


def _ws_app(tmp_path: Path) -> TestClient:
    app = build_app(tmp_path)

    @app.websocket("/ws/echo")
    async def echo(ws: WebSocket) -> None:  # pyright: ignore[reportUnusedFunction]
        await ws.accept()
        await ws.send_text("ok")
        await ws.close()

    return TestClient(app, base_url=BASE_URL)


def test_websocket_requires_query_token_and_allowed_origin(tmp_path: Path) -> None:
    with _ws_app(tmp_path) as client:
        token = Path(make_settings(tmp_path).token_path).read_text(encoding="utf-8")
        ws_base = f"ws://127.0.0.1:{PORT}/ws/echo"
        with client.websocket_connect(f"{ws_base}?token={token}") as ws:
            assert ws.receive_text() == "ok"
        with client.websocket_connect(
            f"{ws_base}?token={token}", headers={"Origin": ALLOWED_ORIGIN}
        ) as ws:
            assert ws.receive_text() == "ok"
        bad: list[tuple[str, dict[str, str]]] = [
            (ws_base, {}),
            (f"{ws_base}?token=yanlis", {}),
            (f"{ws_base}?token={token}", {"Origin": "http://evil.example"}),
            (f"ws://evil.example/ws/echo?token={token}", {}),
        ]
        for url, headers in bad:
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(url, headers=headers):
                pass


def test_every_websocket_route_requires_token(tmp_path: Path) -> None:
    """app.routes içindeki TÜM WebSocketRoute'lar (include_router ile eklenenler dahil) token
    olmadan 1008 ile kapanır; yeni WS uçları otomatik kapsanır."""
    import re

    from fastapi.routing import APIWebSocketRoute
    from starlette.routing import WebSocketRoute

    def ws_paths(routes: Sequence[Any], prefix: str = "") -> list[str]:
        out: list[str] = []
        for r in routes:
            if isinstance(r, WebSocketRoute | APIWebSocketRoute):
                out.append(prefix + r.path)
            elif hasattr(r, "original_router"):  # tembel include (_IncludedRouter)
                inc = getattr(r, "include_context").prefix  # noqa: B009
                out += ws_paths(r.original_router.routes, prefix + inc)
        return out

    app = build_app(tmp_path)
    paths = ws_paths(app.routes)
    assert len(paths) >= 3  # ws.router, ws_events.router, ws_sessions.router
    with TestClient(app, base_url=BASE_URL) as client:
        for path in paths:
            concrete = re.sub(r"\{[^}]+\}", "abc123abc123", path)
            for query in ("", "?token=yanlis"):
                url = f"ws://127.0.0.1:{PORT}{concrete}{query}"
                with (
                    pytest.raises(WebSocketDisconnect) as ei,
                    client.websocket_connect(url),
                ):
                    pass
                assert ei.value.code == 1008, path


# --- açılış reddi -------------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "::", "example.com", ""])
def test_non_loopback_host_refused(tmp_path: Path, host: str) -> None:
    with pytest.raises(InsecureBindError):
        build_app(tmp_path, make_settings(tmp_path, host=host))


def test_loopback_variants() -> None:
    assert ensure_loopback("127.0.0.1") == "127.0.0.1"
    assert ensure_loopback("localhost") == "127.0.0.1"
    assert ensure_loopback("::1") == "::1"
    assert allowed_hosts("127.0.0.1", 9) == {"127.0.0.1:9", "localhost:9"}
    assert "[::1]:9" in allowed_hosts("::1", 9)


@pytest.mark.parametrize("origin", ["*", "null", " "])
def test_wildcard_origin_refused(tmp_path: Path, origin: str) -> None:
    with pytest.raises(ValueError, match="origin"):
        build_app(tmp_path, make_settings(tmp_path, allowed_origins=[origin]))


def test_invalid_routing_refuses_startup(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    policy_path = Path(settings.routing_policy_path)
    data = json.loads(policy_path.read_text(encoding="utf-8"))
    data["profiles"]["coder_standard"]["primary"]["provider"] = "yok"
    policy_path.write_text(json.dumps(data), encoding="utf-8")
    app = build_app(tmp_path, settings)
    with (
        pytest.raises(ConfigError, match="unknown provider"),
        TestClient(app, base_url=BASE_URL),
    ):
        pass
    assert not Path(settings.token_path).exists()
