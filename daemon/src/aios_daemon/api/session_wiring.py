"""``session/`` portlarının somut gerçekleri (ADR-008 D2, D12): ince adaptörler.

``session/`` ile ``core/`` birbirini import etmez; ikisi yalnız burada (``api/``) buluşur.
Adaptörler durum tutmaz: hub/kayıt/saat/politika nesnelerine delege eder.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from aios_daemon.api.errors import ApiException
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.config.loader import ConfigError, load_project_config
from aios_daemon.contracts.api import ProjectCreate
from aios_daemon.contracts.config import ProjectConfig, RoutingPolicy
from aios_daemon.contracts.errors import RunNotFound
from aios_daemon.contracts.run import RunState
from aios_daemon.contracts.session import SessionTime

# session/ ports.py yalnız Protokol tanımlar; adaptörler yapısal olarak uyar.
from aios_daemon.session.ports import ProjectRef

log = logging.getLogger(__name__)

PROJECT_CONFIG_REL = Path(".aios") / "project.yaml"


class HubRunStarter:
    """``RunStarter``: ``OrchestratorHub.start_run`` (proje kilidi hub içinde alınır)."""

    def __init__(self, hub: OrchestratorHub) -> None:
        self._hub = hub

    async def start(self, project_id: str, request: str) -> str:
        return await self._hub.start_run(project_id, request)


class HubRunActivity:
    """``RunActivity``: koşu uç durumda (COMPLETED/ABORTED/INTERRUPTED) değilse etkin sayılır."""

    _DONE = frozenset({RunState.COMPLETED, RunState.ABORTED, RunState.INTERRUPTED})

    def __init__(self, hub: OrchestratorHub) -> None:
        self._hub = hub

    def is_active(self, run_id: str) -> bool:
        try:
            return self._hub.snapshot(run_id).state not in self._DONE
        except RunNotFound:
            return False


class RegistryLookup:
    """``ProjectLookup``: yol zaten kayıtlıysa proje kimliği."""

    def __init__(self, registry: ProjectRegistry) -> None:
        self._registry = registry

    def find(self, path: str) -> str | None:
        try:
            wanted = Path(path).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            return None
        for p in self._registry.list_all():
            try:
                if Path(p.path).resolve() == wanted:
                    return p.id
            except (OSError, RuntimeError, ValueError):
                continue
        return None


class RegistryRegistrar:
    """``ProjectRegistrar``: ``ProjectRegistry.add``; zaten kayıtlıysa mevcut kimliği döner."""

    def __init__(self, registry: ProjectRegistry) -> None:
        self._registry = registry
        self._lookup = RegistryLookup(registry)

    async def register(self, path: str, name: str) -> str:
        existing = self._lookup.find(path)
        if existing is not None:
            return existing
        try:
            return (await self._registry.add(ProjectCreate(path=path, name=name or None))).id
        except ApiException as exc:
            if exc.code == "project_exists":  # yarış: arada başkası kaydetti
                again = self._lookup.find(path)
                if again is not None:
                    return again
            raise


class RegistryResolver:
    """``ProjectResolver``: kayıtlı proje → yol + ``project.yaml`` korunan yollar/bağlam.

    ``project.yaml`` yok/bozuksa ``ProjectConfig`` varsayılanları kullanılır (ASK çalışmaya devam
    eder; gizli desen süzgeci yine uygulanır)."""

    def __init__(self, registry: ProjectRegistry) -> None:
        self._registry = registry

    def resolve(self, project_id: str) -> ProjectRef | None:
        info = self._registry.store.get_project(project_id)
        if info is None:
            return None
        defaults = ProjectConfig(project_name=info.name, primary_language="unknown")
        cfg = defaults
        try:
            cfg = load_project_config(Path(info.path) / PROJECT_CONFIG_REL)
        except (ConfigError, OSError):
            log.warning("project config unreadable, using defaults (project %s)", project_id)
        return ProjectRef(
            project_id=info.id,
            path=info.path,
            protected_paths=tuple(cfg.protected_paths),
            context_file=cfg.context_file,
        )


class HubPolicy:
    """``PolicyProvider``: hub'ın CANLI politikası (onaylı değişiklikte ``hub.set_policy``)."""

    def __init__(self, hub: OrchestratorHub) -> None:
        self._hub = hub

    def current(self) -> RoutingPolicy:
        return self._hub.policy


class WallClock:
    """``Clock``: daemon duvar saati (REST ``server_time`` / havuzla aynı kaynak)."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now

    def now(self) -> SessionTime:
        return self._now()
