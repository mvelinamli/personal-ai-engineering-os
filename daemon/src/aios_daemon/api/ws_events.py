"""Küresel olay akışı: `GET /ws/events?after_seq=N&token=T&types=a,b` (ADR-003 §8).

Masaüstü bildirimleri için tüm koşuların olaylarını tek bağlantıdan akıtır.

Protokol:
* El sıkışma reddi (accept'ten ÖNCE `websocket.close(1008)`; uvicorn bunu **HTTP 403** ile
  yanıtlar, tarayıcı/WKWebView istemcisi 1008 değil **1006** görür):
  - kimlik/Host/Origin reddi (`LocalGuardMiddleware`);
  - geçersiz `after_seq` (negatif / sayı değil; FastAPI sorgu doğrulaması, uç gövdesi çalışmaz).
  Starlette `TestClient` bu durumu `WebSocketDisconnect(code=1008)` olarak gösterir; gerçek
  sunucuda 403'tür (ADR-003 §8).
* Accept SONRASI kapanış (istemci kodu gerçekten görür): bilinmeyen/boş `types` → 1008,
  daemon hazır değil → 1011, kuyruk taşması → 1013.
* `after_seq` YOKSA: ilk mesaj `StreamHello{"type":"hello","last_seq":M}` (M = o anki en büyük
  küresel `seq_id`), ardından yalnız `seq_id > M` olan yeni olaylar akar (geçmiş gönderilmez).
* `after_seq` VARSA: önce `seq_id > after_seq` geçmişi (`HISTORY_PAGE` olayluk sayfalarla), sonra
  canlı olaylar; hello gönderilmez.
* `types=a,b` verilirse yalnız bu `event_type`'lar gönderilir (geçmiş dahil); bilinmeyen ya da
  boş tür → kabul edilip 1008 (`unknown_event_type`) ile kapatılır.
* `/ws/runs` ile aynı kurallar ve aynı uygulama (`ws.stream_events`): boşluk/tekrar yok
  (abonelik → başlangıç noktası → kuyruk; `seq_id <= son` atılır), boşta `StreamPing`, kuyruk
  taşarsa 1013, daemon hazır değilse 1011. Ping'teki `last_seq` son GÖNDERİLEN olaydır (süzülen
  türler ilerletmez; yeniden bağlanırken `after_seq=last_seq` güvenlidir).
"""

from typing import Annotated, get_args

from fastapi import APIRouter, Query, WebSocket

from aios_daemon.api.deps import DaemonState
from aios_daemon.api.ws import CLOSE_INTERNAL, stream_events
from aios_daemon.contracts.events import OSEvent

router = APIRouter()

QUEUE_MAX = 1000
PING_INTERVAL = 20.0
HISTORY_PAGE = 500

CLOSE_POLICY = 1008

KNOWN_EVENT_TYPES: frozenset[str] = frozenset(
    get_args(OSEvent.model_fields["event_type"].annotation)
)


def parse_types(raw: str | None) -> frozenset[str] | None:
    """`a,b` → tür kümesi; None → süzgeç yok. Bilinmeyen/boş öğe → ValueError."""
    if raw is None:
        return None
    items = [t.strip() for t in raw.split(",")]
    unknown = sorted({t for t in items if t not in KNOWN_EVENT_TYPES})
    if unknown:
        raise ValueError(f"bilinmeyen olay türü: {', '.join(repr(t) for t in unknown)}")
    return frozenset(items)


@router.websocket("/ws/events")
async def all_events(
    ws: WebSocket,
    after_seq: Annotated[int | None, Query(ge=0)] = None,
    types: Annotated[str | None, Query()] = None,
) -> None:
    state: DaemonState | None = getattr(ws.app.state, "aios", None)
    await ws.accept()
    if state is None:
        await ws.close(CLOSE_INTERNAL, "daemon hazır değil")
        return
    try:
        wanted = parse_types(types)
    except ValueError:
        await ws.close(CLOSE_POLICY, "unknown_event_type")
        return
    store = state.run_store

    def accept(event: OSEvent) -> bool:
        return wanted is None or event.event_type in wanted

    def history(seq: int) -> list[OSEvent]:
        return store.events_since_all(seq, wanted, HISTORY_PAGE)

    await stream_events(
        ws,
        state.hub,
        accept=accept,
        after_seq=after_seq,
        history=history,
        latest_seq=store.latest_seq,
        page_size=HISTORY_PAGE,
        queue_max=QUEUE_MAX,
        ping_interval=PING_INTERVAL,
    )
