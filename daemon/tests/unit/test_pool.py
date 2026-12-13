import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import ErrorKind, InvokeRequest, InvokeResult, NormalizedEvent
from aios_daemon.drivers.mock import MockAdapter, mock_result
from aios_daemon.drivers.pool import ProviderPool


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _req() -> InvokeRequest:
    return InvokeRequest(prompt="p", workdir=Path("."), mode="text_only", model="")


def _cfg(conc: int = 1, cooldown: int = 900) -> ProviderConfig:
    return ProviderConfig(
        driver="mock",
        max_concurrency=conc,
        cooldown_on_quota_sec=cooldown,
        models={"fast": "concrete-fast"},
    )


def _profile(*names: str) -> Profile:
    refs = [ModelRef(provider=n, model="fast") for n in names]
    return Profile(primary=refs[0], fallback=refs[1:])


def _pool(
    adapters: dict[str, MockAdapter],
    clock: Clock | None = None,
    events: list[dict[str, Any]] | None = None,
    conc: int = 1,
    cooldown: int = 900,
) -> ProviderPool:
    return ProviderPool(
        dict(adapters),  # type: ignore[arg-type]
        {n: _cfg(conc, cooldown) for n in adapters},
        clock=clock or Clock(),
        on_event=events.append if events is not None else None,
    )


def _err(kind: ErrorKind, **kw: Any) -> InvokeResult:
    return mock_result("x", error_kind=kind, **kw)


def test_fallback_chain_and_model_resolution() -> None:
    a = MockAdapter("a", script=[_err("quota_limit")])
    b = MockAdapter("b", script=[{"ok": 1}])
    pool = _pool({"a": a, "b": b})
    r = _run(pool.invoke(_profile("a", "b"), _req()))
    assert r.ok and r.provider == "b"
    assert a.calls[0].model == "concrete-fast" and b.calls[0].model == "concrete-fast"
    assert pool.status()["a"].open


def test_unavailable_falls_back_and_last_error_returned() -> None:
    a = MockAdapter("a", script=[_err("unavailable")])
    b = MockAdapter("b", script=[_err("auth_error")])
    r = _run(_pool({"a": a, "b": b}).invoke(_profile("a", "b"), _req()))
    assert r.error_kind == "auth_error"


def test_no_fallback_on_timeout_schema_crash() -> None:
    for kind in ("timeout", "schema_error", "crash"):
        a = MockAdapter("a", script=[_err(kind)])  # type: ignore[arg-type]
        b = MockAdapter("b")
        r = _run(_pool({"a": a, "b": b}).invoke(_profile("a", "b"), _req()))
        assert r.error_kind == kind and not b.calls


def test_circuit_opens_and_closes_with_fake_clock() -> None:
    clock = Clock()
    events: list[dict[str, Any]] = []
    a = MockAdapter("a", script=[_err("quota_limit"), {"ok": 1}])
    b = MockAdapter("b")
    pool = _pool({"a": a, "b": b}, clock, events, cooldown=100)
    prof = _profile("a", "b")
    _run(pool.invoke(prof, _req()))
    assert any(e["type"] == "quota.circuit_opened" and e["provider"] == "a" for e in events)
    assert pool.status()["a"].cooldown_remaining_sec == 100
    _run(pool.invoke(prof, _req()))
    assert len(a.calls) == 1  # devre açık: atlandı
    clock.t += 99
    assert pool.is_open("a")
    clock.t += 2
    assert not pool.is_open("a")
    r = _run(pool.invoke(prof, _req()))
    assert r.provider == "a" and len(a.calls) == 2


def test_resets_at_takes_precedence_when_later() -> None:
    clock = Clock()
    later = datetime.now(UTC) + timedelta(seconds=5000)
    a = MockAdapter("a", script=[_err("quota_limit").model_copy(update={"quota_resets_at": later})])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock, cooldown=100)
    _run(pool.invoke(_profile("a", "b"), _req()))
    assert 4990 < pool.status()["a"].cooldown_remaining_sec <= 5000
    # daha erken resets_at → cooldown_on_quota_sec kazanır
    soon = datetime.now(UTC) + timedelta(seconds=10)
    a2 = MockAdapter("a", script=[_err("quota_limit").model_copy(update={"quota_resets_at": soon})])
    pool2 = _pool({"a": a2, "b": MockAdapter("b")}, clock, cooldown=100)
    _run(pool2.invoke(_profile("a", "b"), _req()))
    assert pool2.status()["a"].cooldown_remaining_sec == 100


