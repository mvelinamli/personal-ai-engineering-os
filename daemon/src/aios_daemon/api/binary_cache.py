"""`binary_found` önbelleği (ADR-006 D9): CLI sürücülerinin `health_check()` sonucu.

`health_check()` her çağrıda bir alt süreç (`{binary} --version`; gemini/codex için node
açılışı, en çok 10–15 s zaman aşımı) başlatır. UI üst çubuğu 30 s'de bir yokladığı için her
`GET /api/providers/health`'te CLI çalıştırmak pahalıdır ve isteği bloklar. Karar:

- **Açılışta bir kez**, arka planda (açılışı bloklamaz) tüm denetimler paralel koşar.
- İlk GET bu ilk tur bitmemişse onu bekler (sonuç `None` değil, gerçek değer döner).
- Sonuç **en çok `ttl_sec` (5 dk)** eskiyse GET eski değeri hemen döner ve arka planda tek bir
  yenileme başlatır (aynı anda en çok bir tur; tembel ve periyodik, ayrı zamanlayıcı yok).
- Denetim istisnası (zaman aşımı dahil) `False` sayılır; önbellek hiçbir zaman istisna yükseltmez.

Saat monotoniktir (`time.monotonic`; TTL duvar saati sıçramasından etkilenmez); testlerde enjekte
edilir.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Mapping

from aios_daemon.drivers.registry import HealthCheck

BINARY_CHECK_TTL_SEC = 300.0

log = logging.getLogger(__name__)


class BinaryCache:
    def __init__(
        self,
        checks: Mapping[str, HealthCheck],
        *,
        ttl_sec: float = BINARY_CHECK_TTL_SEC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._checks = dict(checks)
        self._ttl = ttl_sec
        self._clock = clock
        self._values: dict[str, bool] = {}
        self._checked_at: float | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def providers(self) -> frozenset[str]:
        """Denetlenen (CLI sürücülü) sağlayıcılar; diğerlerinde `binary_found` None'dır."""
        return frozenset(self._checks)

    def start(self) -> None:
        """Açılış turunu arka planda başlatır (çalışan olay döngüsü gerekir)."""
        self._ensure_refresh()

    async def snapshot(self) -> dict[str, bool]:
        """CLI sağlayıcısı → ikili bulundu mu. İlk tur bitmediyse bekler; eskiyse arka planda
        yeniler ve eski değeri döner."""
        if not self._checks:
            return {}
        if self._checked_at is None:
            task = self._ensure_refresh()
            # İstek iptal edilse de tur sürer (shield); istisna zaten _refresh içinde yutulur.
            await asyncio.shield(task)
        elif self._clock() - self._checked_at >= self._ttl:
            self._ensure_refresh()
        return dict(self._values)

    async def aclose(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def _ensure_refresh(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._refresh(), name="aios-binary-check")
        return self._task

    async def _refresh(self) -> None:
        names = sorted(self._checks)
        results = await asyncio.gather(*(self._one(n) for n in names))
        self._values = dict(zip(names, results, strict=True))
        self._checked_at = self._clock()

    async def _one(self, name: str) -> bool:
        try:
            return bool(await self._checks[name]())
        except Exception as exc:  # zaman aşımı / beklenmeyen hata → bulunamadı say
            log.warning("sağlayıcı %s: ikili denetimi başarısız: %s", name, exc)
            return False
