"""Devre olaylarının lab.db'ye olay döngüsünü BLOKLAMADAN yazılması (ADR-007 D7).

`CircuitEventRecorder` olayı (hafif, bellek içi durum izleme) senkron çevirir; sqlite yazımı ise
tek bir arka plan iş parçacığında, `queue.SimpleQueue` üzerinden yapılır. Böylece havuz olay
döngüsünde yayın yaparken `LabStore` kilidi (uzun okumalar) beklenmez. Kuyruk iş parçacığı
güvenlidir: abone hangi iş parçacığından çağrılırsa çağrılsın çalışır. Kapanışta `aclose()`
kuyruktakileri boşaltır ve iş parçacığını bekler (`asyncio.to_thread`). Yazma hatası havuzu
etkilemez (günlüğe yazılır).
"""

import asyncio
import logging
import queue
import threading
from typing import Any

from aios_daemon.contracts.lab import CircuitEvent
from aios_daemon.core.orchestrator import CircuitEventRecorder
from aios_daemon.lab.store import LabStore

logger = logging.getLogger(__name__)

_STOP = object()


class QueuedCircuitRecorder:
    def __init__(self, recorder: CircuitEventRecorder, store: LabStore) -> None:
        self._recorder = recorder
        self._store = store
        self._queue: queue.SimpleQueue[object] = queue.SimpleQueue()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="circuit-event-writer", daemon=True)
        self._thread.start()

    def __call__(self, event: dict[str, Any]) -> None:
        try:
            rec = self._recorder.to_event(event)
        except Exception as exc:
            logger.warning("circuit_events çevrilemedi: %s", exc)
            return
        if rec is None:
            return
        if self._closed:
            logger.warning("circuit_events kuyruğu kapalı; olay atıldı (%s)", rec.provider)
            return
        self._queue.put(rec)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is _STOP:
                return
            if isinstance(item, threading.Event):  # flush bariyeri
                item.set()
                continue
            assert isinstance(item, CircuitEvent)
            try:
                self._store.record_circuit_event(item)
            except Exception as exc:
                logger.warning("circuit_events yazılamadı: %s", exc)

    def flush_blocking(self, timeout: float = 5.0) -> bool:
        """Kuyruktaki her şey yazılana dek bekler (testler/kapanış); iş parçacığından çağrılır."""
        barrier = threading.Event()
        self._queue.put(barrier)
        return barrier.wait(timeout)

    async def aclose(self) -> None:
        """Yeni olayı reddeder, kuyruğu boşaltır, yazıcı iş parçacığını bekler."""
        if self._closed:
            return
        self._closed = True
        self._queue.put(_STOP)
        await asyncio.to_thread(self._thread.join)
