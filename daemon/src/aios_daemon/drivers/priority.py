"""PrioritySemaphore: birincil öncelikli, gölge kotalı sayaçlı semafor (ADR-007 D3.4).

Kurallar:
- ``priority=PRIMARY`` (0) birincil, ``priority=SHADOW`` (1) gölge kanalıdır.
- Bekleyenler ``(öncelik, geliş sırası)`` ile sıralanır: birincil kendi içinde FIFO'dur ve her
  zaman bekleyen gölgelerin önüne geçer.
- Bekleyen bir birincil varken gölge yuva **alamaz** (hızlı yol da dahil).
- Gölge aynı anda en çok ``shadow_limit`` yuva tutar (varsayılan ``capacity - 1``;
  ``capacity=1`` ⇒ 0: gölge bu semaforu hiç kullanamaz, ``acquire`` ``ValueError`` yükseltir).
- İptal güvenliği: bekleyen iptal edilirse kuyruktan çıkar; yuva kendisine devredildikten sonra
  iptal gelirse yuva geri bırakılır (sızıntı yok) ve sıradaki bekleyen uyandırılır.
- **Kullanım sözleşmesi:** yuva yalnız ``async with sem.slot(p):`` ile alınmalıdır. Çıplak
  ``acquire``/``release`` sahiplik jetonu taşımaz: ``release(p)`` yalnız ``p`` kanalının sayacını
  düşürür, çağıranın gerçekten o kanalda yuva tuttuğunu doğrulayamaz (yanlış kanalla bırakma ya da
  çift bırakma başka bir çağrının yuvasını "çalar"; sayaç sıfırın altına inmez ama kanal sınırı —
  gölge ``shadow_limit`` — bozulabilir). ``slot()`` edinme ile bırakmayı aynı ``p`` ile eşler.

Saf asyncio; saat, I/O, rastgelelik yok.
"""

import asyncio
import contextlib
import itertools
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Final, Literal

Priority = Literal[0, 1]
PRIMARY: Final[Priority] = 0
SHADOW: Final[Priority] = 1


@dataclass(order=True)
class _Waiter:
    priority: int
    seq: int
    fut: asyncio.Future[None] = field(compare=False)


class PrioritySemaphore:
    def __init__(self, capacity: int, *, shadow_limit: int | None = None) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        limit = capacity - 1 if shadow_limit is None else shadow_limit
        if not 0 <= limit <= capacity - 1:
            raise ValueError("shadow_limit must be in the range 0..capacity-1")
        self._capacity = capacity
        self._shadow_limit = limit
        self._in_use: dict[int, int] = {PRIMARY: 0, SHADOW: 0}
        self._waiters: list[_Waiter] = []  # sıralı: (öncelik, seq)
        self._seq = itertools.count()

    # --- sorgular -----------------------------------------------------------------------------

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def shadow_limit(self) -> int:
        return self._shadow_limit

    def in_use(self, priority: Priority | None = None) -> int:
        """Tutulan yuva sayısı (``priority`` verilirse yalnız o kanal)."""
        if priority is None:
            return self._in_use[PRIMARY] + self._in_use[SHADOW]
        return self._in_use[priority]

    def waiting(self, priority: Priority | None = None) -> int:
        """Bekleyen sayısı (``priority`` verilirse yalnız o kanal)."""
        if priority is None:
            return len(self._waiters)
        return sum(1 for w in self._waiters if w.priority == priority)

    def admits(self, priority: Priority) -> bool:
        """Bu kanal semaforu hiç kullanabilir mi (gölge: ``shadow_limit > 0``)."""
        return priority == PRIMARY or self._shadow_limit > 0

    # --- iç kurallar --------------------------------------------------------------------------

    def _slot_free(self, priority: int) -> bool:
        if self.in_use() >= self._capacity:
            return False
        return priority == PRIMARY or self._in_use[SHADOW] < self._shadow_limit

    def _take(self, priority: int) -> None:
        self._in_use[priority] += 1

    def _wake(self) -> None:
        """Baştaki bekleyenlere sırayla yuva devreder. Baş bekleyen yuva alamıyorsa durur:
        birincil başta ise kapasite doludur; gölge başta ise geri kalan herkes gölgedir ve
        aynı sınıra takılır."""
        while self._waiters:
            head = self._waiters[0]
            if head.fut.done():  # iptal edilmiş (kendisi de çıkaracak; burada temizlenir)
                self._waiters.pop(0)
                continue
            if not self._slot_free(head.priority):
                return
            self._waiters.pop(0)
            self._take(head.priority)
            head.fut.set_result(None)

    # --- edinme / bırakma ---------------------------------------------------------------------

    async def acquire(self, priority: Priority = PRIMARY) -> None:
        """Düşük düzey edinme; doğrudan kullanmayın — ``slot()`` (modül belgesi: sözleşme)."""
        if priority not in (PRIMARY, SHADOW):
            raise ValueError(f"unknown priority: {priority!r}")
        if not self.admits(priority):
            raise ValueError("shadow cannot use this semaphore (shadow_limit=0)")
        # Hızlı yol: önünde (aynı ya da daha yüksek öncelikli) bekleyen yoksa ve yuva boşsa.
        ahead = any(w.priority <= priority and not w.fut.done() for w in self._waiters)
        if not ahead and self._slot_free(priority):
            self._take(priority)
            return
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        waiter = _Waiter(priority, next(self._seq), fut)
        # Sıralı ekle (bisect yerine düz tarama: bekleyen sayısı küçüktür).
        idx = next((i for i, w in enumerate(self._waiters) if waiter < w), len(self._waiters))
        self._waiters.insert(idx, waiter)
        try:
            await fut
        except asyncio.CancelledError:
            if fut.done() and not fut.cancelled():
                # Yuva devredildikten sonra iptal: yuvayı geri ver (sızıntı yok).
                self.release(priority)
            else:
                with contextlib.suppress(ValueError):
                    self._waiters.remove(waiter)
                # Bekleyen birincilin çıkması gölgelerin önünü açabilir.
                self._wake()
            raise

    def release(self, priority: Priority = PRIMARY) -> None:
        """Düşük düzey bırakma; yalnız ``slot()`` (ve ``acquire``'ın iptal yolu) çağırır.
        Aynı ``priority`` ile ve edinme başına tam bir kez çağrılmalıdır."""
        if self._in_use[priority] <= 0:
            raise ValueError(f"cannot release a slot that is not held (priority {priority})")
        self._in_use[priority] -= 1
        self._wake()

    @contextlib.asynccontextmanager
    async def slot(self, priority: Priority = PRIMARY) -> AsyncGenerator[None]:
        """``async with sem.slot(p):`` — çıkışta (iptal/hata dahil) yuva bırakılır."""
        await self.acquire(priority)
        try:
            yield
        finally:
            self.release(priority)
