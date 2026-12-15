"""`/ws/sessions/{id}` (ADR-008 D10): replay, canlı akış, since_seq, kapanış kodları, güvenlik."""

import contextlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api import ws_sessions
from aios_daemon.contracts.session import SessionEvent
from aios_daemon.session import service as service_mod
from tests.api.conftest import ALLOWED_ORIGIN, BASE_URL, PORT, SessionDaemon
from tests.api.session_support import Brain, build_session_app, wait_until
from tests.api.test_ws import recv_json


def url(
    d: SessionDaemon, sid: str, since_seq: int | None = None, *, token: str | None = None
) -> str:
    q = f"?token={token if token is not None else d.token}"
    if since_seq is not None:
        q += f"&since_seq={since_seq}"
    return f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}{q}"


def read_until(sock: WebSocketTestSession, type_: str, limit: int = 50) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for _ in range(limit):
        msg = recv_json(sock)
        out.append(msg)
        if msg.get("type") == type_:
            return out
    raise AssertionError(f"{type_} gelmedi: {[m.get('type') for m in out]}")


def feeds(d: SessionDaemon) -> int:
    return len(d.state.sessions._feeds)  # pyright: ignore[reportPrivateUsage]


# --- güvenlik ---------------------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "yanlis", ""])
def test_missing_or_wrong_token_rejected(sdaemon: SessionDaemon, token: str | None) -> None:
    sid = sdaemon.mk()["session_id"]
    u = f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}"
    if token is not None:
        u += f"?token={token}"
    with pytest.raises(WebSocketDisconnect) as ei, sdaemon.client.websocket_connect(u):
        pass
    assert ei.value.code == 1008


