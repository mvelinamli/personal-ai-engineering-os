"""`/ws/events` küresel olay akışı: hello, geçmiş + canlı, tür süzgeci, geri basınç, red kodları.

Her alım `recv_json` ile süre sınırlıdır; kapanış beklenen testler de `recv_until_close` ile.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api import ws_events as wse_mod
from aios_daemon.contracts.events import OSEvent
from aios_daemon.lab.run_store import RunStore
from tests.api.conftest import PORT, Daemon
from tests.api.test_ws import dispatch, listeners, make_run, recv_json, wait_until


def persist(daemon: Daemon, run_id: str, n: int = 1, type: str = "task.progress") -> list[OSEvent]:
    store = daemon.state.run_store
    out: list[OSEvent] = []
    for i in range(n):
        seq = store.append_event(run_id, type, {"i": i})
        out.append(RunStore.events_since(store, run_id, seq - 1)[0])  # yamadan bağımsız
    return out


def emit(daemon: Daemon, run_id: str, n: int = 1, type: str = "task.progress") -> list[OSEvent]:
    """Orkestratör gibi: önce yaz, sonra canlı yayınla."""
    events = persist(daemon, run_id, n, type)
    for e in events:
        dispatch(daemon, e)
    return events


def url(daemon: Daemon, after_seq: int | str | None = None, types: str | None = None) -> str:
    q = f"?token={daemon.token}"
    if after_seq is not None:
        q += f"&after_seq={after_seq}"
    if types is not None:
        q += f"&types={types}"
    return f"ws://127.0.0.1:{PORT}/ws/events{q}"


def recv_events(sock: WebSocketTestSession, n: int) -> list[OSEvent]:
    out: list[OSEvent] = []
    while len(out) < n:
        msg = recv_json(sock)
        if "event_type" not in msg:
            assert msg["type"] == "ping", msg
            continue
        out.append(OSEvent.model_validate(msg))
    return out


def seqs(events: list[OSEvent]) -> list[int]:
    return [e.seq_id for e in events]


def recv_until_close(sock: WebSocketTestSession) -> tuple[list[dict[str, Any]], int]:
    """Kapanışa dek mesajları toplar (her alım süre sınırlı); (mesajlar, kapanış kodu)."""
    got: list[dict[str, Any]] = []
    while True:
        try:
            got.append(recv_json(sock))
        except WebSocketDisconnect as exc:
            return got, exc.code


@pytest.fixture
def two_runs(daemon: Daemon) -> Iterator[Daemon]:
    make_run(daemon, "r1")
    make_run(daemon, "r2")
    yield daemon


# --- hello / akış ---------------------------------------------------------------------------


def test_hello_then_only_new_events(two_runs: Daemon) -> None:
    d = two_runs
    old = persist(d, "r1", 2) + persist(d, "r2", 1)
    with d.client.websocket_connect(url(d)) as sock:
        assert recv_json(sock) == {"type": "hello", "last_seq": old[-1].seq_id}
        wait_until(lambda: listeners(d) == 1)
        dispatch(d, old[-1])  # geç yayınlanan eski olay: atılır
        live = emit(d, "r2", 1) + emit(d, "r1", 2)
        assert seqs(recv_events(sock, 3)) == seqs(live)
    wait_until(lambda: listeners(d) == 0)


def test_hello_on_empty_store_is_zero(daemon: Daemon) -> None:
    with daemon.client.websocket_connect(url(daemon)) as sock:
        assert recv_json(sock) == {"type": "hello", "last_seq": 0}


def test_hello_race_no_gap_no_duplicate(two_runs: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    d = two_runs
    store = d.state.run_store
    before = persist(d, "r1", 1)
    original = store.latest_seq
    racing: list[OSEvent] = []
    after: list[OSEvent] = []

    def latest() -> int:
        # Abonelik açık: M okunmadan önce yazılmış ama geç yayınlanan olay (M'ye dahil) ...
        racing.extend(persist(d, "r2", 1))
        m = original()
        for e in racing:
            dispatch(d, e)
        # ... ve M okunduktan sonra yazılan olay: yalnız canlı gelir.
        after.extend(emit(d, "r1", 1))
        return m

    monkeypatch.setattr(store, "latest_seq", latest)
    with d.client.websocket_connect(url(d)) as sock:
        hello = recv_json(sock)
        assert hello == {"type": "hello", "last_seq": racing[-1].seq_id}
        assert hello["last_seq"] > before[-1].seq_id
        got = recv_events(sock, 1)
        tail = emit(d, "r2", 1)
        got += recv_events(sock, 1)
    assert seqs(got) == seqs(after + tail)


def test_after_seq_history_then_live_multiple_runs(two_runs: Daemon) -> None:
    d = two_runs
    old = persist(d, "r1", 1) + persist(d, "r2", 2) + persist(d, "r1", 1)
    with d.client.websocket_connect(url(d, after_seq=old[0].seq_id)) as sock:
        got = recv_events(sock, 3)
        assert seqs(got) == seqs(old[1:])
        wait_until(lambda: listeners(d) == 1)
        live = emit(d, "r2", 1) + emit(d, "r1", 1) + emit(d, "r2", 1)
        got_live = recv_events(sock, 3)
    assert seqs(got_live) == seqs(live)
    assert [e.run_id for e in got + got_live] == ["r2", "r2", "r1", "r2", "r1", "r2"]


def test_after_seq_zero_sends_everything_no_hello(two_runs: Daemon) -> None:
    d = two_runs
    old = persist(d, "r1", 1) + persist(d, "r2", 1)
    with d.client.websocket_connect(url(d, after_seq=0)) as sock:
        first = recv_json(sock)
        assert first == old[0].model_dump(mode="json")
        assert seqs(recv_events(sock, 1)) == seqs(old[1:])


def test_history_paging_and_race_no_duplicates(
    two_runs: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wse_mod, "HISTORY_PAGE", 2)
    d = two_runs
    store = d.state.run_store
    history = persist(d, "r1", 3) + persist(d, "r2", 2)
    original = store.events_since_all
    calls: list[int] = []
    after: list[OSEvent] = []

    def racing(after_seq: int, types: Any = None, limit: int | None = None) -> list[OSEvent]:
        result = original(after_seq, types, limit)
        if not calls:
            # Abonelik açık: geçmişte de olan olayların geç yayını + sorgudan sonra yeni olay.
            dispatch(d, history[-1])
            dispatch(d, history[0])
            after.extend(emit(d, "r2", 1))
        calls.append(after_seq)
        return result

    monkeypatch.setattr(store, "events_since_all", racing)
    with d.client.websocket_connect(url(d, after_seq=0)) as sock:
        got = recv_events(sock, 6)
        tail = emit(d, "r1", 1)
        got += recv_events(sock, 1)
    assert seqs(got) == seqs(history + after + tail)
    assert len(set(seqs(got))) == len(got)
    assert len(calls) >= 3  # sayfalı okundu


def test_reconnect_resumes_without_loss_or_duplicates(two_runs: Daemon) -> None:
    d = two_runs
    with d.client.websocket_connect(url(d)) as sock:
        last = recv_json(sock)["last_seq"]
        wait_until(lambda: listeners(d) == 1)
        first = emit(d, "r1", 1) + emit(d, "r2", 1)
        got = recv_events(sock, 2)
    wait_until(lambda: listeners(d) == 0)
    missed = persist(d, "r2", 1) + persist(d, "r1", 1)
    with d.client.websocket_connect(url(d, after_seq=got[-1].seq_id)) as sock:
        got += recv_events(sock, 2)
        wait_until(lambda: listeners(d) == 1)
        more = emit(d, "r1", 1)
        got += recv_events(sock, 1)
    assert last == 0
    assert seqs(got) == seqs(first + missed + more)


def test_ping_when_idle(two_runs: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wse_mod, "PING_INTERVAL", 0.05)
    d = two_runs
    (ev,) = persist(d, "r1")
    with d.client.websocket_connect(url(d, after_seq=0)) as sock:
        assert seqs(recv_events(sock, 1)) == [ev.seq_id]
        assert recv_json(sock) == {"type": "ping", "last_seq": ev.seq_id}


# --- tür süzgeci ----------------------------------------------------------------------------


def test_types_filter_history_and_live(two_runs: Daemon) -> None:
    d = two_runs
    persist(d, "r1", 2)
    want_old = persist(d, "r2", 1, "run.completed") + persist(d, "r1", 1, "plan.proposed")
    persist(d, "r2", 1)
    with d.client.websocket_connect(
        url(d, after_seq=0, types="run.completed,plan.proposed")
    ) as sock:
        assert seqs(recv_events(sock, 2)) == seqs(want_old)
        wait_until(lambda: listeners(d) == 1)
        emit(d, "r1", 3)  # süzülür
        live = emit(d, "r2", 1, "plan.proposed")
        got = recv_events(sock, 1)
    assert seqs(got) == seqs(live)


def test_types_filter_with_hello(two_runs: Daemon) -> None:
    d = two_runs
    old = persist(d, "r1", 1, "run.completed")
    with d.client.websocket_connect(url(d, types="run.completed")) as sock:
        assert recv_json(sock) == {"type": "hello", "last_seq": old[-1].seq_id}
        wait_until(lambda: listeners(d) == 1)
        emit(d, "r2", 2)
        live = emit(d, "r1", 1, "run.completed")
        assert seqs(recv_events(sock, 1)) == seqs(live)


@pytest.mark.parametrize("types", ["nope", "run.completed,nope", "", "run.completed,"])
def test_unknown_type_closes_1008(daemon: Daemon, types: str) -> None:
    with daemon.client.websocket_connect(url(daemon, types=types)) as sock:
        got, code = recv_until_close(sock)
    assert got == []
    assert code == 1008
    assert listeners(daemon) == 0


@pytest.mark.parametrize("after_seq", ["-1", "abc", "1.5"])
def test_invalid_after_seq_rejected_1008(daemon: Daemon, after_seq: str) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        daemon.client.websocket_connect(url(daemon, after_seq=after_seq)) as sock,
    ):
        recv_json(sock)
    assert exc.value.code == 1008


# --- geri basınç ----------------------------------------------------------------------------


def test_overflow_closes_1013_and_resume_is_lossless(
    two_runs: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wse_mod, "QUEUE_MAX", 3)
    d = two_runs
    store = d.state.run_store
    history = persist(d, "r1", 2)
    original = store.events_since_all
    flood: list[OSEvent] = []

    def slow(after_seq: int, types: Any = None, limit: int | None = None) -> list[OSEvent]:
        result = original(after_seq, types, limit)
        if not flood:
            flood.extend(emit(d, "r2", 4) + emit(d, "r1", 2))  # tüketici geçmişteyken taşar
        return result

    monkeypatch.setattr(store, "events_since_all", slow)
    with d.client.websocket_connect(url(d, after_seq=0)) as sock:
        msgs, code = recv_until_close(sock)
    assert code == 1013
    got = [int(m["seq_id"]) for m in msgs if "event_type" in m]
    wait_until(lambda: listeners(d) == 0)
    monkeypatch.setattr(store, "events_since_all", original)
    with d.client.websocket_connect(url(d, after_seq=got[-1])) as sock:
        rest = seqs(history + flood)[len(got) :]
        got += seqs(recv_events(sock, len(rest)))
    assert got == seqs(history + flood)


# --- red ------------------------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "yanlis"])
def test_missing_or_wrong_token_rejected(daemon: Daemon, token: str | None) -> None:
    q = "" if token is None else f"?token={token}"
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        daemon.client.websocket_connect(f"ws://127.0.0.1:{PORT}/ws/events{q}") as sock,
    ):
        recv_json(sock)
    assert exc.value.code == 1008


def test_foreign_origin_rejected(daemon: Daemon) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        daemon.client.websocket_connect(url(daemon), headers={"Origin": "http://evil.example"}),
    ):
        pass
    assert exc.value.code == 1008


def test_not_ready_closes_1011(daemon: Daemon) -> None:
    target = url(daemon)
    state = daemon.app.state.aios
    daemon.app.state.aios = None
    try:
        with daemon.client.websocket_connect(target) as sock:
            got, code = recv_until_close(sock)
    finally:
        daemon.app.state.aios = state
    assert got == []
    assert code == 1011
