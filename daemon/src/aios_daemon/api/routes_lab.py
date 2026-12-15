"""AI Lab uçları (ADR-007 D11): model istatistikleri, ham telemetri, istatistik snapshot'ı, gölge
deneyleri/durumu, danışman raporu ve insan onaylı politika yönetimi.

Bloklayıcı işler (sqlite okumaları, istatistik hesabı, `PolicyManager` dosya yazımı + fsync)
`asyncio.to_thread` ile çalışır; olay döngüsü bloklanmaz. Politika değişikliği YALNIZ
`POST /policy/apply|rollback` ve `POST /shadow/toggle` ile, açık onayla ve iyimser kilitle
(base_revision + base_sha256) yapılır; danışman çıktısı hiçbir yolla kendiliğinden uygulanmaz.
Hata eşlemesi: 404 `not_found`, 409 `conflict`, 422 `config_invalid`/`validation_error`.
"""

import asyncio
import statistics
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from aios_daemon.api.deps import DaemonState, get_lab_store, get_policy_manager, get_state
from aios_daemon.api.errors import ApiException
from aios_daemon.config.loader import load_routing_policy
from aios_daemon.contracts.api import ApiError
from aios_daemon.contracts.config import RoutingPolicy
from aios_daemon.contracts.lab import (
    AdvisorAnalyzeRequest,
    AdvisorParams,
    AdvisorReport,
    LabStatsSnapshot,
    PolicyApplyRequest,
    PolicyApplyResponse,
    PolicyDocument,
    PolicyRevisionList,
    PolicyRollbackRequest,
    ShadowExperimentPage,
    ShadowStatusResponse,
    ShadowToggleRequest,
    StatsParams,
)
from aios_daemon.contracts.limits import INT_MAX
from aios_daemon.contracts.telemetry import ExecutionTelemetry, Lane
from aios_daemon.core.shadow_runner import utc_day_bounds
from aios_daemon.lab import advisor, stats
from aios_daemon.lab.policy_manager import PolicyManager
from aios_daemon.lab.store import LabStore

router = APIRouter(prefix="/api/lab", tags=["lab"])

# Yazma uçlarının ortak hata gövdeleri (OpenAPI).
Responses = dict[int | str, dict[str, Any]]
_ERR_404: Responses = {404: {"model": ApiError, "description": "rapor/yedek/politika yok"}}
_ERR_409: Responses = {
    409: {"model": ApiError, "description": "iyimser kilit: eski revizyon/sha/old_value"}
}
_ERR_422: Responses = {422: {"model": ApiError, "description": "geçersiz istek ya da politika"}}
_ERR_500: Responses = {500: {"model": ApiError, "description": "beklenmeyen sunucu/depo hatası"}}
_WRITE_ERRORS: Responses = {**_ERR_404, **_ERR_409, **_ERR_422}

Manager = Annotated[PolicyManager, Depends(get_policy_manager)]
Store = Annotated[LabStore, Depends(get_lab_store)]
State = Annotated[DaemonState, Depends(get_state)]

Role = Literal["triage", "planner", "worker", "compressor", "verifier"]


class TierCounts(BaseModel):
    skip: int
    light: int
    full: int


class LabModelRow(BaseModel):
    provider: str
    model_name: str
    role: str
    calls: int
    success_rate: float  # failure_tag == "none" oranı (0..1)
    avg_duration_ms: float
    median_duration_ms: float
    tokens_in: int
    tokens_out: int
    verify_tiers: TierCounts


class LabModelsResponse(BaseModel):
    models: list[LabModelRow]


class LabExecutionsResponse(BaseModel):
    items: list[ExecutionTelemetry]
    total: int
    limit: int
    offset: int


@router.get("/models")
async def lab_models(
    store: Annotated[LabStore, Depends(get_lab_store)],
    project: str | None = None,
    since: datetime | None = None,
    role: Role | None = None,
    lane: Lane | None = "primary",
) -> LabModelsResponse:
    groups = await asyncio.to_thread(
        store.aggregate_models, project=project, since=since, role=role, lane=lane
    )
    rows = [
        LabModelRow(
            provider=g["provider"],
            model_name=g["model_name"],
            role=g["role"],
            calls=g["calls"],
            success_rate=g["successes"] / g["calls"],
            avg_duration_ms=g["avg_duration_ms"],
            median_duration_ms=float(statistics.median(g["durations"])),
            tokens_in=g["tokens_in"],
            tokens_out=g["tokens_out"],
            verify_tiers=TierCounts(
                skip=g["tier_skip"], light=g["tier_light"], full=g["tier_full"]
            ),
        )
        for g in groups
    ]
    return LabModelsResponse(models=rows)