def test_foreign_origin_rejected(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    with (
        pytest.raises(WebSocketDisconnect) as ei,
        sdaemon.client.websocket_connect(
            url(sdaemon, sid), headers={"Origin": "http://evil.example"}
        ),
    ):
        pass
    assert ei.value.code == 1008
    with sdaemon.client.websocket_connect(url(sdaemon, sid), headers={"Origin": ALLOWED_ORIGIN}):
        pass


def test_negative_since_seq_rejected(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    with (
        pytest.raises(WebSocketDisconnect),
        sdaemon.client.websocket_connect(url(sdaemon, sid, -1)),
    ):
        pass


def test_unknown_session_closes_4404(sdaemon: SessionDaemon) -> None:
    with (
        sdaemon.client.websocket_connect(url(sdaemon, "0123456789ab", 0)) as sock,
        pytest.raises(WebSocketDisconnect) as ei,
    ):
        sock.receive_json()
    assert ei.value.code == 4404


# --- replay + canlı akış ------------------------------------------------------------------------


def test_hello_then_live_turn_stream(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    with sdaemon.client.websocket_connect(url(sdaemon, sid)) as sock:
        hello = recv_json(sock)
        assert hello == {"type": "hello", "last_seq": 0}
        acc = sdaemon.say(sid, "selam")
        msgs = read_until(sock, "session.turn_completed")
    types = [m["type"] for m in msgs]
    assert types[0] == "session.turn_started"
    deltas = [m for m in msgs if m["type"] == "session.message_delta"]
    assert deltas and all(m["seq"] is None for m in deltas)
    assert "".join(m["payload"]["text"] for m in deltas) == "Merhaba dünya"
    done = msgs[-1]
    assert done["payload"]["turn_id"] == acc["turn_id"] and done["seq"] is not None
    for m in msgs:
        SessionEvent.model_validate(m)
    seqs = [m["seq"] for m in msgs if m["seq"] is not None]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    wait_until(lambda: feeds(sdaemon) == 0, what="abonelik temizliği")


def test_replay_from_zero_and_since_seq_no_gaps_no_dups(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    sdaemon.say(sid, "bir")
    sdaemon.settle(sid)
    last = sdaemon.snap(sid)["last_seq"]
    with sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock:
        seqs: list[int] = []
        while len(seqs) < last:
            m = recv_json(sock)
            assert m["seq"] is not None  # tur bitti: delta halkası boş
            seqs.append(m["seq"])
    assert seqs == list(range(1, last + 1))
    mid = seqs[1]
    with sdaemon.client.websocket_connect(url(sdaemon, sid, mid)) as sock:
        got = [recv_json(sock)["seq"] for _ in range(last - mid)]
        assert got == list(range(mid + 1, last + 1))
        # canlı olay replay'den hemen sonra, tekrarsız
        sdaemon.say(sid, "iki")
        nxt = read_until(sock, "session.turn_started")[-1]
        assert nxt["seq"] == last + 1
    # after_seq takma adı
    with sdaemon.client.websocket_connect(
        f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}?token={sdaemon.token}&after_seq={last}"
    ) as sock:
        assert recv_json(sock)["seq"] == last + 1


def test_in_flight_delta_ring_replayed_on_reconnect(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    sdaemon.brain.hold.clear()
    try:
        sdaemon.say(sid)
        wait_until(lambda: sdaemon.snap(sid)["in_flight"] is not None, what="in_flight")
        snap = sdaemon.snap(sid)
        assert snap["in_flight"]["text_so_far"] == "Merhaba dünya"
        with sdaemon.client.websocket_connect(url(sdaemon, sid, snap["last_seq"])) as sock:
            first = recv_json(sock)
            assert first["type"] == "session.message_delta" and first["seq"] is None
            sdaemon.brain.hold.set()
            msgs = read_until(sock, "session.turn_completed")
            assert msgs[-1]["payload"]["turn_id"] == snap["in_flight"]["turn_id"]
    finally:
        sdaemon.brain.hold.set()


def test_ping_when_idle(sdaemon: SessionDaemon, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_sessions, "PING_INTERVAL", 0.05)
    sid = sdaemon.mk()["session_id"]
    with sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock:
        assert recv_json(sock) == {"type": "ping", "last_seq": 0}


# --- kapanış kodları ----------------------------------------------------------------------------


def test_session_deleted_closes_4404(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    with sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock:
        wait_until(lambda: feeds(sdaemon) == 1, what="abonelik")
        assert (
            sdaemon.client.delete(f"/api/sessions/{sid}", headers=sdaemon.auth).status_code == 204
        )
        with pytest.raises(WebSocketDisconnect) as ei:
            recv_json(sock)
    assert ei.value.code == 4404 and ei.value.reason == "session_deleted"


def test_slow_client_overflow_closes_1013(
    sdaemon: SessionDaemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = sdaemon.mk()["session_id"]
    with sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock:
        wait_until(lambda: feeds(sdaemon) == 1, what="abonelik")
        monkeypatch.setattr(service_mod, "SUBSCRIPTION_MAX_BUFFER", 0)
        sdaemon.say(sid)
        with pytest.raises(WebSocketDisconnect) as ei:
            for _ in range(20):
                recv_json(sock)
    assert ei.value.code == 1013
    monkeypatch.undo()
    # tur etkilenmedi; yeniden bağlanan kayıpsız alır
    snap = sdaemon.settle(sid)
    assert snap["turns"][-1]["status"] == "complete"
    with sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock2:
        seqs = [recv_json(sock2)["seq"] for _ in range(snap["last_seq"])]
    assert seqs == list(range(1, snap["last_seq"] + 1))


def test_shutdown_closes_1001(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    with sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock:
        wait_until(lambda: feeds(sdaemon) == 1, what="abonelik")
        assert sdaemon.client.portal is not None
        sdaemon.client.portal.call(sdaemon.state.sessions.shutdown)
        with pytest.raises(WebSocketDisconnect) as ei:
            recv_json(sock)
    assert ei.value.code == 1001


# --- büyük tamsayı, takma ad, beklenmeyen istisna, gerçek kapanış -----------------------------


@pytest.mark.parametrize("name", ["since_seq", "after_seq"])
def test_huge_seq_rejected_1008(sdaemon: SessionDaemon, name: str) -> None:
    sid = sdaemon.mk()["session_id"]
    u = f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}?token={sdaemon.token}&{name}={2**70}"
    with pytest.raises(WebSocketDisconnect) as ei, sdaemon.client.websocket_connect(u):
        pass
    assert ei.value.code == 1008


def test_after_seq_alias_alone_and_since_wins(sdaemon: SessionDaemon) -> None:
    sid = sdaemon.mk()["session_id"]
    sdaemon.say(sid)
    snap = sdaemon.settle(sid)
    last = snap["last_seq"]
    assert last >= 3
    base = f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}?token={sdaemon.token}"
    # yalnız after_seq: hello yok, seq > after_seq oynatılır
    with sdaemon.client.websocket_connect(f"{base}&after_seq={last - 2}") as sock:
        assert [recv_json(sock)["seq"] for _ in range(2)] == [last - 1, last]
    # ikisi birlikte: since_seq kazanır
    with sdaemon.client.websocket_connect(f"{base}&since_seq={last - 1}&after_seq=0") as sock:
        assert recv_json(sock)["seq"] == last


def test_unexpected_exception_closes_1011_without_body_log(
    sdaemon: SessionDaemon, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sid = sdaemon.mk()["session_id"]

    def boom(*_a: object, **_k: object) -> None:
        raise ValueError("GIZLI-ICERIK-9917")

    monkeypatch.setattr(sdaemon.state.sessions, "subscribe", boom)
    with (
        caplog.at_level("ERROR", logger=ws_sessions.__name__),
        pytest.raises(WebSocketDisconnect) as ei,
        sdaemon.client.websocket_connect(url(sdaemon, sid, 0)) as sock,
    ):
        recv_json(sock)
    assert ei.value.code == 1011
    text = "\n".join(r.getMessage() for r in caplog.records) + caplog.text
    assert "ValueError" in text
    assert "GIZLI-ICERIK-9917" not in text
    assert all(r.exc_info is None for r in caplog.records)


def test_real_lifespan_shutdown_closes_open_ws_1001(tmp_path: Path) -> None:
    """Gerçek lifespan kapanışı (`lifespan.shutdown` → `sessions.shutdown` adımı) açık WS'ye 1001
    verir. Starlette TestClient, açık WS varken bağlamdan çıkamaz (WS `_run` görevi istemci
    kapanana dek bekler); bu yüzden kapanış mesajı `wait_shutdown` ile açıkça gönderilir, çıkış
    temizliği sonra yapılır (ikinci `wait_shutdown` hatası yutulur)."""
    app = build_session_app(tmp_path, Brain())
    client = TestClient(app, base_url=BASE_URL)
    d = SessionDaemon(client=client, app=app, tmp_path=tmp_path, brain=Brain())
    client.__enter__()
    try:
        sid = d.mk()["session_id"]
        with client.websocket_connect(url(d, sid, 0)) as sock:
            wait_until(lambda: feeds(d) == 1, what="abonelik")
            assert client.portal is not None
            client.portal.call(client.wait_shutdown)
            with pytest.raises(WebSocketDisconnect) as ei:
                recv_json(sock)
        assert ei.value.code == 1001 and ei.value.reason == "shutting_down"
    finally:
        with contextlib.suppress(Exception):
            client.__exit__(None, None, None)
