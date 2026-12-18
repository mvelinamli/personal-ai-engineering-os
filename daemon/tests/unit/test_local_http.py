import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest, NormalizedEvent
from aios_daemon.drivers.local_http import OpenAICompatibleHttpAdapter

Handler = Callable[[httpx.Request], httpx.Response]


def _adapter(handler: Handler, *, json_mode: bool = True) -> OpenAICompatibleHttpAdapter:
    return OpenAICompatibleHttpAdapter(
        "ollama",
        base_url="http://localhost:11434/v1/",
        models={"fast": "llama3"},
        json_mode=json_mode,
        transport=httpx.MockTransport(handler),
    )


def _req(
    mode: InvokeMode = "text_only", schema: dict[str, Any] | None = None, system: str = ""
) -> InvokeRequest:
    return InvokeRequest(
        prompt="selam",
        system_prompt=system,
        workdir=Path("."),
        mode=mode,
        model="fast",
        output_schema=schema,
        timeout_sec=5,
    )


def _ok(content: str) -> Handler:
    def h(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    return h


def test_success_json_and_request_shape() -> None:
    seen: list[dict[str, Any]] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(json.loads(r.content))
        assert str(r.url) == "http://localhost:11434/v1/chat/completions"
        return _ok('{"a": 1}')(r)

    events: list[NormalizedEvent] = []
    schema = {"required": ["a"]}
    res = asyncio.run(_adapter(h).invoke(_req(schema=schema, system="sys"), events.append))
    assert res.ok and res.parsed_json == {"a": 1}
    assert (res.tokens_in, res.tokens_out) == (7, 3)
    assert res.model == "llama3"
    assert len(events) == 1 and events[0].kind == "message"
    body = seen[0]
    assert "reasoning_effort" not in body and "max_tokens" not in body
    assert body["stream"] is False
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == schema


def test_json_object_and_no_json_mode() -> None:
    seen: list[dict[str, Any]] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(json.loads(r.content))
        return _ok("merhaba")(r)

    asyncio.run(_adapter(h).invoke(_req()))
    asyncio.run(_adapter(h, json_mode=False).invoke(_req()))
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in seen[1]


def test_schema_error_missing_field() -> None:
    res = asyncio.run(_adapter(_ok('{"b": 1}')).invoke(_req(schema={"required": ["a"]})))
    assert res.error_kind == "schema_error"


def test_quota_with_retry_after() -> None:
    def h(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "30"})

    res = asyncio.run(_adapter(h).invoke(_req()))
    assert res.error_kind == "quota_limit" and res.quota_resets_at is not None


def test_auth_error() -> None:
    res = asyncio.run(_adapter(lambda _: httpx.Response(401)).invoke(_req()))
    assert res.error_kind == "auth_error"


def test_server_error_unavailable() -> None:
    res = asyncio.run(_adapter(lambda _: httpx.Response(503)).invoke(_req()))
    assert res.error_kind == "unavailable"


