"""app.py bağlaması (ADR-007 D adımı): gölge yaşam döngüsü, tuz dosyası, devre kaydedici."""

import stat
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import load_or_create_salt
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.contracts.lab import CircuitEvent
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
    if sys.platform != "win32":  # Windows'ta POSIX kip bitleri anlamsız (ADR-014)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert salts[0] == salts[1] == path.read_text(encoding="utf-8").strip() and len(salts[0]) >= 32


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
        deadline = time.monotonic() + 5  # yazım arka plan iş parçacığında (asenkron)
        while time.monotonic() < deadline and not d.state.lab_store.fetch_circuit_events():
            time.sleep(0.01)
        (ev,) = d.state.lab_store.fetch_circuit_events()
        assert ev.provider == "claude" and ev.to_state == "open" and ev.from_state == "closed"
        assert ev.reason == "quota_limit"
    # kapanışta abonelik bırakılır
    assert not pool._subscribers  # pyright: ignore[reportPrivateUsage]


def test_load_or_create_salt_atomic_and_no_leftovers(tmp_path: Path) -> None:
    p = tmp_path / "d" / "salt"
    s1 = load_or_create_salt(p)
    assert load_or_create_salt(p) == s1
    if sys.platform != "win32":  # Windows'ta POSIX kip bitleri anlamsız (ADR-014)
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert [x.name for x in p.parent.iterdir()] == ["salt"]  # geçici dosya kalmaz


def test_load_or_create_salt_regenerates_empty_and_rejects_symlink(tmp_path: Path) -> None:
    p = tmp_path / "salt"
    p.write_text("", encoding="utf-8")
    s = load_or_create_salt(p)
    assert len(s) >= 32 and p.read_text(encoding="utf-8").strip() == s
    real = tmp_path / "real"
    real.write_text("abc\n", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="symlink"):
        load_or_create_salt(link)


def test_circuit_writer_does_not_write_on_caller_thread(tmp_path: Path) -> None:
    import threading

    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        d = Daemon(client=client, app=app, tmp_path=tmp_path)
        store = d.state.lab_store
        writers: list[str] = []
        orig = store.record_circuit_event

        def spy(ev: CircuitEvent) -> int:
            writers.append(threading.current_thread().name)
            return orig(ev)

        store.record_circuit_event = spy  # type: ignore[method-assign]
        for i in range(3):
            d.state.hub.pool._emit(  # pyright: ignore[reportPrivateUsage]
                {
                    "type": "pool.circuit_opened",
                    "provider": "claude",
                    "reason": "quota_limit",
                    "state": "open",
                    "from_state": "closed",
                    "quota_scope": "window",
                    "cooldown_until": None,
                    "updated_at": f"2026-12-14T10:0{i}:00+00:00",
                },
                None,
            )
    # kapanışta kuyruk boşaltılmış olmalı
    assert len(writers) == 3 and set(writers) == {"circuit-event-writer"}


def test_policy_apply_runs_on_event_loop_thread(caplog: pytest.LogCaptureFixture) -> None:
    import asyncio
    import logging
    import threading

    from aios_daemon.api.app import _on_applied  # pyright: ignore[reportPrivateUsage]

    class FakeHub:
        def __init__(self) -> None:
            self.threads: list[int] = []
            self.fail = False

        def set_policy(self, policy: object) -> None:
            self.threads.append(threading.get_ident())
            if self.fail:
                raise RuntimeError("boom")

    async def main(caplog: pytest.LogCaptureFixture) -> None:
        hub = FakeHub()
        loop = asyncio.get_running_loop()
        cb = _on_applied(hub, loop)  # type: ignore[arg-type]
        pol = type("P", (), {"policy_revision": "r"})()
        await asyncio.to_thread(cb, pol, None)  # type: ignore[arg-type]
        assert hub.threads == [threading.get_ident()]  # olay döngüsü iş parçacığında
        hub.fail = True
        with caplog.at_level(logging.ERROR):
            await asyncio.to_thread(cb, pol, None)  # type: ignore[arg-type]
        assert any("could not be applied live" in r.message for r in caplog.records)

    asyncio.run(main(caplog))


