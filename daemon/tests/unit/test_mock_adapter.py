import asyncio
from collections.abc import Awaitable
from pathlib import Path

from aios_daemon.contracts.drivers import InvokeRequest, NormalizedEvent
from aios_daemon.drivers.mock import MockAdapter, mock_result


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


def _req(model: str = "m1") -> InvokeRequest:
    return InvokeRequest(prompt="p", workdir=Path("."), mode="text_only", model=model)


def test_empty_script_ok() -> None:
    _run(_test_empty_script_ok())


async def _test_empty_script_ok() -> None:
    a = MockAdapter("x")
    r = await a.invoke(_req())
    assert r.ok and r.parsed_json == {} and r.provider == "x" and r.model == "m1"
    assert len(a.calls) == 1


def test_script_consumed_then_repeats_last() -> None:
    _run(_test_script_consumed_then_repeats_last())


async def _test_script_consumed_then_repeats_last() -> None:
    a = MockAdapter(
        "x",
        script=[{"n": 1}, mock_result("z", error_kind="crash", detail="d"), lambda _r: {"n": 3}],
    )
    r1, r2, r3, r4 = [await a.invoke(_req()) for _ in range(4)]
    assert r1.parsed_json == {"n": 1} and r1.raw_output == '{"n": 1}'
    assert r2.error_kind == "crash" and r2.provider == "x"
    assert r3.parsed_json == {"n": 3} and r4.parsed_json == {"n": 3}


def test_async_callable_step() -> None:
    _run(_test_async_callable_step())


async def _test_async_callable_step() -> None:
    async def step(_r: InvokeRequest) -> dict[str, int]:
        return {"k": 1}

    r = await MockAdapter("x", script=[step]).invoke(_req())
    assert r.parsed_json == {"k": 1}


def test_event_and_health() -> None:
    _run(_test_event_and_health())


async def _test_event_and_health() -> None:
    events: list[NormalizedEvent] = []
    a = MockAdapter("x", healthy=False)
    await a.invoke(_req(), events.append)
    assert [e.kind for e in events] == ["message"]
    assert await a.health_check() is False


def test_max_active() -> None:
    _run(_test_max_active())


async def _test_max_active() -> None:
    a = MockAdapter("x", delay=0.05)
    await asyncio.gather(*(a.invoke(_req()) for _ in range(3)))
    assert a.max_active == 3 and a.active == 0


def test_deltas_only_when_stream_text() -> None:
    a = MockAdapter("a", script=[{"ok": 1}], deltas=["ab", "cde"])
    seen: list[NormalizedEvent] = []
    _run(a.invoke(_req(), seen.append))
    assert [e.kind for e in seen] == ["message"]
    seen.clear()
    res = _run(a.invoke(_req().model_copy(update={"stream_text": True}), seen.append))
    deltas = [e for e in seen if e.kind == "message_delta"]
    assert [d.summary for d in deltas] == ["ab", "cde"]
    assert [d.raw_meta["offset"] for d in deltas] == [0, 2]
    assert res.parsed_json == {"ok": 1}