@router.get("/executions")
async def lab_executions(
    store: Annotated[LabStore, Depends(get_lab_store)],
    project: str | None = None,
    since: datetime | None = None,
    role: Role | None = None,
    lane: Lane | None = "primary",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=INT_MAX)] = 0,
) -> LabExecutionsResponse:
    items, total = await asyncio.to_thread(
        store.query_executions,
        project=project,
        since=since,
        role=role,
        lane=lane,
        limit=limit,
        offset=offset,
    )
    return LabExecutionsResponse(items=items, total=total, limit=limit, offset=offset)


# --- istatistik snapshot'ı ve gölge deneyleri (D8, D11) -------------------------------------------


def _disk_policy(path: str) -> RoutingPolicy:
    """Diskteki politika (doğruluk kaynağı: elle düzenleme sonrası da güncel)."""
    return load_routing_policy(Path(path).expanduser())


def _stats_params(policy: RoutingPolicy) -> StatsParams:
    le = policy.lab_experiments
    return StatsParams(
        min_samples_display=le.min_samples_display, min_samples_advise=le.min_samples_advise
    )


def _snapshot(
    store: LabStore,
    policy: RoutingPolicy,
    *,
    project: str | None,
    days: int | None,
    revision: str | None,
    now: datetime,
) -> LabStatsSnapshot:
    since = None if days is None else now - timedelta(days=days)
    inp = store.fetch_stats_input(
        project=project, since=since, policy_revision=revision, window_days=days
    )
    return stats.compute(inp, _stats_params(policy))


@router.get("/stats")
async def lab_stats(
    store: Store,
    state: State,
    project: str | None = None,
    days: Annotated[int | None, Query(ge=1, le=365)] = 30,
    revision: str | None = None,
) -> LabStatsSnapshot:
    """Deterministik istatistik snapshot'ı (Wilson GA, kırılımlar, gölge liderlik tablosu).
    `days`: pencere (varsayılan 30); `revision`: politika revizyonu süzgeci."""
    policy = await asyncio.to_thread(_disk_policy, state.settings.routing_policy_path)
    return await asyncio.to_thread(
        _snapshot, store, policy, project=project, days=days, revision=revision, now=state.now()
    )


def _shadow_page(
    store: LabStore,
    policy: RoutingPolicy,
    *,
    project: str | None,
    days: int | None,
    revision: str | None,
    limit: int,
    offset: int,
    now: datetime,
) -> ShadowExperimentPage:
    since = None if days is None else now - timedelta(days=days)
    page = store.query_shadow_experiments(
        project=project, since=since, policy_revision=revision, limit=limit, offset=offset
    )
    board = _snapshot(store, policy, project=project, days=days, revision=revision, now=now).shadow
    return ShadowExperimentPage(
        items=page.items, total=page.total, skipped_rows=page.skipped, leaderboard=board
    )


@router.get("/shadow")
async def lab_shadow(
    store: Store,
    state: State,
    project: str | None = None,
    days: Annotated[int | None, Query(ge=1, le=365)] = None,
    revision: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=INT_MAX)] = 0,
) -> ShadowExperimentPage:
    """Gölge deneyleri (en yeni önce) + aday başına liderlik tablosu (pencere/süzgeç aynı)."""
    policy = await asyncio.to_thread(_disk_policy, state.settings.routing_policy_path)
    return await asyncio.to_thread(
        _shadow_page,
        store,
        policy,
        project=project,
        days=days,
        revision=revision,
        limit=limit,
        offset=offset,
        now=state.now(),
    )


@router.get("/shadow/status")
async def lab_shadow_status(store: Store, state: State) -> ShadowStatusResponse:
    """Gölge durumu: anahtar, bugünkü (UTC günü) kullanım/tavan, kuyruk, çalışan deney."""
    hub = state.hub
    exp = hub.policy.lab_experiments  # canlı politika (yeni koşuların gördüğü)
    start, end = utc_day_bounds(state.now())
    usage = await asyncio.to_thread(store.shadow_usage, start, end)
    shadow = hub.shadow
    return ShadowStatusResponse(
        enabled=exp.shadow_enabled,
        today_count=usage.experiments,
        max_per_day=exp.shadow_max_per_day,
        today_llm_calls=usage.llm_calls,
        today_tokens_in=usage.tokens_in,
        today_tokens_out=usage.tokens_out,
        today_tokens_unknown=usage.tokens_unknown,
        queue_len=0 if shadow is None else shadow.queue_len,
        running=None if shadow is None else shadow.running,
        last_skip_reason=None if shadow is None else shadow.last_skip_reason,
    )


