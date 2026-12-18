"""FastAPI dependency'leri. HTTP ve WebSocket uçlarında aynı şekilde kullanılabilir.

Durum lifespan'da `app.state.aios` (`DaemonState`) içine konur.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import Depends, HTTPException
from starlette.requests import HTTPConnection

from aios_daemon.api.binary_cache import BinaryCache
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.api.model_catalog import ModelCatalogService
from aios_daemon.contracts.config import AppConfig, DaemonSettings, RoutingPolicy
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.lab.policy_manager import PolicyManager
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.session.service import SessionService

if TYPE_CHECKING:
    from aios_daemon.api.projects import ProjectRegistry


@dataclass
class DaemonState:
    settings: DaemonSettings
    token: str
    app_config: AppConfig
    run_store: RunStore
    lab_store: LabStore
    projects: "ProjectRegistry"
    hub: OrchestratorHub
    binaries: BinaryCache  # CLI `binary_found` önbelleği (ADR-006 D9)
    now: Callable[[], datetime]  # UTC duvar saati; havuzla AYNI kaynak (server_time)
    policy_manager: PolicyManager  # routing_policy.yaml'ın tek yazıcısı (ADR-007 D10)
    sessions: SessionService  # ASK/DESIGN oturumları (ADR-008)
    models: ModelCatalogService  # model kataloğu + yerel keşif (ADR-012 D1)
    benchmark_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    benchmark_completed: int = 0
    benchmark_total: int = 0

    @property
    def policy(self) -> RoutingPolicy:
        """Yeni koşuların kullandığı canlı politika (onaylı değişiklikte `hub.set_policy`)."""
        return self.hub.policy


def get_state(conn: HTTPConnection) -> DaemonState:
    state = getattr(conn.app.state, "aios", None)
    if state is None:
        raise HTTPException(503, "daemon not ready")
    return cast(DaemonState, state)


def get_settings(conn: HTTPConnection) -> DaemonSettings:
    return get_state(conn).settings


def get_hub(conn: HTTPConnection) -> OrchestratorHub:
    return get_state(conn).hub


def get_run_store(conn: HTTPConnection) -> RunStore:
    return get_state(conn).run_store


def get_lab_store(conn: HTTPConnection) -> LabStore:
    return get_state(conn).lab_store


def get_policy_manager(conn: HTTPConnection) -> PolicyManager:
    return get_state(conn).policy_manager


def get_sessions(conn: HTTPConnection) -> SessionService:
    return get_state(conn).sessions


def get_projects(conn: HTTPConnection) -> "ProjectRegistry":
    return get_state(conn).projects


def get_orchestrator(
    run_id: str, hub: Annotated[OrchestratorHub, Depends(get_hub)]
) -> Orchestrator:
    """`{run_id}` yol parametreli uçlar için koşunun orkestratörü (bilinmeyen koşu → 404)."""
    return hub.orchestrator_for_run(run_id)