def test_auth_error_permanent_until_reset() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("auth_error"), {"ok": 1}])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock)
    prof = _profile("a", "b")
    _run(pool.invoke(prof, _req()))
    clock.t += 10**7
    assert pool.is_open("a") and pool.status()["a"].permanent
    pool.reset("a")
    assert not pool.is_open("a")
    assert _run(pool.invoke(prof, _req())).provider == "a"


def test_unavailable_short_cooldown() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("unavailable")])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock)
    _run(pool.invoke(_profile("a", "b"), _req()))
    assert pool.is_open("a")
    clock.t += 61
    assert not pool.is_open("a")


def test_require_edit_filter() -> None:
    a = MockAdapter("a", can_edit=False)
    b = MockAdapter("b")
    r = _run(_pool({"a": a, "b": b}).invoke(_profile("a", "b"), _req(), require_edit=True))
    assert r.provider == "b" and not a.calls


def test_exclude_families() -> None:
    a = MockAdapter("a", family="anthropic")
    b = MockAdapter("b", family="openai")
    pool = _pool({"a": a, "b": b})
    r = _run(pool.invoke(_profile("a", "b"), _req(), exclude_families={"anthropic"}))
    assert r.provider == "b" and not a.calls


def test_no_candidates_unavailable_with_reasons() -> None:
    a = MockAdapter("a", family="anthropic")
    events: list[dict[str, Any]] = []
    pool = _pool({"a": a}, events=events)
    r = _run(pool.invoke(_profile("a"), _req(), exclude_families={"anthropic"}))
    assert r.error_kind == "unavailable" and "aile dışlandı" in r.error_detail
    assert any(e["type"] == "pool.skipped" for e in events)
    r2 = _run(pool.invoke(Profile(), _req()))
    assert r2.error_kind == "unavailable"


def test_semaphore_limits_concurrency() -> None:
    a = MockAdapter("a", delay=0.02)
    pool = _pool({"a": a}, conc=2)

    async def go() -> None:
        await asyncio.gather(*[pool.invoke(_profile("a"), _req()) for _ in range(6)])

    _run(go())
    assert a.max_active == 2 and len(a.calls) == 6
    assert pool.status()["a"].active == 0


def test_per_call_on_event() -> None:
    a = MockAdapter("a", script=[_err("quota_limit")])
    seen: list[dict[str, Any]] = []
    pool = _pool({"a": a})
    _run(pool.invoke(_profile("a"), _req(), on_event=seen.append))
    assert [e["type"] for e in seen] == ["quota.circuit_opened", "pool.fallback"]


def test_adapter_events_forwarded() -> None:
    a = MockAdapter("a")
    seen: list[NormalizedEvent] = []
    r = _run(_pool({"a": a}).invoke(_profile("a"), _req(), on_adapter_event=seen.append))
    assert r.ok
    assert [e.kind for e in seen] == ["message"]


def test_workspace_write_skips_local_without_opening_circuit() -> None:
    local = MockAdapter("local", can_edit=False)
    cloud = MockAdapter("cloud")
    pool = _pool({"local": local, "cloud": cloud})
    prof = _profile("local", "cloud")
    w = _req().model_copy(update={"mode": "workspace_write"})
    r = _run(pool.invoke(prof, w))
    assert r.provider == "cloud" and not local.calls
    assert not pool.is_open("local")
    r2 = _run(pool.invoke(prof, _req().model_copy(update={"mode": "read_only"})))
    assert r2.provider == "local" and len(local.calls) == 1


def test_circuit_rechecked_after_semaphore_wait() -> None:
    a = MockAdapter("a", script=[_err("quota_limit")], delay=0.02)
    b = MockAdapter("b")
    pool = _pool({"a": a, "b": b})
    prof = _profile("a", "b")

    async def both() -> list[InvokeResult]:
        return list(await asyncio.gather(pool.invoke(prof, _req()), pool.invoke(prof, _req())))

    r1, r2 = _run(both())
    assert r1.provider == "b" and r2.provider == "b"
    assert len(a.calls) == 1  # ikinci çağrı semaforu bekledikten sonra devreyi görüp atladı


def test_family_of() -> None:
    pool = ProviderPool({"a": MockAdapter("a", "openai")}, {"a": _cfg()})
    assert pool.family_of("a") == "openai"
    assert pool.family_of("yok") is None
