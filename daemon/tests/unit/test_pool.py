import asyncio
import contextlib
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import (
    PROMPT_TOO_LARGE_PREFIX,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
)
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.drivers.circuit import HealthPersistence
from aios_daemon.drivers.mock import MockAdapter, mock_result
from aios_daemon.drivers.pool import (
    HALF_OPEN_BUSY,
    SHADOW_CIRCUIT_PRESSURE,
    SHADOW_NO_FALLBACK_EVENT,
    SHADOW_NO_SLOT,
    ProviderPool,
)


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


T0 = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


class Clock:
    """Sahte duvar saati (`now`); `t` saniye cinsinden ilerletilir."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> datetime:
        return T0 + timedelta(seconds=self.t)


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
    store: HealthPersistence | None = None,
) -> ProviderPool:
    return ProviderPool(
        dict(adapters),  # type: ignore[arg-type]
        {n: _cfg(conc, cooldown) for n in adapters},
        now=clock or Clock(),
        on_event=events.append if events is not None else None,
        persistence=store,
    )


def _err(kind: ErrorKind, **kw: Any) -> InvokeResult:
    base = mock_result("x", error_kind=kind, detail=kw.pop("detail", ""))
    return InvokeResult.model_validate({**base.model_dump(), **kw})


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


def test_prompt_too_large_falls_back_without_opening_circuit() -> None:
    big = _err("crash", detail=f"{PROMPT_TOO_LARGE_PREFIX}: 200000 bytes > 100000")
    a = MockAdapter("a", script=[big, {"ok": 1}])
    b = MockAdapter("b", script=[{"ok": 2}])
    pool = _pool({"a": a, "b": b})
    r = _run(pool.invoke(_profile("a", "b"), _req()))
    assert r.ok and r.provider == "b"
    assert not pool.is_open("a") and not pool.status()["a"].open
    # normal boyutlu istem hala a'ya gider
    r2 = _run(pool.invoke(_profile("a", "b"), _req()))
    assert r2.ok and r2.provider == "a"
    # son aday da büyükse sonuç crash olarak döner
    c = MockAdapter("c", script=[big])
    r3 = _run(_pool({"c": c}).invoke(_profile("c"), _req()))
    assert r3.error_kind == "crash"


def test_no_fallback_on_timeout_schema_crash() -> None:
    for kind in ("timeout", "schema_error", "crash"):
        a = MockAdapter("a", script=[_err(kind)])  # type: ignore[arg-type]
        b = MockAdapter("b")
        r = _run(_pool({"a": a, "b": b}).invoke(_profile("a", "b"), _req()))
        assert r.error_kind == kind and not b.calls


def test_circuit_opens_half_opens_and_closes_with_fake_now() -> None:
    clock = Clock()
    events: list[dict[str, Any]] = []
    window = _err("quota_limit", quota_scope="window")
    a = MockAdapter("a", script=[window, {"ok": 1}])
    b = MockAdapter("b")
    pool = _pool({"a": a, "b": b}, clock, events, cooldown=100)
    prof = _profile("a", "b")
    _run(pool.invoke(prof, _req()))
    opened = next(e for e in events if e["type"] == "quota.circuit_opened")
    assert opened["provider"] == "a" and opened["quota_scope"] == "window"
    assert opened["state"] == "open" and opened["consecutive_failures"] == 1
    assert opened["cooldown_until"] == (T0 + timedelta(seconds=100)).isoformat()
    assert opened["cooldown_sec"] == 100
    assert pool.status()["a"].cooldown_remaining_sec == 100
    _run(pool.invoke(prof, _req()))
    assert len(a.calls) == 1  # devre açık: atlandı
    clock.t += 99
    assert pool.is_open("a")
    clock.t += 2
    assert not pool.is_open("a")
    assert pool.status()["a"].state == "half_open"
    assert any(e["type"] == "pool.circuit_half_open" for e in events)
    r = _run(pool.invoke(prof, _req()))
    assert r.provider == "a" and len(a.calls) == 2
    h = pool.health("a")
    assert h is not None and h.state == "closed" and h.consecutive_failures == 0
    assert h.cooldown_until is None and h.quota_scope is None and h.opened_at is None
    assert events[-1]["type"] == "pool.circuit_closed"


def test_resets_at_is_lower_bound_with_fake_now() -> None:
    clock = Clock()
    later = T0 + timedelta(seconds=5000)
    q = _err("quota_limit", quota_resets_at=later)  # tür belirsiz (K5): R tavanı aşsa da uyulur
    pool = _pool({"a": MockAdapter("a", script=[q]), "b": MockAdapter("b")}, clock, cooldown=100)
    _run(pool.invoke(_profile("a", "b"), _req()))
    assert pool.status()["a"].cooldown_remaining_sec == 5000
    # kısa resets_at → geri çekilme terimi (60 s) kazanır
    soon = _err("quota_limit", quota_resets_at=T0 + timedelta(seconds=10))
    pool2 = _pool({"a": MockAdapter("a", script=[soon]), "b": MockAdapter("b")}, clock)
    _run(pool2.invoke(_profile("a", "b"), _req()))
    assert pool2.status()["a"].cooldown_remaining_sec == 60
    # tz'siz quota_resets_at UTC sayılır
    naive = _err("quota_limit", quota_scope="window", quota_resets_at=datetime(2026, 12, 14, 14))
    pool3 = _pool({"a": MockAdapter("a", script=[naive]), "b": MockAdapter("b")}, clock)
    _run(pool3.invoke(_profile("a", "b"), _req()))
    assert pool3.status()["a"].cooldown_remaining_sec == 7200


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
    assert r.error_kind == "unavailable" and "family excluded" in r.error_detail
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


# --- ADR-006: yarı açık deneme, geri çekilme, kalıcılık ------------------------------------------


class FakeStore:
    """Sahte ``HealthPersistence``: yazılanları sırayla tutar; isteğe bağlı gecikme/hata."""

    def __init__(
        self, rows: list[ProviderHealth] | None = None, *, delay: float = 0.0, fail: bool = False
    ) -> None:
        self.rows = rows or []
        self.saved: list[ProviderHealth] = []
        self.delay = delay
        self.fail = fail

    def load_provider_health(self) -> list[ProviderHealth]:
        return list(self.rows)

    def save_provider_health(self, h: ProviderHealth) -> None:
        if self.delay:
            time.sleep(self.delay)  # iş parçacığında (asyncio.to_thread) çalışır
        if self.fail:
            raise OSError("disk dolu")
        self.saved.append(h)


def _opened(pool: ProviderPool, provider: str) -> ProviderHealth:
    h = pool.health(provider)
    assert h is not None
    return h


def test_half_open_allows_single_probe_concurrent_call_skipped() -> None:
    clock = Clock()
    events: list[dict[str, Any]] = []
    a = MockAdapter("a", script=[_err("unavailable"), {"ok": 1}], delay=0.02)
    b = MockAdapter("b")
    pool = _pool({"a": a, "b": b}, clock, events, conc=2)
    prof = _profile("a", "b")
    _run(pool.invoke(prof, _req()))
    clock.t += 60
    assert pool.status()["a"].state == "half_open"

    async def both() -> list[InvokeResult]:
        return list(await asyncio.gather(pool.invoke(prof, _req()), pool.invoke(prof, _req())))

    r1, r2 = _run(both())
    assert len(a.calls) == 2  # ilk açılış + TEK deneme
    assert {r1.provider, r2.provider} == {"a", "b"}
    assert any(e["type"] == "pool.skipped" and e["reason"] == HALF_OPEN_BUSY for e in events)
    assert _opened(pool, "a").state == "closed" and not pool.probe_in_flight("a")


def test_probe_cancel_releases_flag_and_stays_half_open() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("unavailable"), {"ok": 1}])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock)
    prof = _profile("a", "b")
    _run(pool.invoke(prof, _req()))
    clock.t += 61
    slow = MockAdapter("a", script=[{"ok": 1}], delay=5)
    pool._adapters["a"] = slow  # pyright: ignore[reportPrivateUsage]

    async def go() -> None:
        task = asyncio.create_task(pool.invoke(prof, _req()))
        await asyncio.sleep(0.02)
        assert pool.probe_in_flight("a") and pool.status()["a"].probe_in_flight
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    _run(go())
    assert not pool.probe_in_flight("a")
    assert _opened(pool, "a").state == "half_open"


def test_rate_backoff_sequence_and_reset_on_close() -> None:
    clock = Clock()
    rate = _err("quota_limit", quota_scope="rate")
    a = MockAdapter("a", script=[rate, rate, rate, {"ok": 1}, rate])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock)
    prof = _profile("a", "b")
    waits: list[float] = []
    for _ in range(3):
        _run(pool.invoke(prof, _req()))
        h = _opened(pool, "a")
        assert h.state == "open" and h.quota_scope == "rate"
        waits.append(pool.status()["a"].cooldown_remaining_sec)
        clock.t += waits[-1]
    assert waits == [60, 120, 120]
    assert _opened(pool, "a").consecutive_failures == 3
    assert _run(pool.invoke(prof, _req())).provider == "a"  # deneme başarılı → closed
    h = _opened(pool, "a")
    assert h.state == "closed" and h.consecutive_failures == 0
    _run(pool.invoke(prof, _req()))
    assert pool.status()["a"].cooldown_remaining_sec == 60  # geri çekilme baştan


def test_timeout_in_half_open_closes_and_resets_counter() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("quota_limit"), _err("timeout")])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock)
    _run(pool.invoke(_profile("a", "b"), _req()))
    clock.t += 60
    r = _run(pool.invoke(_profile("a", "b"), _req()))
    assert r.error_kind == "timeout"
    h = _opened(pool, "a")
    assert h.state == "closed" and h.consecutive_failures == 0 and h.cooldown_until is None


def test_persistence_writes_transitions_and_last_write_is_last_state() -> None:
    clock = Clock()
    store = FakeStore(delay=0.03)
    a = MockAdapter("a", script=[_err("quota_limit", quota_scope="window")])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock, store=store)

    async def go() -> None:
        async def reset_soon() -> None:
            await asyncio.sleep(0.01)  # ilk yazma (open) iş parçacığında sürerken
            pool.reset("a")
            await pool.flush()

        await asyncio.gather(pool.invoke(_profile("a", "b"), _req()), reset_soon())

    _run(go())
    assert [h.state for h in store.saved] == ["open", "closed"]
    assert store.saved[-1] == pool.health("a")


def test_persist_failure_does_not_break_invoke() -> None:
    events: list[dict[str, Any]] = []
    store = FakeStore(fail=True)
    a = MockAdapter("a", script=[_err("unavailable")])
    pool = _pool({"a": a, "b": MockAdapter("b")}, Clock(), events, store=store)
    r = _run(pool.invoke(_profile("a", "b"), _req()))
    assert r.ok and r.provider == "b"
    failed = [e for e in events if e["type"] == "pool.health_persist_failed"]
    assert failed and failed[0]["provider"] == "a" and "disk dolu" in failed[0]["detail"]
    assert pool.is_open("a")  # bellek durumu geçerli kalır


def test_load_health_rules_and_flush() -> None:
    clock = Clock()
    now = clock()
    rows = [
        ProviderHealth(
            provider="a",
            state="open",
            reason="quota_limit",
            quota_scope="window",
            cooldown_until=now - timedelta(seconds=1),
            consecutive_failures=1,
            opened_at=now - timedelta(hours=1),
            updated_at=now - timedelta(hours=1),
        ),
        ProviderHealth(
            provider="b",
            state="open",
            reason="unavailable",
            cooldown_until=now + timedelta(days=30),
            consecutive_failures=1,
            updated_at=now,
        ),
        ProviderHealth(
            provider="c",
            state="open",
            reason="auth_error",
            consecutive_failures=1,
            updated_at=now,
        ),
        ProviderHealth(provider="ghost", state="open", reason="auth_error", updated_at=now),
    ]
    store = FakeStore(rows)
    adapters = {
        "a": MockAdapter("a"),
        "b": MockAdapter("b"),
        "c": MockAdapter("c", script=[_err("auth_error", detail="login")]),
    }
    pool = _pool(adapters, clock, store=store)
    pool.load_health(store.load_provider_health())
    st = pool.status()
    assert st["a"].state == "half_open"
    assert st["b"].state == "open" and st["b"].cooldown_remaining_sec == 7 * 24 * 3600
    assert st["c"].state == "half_open"  # K3: süresiz auth → yarı açık
    assert "ghost" not in st and pool.health("ghost") is None
    _run(pool.flush())
    assert sorted(h.provider for h in store.saved) == ["a", "b", "c"]
    # K3: deneme yine auth → süresiz open
    r = _run(pool.invoke(_profile("c", "a"), _req()))
    assert r.provider == "a"
    c = _opened(pool, "c")
    assert c.permanent and c.consecutive_failures == 2 and c.last_error == "login"
    assert [h for h in store.saved if h.provider == "c"][-1] == c
    assert _opened(pool, "a").state == "closed"  # a'nın yarı açık denemesi başarılı


def test_health_none_without_record_and_reset_persists() -> None:
    store = FakeStore()
    a = MockAdapter("a", script=[_err("auth_error")])
    pool = _pool({"a": a, "b": MockAdapter("b")}, Clock(), store=store)
    assert pool.health("a") is None and pool.health_all() == {"a": None, "b": None}
    _run(pool.invoke(_profile("a", "b"), _req()))
    assert _opened(pool, "a").permanent
    h = pool.reset("a")
    assert h.state == "closed" and h.reason == "auth_error"  # reason UI için kalır
    _run(pool.flush())
    assert store.saved[-1] == h


def test_injected_now_drives_unavailable_cooldown() -> None:
    t = [datetime(2026, 12, 14, 12, 0, tzinfo=UTC)]
    a = MockAdapter("a", script=[_err("unavailable")])
    pool = ProviderPool(
        {"a": a, "b": MockAdapter("b")},
        {"a": _cfg(), "b": _cfg()},
        now=lambda: t[0],
    )
    _run(pool.invoke(_profile("a", "b"), _req()))
    assert pool.is_open("a")
    t[0] += timedelta(seconds=61)
    assert not pool.is_open("a")


def test_legacy_clock_parameter_removed() -> None:
    with pytest.raises(TypeError):
        ProviderPool({}, {}, clock=lambda: 0.0)  # type: ignore[call-arg]


# --- düzeltme turu: half_open'da eski çağrı, flush iptali, reason, tz ------------------------


class Ctl(MockAdapter):
    """Her çağrıyı testin elle tamamladığı bir Future'a bağlar."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.q: asyncio.Queue[asyncio.Future[InvokeResult]] = asyncio.Queue()

    async def invoke(
        self, req: InvokeRequest, on_event: Callable[[NormalizedEvent], None] | None = None
    ) -> InvokeResult:
        fut: asyncio.Future[InvokeResult] = asyncio.get_running_loop().create_future()
        await self.q.put(fut)
        return await fut