def test_hub_construction_failure_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    def boom(self: OrchestratorHub, **_: object) -> None:
        raise RuntimeError("hub kurulamadı")

    monkeypatch.setattr(OrchestratorHub, "__init__", boom)
    app = build_app(tmp_path)
    with pytest.raises(RuntimeError, match="hub kurulamadı"), TestClient(app, base_url=BASE_URL):
        pass
    assert not [t for t in threading.enumerate() if t.name == "circuit-event-writer"]
    # kilit bırakıldı: ikinci açılış DaemonAlreadyRunning vermez
    monkeypatch.undo()
    with TestClient(build_app(tmp_path), base_url=BASE_URL):
        pass


def _cleanup_harness(
    monkeypatch: pytest.MonkeyPatch, *, writer_fails: bool, unsub_fails: bool
) -> list[str]:
    from aios_daemon.api.circuit_writer import QueuedCircuitRecorder
    from aios_daemon.drivers.pool import ProviderPool
    from aios_daemon.lab.run_store import RunStore
    from aios_daemon.lab.store import LabStore

    closed: list[str] = []
    run_close, lab_close = RunStore.close, LabStore.close
    aclose = QueuedCircuitRecorder.aclose
    subscribe = ProviderPool.subscribe

    def hub_boom(self: OrchestratorHub, **_: object) -> None:
        raise RuntimeError("hub kurulamadı")

    async def writer_boom(self: QueuedCircuitRecorder) -> None:
        await aclose(self)  # iş parçacığı yine de durur
        if writer_fails:
            raise OSError("yazıcı kapanamadı")

    def sub_wrap(self: ProviderPool, cb: Any) -> Callable[[], None]:
        real_unsub = subscribe(self, cb)

        def unsub() -> None:
            real_unsub()
            if unsub_fails:
                raise ValueError("abonelik kaldırılamadı")

        return unsub

    def run_spy(self: RunStore) -> None:
        closed.append("run_store")
        run_close(self)

    def lab_spy(self: LabStore) -> None:
        closed.append("lab_store")
        lab_close(self)

    monkeypatch.setattr(OrchestratorHub, "__init__", hub_boom)
    monkeypatch.setattr(QueuedCircuitRecorder, "aclose", writer_boom)
    monkeypatch.setattr(ProviderPool, "subscribe", sub_wrap)
    monkeypatch.setattr(RunStore, "close", run_spy)
    monkeypatch.setattr(LabStore, "close", lab_spy)
    return closed


def test_startup_cleanup_closes_stores_even_if_circuit_writer_close_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    closed = _cleanup_harness(monkeypatch, writer_fails=True, unsub_fails=False)
    app = build_app(tmp_path)
    with (
        caplog.at_level("ERROR"),
        pytest.raises(RuntimeError, match="hub kurulamadı"),  # ORİJİNAL hata maskelenmez
        TestClient(app, base_url=BASE_URL),
    ):
        pass
    assert closed == ["run_store", "lab_store"]
    assert any("circuit writer" in r.message and r.exc_info for r in caplog.records)


def test_startup_cleanup_survives_unsubscribe_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    closed = _cleanup_harness(monkeypatch, writer_fails=False, unsub_fails=True)
    app = build_app(tmp_path)
    with (
        caplog.at_level("ERROR"),
        pytest.raises(RuntimeError, match="hub kurulamadı"),
        TestClient(app, base_url=BASE_URL),
    ):
        pass
    assert closed == ["run_store", "lab_store"]
    assert any("circuit subscription" in r.message and r.exc_info for r in caplog.records)


@pytest.mark.skipif(
    sys.platform == "win32", reason="os.fchmod Windows'ta yok; fchmod_private no-op"
)
def test_load_or_create_salt_closes_tmp_fd_when_fchmod_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import tempfile

    fds: list[int] = []
    real_mkstemp = tempfile.mkstemp

    def mkstemp_spy(*, prefix: str, dir: Path) -> tuple[int, str]:
        fd, name = real_mkstemp(prefix=prefix, dir=dir)
        fds.append(fd)
        return fd, name

    def fchmod_boom(fd: int, mode: int) -> None:
        raise OSError("fchmod başarısız")

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp_spy)
    monkeypatch.setattr(os, "fchmod", fchmod_boom)
    p = tmp_path / "d" / "salt"
    with pytest.raises(OSError, match="fchmod"):
        load_or_create_salt(p)
    (fd,) = fds
    with pytest.raises(OSError):
        os.fstat(fd)  # tanıtıcı kapatılmış (sızıntı yok)
    assert list(p.parent.iterdir()) == []  # geçici dosya da silindi
