"""PrioritySemaphore (ADR-007 D3.4): zamanlayıcısız, deterministik testler.

Bekleme noktaları yalnız ``asyncio.sleep(0)`` ile olay döngüsüne sıra verilerek ilerletilir;
duvar saatine bağlı bekleme yoktur.
"""

import asyncio
import contextlib
from collections.abc import Awaitable

import pytest

from aios_daemon.drivers.priority import PRIMARY, SHADOW, Priority, PrioritySemaphore


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


async def _settle(n: int = 5) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


def _grab(sem: PrioritySemaphore, p: Priority, order: list[str], tag: str) -> asyncio.Task[None]:
    async def go() -> None:
        await sem.acquire(p)
        order.append(tag)

    return asyncio.create_task(go())


def test_validation_and_defaults() -> None:
    with pytest.raises(ValueError):
        PrioritySemaphore(0)
    with pytest.raises(ValueError):
        PrioritySemaphore(2, shadow_limit=2)
    with pytest.raises(ValueError):
        PrioritySemaphore(2, shadow_limit=-1)
    s = PrioritySemaphore(3)
    assert s.capacity == 3 and s.shadow_limit == 2
    assert s.admits(PRIMARY) and s.admits(SHADOW)
    one = PrioritySemaphore(1)
    assert one.shadow_limit == 0 and not one.admits(SHADOW) and one.admits(PRIMARY)


def test_capacity_one_shadow_never_acquires() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(1)
        with pytest.raises(ValueError):
            await sem.acquire(SHADOW)
        assert sem.in_use() == 0 and sem.waiting() == 0

    _run(go())


def test_release_without_hold_raises() -> None:
    sem = PrioritySemaphore(2)
    with pytest.raises(ValueError):
        sem.release(PRIMARY)
    with pytest.raises(ValueError):
        sem.release(SHADOW)


def test_primary_fifo_and_fast_path() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(1)
        await sem.acquire(PRIMARY)  # hızlı yol
        order: list[str] = []
        tasks = [_grab(sem, PRIMARY, order, f"p{i}") for i in range(3)]
        await _settle()
        assert sem.waiting(PRIMARY) == 3 and order == []
        for _ in range(3):
            sem.release(PRIMARY)
            await _settle()
        assert order == ["p0", "p1", "p2"]
        await asyncio.gather(*tasks)
        sem.release(PRIMARY)
        assert sem.in_use() == 0

    _run(go())


def test_waiting_primary_overtakes_earlier_shadow() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(2)
        await sem.acquire(PRIMARY)
        await sem.acquire(PRIMARY)
        order: list[str] = []
        s = _grab(sem, SHADOW, order, "s")
        await _settle()
        p = _grab(sem, PRIMARY, order, "p")  # gölgeden SONRA geldi
        await _settle()
        assert sem.waiting(SHADOW) == 1 and sem.waiting(PRIMARY) == 1
        sem.release(PRIMARY)
        await _settle()
        assert order == ["p"]  # bekleyen birincil varken gölge alamadı
        sem.release(PRIMARY)
        await _settle()
        assert order == ["p", "s"]
        await asyncio.gather(s, p)
        assert sem.in_use(PRIMARY) == 1 and sem.in_use(SHADOW) == 1

    _run(go())


def test_released_slot_goes_to_waiting_primary_not_new_shadow() -> None:
    async def go() -> None:
        # Bırakılan yuva aynı adımda bekleyen birincile devredilir; yeni gölge araya giremez.
        sem = PrioritySemaphore(3)
        for _ in range(3):
            await sem.acquire(PRIMARY)
        order: list[str] = []
        p = _grab(sem, PRIMARY, order, "p")
        await _settle()
        # Yuva bırakılır ama devir aynı adımda bekleyen birincile gider; gölge araya giremez.
        sem.release(PRIMARY)
        s = _grab(sem, SHADOW, order, "s")
        await _settle()
        assert order == ["p"] and sem.waiting(SHADOW) == 1
        sem.release(PRIMARY)
        await _settle()
        assert order == ["p", "s"]
        await asyncio.gather(p, s)

    _run(go())