def _ok(provider: str = "a") -> InvokeResult:
    return mock_result("ok").model_copy(update={"provider": provider})


def _ctl_pool(clock: Clock) -> tuple[ProviderPool, Ctl]:
    a = Ctl("a")
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock, conc=3)  # type: ignore[dict-item]
    return pool, a


def test_stale_call_in_half_open_does_not_close_circuit() -> None:
    clock = Clock()
    pool, a = _ctl_pool(clock)
    prof = _profile("a", "b")

    async def go() -> None:
        long_call = asyncio.create_task(pool.invoke(prof, _req()))  # closed'da başlar
        f_long = await a.q.get()
        quick = asyncio.create_task(pool.invoke(prof, _req()))
        (await a.q.get()).set_result(_err("quota_limit", quota_scope="window"))
        await quick
        assert pool.status()["a"].state == "open"
        clock.t += 901
        assert pool.status()["a"].state == "half_open"
        f_long.set_result(_err("timeout"))  # eski çağrı, deneme değil
        await long_call

    _run(go())
    h = _opened(pool, "a")
    assert h.state == "half_open" and h.consecutive_failures == 1


def test_stale_fallback_error_does_not_shadow_probe_success() -> None:
    clock = Clock()
    pool, a = _ctl_pool(clock)
    prof = _profile("a", "b")

    async def go() -> None:
        stale = asyncio.create_task(pool.invoke(prof, _req()))
        f_stale = await a.q.get()
        opener = asyncio.create_task(pool.invoke(prof, _req()))
        (await a.q.get()).set_result(_err("unavailable"))
        await opener
        clock.t += 60
        probe = asyncio.create_task(pool.invoke(prof, _req()))
        f_probe = await a.q.get()
        assert pool.probe_in_flight("a")
        f_stale.set_result(_err("unavailable"))  # eski çağrının yedek türü hatası
        assert (await stale).provider == "b"
        h = _opened(pool, "a")
        assert h.state == "half_open" and h.consecutive_failures == 1
        f_probe.set_result(_ok())
        assert (await probe).ok

    _run(go())
    h = _opened(pool, "a")
    assert h.state == "closed" and h.consecutive_failures == 0


