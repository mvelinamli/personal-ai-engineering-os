"""ASK/DESIGN/CHAT oturum uçları (ADR-008 D11; ADR-012 D4 görev ucu). Hepsi token/Host/Origin
korumasının arkasındadır.

İnce katman: iş mantığı ``SessionService``'tedir; ``SessionError`` ``api/errors.py``'de
``{code, message, error_kind?}`` gövdesiyle ve aynı HTTP durumuyla döner.

Uzun işler 202 döner (tur, eleştiri); sonuç ``/ws/sessions/{id}``'den akar. Sohbet/defter/
eleştiri içeriği hiçbir günlük satırına yazılmaz (bu modül içerik loglamaz; ``logging_redact``
ek koruma sağlar).
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from aios_daemon.api.deps import get_sessions
from aios_daemon.contracts.limits import INT_MAX
from aios_daemon.contracts.session import (
    ApplyFindingRequest,
    ChangeModelRequest,
    ChatTurn,
    CreateSessionRequest,
    DecisionLedger,
    LedgerReason,
    PromoteConfirmRequest,
    PromotePlan,
    PromotePrepareRequest,
    PromoteResponse,
    SendTurnRequest,
    Session,
    SessionMode,
    SessionSnapshot,
    SessionStatus,
    SessionTask,
    SessionUsage,
    StartTaskRequest,
    StartTaskResponse,
    UpdateSessionRequest,
)
from aios_daemon.session.service import SessionService

MAX_INT = INT_MAX

router = APIRouter(prefix="/api/sessions", tags=["sessions"])

Svc = Annotated[SessionService, Depends(get_sessions)]


# --- yanıt gövdeleri (OpenAPI → ui/src/api/schema.gen.ts) --------------------------------


class TurnAccepted(BaseModel):
    """``POST .../turns`` 202: ``turn_id`` asistan turudur (= ``in_flight.turn_id``)."""

    turn_id: str
    user_turn_id: str
    user_idx: int
    assistant_idx: int


class CritiqueStarted(BaseModel):
    """``POST .../critique`` 202: kart ``session.critique_ready`` olayıyla gelir."""

    session_id: str
    status: Literal["started"] = "started"


class LedgerRevisionInfo(BaseModel):
    revision: int
    reason: LedgerReason
    created_at: datetime


class RevertLedgerRequest(BaseModel):
    revision: int = Field(ge=0, le=MAX_INT)


class ApplyFindingResponse(BaseModel):
    ledger: DecisionLedger
    added: bool  # False → "zaten var": defter değişmedi
    message: str


# --- oturum CRUD -------------------------------------------------------------------------


@router.post("", status_code=201)
async def create_session(body: CreateSessionRequest, svc: Svc) -> Session:
    """``mode`` verilmezse ``chat`` (ADR-012 D3); model verilmezse ``chat_default``."""
    return svc.create_session(
        body.mode,
        title=body.title,
        project_id=body.project_id,
        provider=body.provider,
        model=body.model,
        ask_tools=body.ask_tools,
    )


@router.get("")
async def list_sessions(
    svc: Svc,
    mode: SessionMode | None = None,
    project_id: str | None = None,
    status: SessionStatus | None = None,
    drafts_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[Session]:
    return svc.list_sessions(
        mode=mode, project_id=project_id, status=status, drafts_only=drafts_only, limit=limit
    )


# `usage` sabit yolu `{session_id}` yollarından ÖNCE tanımlanır.
@router.get("/usage")
async def session_usage(svc: Svc, days: Annotated[int, Query(ge=1, le=365)] = 7) -> SessionUsage:
    return svc.usage(days)


@router.get("/{session_id}")
async def get_session(session_id: str, svc: Svc) -> Session:
    return svc.get_session(session_id)


@router.patch("/{session_id}")
async def update_session(session_id: str, body: UpdateSessionRequest, svc: Svc) -> Session:
    return svc.update_session(
        session_id, title=body.title, status=body.status, ask_tools=body.ask_tools
    )


@router.delete("/{session_id}", status_code=204)
async def delete_session(session_id: str, svc: Svc) -> Response:
    await svc.delete_session(session_id)
    return Response(status_code=204)


# --- okuma -------------------------------------------------------------------------------


@router.get("/{session_id}/snapshot")
async def get_snapshot(
    session_id: str, svc: Svc, turn_limit: Annotated[int, Query(ge=1, le=500)] = 50
) -> SessionSnapshot:
    return svc.snapshot(session_id, turn_limit=turn_limit)


@router.get("/{session_id}/turns")
async def list_turns(
    session_id: str,
    svc: Svc,
    before_idx: Annotated[int | None, Query(ge=0, le=MAX_INT)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[ChatTurn]:
    return svc.list_turns(session_id, before_idx=before_idx, limit=limit)


# --- tur ---------------------------------------------------------------------------------


@router.post("/{session_id}/turns", status_code=202)
async def send_turn(session_id: str, body: SendTurnRequest, svc: Svc) -> TurnAccepted:
    started = svc.send_turn(session_id, body.content)
    return TurnAccepted(
        turn_id=started.turn_id,
        user_turn_id=started.user_turn_id,
        user_idx=started.user_idx,
        assistant_idx=started.assistant_idx,
    )


@router.post("/{session_id}/turns/cancel")
async def cancel_turn(session_id: str, svc: Svc) -> Session:
    await svc.cancel_turn(session_id)
    return svc.get_session(session_id)


@router.patch("/{session_id}/model")
async def change_model(session_id: str, body: ChangeModelRequest, svc: Svc) -> Session:
    return await svc.change_model(session_id, body.provider, body.model)


# --- Karar Defteri -----------------------------------------------------------------------


@router.get("/{session_id}/ledger")
async def get_ledger(session_id: str, svc: Svc) -> DecisionLedger | None:
    return svc.get_ledger(session_id)


@router.get("/{session_id}/ledger/revisions")
async def ledger_revisions(session_id: str, svc: Svc) -> list[LedgerRevisionInfo]:
    return [
        LedgerRevisionInfo(revision=rev, reason=reason, created_at=at)
        for rev, reason, at in svc.ledger_revisions(session_id)
    ]


@router.post("/{session_id}/ledger/revert")
async def revert_ledger(session_id: str, body: RevertLedgerRequest, svc: Svc) -> DecisionLedger:
    return svc.revert_ledger(session_id, body.revision)


# --- eleştiri ----------------------------------------------------------------------------


@router.post("/{session_id}/critique", status_code=202)
async def start_critique(session_id: str, svc: Svc) -> CritiqueStarted:
    svc.start_critique(session_id)
    return CritiqueStarted(session_id=session_id)


@router.post("/{session_id}/critiques/{critique_id}/apply")
async def apply_finding(
    session_id: str, critique_id: str, body: ApplyFindingRequest, svc: Svc
) -> ApplyFindingResponse:
    res = svc.apply_critique_finding(session_id, critique_id, body.finding_index)
    return ApplyFindingResponse(ledger=res.ledger, added=res.added, message=res.message)


# --- Promote to Build --------------------------------------------------------------------


@router.post("/{session_id}/promote/prepare")
async def promote_prepare(session_id: str, body: PromotePrepareRequest, svc: Svc) -> PromotePlan:
    return await svc.promote_prepare(session_id, body)


@router.post("/{session_id}/promote/confirm")
async def promote_confirm(
    session_id: str, body: PromoteConfirmRequest, svc: Svc
) -> PromoteResponse:
    return await svc.promote_confirm(session_id, body)


# --- sohbetten görev (ADR-012 D4) --------------------------------------------------------


@router.get("/{session_id}/tasks")
async def list_tasks(session_id: str, svc: Svc) -> list[SessionTask]:
    return svc.list_tasks(session_id)


@router.post("/{session_id}/tasks", status_code=201)
async def start_task(session_id: str, body: StartTaskRequest, svc: Svc) -> StartTaskResponse:
    """Onaylanan görevi BUILD hattında başlatır (``RunStarter``). Koşu durumu ``/ws/events``."""
    res = await svc.start_task(
        session_id, proposal_id=body.proposal_id, turn_id=body.turn_id, request=body.request
    )
    return StartTaskResponse(run_id=res.run_id, proposal_id=res.proposal_id, title=res.title)
