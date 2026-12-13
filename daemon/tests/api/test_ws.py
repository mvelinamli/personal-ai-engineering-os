"""`/ws/runs/{run_id}` olay akışı: geçmiş + canlı, boşluksuz/tekrarsız, geri basınç, güvenlik."""

import queue
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api import ws as ws_mod
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import RunSnapshot, RunState
from aios_daemon.lab.run_store import RunStore
from tests.api.conftest import ALLOWED_ORIGIN, PORT, Daemon


def make_run(daemon: Daemon, run_id: str) -> None:
    now = datetime.now(UTC)
    daemon.state.run_store.create_run(
        RunSnapshot(
            run_id=run_id,
            state=RunState.EXECUTING_TASKS,
            request="r",
            base_commit="abc",
            created_at=now,
            updated_at=now,
        )
    )


def persist(daemon: Daemon, run_id: str, n: int = 1) -> list[OSEvent]:
    """Olayı runs.db'ye yazar (canlı yayın yok)."""
    store = daemon.state.run_store
    out: list[OSEvent] = []
    for i in range(n):
        seq = store.append_event(run_id, "task.progress", {"i": i})
        out.append(RunStore.events_since(store, run_id, seq - 1)[0])  # yamadan bağımsız
    return out


def dispatch(daemon: Daemon, event: OSEvent) -> None:
    daemon.state.hub._dispatch(event)  # pyright: ignore[reportPrivateUsage]


def emit(daemon: Daemon, run_id: str, n: int = 1) -> list[OSEvent]:
    """Orkestratör gibi: önce yaz, sonra canlı yayınla."""
    events = persist(daemon, run_id, n)
    for e in events:
        dispatch(daemon, e)
    return events


def url(daemon: Daemon, run_id: str, after_seq: int | None = None) -> str:
    q = f"?token={daemon.token}"
    if after_seq is not None:
        q += f"&after_seq={after_seq}"
    return f"ws://127.0.0.1:{PORT}/ws/runs/{run_id}{q}"


def recv_json(sock: WebSocketTestSession, timeout: float = 5.0) -> dict[str, Any]:
    """`receive_json()` süre sınırlı: olay kaybolursa sonsuz asılmak yerine AssertionError."""
    box: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def run() -> None:
        try:
            box.put((True, sock.receive_json()))
        except BaseException as e:
            box.put((False, e))

    threading.Thread(target=run, daemon=True).start()
    try:
        ok, val = box.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError(f"WS mesajı {timeout}s içinde gelmedi") from None
    if not ok:
        raise val
    return val  # type: ignore[no-any-return]


def recv_seqs(sock: WebSocketTestSession, n: int) -> list[int]:
    seqs: list[int] = []
    while len(seqs) < n:
        msg = recv_json(sock)
        if "event_type" not in msg:
            continue  # ping
        OSEvent.model_validate(msg)
        seqs.append(int(msg["seq_id"]))
    return seqs


def listeners(daemon: Daemon) -> int:
    return len(daemon.state.hub._listeners)  # pyright: ignore[reportPrivateUsage]