def test_stale_auth_during_probe_does_not_lock_circuit() -> None:
    clock = Clock()
    pool, a = _ctl_pool(clock)
    prof = _profile("a", "b")

    async def go() -> None:
        stale = asyncio.create_task(pool.invoke(prof, _req()))  # açılıştan önce başlar
        f_stale = await a.q.get()
        opener = asyncio.create_task(pool.invoke(prof, _req()))
        (await a.q.get()).set_result(_err("unavailable"))
        await opener
        clock.t += 60
        probe = asyncio.create_task(pool.invoke(prof, _req()))
        f_probe = await a.q.get()
        assert pool.probe_in_flight("a")
        f_stale.set_result(_err("auth_error", error_detail="eski oturum"))
        await stale
        h = _opened(pool, "a")
        assert h.state == "half_open" and not h.permanent and h.last_error == "eski oturum"
        f_probe.set_result(_ok())
        assert (await probe).ok

    _run(go())
    assert _opened(pool, "a").state == "closed"


def test_stale_success_in_half_open_keeps_half_open_then_probe_closes() -> None:
    clock = Clock()
    pool, a = _ctl_pool(clock)
    prof = _profile("a", "b")

    async def go() -> None:
        stale = asyncio.create_task(pool.invoke(prof, _req()))
        f_stale = await a.q.get()
        opener = asyncio.create_task(pool.invoke(prof, _req()))
        (await a.q.get()).set_result(_err("unavailable"))
        await opener
        clock.t += 60
        f_stale.set_result(_ok())
        await stale
        assert _opened(pool, "a").state == "half_open"
        probe = asyncio.create_task(pool.invoke(prof, _req()))
        (await a.q.get()).set_result(_ok())
        await probe

    _run(go())
    assert _opened(pool, "a").state == "closed"


