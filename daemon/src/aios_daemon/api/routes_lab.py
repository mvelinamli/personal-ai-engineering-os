"""AI Lab uçları: model istatistikleri ve ham telemetri listesi (salt okunur)."""

import asyncio
import statistics
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from aios_daemon.api.deps import get_lab_store
from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.lab.store import LabStore

router = APIRouter(prefix="/api/lab", tags=["lab"])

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
) -> LabModelsResponse:
    groups = await asyncio.to_thread(
        store.aggregate_models, project=project, since=since, role=role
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
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LabExecutionsResponse:
    items, total = await asyncio.to_thread(
        store.query_executions,
        project=project,
        since=since,
        role=role,
        limit=limit,
        offset=offset,
    )
    return LabExecutionsResponse(items=items, total=total, limit=limit, offset=offset)
