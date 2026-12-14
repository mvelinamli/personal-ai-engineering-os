"""app.py bağlaması (ADR-007 D adımı): gölge yaşam döngüsü, tuz dosyası, devre kaydedici."""

import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import load_or_create_salt
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.core.shadow_runner import ShadowRunner
from tests.api.conftest import BASE_URL, Daemon, build_app


def test_shadow_lifecycle_order_and_hub_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    start, aclose, shutdown = ShadowRunner.start, ShadowRunner.aclose, OrchestratorHub.shutdown

    def start_spy(self: ShadowRunner) -> None:
        calls.append("shadow.start")
        start(self)

    async def aclose_spy(self: ShadowRunner) -> None:
        calls.append("shadow.aclose")
        await aclose(self)

    async def shutdown_spy(self: OrchestratorHub) -> None:
        calls.append("hub.shutdown")
        await shutdown(self)

    monkeypatch.setattr(ShadowRunner, "start", start_spy)
    monkeypatch.setattr(ShadowRunner, "aclose", aclose_spy)
    monkeypatch.setattr(OrchestratorHub, "shutdown", shutdown_spy)
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        d = Daemon(client=client, app=app, tmp_path=tmp_path)
        assert calls == ["shadow.start"]
        shadow = d.state.hub.shadow
        assert isinstance(shadow, ShadowRunner)
        assert shadow._policy() is d.state.hub.policy  # pyright: ignore[reportPrivateUsage]
    assert calls == ["shadow.start", "shadow.aclose", "hub.shutdown"]  # gölge hub'dan ÖNCE


def test_salt_file_created_0600_and_stable(tmp_path: Path) -> None:
    salts: list[str] = []
    for _ in range(2):
        app = build_app(tmp_path)
        with TestClient(app, base_url=BASE_URL) as client:
            d = Daemon(client=client, app=app, tmp_path=tmp_path)
            shadow = d.state.hub.shadow
            assert shadow is not None
            salts.append(shadow._salt)  # pyright: ignore[reportPrivateUsage]
    path = tmp_path / ".aios" / "lab_salt"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert salts[0] == salts[1] == path.read_text().strip() and len(salts[0]) >= 32


def test_load_or_create_salt_rejects_empty_file(tmp_path: Path) -> None:
    p = tmp_path / "salt"
    p.write_text("")
    with pytest.raises(ValueError, match="boş"):
        load_or_create_salt(p)


def test_circuit_recorder_subscribed_to_pool(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        d = Daemon(client=client, app=app, tmp_path=tmp_path)
        pool = d.state.hub.pool
        pool._emit(  # pyright: ignore[reportPrivateUsage]
            {
                "type": "pool.circuit_opened",
                "provider": "claude",
                "reason": "quota_limit",
                "state": "open",
                "from_state": "closed",
                "quota_scope": "window",
                "cooldown_until": None,
                "updated_at": "2026-12-14T10:00:00+00:00",
            },
            None,
        )
        (ev,) = d.state.lab_store.fetch_circuit_events()
        assert ev.provider == "claude" and ev.to_state == "open" and ev.from_state == "closed"
        assert ev.reason == "quota_limit"
    # kapanışta abonelik bırakılır
    assert not pool._subscribers  # pyright: ignore[reportPrivateUsage]