class GateStore(FakeStore):
    """Yazmayı bir threading.Event'e bağlar: iptal yazma sürerken gelir."""

    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def save_provider_health(self, h: ProviderHealth) -> None:
        self.started.set()
        self.release.wait(5)
        self.saved.append(h)


def test_flush_cancel_keeps_dirty_and_preserves_write_order() -> None:
    store = GateStore()
    pool = _pool({"a": MockAdapter("a"), "b": MockAdapter("b")}, Clock(), store=store)
    a_open = _err("auth_error")
    pool._record("a", a_open, None, probe=False)  # pyright: ignore[reportPrivateUsage]
    pool._record("b", a_open, None, probe=False)  # pyright: ignore[reportPrivateUsage]

    async def go() -> None:
        task = asyncio.create_task(pool.flush())
        await asyncio.to_thread(store.started.wait, 5)  # "a" yazılıyor
        task.cancel()
        await asyncio.sleep(0.01)
        pool.reset("a")  # yeni durum; eski yazma hâlâ iş parçacığında
        second = asyncio.create_task(pool.flush())
        await asyncio.sleep(0.01)
        assert not second.done()  # kilit, iptal edilen yazma bitene dek tutulur
        store.release.set()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert task.cancelled()
        await second

    _run(go())
    a_states = [h.state for h in store.saved if h.provider == "a"]
    assert a_states == ["open", "closed"]  # son yazılan son durum
    assert [h for h in store.saved if h.provider == "b"]  # iptalde düşmedi
    assert [h for h in store.saved if h.provider == "a"][-1] == pool.health("a")
    assert not pool._dirty  # pyright: ignore[reportPrivateUsage]