def test_connect_error_unavailable() -> None:
    def h(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("reddedildi", request=r)

    res = asyncio.run(_adapter(h).invoke(_req()))
    assert res.error_kind == "unavailable"


def test_read_timeout() -> None:
    def h(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("yavaş", request=r)

    res = asyncio.run(_adapter(h).invoke(_req()))
    assert res.error_kind == "timeout" and res.exit_code is None


def test_malformed_body_crash() -> None:
    res = asyncio.run(_adapter(lambda _: httpx.Response(200, text="not json")).invoke(_req()))
    assert res.error_kind == "crash"


def test_workspace_write_rejected_without_network() -> None:
    def h(_: httpx.Request) -> httpx.Response:
        raise AssertionError("ağa gidilmemeli")

    res = asyncio.run(_adapter(h).invoke(_req(mode="workspace_write")))
    assert res.error_kind == "crash"  # devre açmayan yetenek reddi
    assert "cannot edit files" in res.error_detail


def test_on_event_exception_does_not_break_invoke() -> None:
    def boom(_: NormalizedEvent) -> None:
        raise RuntimeError("callback patladı")

    res = asyncio.run(_adapter(_ok("merhaba")).invoke(_req(), boom))
    assert res.ok and res.raw_output == "merhaba"


def test_unexpected_exception_becomes_crash() -> None:
    def h(_: httpx.Request) -> httpx.Response:
        raise ValueError("beklenmedik")

    res = asyncio.run(_adapter(h).invoke(_req()))
    assert res.error_kind == "crash" and "beklenmedik" in res.error_detail


def test_health_check() -> None:
    assert asyncio.run(_adapter(lambda _: httpx.Response(200, json={})).health_check())
    assert not asyncio.run(_adapter(lambda _: httpx.Response(500)).health_check())

    def h(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("x", request=r)

    assert not asyncio.run(_adapter(h).health_check())


def _sse(*pieces: str) -> bytes:
    lines = ["data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces]
    lines.append(
        "data: "
        + json.dumps({"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2}})
    )
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


def test_stream_text_sse_deltas_and_final_result() -> None:
    sent: list[dict[str, Any]] = []

    def h(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return httpx.Response(
            200, content=_sse("ab", "cd", "e"), headers={"content-type": "text/event-stream"}
        )

    seen: list[NormalizedEvent] = []
    res = asyncio.run(
        _adapter(h).invoke(_req().model_copy(update={"stream_text": True}), seen.append)
    )
    assert sent[0]["stream"] is True
    assert res.ok and res.raw_output == "abcde"
    assert (res.tokens_in, res.tokens_out) == (4, 2)
    deltas = [e for e in seen if e.kind == "message_delta"]
    assert [e.summary for e in deltas] == ["ab", "cd", "e"]
    assert [e.raw_meta["offset"] for e in deltas] == [0, 2, 4]
    assert seen[-1].kind == "message"


def test_no_stream_text_sends_stream_false_and_no_delta() -> None:
    sent: list[dict[str, Any]] = []
    inner = _ok("x")

    def h(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return inner(req)

    seen: list[NormalizedEvent] = []
    asyncio.run(_adapter(h).invoke(_req(), seen.append))
    assert sent[0]["stream"] is False
    assert all(e.kind != "message_delta" for e in seen)


def test_stream_text_http_error_status() -> None:
    res = asyncio.run(
        _adapter(lambda _: httpx.Response(429)).invoke(
            _req().model_copy(update={"stream_text": True})
        )
    )
    assert res.error_kind == "quota_limit"


def _stream_req() -> InvokeRequest:
    return _req().model_copy(update={"stream_text": True})


def test_stream_options_include_usage_only_when_streaming() -> None:
    sent: list[dict[str, Any]] = []

    def h(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return httpx.Response(200, content=_sse("a"))

    asyncio.run(_adapter(h).invoke(_stream_req()))
    assert sent[0]["stream_options"] == {"include_usage": True}
    sent.clear()
    asyncio.run(
        _adapter(lambda r: (sent.append(json.loads(r.content)), _ok("x")(r))[1]).invoke(_req())
    )
    assert "stream_options" not in sent[0]


def test_malformed_sse_data_keeps_earlier_deltas_and_crashes() -> None:
    body = (
        "data: "
        + json.dumps({"choices": [{"delta": {"content": "ab"}}]})
        + "\n\ndata: {bozuk\n\ndata: "
        + json.dumps({"choices": [{"delta": {"content": "zz"}}]})
        + "\n\n"
    ).encode()
    seen: list[NormalizedEvent] = []
    res = asyncio.run(
        _adapter(lambda _: httpx.Response(200, content=body)).invoke(_stream_req(), seen.append)
    )
    assert [e.summary for e in seen if e.kind == "message_delta"] == ["ab"]
    assert not res.ok and res.error_kind == "crash"


def test_lines_after_done_are_ignored() -> None:
    body = (
        "data: "
        + json.dumps({"choices": [{"delta": {"content": "ab"}}]})
        + "\n\ndata: [DONE]\n\ndata: "
        + json.dumps({"choices": [{"delta": {"content": "zz"}}]})
        + "\n\ndata: {bozuk\n\n"
    ).encode()
    seen: list[NormalizedEvent] = []
    res = asyncio.run(
        _adapter(lambda _: httpx.Response(200, content=body)).invoke(_stream_req(), seen.append)
    )
    assert res.ok and res.raw_output == "ab"
    assert [e.summary for e in seen if e.kind == "message_delta"] == ["ab"]


def test_generation_settings() -> None:
    seen: list[dict[str, Any]] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(json.loads(r.content))
        return _ok("{}")(r)

    for thinking in (False, True):
        adapter = OpenAICompatibleHttpAdapter(
            "ollama",
            base_url="http://localhost:11434/v1",
            models={},
            json_mode=True,
            thinking=thinking,
            max_tokens=256,
            transport=httpx.MockTransport(handler),
        )
        assert asyncio.run(adapter.invoke(_req())).ok
    assert [body["reasoning_effort"] for body in seen] == ["none", "medium"]
    assert all(body["max_tokens"] == 256 for body in seen)