def test_shadow_limited_to_capacity_minus_one() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(3)
        await sem.acquire(SHADOW)
        await sem.acquire(SHADOW)
        order: list[str] = []
        s3 = _grab(sem, SHADOW, order, "s3")
        await _settle()
        assert order == [] and sem.in_use() == 2  # bir yuva boş ama gölge sınırı dolu
        await sem.acquire(PRIMARY)  # birincil boş yuvayı hemen alır
        assert sem.in_use(PRIMARY) == 1
        sem.release(PRIMARY)
        await _settle()
        assert order == []  # boşalan yuva gölgeye gitmez (sınır)
        sem.release(SHADOW)
        await _settle()
        assert order == ["s3"]
        await s3
        assert sem.in_use(SHADOW) == 2 and sem.in_use(PRIMARY) == 0

    _run(go())


def test_explicit_shadow_limit_zero_with_capacity() -> None:
    sem = PrioritySemaphore(4, shadow_limit=0)
    assert not sem.admits(SHADOW)


def test_cancel_waiting_primary_unblocks_shadow() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(2)
        await sem.acquire(PRIMARY)
        await sem.acquire(PRIMARY)
        order: list[str] = []
        p = _grab(sem, PRIMARY, order, "p")
        s = _grab(sem, SHADOW, order, "s")
        await _settle()
        p.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await p
        assert sem.waiting(PRIMARY) == 0 and sem.waiting(SHADOW) == 1
        sem.release(PRIMARY)
        await _settle()
        assert order == ["s"]
        await s
        assert sem.in_use(PRIMARY) == 1 and sem.in_use(SHADOW) == 1

    _run(go())


def test_cancel_after_grant_returns_slot() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(1)
        await sem.acquire(PRIMARY)
        order: list[str] = []
        a = _grab(sem, PRIMARY, order, "a")
        b = _grab(sem, PRIMARY, order, "b")
        await _settle()
        sem.release(PRIMARY)  # yuva a'ya devredildi; a henüz uyanmadı
        assert sem.in_use(PRIMARY) == 1 and sem.waiting() == 1
        a.cancel()  # devirden sonra iptal
        with pytest.raises(asyncio.CancelledError):
            await a
        await _settle()
        assert order == ["b"]  # a'nın yuvası geri verildi ve b'ye geçti (sızıntı yok)
        await b
        sem.release(PRIMARY)
        assert sem.in_use() == 0 and sem.waiting() == 0

    _run(go())


def test_slot_context_releases_on_error_and_cancel() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(2)
        with pytest.raises(RuntimeError):
            async with sem.slot(SHADOW):
                assert sem.in_use(SHADOW) == 1
                raise RuntimeError("x")
        assert sem.in_use() == 0

        gate = asyncio.Event()
        entered = asyncio.Event()

        async def hold() -> None:
            async with sem.slot(PRIMARY):
                entered.set()
                await gate.wait()

        t = asyncio.create_task(hold())
        await entered.wait()
        assert sem.in_use(PRIMARY) == 1
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t
        assert sem.in_use() == 0

    _run(go())


def test_mixed_cancellations_leave_no_leak() -> None:
    async def go() -> None:
        sem = PrioritySemaphore(3)
        gate = asyncio.Event()
        max_seen = {"all": 0, "shadow": 0}

        async def worker(p: Priority) -> None:
            async with sem.slot(p):
                max_seen["all"] = max(max_seen["all"], sem.in_use())
                max_seen["shadow"] = max(max_seen["shadow"], sem.in_use(SHADOW))
                await gate.wait()

        prios: list[Priority] = [SHADOW if i % 3 else PRIMARY for i in range(30)]
        tasks = [asyncio.create_task(worker(p)) for p in prios]
        await _settle()
        for t in tasks[::4]:
            t.cancel()
        await _settle()
        gate.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        assert sem.in_use() == 0 and sem.waiting() == 0
        assert max_seen["all"] <= 3 and max_seen["shadow"] <= 2

    _run(go())