def test_failed_write_stays_dirty_and_retries_next_flush() -> None:
    events: list[dict[str, Any]] = []
    store = FakeStore(fail=True)
    pool = _pool({"a": MockAdapter("a"), "b": MockAdapter("b")}, Clock(), events, store=store)
    pool.reset("a")
    pool._record("a", _err("unavailable"), None, probe=False)  # pyright: ignore[reportPrivateUsage]
    _run(pool.flush())
    assert pool._dirty == {"a"}  # pyright: ignore[reportPrivateUsage]
    assert len([e for e in events if e["type"] == "pool.health_persist_failed"]) == 1
    store.fail = False
    _run(pool.flush())
    assert store.saved == [pool.health("a")] and not pool._dirty  # pyright: ignore[reportPrivateUsage]


def test_persist_failure_reported_once_per_error_text() -> None:
    events: list[dict[str, Any]] = []
    store = FakeStore(fail=True)
    pool = _pool({"a": MockAdapter("a"), "b": MockAdapter("b")}, Clock(), events, store=store)

    def failed() -> int:
        return len([e for e in events if e["type"] == "pool.health_persist_failed"])

    pool._record("a", _err("unavailable"), None, probe=False)  # pyright: ignore[reportPrivateUsage]
    for _ in range(3):
        _run(pool.flush())
    assert failed() == 1  # aynı hata tekrar bildirilmez

    def other_error(h: ProviderHealth) -> None:
        raise PermissionError("salt okunur")

    store.save_provider_health = other_error  # type: ignore[method-assign]
    _run(pool.flush())
    assert failed() == 2  # hata metni değişti
    del store.save_provider_health  # sınıf yöntemine dön (fail=True → "disk dolu")
    store.fail = False
    _run(pool.flush())
    assert not pool._dirty  # pyright: ignore[reportPrivateUsage]
    store.fail = True
    pool.reset("a")
    _run(pool.flush())
    assert failed() == 3  # başarılı yazma bayrağı sıfırladı: ilk hata yine bildirilir


def test_status_reason_kept_in_half_open() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("unavailable")])
    pool = _pool({"a": a, "b": MockAdapter("b")}, clock)
    _run(pool.invoke(_profile("a", "b"), _req()))
    assert pool.status()["a"].reason == "unavailable"
    clock.t += 60
    st = pool.status()["a"]
    assert st.state == "half_open" and st.reason == "unavailable" and not st.open
    assert pool.status()["b"].reason == ""


def test_non_utc_aware_now_is_normalized() -> None:
    plus3 = timezone(timedelta(hours=3))
    clock = Clock()
    a = MockAdapter("a", script=[_err("unavailable")])
    pool = ProviderPool(
        {"a": a, "b": MockAdapter("b")},
        {"a": _cfg(), "b": _cfg()},
        now=lambda: clock().astimezone(plus3),
    )
    _run(pool.invoke(_profile("a", "b"), _req()))
    h = _opened(pool, "a")
    assert h.cooldown_until == T0 + timedelta(seconds=60)
    assert h.updated_at.utcoffset() == timedelta(0)
    assert pool.status()["a"].cooldown_remaining_sec == 60
    clock.t += 60
    assert pool.status()["a"].state == "half_open"


# --- ön-uç yalıtım reddi (ADR-006 D4: workspace_refusal) ----------------------------------------


class Refusing(MockAdapter):
    """``workspace_refusal`` sonucu test içinde değiştirilebilen sahte sürücü."""

    refuse: str | None = None

    def workspace_refusal(self, workdir: Path) -> str | None:
        del workdir
        return self.refuse


def test_default_adapter_has_no_workspace_refusal() -> None:
    assert MockAdapter("a").workspace_refusal(Path(".")) is None


def test_google_refusal_skips_to_fallback_without_touching_circuit(tmp_path: Path) -> None:
    from aios_daemon.drivers.google_cli import GoogleCliAdapter

    work = tmp_path / "wt"
    (work / ".gemini").mkdir(parents=True)
    # İkili yok: çağrılsaydı ``unavailable`` dönüp devreyi açardı.
    g = GoogleCliAdapter("g", binary=str(tmp_path / "yok"), models={"fast": "x"}, home=tmp_path)
    b = MockAdapter("b", script=[{"ok": 1}])
    events: list[dict[str, Any]] = []
    pool = ProviderPool(
        {"g": g, "b": b},
        {"g": _cfg(), "b": _cfg()},
        now=Clock(),
        on_event=events.append,
    )
    req = InvokeRequest(prompt="p", workdir=work, mode="read_only", model="")
    r = _run(pool.invoke(_profile("g", "b"), req))
    assert r.ok and r.provider == "b"
    fb = [e for e in events if e["type"] == "pool.fallback"]
    assert len(fb) == 1 and fb[0]["provider"] == "g"
    assert fb[0]["reason"] == "workspace_refusal" and ".gemini" in fb[0]["detail"]
    assert pool.health("g") is None  # devre kaydı yok (closed, geçiş yok)
    assert not any(e["type"].endswith("circuit_opened") for e in events)