def wait_until(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("koşul zaman aşımında gerçekleşmedi")
        time.sleep(0.01)


def seqs_of(events: list[OSEvent]) -> list[int]:
    return [e.seq_id for e in events]


# --- akış ---------------------------------------------------------------------------------------


def test_history_then_live_in_order(daemon: Daemon) -> None:
    make_run(daemon, "r1")
    old = persist(daemon, "r1", 3)
    with daemon.client.websocket_connect(url(daemon, "r1", after_seq=old[0].seq_id)) as sock:
        assert recv_seqs(sock, 2) == seqs_of(old[1:])
        wait_until(lambda: listeners(daemon) == 1)
        live = emit(daemon, "r1", 3)
        assert recv_seqs(sock, 3) == seqs_of(live)
    wait_until(lambda: listeners(daemon) == 0)


def test_message_is_osevent_json(daemon: Daemon) -> None:
    make_run(daemon, "r1")
    (ev,) = persist(daemon, "r1")
    with daemon.client.websocket_connect(url(daemon, "r1")) as sock:
        assert recv_json(sock) == ev.model_dump(mode="json")


def test_reconnect_resumes_without_loss_or_duplicates(daemon: Daemon) -> None:
    make_run(daemon, "r1")
    first = persist(daemon, "r1", 2)
    with daemon.client.websocket_connect(url(daemon, "r1")) as sock:
        got = recv_seqs(sock, 2)
        wait_until(lambda: listeners(daemon) == 1)
        live = emit(daemon, "r1", 1)
        got += recv_seqs(sock, 1)
    wait_until(lambda: listeners(daemon) == 0)
    missed = persist(daemon, "r1", 2)  # bağlantı yokken
    with daemon.client.websocket_connect(url(daemon, "r1", after_seq=got[-1])) as sock:
        got += recv_seqs(sock, 2)
        wait_until(lambda: listeners(daemon) == 1)
        more = emit(daemon, "r1", 1)
        got += recv_seqs(sock, 1)
    assert got == seqs_of(first + live + missed + more)


def test_live_event_during_replay_not_duplicated(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_run(daemon, "r1")
    store = daemon.state.run_store
    history = persist(daemon, "r1", 2)
    original = store.events_since
    after: list[OSEvent] = []

    def racing(run_id: str, seq_id: int) -> list[OSEvent]:
        # Abonelik açık: yazılmış ama yayını geç kalmış olay (geçmişte de var) + yeni olay.
        result = original(run_id, seq_id)
        dispatch(daemon, history[-1])
        dispatch(daemon, history[0])
        after.extend(emit(daemon, "r1", 2))
        # Sorgudan sonra yazılan olay geçmişte görünmez; yalnız canlı gelir.
        return result

    monkeypatch.setattr(store, "events_since", racing)
    with daemon.client.websocket_connect(url(daemon, "r1")) as sock:
        got = recv_seqs(sock, 4)
        tail = emit(daemon, "r1", 1)
        got += recv_seqs(sock, 1)
    assert got == seqs_of(history + after + tail)
    assert len(set(got)) == len(got)


def test_other_runs_events_are_not_delivered(daemon: Daemon) -> None:
    make_run(daemon, "r1")
    make_run(daemon, "r2")
    persist(daemon, "r2", 2)
    mine = persist(daemon, "r1", 1)
    with daemon.client.websocket_connect(url(daemon, "r1")) as sock:
        assert recv_seqs(sock, 1) == seqs_of(mine)
        wait_until(lambda: listeners(daemon) == 1)
        emit(daemon, "r2", 3)
        live = emit(daemon, "r1", 1)
        assert recv_seqs(sock, 1) == seqs_of(live)


def test_ping_when_idle(daemon: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_mod, "PING_INTERVAL", 0.05)
    make_run(daemon, "r1")
    (ev,) = persist(daemon, "r1")
    with daemon.client.websocket_connect(url(daemon, "r1")) as sock:
        assert recv_seqs(sock, 1) == [ev.seq_id]
        assert recv_json(sock) == {"type": "ping", "last_seq": ev.seq_id}


# --- geri basınç --------------------------------------------------------------------------------


def test_overflow_closes_1013_and_resume_is_lossless(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ws_mod, "QUEUE_MAX", 3)
    make_run(daemon, "r1")
    store = daemon.state.run_store
    history = persist(daemon, "r1", 2)
    original = store.events_since
    flood: list[OSEvent] = []

    def slow(run_id: str, seq_id: int) -> list[OSEvent]:
        result = original(run_id, seq_id)
        flood.extend(emit(daemon, "r1", 6))  # tüketici geçmişte takılıyken kuyruk taşar
        return result

    monkeypatch.setattr(store, "events_since", slow)
    got: list[int] = []
    with daemon.client.websocket_connect(url(daemon, "r1")) as sock:
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                got += recv_seqs(sock, 1)
        assert exc.value.code == 1013
    wait_until(lambda: listeners(daemon) == 0)
    monkeypatch.setattr(store, "events_since", original)
    with daemon.client.websocket_connect(url(daemon, "r1", after_seq=got[-1])) as sock:
        rest = seqs_of(history + flood)[len(got) :]
        got += recv_seqs(sock, len(rest))
    assert got == seqs_of(history + flood)


# --- red ----------------------------------------------------------------------------------------


def test_unknown_run_closes_4404(daemon: Daemon) -> None:
    with daemon.client.websocket_connect(url(daemon, "yok")) as sock:
        with pytest.raises(WebSocketDisconnect) as exc:
            sock.receive_json()
        assert exc.value.code == 4404
    assert listeners(daemon) == 0


@pytest.mark.parametrize("token", [None, "yanlis"])
def test_missing_or_wrong_token_rejected(daemon: Daemon, token: str | None) -> None:
    make_run(daemon, "r1")
    q = "" if token is None else f"?token={token}"
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        daemon.client.websocket_connect(f"ws://127.0.0.1:{PORT}/ws/runs/r1{q}"),
    ):
        pass
    assert exc.value.code == 1008


def test_foreign_origin_rejected(daemon: Daemon) -> None:
    make_run(daemon, "r1")
    ev = persist(daemon, "r1", 1)
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        daemon.client.websocket_connect(
            url(daemon, "r1"), headers={"Origin": "http://evil.example"}
        ),
    ):
        pass
    assert exc.value.code == 1008
    with daemon.client.websocket_connect(
        url(daemon, "r1"), headers={"Origin": ALLOWED_ORIGIN}
    ) as sock:
        assert recv_seqs(sock, 1) == seqs_of(ev)
