"""Oturum olay akışı: `GET /ws/sessions/{session_id}?since_seq=N&token=...` (ADR-008 D10).

Protokol:
* Kimlik/Host/Origin denetimi `LocalGuardMiddleware`'dedir (red → accept'ten önce kapatma;
  gerçek sunucuda el sıkışma HTTP 403).
* Geçersiz `since_seq`/`after_seq` (negatif, sayı değil ya da `MAX_SEQ`'i aşan) guard'ta DEĞİL,
  FastAPI `Query(ge=0, le=MAX_SEQ)` doğrulamasında reddedilir: WS 1008 ile kapanır.
* Bilinmeyen oturum → kabul edilip 4404 ile kapatılır; daemon hazır değil ya da beklenmeyen
  istisna → 1011 (günlüğe yalnız istisna türü yazılır; gövde/içerik yazılmaz).
* Her mesaj bir `SessionEvent` JSON'udur (`model_dump(mode="json")`). KALICI olaylarda `seq` oturum
  başına artandır; `message_delta`'da `seq` null'dır (kalıcı değil).
* `since_seq` VARSA: `seq > since_seq` kalıcı olaylar boşluksuz/tekrarsız oynatılır, ardından
  (uçuşta tur varsa) turun delta halkası ve canlı olaylar gelir. `since_seq` YOKSA: ilk mesaj
  `SessionHello{"type":"hello","last_seq":M}`, ardından yalnız yeni olaylar (+ uçuştaki turun
  delta halkası) akar. İstemci bağlanınca önce `GET .../snapshot` okumalı ve
  `since_seq=snapshot.last_seq` ile bağlanmalıdır; delta'lar `in_flight.offset` ile tekrarsızlanır.
* Boşta her `PING_INTERVAL` saniyede `{"type":"ping","last_seq":N}` gelir; `event_type`/`type`
  "session.*" olmayan mesajlar olay değildir.
* Yavaş istemci (servis abonelik arabelleği taşar) → 1013; kalıcı olaylar sonra `since_seq` ile
  yeniden bağlanarak kayıpsız alınır, tur etkilenmez.
* Oturum silinince 4404 (`session_deleted`); daemon kapanırken 1001 (`shutting_down`).
"""

import asyncio
import contextlib
import logging
from typing import Annotated

from fastapi import APIRouter, Query, WebSocket
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api.deps import DaemonState
from aios_daemon.contracts.limits import INT_MAX
from aios_daemon.contracts.session import SessionEvent, SessionHello, SessionPing
from aios_daemon.session.service import (
    SessionError,
    SessionService,
    Subscription,
    SubscriptionOverflowError,
)

router = APIRouter()
log = logging.getLogger(__name__)

PING_INTERVAL = 20.0

CLOSE_GOING_AWAY = 1001
MAX_SEQ = INT_MAX
CLOSE_INTERNAL = 1011
CLOSE_TRY_AGAIN_LATER = 1013
CLOSE_UNKNOWN_SESSION = 4404


async def _drain_client(ws: WebSocket) -> None:
    """İstemci mesajlarını yok sayar; bağlantı kapanınca döner."""
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return


async def _next_event(sub: Subscription) -> SessionEvent | None:
    """Sıradaki olay; abonelik bittiyse (oturum silindi / kapanış) ``None``."""
    try:
        return await sub.__anext__()
    except StopAsyncIteration:
        return None


async def _close_internal(ws: WebSocket, exc: BaseException) -> None:
    """Beklenmeyen istisna: gövdesiz günlük (yalnız tür; içerik sızmaz) + 1011 ile kapanış."""
    log.error("oturum WS beklenmeyen hata: %s", type(exc).__name__)
    with contextlib.suppress(Exception):
        await ws.close(CLOSE_INTERNAL, "internal_error")


def _session_exists(svc: SessionService, session_id: str) -> bool:
    try:
        svc.get_session(session_id)
    except SessionError:
        return False
    return True


@router.websocket("/ws/sessions/{session_id}")
async def session_events(
    ws: WebSocket,
    session_id: str,
    since_seq: Annotated[int | None, Query(ge=0, le=MAX_SEQ)] = None,
    after_seq: Annotated[int | None, Query(ge=0, le=MAX_SEQ)] = None,
) -> None:
    """`after_seq`, `since_seq` takma adıdır (ADR-008 D10 metni); ikisi de varsa `since_seq`."""
    state: DaemonState | None = getattr(ws.app.state, "aios", None)
    await ws.accept()
    if state is None:
        await ws.close(CLOSE_INTERNAL, "daemon hazır değil")
        return
    svc = state.sessions
    since = since_seq if since_seq is not None else after_seq
    hello: SessionHello | None = None
    try:
        if since is None:
            # Senkron: last_seq okuma ile abonelik arasında await yok → olay kaçmaz/tekrarlanmaz.
            last = svc.store.last_seq(session_id)
            hello = SessionHello(last_seq=last)
            sub = svc.subscribe(session_id, last)
        else:
            last = since
            sub = svc.subscribe(session_id, since)
    except SessionError as exc:
        if exc.status == 404:
            await ws.close(CLOSE_UNKNOWN_SESSION, "unknown_session")
        else:
            await ws.close(CLOSE_INTERNAL, exc.code)
        return
    except Exception as exc:
        await _close_internal(ws, exc)
        return

    receiver = asyncio.create_task(_drain_client(ws))
    getter: asyncio.Task[SessionEvent | None] | None = None
    try:
        if hello is not None:
            await ws.send_json(hello.model_dump(mode="json"))
        while True:
            getter = asyncio.create_task(_next_event(sub))
            done, _ = await asyncio.wait(
                {getter, receiver}, timeout=PING_INTERVAL, return_when=asyncio.FIRST_COMPLETED
            )
            if getter not in done:
                getter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await getter
                getter = None
                if receiver in done:
                    return
                await ws.send_json(SessionPing(last_seq=last).model_dump(mode="json"))
                continue
            try:
                event = getter.result()
            except SubscriptionOverflowError:
                await ws.close(
                    CLOSE_TRY_AGAIN_LATER, "geride kalındı; since_seq ile yeniden bağlan"
                )
                return
            finally:
                getter = None
            if event is None:
                if _session_exists(svc, session_id):
                    await ws.close(CLOSE_GOING_AWAY, "shutting_down")
                else:
                    await ws.close(CLOSE_UNKNOWN_SESSION, "session_deleted")
                return
            await ws.send_json(event.model_dump(mode="json"))
            if event.seq is not None and event.seq > last:
                last = event.seq
    except (WebSocketDisconnect, RuntimeError, OSError):
        return  # istemci gitti / gönderim başarısız
    except Exception as exc:
        await _close_internal(ws, exc)
        return
    finally:
        sub.close()
        for task in (getter, receiver):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