def test_refusal_does_not_consume_half_open_probe() -> None:
    clock = Clock()
    a = Refusing("a", script=[_err("unavailable"), {"ok": 1}])
    b = MockAdapter("b")
    pool = _pool({"a": a, "b": b}, clock)
    prof = _profile("a", "b")
    _run(pool.invoke(prof, _req()))
    clock.t += 60
    assert pool.status()["a"].state == "half_open"
    a.refuse = "Gemini reddedildi: .gemini"
    r = _run(pool.invoke(prof, _req()))
    assert r.provider == "b" and len(a.calls) == 1
    st = pool.status()["a"]
    assert st.state == "half_open" and not st.probe_in_flight
    a.refuse = None
    r2 = _run(pool.invoke(prof, _req()))
    assert r2.provider == "a" and len(a.calls) == 2  # deneme hakkı korunmuştu
    assert pool.status()["a"].state == "closed"


def test_refusal_single_candidate_is_unavailable() -> None:
    a = Refusing("a")
    a.refuse = "Gemini reddedildi: .gemini"
    r = _run(_pool({"a": a}).invoke(_profile("a"), _req()))
    assert r.error_kind == "unavailable" and "reddedildi" in r.error_detail
    assert not a.calls


# --- ADR-007 P: gölge kanalı (lane), öncelikli yuva, küresel abonelik ------------------------


