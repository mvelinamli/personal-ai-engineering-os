"""Koşu olay akışı: `GET /ws/runs/{run_id}?after_seq=N&token=...` (ARCHITECTURE.md §7).

Protokol:
* Kimlik/Host/Origin denetimi `LocalGuardMiddleware`'dedir (red → accept'ten önce kapatma: gerçek
  sunucuda el sıkışma HTTP 403, istemci 1006 görür; geçersiz `after_seq` de aynı yolla reddedilir).
* Bilinmeyen koşu → kabul edilip 4404 ile kapatılır (tarayıcı kodu görebilsin diye).
* Her mesaj bir `OSEvent` JSON'udur (`model_dump(mode="json")`), `seq_id` kesin artan sırada,
  yalnız bu koşunun olayları; `seq_id > after_seq` olanların tümü boşluksuz ve tekrarsız gelir.
  `seq_id` koşular arası küresel bir sayaçtır: koşu içinde artan ama ardışık olmayabilir.
* Boşta kalınca her `PING_INTERVAL` saniyede `{"type": "ping", "last_seq": N}` gönderilir;
  `event_type` alanı olmayan mesajlar olay değildir, istemci yok sayar.
* İstemci geride kalır ve canlı kuyruk (`QUEUE_MAX`) taşarsa bağlantı 1013 ile kapanır: istemci
  son aldığı `seq_id` ile `after_seq` vererek yeniden bağlanır; olaylar runs.db'de olduğu için kayıp
  yoktur.
* Koşu terminal duruma geçse de bağlantı açık kalır; kapatmak istemcinin işidir.

Boşluksuzluk: önce canlı abonelik açılır, sonra `events_since(after_seq)` ile geçmiş gönderilir,
sonra kuyruk tüketilir; son gönderilen `seq_id`'den küçük/eşit olaylar atılır.
"""

import asyncio
import contextlib
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Query, WebSocket
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api.deps import DaemonState
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.contracts.events import OSEvent, StreamHello, StreamPing

router = APIRouter()

QUEUE_MAX = 1000
PING_INTERVAL = 20.0

CLOSE_UNKNOWN_RUN = 4404
CLOSE_TRY_AGAIN_LATER = 1013
CLOSE_INTERNAL = 1011

EventFilter = Callable[[OSEvent], bool]


class _LiveFeed:
    """Hub dinleyicisi → sınırlı asyncio kuyruğu. Dinleyici her iş parçacığından çağrılabilir.

    Yalnız `accept(event)` doğru olan olaylar kuyruğa girer (süzülen olay taşmaya sayılmaz).
    """

    def __init__(self, accept: EventFilter, loop: asyncio.AbstractEventLoop, maxsize: int) -> None:
        self.accept = accept
        self.loop = loop
        self.queue: asyncio.Queue[OSEvent] = asyncio.Queue(maxsize=maxsize)
        self.overflowed = False

    def _push(self, event: OSEvent) -> None:
        if self.overflowed:
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.overflowed = True

    def __call__(self, event: OSEvent) -> None:
        if not self.accept(event):
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self._push(event)
        else:
            self.loop.call_soon_threadsafe(self._push, event)


async def _drain_client(ws: WebSocket) -> None:
    """İstemci mesajlarını yok sayar; bağlantı kapanınca döner."""
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return


async def stream_events(
    ws: WebSocket,
    hub: OrchestratorHub,
    *,
    accept: EventFilter,
    after_seq: int | None,
    history: Callable[[int], list[OSEvent]],
    latest_seq: Callable[[], int] | None = None,
    page_size: int | None = None,
    queue_max: int,
    ping_interval: float,
) -> None:
    """Kabul edilmiş `ws` üzerinden geçmiş + canlı olay akışı (`/ws/runs` ve `/ws/events`).

    Yarışsızlık: önce canlı abonelik açılır, SONRA başlangıç noktası belirlenir:
    * `after_seq` verildiyse `history(son)` ile geçmiş gönderilir (`page_size` verilirse sayfa
      sayfa, dönen parti `page_size`'tan kısa olana dek);
    * verilmediyse `latest_seq()` okunur ve `StreamHello` gönderilir (geçmiş yok).
    Ardından kuyruk tüketilir; `seq_id <= son gönderilen` olaylar atılır. Abonelik sorgudan önce
    açıldığı için sorgudan sonra yazılan her olay kuyruktadır (boşluk yok), sorguda görünen ama
    geç yayınlanan olay da atılır (tekrar yok). Kuyruk taşarsa 1013.
    """
    feed = _LiveFeed(accept, asyncio.get_running_loop(), queue_max)
    unsubscribe = hub.subscribe(feed)
    receiver: asyncio.Task[None] | None = None
    try:
        receiver = asyncio.create_task(_drain_client(ws))
        if after_seq is None:
            if latest_seq is None:
                raise ValueError("after_seq yoksa latest_seq gerekli")
            last = await asyncio.to_thread(latest_seq)
            await ws.send_json(StreamHello(last_seq=last).model_dump(mode="json"))
        else:
            last = after_seq
            while True:
                batch = await asyncio.to_thread(history, last)
                for event in batch:
                    if receiver.done():
                        return
                    if event.seq_id > last:
                        await ws.send_json(event.model_dump(mode="json"))
                        last = event.seq_id
                if page_size is None or len(batch) < page_size:
                    break
        while True:
            if feed.overflowed:
                await ws.close(
                    CLOSE_TRY_AGAIN_LATER, "geride kalındı; after_seq ile yeniden bağlan"
                )
                return
            getter = asyncio.create_task(feed.queue.get())
            done, _ = await asyncio.wait(
                {getter, receiver}, timeout=ping_interval, return_when=asyncio.FIRST_COMPLETED
            )
            if getter not in done:
                getter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await getter
                if receiver in done:
                    return
                await ws.send_json(StreamPing(last_seq=last).model_dump(mode="json"))
                continue
            event = getter.result()
            if event.seq_id > last:
                await ws.send_json(event.model_dump(mode="json"))
                last = event.seq_id
    except (WebSocketDisconnect, RuntimeError, OSError):
        return  # istemci gitti / gönderim başarısız
    finally:
        unsubscribe()
        if receiver is not None and not receiver.done():
            receiver.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await receiver


@router.websocket("/ws/runs/{run_id}")
async def run_events(
    ws: WebSocket,
    run_id: str,
    after_seq: Annotated[int, Query(ge=0)] = 0,
) -> None:
    state: DaemonState | None = getattr(ws.app.state, "aios", None)
    await ws.accept()
    if state is None:
        await ws.close(CLOSE_INTERNAL, "daemon hazır değil")
        return
    store = state.run_store
    if store.load_run(run_id) is None and store.project_of_run(run_id) is None:
        await ws.close(CLOSE_UNKNOWN_RUN, "unknown_run")
        return

    await stream_events(
        ws,
        state.hub,
        accept=lambda e: e.run_id == run_id,
        after_seq=after_seq,
        history=lambda seq: store.events_since(run_id, seq),
        queue_max=QUEUE_MAX,
        ping_interval=PING_INTERVAL,
    )