@router.post("/shadow/toggle", responses=_WRITE_ERRORS)
async def lab_shadow_toggle(
    body: ShadowToggleRequest, manager: Manager, state: State
) -> PolicyApplyResponse:
    """Gölge deneyleri anahtarı (insan eylemi; `source="manual_toggle"`, yalnız
    `lab_experiments.shadow_*`). Yeni koşular hemen yeni politikayı alır (K6)."""
    res = await asyncio.to_thread(manager.toggle_shadow, body)
    return PolicyApplyResponse(revision=res.revision, document=_with_live(res.document, state))


# --- danışman (D9; 0 token) -----------------------------------------------------------------------


@router.post("/advisor/analyze")
async def lab_advisor_analyze(
    body: AdvisorAnalyzeRequest, store: Store, state: State
) -> AdvisorReport:
    """Kural tabanlı danışman raporu üretir ve `advisor_reports`'a yazar (idempotent: aynı
    snapshot + politika revizyonu + parametre → aynı `report_id`). Hiçbir şey uygulanmaz."""

    def work() -> AdvisorReport:
        policy = _disk_policy(state.settings.routing_policy_path)
        snap = _snapshot(
            store,
            policy,
            project=body.project,
            days=body.days,
            revision=body.revision,
            now=state.now(),
        )
        report = advisor.advise(snap, policy, AdvisorParams())
        store.save_advisor_report(report, state.now())
        return report

    return await asyncio.to_thread(work)


@router.get("/advisor/reports/{report_id}", responses=_ERR_404)
async def lab_advisor_report(report_id: str, store: Store) -> AdvisorReport:
    report = await asyncio.to_thread(store.load_advisor_report, report_id)
    if report is None:
        raise ApiException(404, "not_found", f"report not found: {report_id}")
    return report


# --- politika (D10) -------------------------------------------------------------------------------


def _with_live(doc: PolicyDocument, state: DaemonState) -> PolicyDocument:
    return doc.model_copy(update={"live_revision": state.hub.policy.policy_revision})


@router.get("/policy", responses={**_ERR_404, **_ERR_422})
async def lab_policy(manager: Manager, state: State) -> PolicyDocument:
    """Diskteki politika (revizyon, sha256, metin) — iyimser kilidin `base_*` kaynağı.
    `live_revision`: bellekteki (yeni koşuların gördüğü) politika revizyonu; `revision`'dan
    farklıysa elle düzenleme canlıya geçmemiştir. Bozuk dosya → 422 (yol maskeli)."""
    return _with_live(await asyncio.to_thread(manager.current), state)


@router.get("/policy/revisions", responses=_ERR_500)
async def lab_policy_revisions(manager: Manager) -> PolicyRevisionList:
    return PolicyRevisionList(items=await asyncio.to_thread(manager.revisions))


@router.post("/policy/apply", responses=_WRITE_ERRORS)
async def lab_policy_apply(
    body: PolicyApplyRequest, manager: Manager, state: State
) -> PolicyApplyResponse:
    """Tek bir öneriyi ya da tek bir `group_id` grubunu açık onayla uygular (K5 a)."""
    res = await asyncio.to_thread(manager.apply, body)
    return PolicyApplyResponse(revision=res.revision, document=_with_live(res.document, state))


@router.post("/policy/rollback/{revision}", responses=_WRITE_ERRORS)
async def lab_policy_rollback(
    revision: str, body: PolicyRollbackRequest, manager: Manager, state: State
) -> PolicyApplyResponse:
    """`revision` içeriğini YENİ bir revizyon olarak geri yazar (geçmiş silinmez)."""
    res = await asyncio.to_thread(
        manager.rollback,
        revision,
        base_revision=body.base_revision,
        base_sha256=body.base_sha256,
    )
    return PolicyApplyResponse(revision=res.revision, document=_with_live(res.document, state))
