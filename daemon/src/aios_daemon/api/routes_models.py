"""Model kataloğu ucu (ADR-012 D1): ``GET /api/models``. Token + Host + Origin korumalı
(``LocalGuardMiddleware``; ``/api/health`` dışındaki her uç gibi). LLM çağrısı yok (0 token).

Sağlık kaynağı ``/api/providers/health`` ile aynıdır (havuz devre durumu + ``binary_found``
önbelleği); tembel ``tick`` geçişleri ``pool.flush()`` ile kalıcılaşır.
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from aios_daemon.api.deps import DaemonState, get_state
from aios_daemon.contracts.models import ModelCatalog

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("")
async def list_models(state: Annotated[DaemonState, Depends(get_state)]) -> ModelCatalog:
    """Sağlayıcıya göre gruplu modeller. ``local_http`` grubunda sunucu kapalıysa
    ``health="offline"`` + ``error`` döner (yapılandırılmış takma adlar yine listelenir)."""
    found = await state.binaries.snapshot()
    catalog = await state.models.catalog(found)
    await state.hub.pool.flush()
    return catalog
