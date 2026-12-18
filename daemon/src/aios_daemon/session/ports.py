"""``session/`` portları (ADR-008 D2): somut gerçekleri ``api/app.py`` bağlar.

Saf modül: yalnız ``contracts/`` ve ``typing``/``dataclasses``; I/O, saat, asyncio yok.
"""

from dataclasses import dataclass
from typing import Protocol

from aios_daemon.contracts.config import RoutingPolicy
from aios_daemon.contracts.session import SessionTime


@dataclass(frozen=True)
class ProjectRef:
    """Kayıtlı projenin oturumlara açılan görünümü."""

    project_id: str
    path: str
    protected_paths: tuple[str, ...]
    context_file: str


class RunStarter(Protocol):
    """Promote'un ve sohbetten görevin (ADR-012 D4) BUILD başlatma kapısı (gerçeği:
    ``OrchestratorHub.start_run`` üstünde adaptör)."""

    async def start(self, project_id: str, request: str) -> str:
        """Koşuyu başlatır, ``run_id`` döner."""
        ...


class RunActivity(Protocol):
    """ADR-013 D6: oturumdan başlatılmış koşunun hâlâ sürüp sürmediği (gerçeği: hub üstünde
    adaptör). Bilinmeyen koşu → ``False``."""

    def is_active(self, run_id: str) -> bool: ...


class ProjectRegistrar(Protocol):
    """Promote'un proje kaydı (gerçeği: ``ProjectRegistry.add`` üstünde adaptör)."""

    async def register(self, path: str, name: str) -> str:
        """Projeyi kaydeder (varsa mevcut kaydı döner), ``project_id`` döner."""
        ...


class PolicyProvider(Protocol):
    def current(self) -> RoutingPolicy: ...


class ProjectResolver(Protocol):
    def resolve(self, project_id: str) -> ProjectRef | None:
        """Kayıt yoksa ``None``."""
        ...


class Clock(Protocol):
    def now(self) -> SessionTime: ...


class ModelDiscovery(Protocol):
    """ADR-012 D2: yerel (``local_http``) sunucuda keşfedilmiş model kimlikleri (gerçeği:
    ``api/model_catalog.ModelCatalogService``; ``GET /api/models`` ile dolar)."""

    def is_discovered(self, provider: str, model_id: str) -> bool: ...
