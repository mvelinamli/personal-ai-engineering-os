"""`/ws/runs` ve `/ws/events` olay-dışı mesajlarının biçimi (ADR-003)."""

from aios_daemon.contracts.events import StreamHello, StreamPing


def test_hello_and_ping_wire_format() -> None:
    assert StreamHello(last_seq=7).model_dump(mode="json") == {"type": "hello", "last_seq": 7}
    assert StreamPing(last_seq=0).model_dump(mode="json") == {"type": "ping", "last_seq": 0}


def test_stream_messages_are_not_events() -> None:
    # İstemciler `event_type` alanı olmayan mesajları olay saymaz.
    assert "event_type" not in StreamHello.model_fields
    assert "event_type" not in StreamPing.model_fields