class Tagged(MockAdapter):
    """Her çağrıyı (istem, Future) olarak kuyruğa koyar; test elle tamamlar (zamanlayıcısız)."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.pending: list[tuple[str, asyncio.Future[InvokeResult]]] = []

    async def invoke(
        self, req: InvokeRequest, on_event: Callable[[NormalizedEvent], None] | None = None
    ) -> InvokeResult:
        self.calls.append(req)
        fut: asyncio.Future[InvokeResult] = asyncio.get_running_loop().create_future()
        self.pending.append((req.prompt, fut))
        return await fut

    def finish(self, prompt: str, result: InvokeResult | None = None) -> None:
        for i, (p, fut) in enumerate(self.pending):
            if p == prompt:
                self.pending.pop(i)
                fut.set_result(result or _ok(self.name))
                return
        raise AssertionError(f"bekleyen çağrı yok: {prompt}")

    def started(self) -> list[str]:
        return [p for p, _ in self.pending]


def _preq(prompt: str) -> InvokeRequest:
    return _req().model_copy(update={"prompt": prompt})


async def _settle(n: int = 8) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


def test_shadow_lane_waits_behind_primary_and_respects_limit() -> None:
    a = Tagged("a")
    pool = _pool({"a": a}, conc=2)  # type: ignore[dict-item]
    prof = _profile("a")

    async def go() -> None:
        p1 = asyncio.create_task(pool.invoke(prof, _preq("p1")))
        s1 = asyncio.create_task(pool.invoke(prof, _preq("s1"), lane="shadow"))
        await _settle()
        assert a.started() == ["p1", "s1"] and pool.slot_usage("a") == (1, 1)
        s2 = asyncio.create_task(pool.invoke(prof, _preq("s2"), lane="shadow"))
        await _settle()
        p2 = asyncio.create_task(pool.invoke(prof, _preq("p2")))  # gölgeden sonra geldi
        await _settle()
        assert a.started() == ["p1", "s1"]  # yuva dolu; s2 ve p2 bekliyor
        a.finish("s1")
        await _settle()
        assert a.started() == ["p1", "p2"]  # boşalan yuva bekleyen birincile gitti
        a.finish("p1")
        await _settle()
        assert a.started() == ["p2", "s2"]
        a.finish("p2")
        a.finish("s2")
        results = await asyncio.gather(p1, s1, s2, p2)
        assert all(r.ok for r in results)
        assert pool.slot_usage("a") == (0, 0) and pool.status()["a"].active == 0

    _run(go())


def test_shadow_limit_leaves_slot_for_primary() -> None:
    a = Tagged("a")
    pool = _pool({"a": a}, conc=2)  # type: ignore[dict-item]
    prof = _profile("a")

    async def go() -> None:
        s1 = asyncio.create_task(pool.invoke(prof, _preq("s1"), lane="shadow"))
        s2 = asyncio.create_task(pool.invoke(prof, _preq("s2"), lane="shadow"))
        await _settle()
        assert a.started() == ["s1"]  # gölge en çok max_concurrency-1 yuva
        p = asyncio.create_task(pool.invoke(prof, _preq("p")))
        await _settle()
        assert a.started() == ["s1", "p"]  # birincil beklemeden girdi
        for name in ("p", "s1"):
            a.finish(name)
        await _settle()
        a.finish("s2")
        await asyncio.gather(s1, s2, p)
        assert pool.slot_usage("a") == (0, 0)

    _run(go())


def test_shadow_cancel_while_waiting_or_running_no_leak() -> None:
    a = Tagged("a")
    pool = _pool({"a": a}, conc=2)  # type: ignore[dict-item]
    prof = _profile("a")

    async def go() -> None:
        s1 = asyncio.create_task(pool.invoke(prof, _preq("s1"), lane="shadow"))
        s2 = asyncio.create_task(pool.invoke(prof, _preq("s2"), lane="shadow"))
        await _settle()
        s2.cancel()  # yuva bekliyordu
        s1.cancel()  # çağrı sürüyordu (önalım)
        for t in (s1, s2):
            with contextlib.suppress(asyncio.CancelledError):
                await t
        assert pool.slot_usage("a") == (0, 0) and pool.status()["a"].active == 0
        assert a.started() == ["s1"]  # s2 hiç başlamadı

    _run(go())
    assert pool.health("a") is None  # iptal devreye işlenmez


def test_shadow_no_slot_when_max_concurrency_one() -> None:
    a = MockAdapter("a")
    events: list[dict[str, Any]] = []
    pool = _pool({"a": a}, events=events)
    r = _run(pool.invoke(_profile("a"), _req(), lane="shadow"))
    assert r.error_kind == "unavailable" and SHADOW_NO_SLOT in r.error_detail
    assert not a.calls
    assert events[0]["type"] == "pool.skipped" and events[0]["reason"] == SHADOW_NO_SLOT
    assert pool.shadow_block_reason("a") == SHADOW_NO_SLOT
    assert _run(pool.invoke(_profile("a"), _req())).ok  # birincil etkilenmez


def test_shadow_uses_no_fallback_and_quota_opens_circuit() -> None:
    a = MockAdapter("a", script=[_err("quota_limit")])
    b = MockAdapter("b")
    events: list[dict[str, Any]] = []
    pool = _pool({"a": a, "b": b}, events=events, conc=2)
    r = _run(pool.invoke(_profile("a", "b"), _req(), lane="shadow"))
    assert r.error_kind == "quota_limit" and not b.calls
    assert pool.is_open("a")  # gölge kota hatası devreyi normal şekilde açar
    assert any(e["type"] == "quota.circuit_opened" for e in events)


def test_shadow_skips_open_and_half_open_without_consuming_probe() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("unavailable"), {"ok": 1}])
    pool = _pool({"a": a}, clock, conc=2)
    prof = _profile("a")
    _run(pool.invoke(prof, _req()))
    assert pool.is_open("a")
    block = pool.shadow_block_reason("a")
    assert block is not None and block.startswith(SHADOW_CIRCUIT_PRESSURE)
    r = _run(pool.invoke(prof, _req(), lane="shadow"))
    assert r.error_kind == "unavailable" and len(a.calls) == 1
    clock.t += 61
    assert pool.status()["a"].state == "half_open"
    r = _run(pool.invoke(prof, _req(), lane="shadow"))
    assert SHADOW_CIRCUIT_PRESSURE in r.error_detail and len(a.calls) == 1
    assert pool.status()["a"].state == "half_open" and not pool.probe_in_flight("a")
    assert _run(pool.invoke(prof, _req())).ok  # deneme hakkı birincile kaldı
    assert pool.status()["a"].state == "closed" and pool.shadow_block_reason("a") is None


def test_shadow_rechecks_circuit_after_slot_wait() -> None:
    a = Tagged("a")
    pool = _pool({"a": a}, conc=2)  # type: ignore[dict-item]
    prof = _profile("a")

    async def go() -> None:
        s1 = asyncio.create_task(pool.invoke(prof, _preq("s1"), lane="shadow"))
        s2 = asyncio.create_task(pool.invoke(prof, _preq("s2"), lane="shadow"))
        await _settle()
        a.finish("s1", _err("quota_limit"))
        r1, r2 = await asyncio.gather(s1, s2)
        assert r1.error_kind == "quota_limit"
        assert r2.error_kind == "unavailable" and "circuit open" in r2.error_detail
        assert a.started() == []

    _run(go())


def test_shadow_block_reason_unknown_provider() -> None:
    pool = _pool({"a": MockAdapter("a")}, conc=2)
    assert pool.shadow_block_reason("zz") == "provider not defined"
    assert pool.shadow_block_reason("a") is None


def test_subscribe_receives_all_events_and_errors_are_swallowed() -> None:
    a = MockAdapter("a", script=[_err("quota_limit")])
    pool = _pool({"a": a})
    seen: list[str] = []

    def boom(_: dict[str, Any]) -> None:
        raise RuntimeError("abone bozuk")

    pool.subscribe(boom)
    unsub = pool.subscribe(lambda e: seen.append(e["type"]))
    r = _run(pool.invoke(_profile("a"), _req()))
    assert r.error_kind == "quota_limit"  # abone hatası çağrıyı düşürmedi
    assert seen == ["quota.circuit_opened", "pool.fallback"]
    unsub()
    unsub()  # ikinci çağrı zararsız
    pool.reset("a")
    assert seen == ["quota.circuit_opened", "pool.fallback"]


# --- denetim düzeltmeleri: olaylarda lane/from_state/updated_at, gölge yarışları -------------


def test_events_carry_lane_and_shadow_has_no_fallback_event() -> None:
    clock = Clock()
    a = MockAdapter("a", script=[_err("quota_limit")])
    b = MockAdapter("b")
    events: list[dict[str, Any]] = []
    pool = _pool({"a": a, "b": b}, clock, events=events, conc=2)
    r = _run(pool.invoke(_profile("a", "b"), _req(), lane="shadow"))
    assert r.error_kind == "quota_limit" and not b.calls
    assert [e["type"] for e in events] == ["quota.circuit_opened", SHADOW_NO_FALLBACK_EVENT]
    assert all(e["lane"] == "shadow" for e in events)
    opened = events[0]
    assert opened["from_state"] == "closed" and opened["state"] == "open"
    assert opened["updated_at"] == T0.isoformat()
    assert events[1]["reason"] == "quota_limit"
    events.clear()
    assert _run(pool.invoke(_profile("a", "b"), _req())).ok  # birincil: a açık → b
    assert [e["type"] for e in events] == ["pool.skipped"]
    assert events[0]["lane"] == "primary"
    events.clear()
    clock.t += 5
    pool.reset("a")  # çağrı dışı olay: lane alanı yok
    [closed] = events
    assert closed["type"] == "pool.circuit_closed" and "lane" not in closed
    assert closed["from_state"] == "open" and closed["updated_at"] == clock().isoformat()


def test_shadow_workspace_refusal_is_not_reported_as_fallback() -> None:
    a = Refusing("a")
    a.refuse = "yalıtım reddi"
    events: list[dict[str, Any]] = []
    pool = _pool({"a": a, "b": MockAdapter("b")}, events=events, conc=2)
    r = _run(pool.invoke(_profile("a", "b"), _req(), lane="shadow"))
    assert r.error_kind == "unavailable" and not a.calls
    assert [(e["type"], e["reason"], e["lane"]) for e in events] == [
        (SHADOW_NO_FALLBACK_EVENT, "workspace_refusal", "shadow")
    ]


def test_shadow_result_after_circuit_opened_is_stale() -> None:
    """Gölge çağrısı sürerken birincil devreyi açar; gölgenin geç gelen başarısı devreyi
    kapatmaz (deneme değil), geç gelen hatası da yarı açık devrede deneme sayılmaz."""
    clock = Clock()
    a = Tagged("a")
    pool = _pool({"a": a}, clock, conc=3)  # type: ignore[dict-item]
    prof = _profile("a")

    async def go() -> None:
        s1 = asyncio.create_task(pool.invoke(prof, _preq("s1"), lane="shadow"))
        s2 = asyncio.create_task(pool.invoke(prof, _preq("s2"), lane="shadow"))
        p1 = asyncio.create_task(pool.invoke(prof, _preq("p1")))
        await _settle()
        assert sorted(a.started()) == ["p1", "s1", "s2"]
        a.finish("p1", _err("unavailable"))
        assert (await p1).error_kind == "unavailable"
        assert pool.status()["a"].state == "open"
        a.finish("s1")  # açık devrede eski başarı
        assert (await s1).ok
        h = pool.health("a")
        assert h is not None and h.state == "open" and h.consecutive_failures == 1
        clock.t += 61
        assert pool.status()["a"].state == "half_open"
        a.finish("s2", _err("timeout"))  # yarı açıkta eski hata: deneme değil
        assert (await s2).error_kind == "timeout"
        h = pool.health("a")
        assert h is not None and h.state == "half_open" and not pool.probe_in_flight("a")
        assert pool.slot_usage("a") == (0, 0)

    _run(go())


def test_shadow_cancel_and_waiting_primary_resolve_together() -> None:
    """Gölge iptali ile birincilin bitişi aynı adımda: bekleyen birincil yuvayı alır, sızıntı
    yok, gölge sonradan yuva alamaz."""
    a = Tagged("a")
    pool = _pool({"a": a}, conc=2)  # type: ignore[dict-item]
    prof = _profile("a")

    async def go() -> None:
        p1 = asyncio.create_task(pool.invoke(prof, _preq("p1")))
        s1 = asyncio.create_task(pool.invoke(prof, _preq("s1"), lane="shadow"))
        await _settle()
        p2 = asyncio.create_task(pool.invoke(prof, _preq("p2")))
        s2 = asyncio.create_task(pool.invoke(prof, _preq("s2"), lane="shadow"))
        await _settle()
        assert a.started() == ["p1", "s1"] and pool.slot_usage("a") == (1, 1)
        s1.cancel()
        a.finish("p1")
        with contextlib.suppress(asyncio.CancelledError):
            await s1
        assert (await p1).ok
        await _settle()
        live = [p for p, fut in a.pending if not fut.done()]  # iptal edilen s1 hariç
        assert live == ["p2", "s2"]  # önce birincil, sonra gölge (limit 1)
        assert pool.slot_usage("a") == (1, 1)
        a.finish("p2")
        a.finish("s2")
        await asyncio.gather(p2, s2)
        assert pool.slot_usage("a") == (0, 0) and pool.status()["a"].active == 0

    _run(go())
