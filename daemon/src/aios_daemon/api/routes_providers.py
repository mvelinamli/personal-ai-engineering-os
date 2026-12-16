"""Sağlayıcı sağlığı uçları (ADR-006 D9): küresel devre durumu ve elle sıfırlama.

Durum koşudan bağımsızdır (olay günlüğü `run_id` ister); bu yüzden REST ile sunulur. Bellekteki
havuz durumu süreç içinde tek doğruluk kaynağıdır; GET tembel `tick`'i uygular (süresi dolan açık
devre `half_open` olur) ve bu geçişi `await pool.flush()` ile runs.db'ye yazar.
Token gerekir (`LocalGuardMiddleware`; `/api/health` dışındaki her uç gibi).
"""

import math
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends

from aios_daemon.api.deps import DaemonState, get_state
from aios_daemon.api.errors import ApiException
from aios_daemon.contracts.config import DriverName, ProviderConfig
from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.health import ProviderHealth, ProviderHealthList, ProviderHealthView
from aios_daemon.drivers.pool import ProviderPool

router = APIRouter(prefix="/api/providers", tags=["providers"])

# Havuzda bağdaştırıcısı olmayan (yalnız test fabrikalarında) sağlayıcı için aile tahmini.
_DRIVER_FAMILY: dict[DriverName, ModelFamily] = {
    "claude_code_cli": "anthropic",
    "openai_codex_cli": "openai",
    "google_gemini_cli": "google",
    "google_antigravity_cli": "google",
    "openai_compatible_http": "local",
    "mock": "local",
}


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)


def _view(
    name: str,
    cfg: ProviderConfig,
    pool: ProviderPool,
    h: ProviderHealth | None,
    binary_found: bool | None,
    now: datetime,
) -> ProviderHealthView:
    """Kalıcı durum + yapılandırma + çalışma anı bilgisi. ``h is None`` ⇒ hiç kayıt yok (temiz
    ``closed``, ``updated_at=None``)."""
    state = h.state if h is not None else "closed"
    remaining: int | None = None
    if h is not None and h.state == "open" and h.cooldown_until is not None:
        # Yukarı yuvarlanır: devre açıkken geri sayım 0 göstermez.
        remaining = max(0, math.ceil((h.cooldown_until - now).total_seconds()))
    active = state == "closed" or (state == "half_open" and not pool.probe_in_flight(name))
    return ProviderHealthView(
        provider=name,
        driver=cfg.driver,
        model_family=pool.family_of(name) or _DRIVER_FAMILY[cfg.driver],
        state=state,
        reason=h.reason if h is not None else "none",
        quota_scope=h.quota_scope if h is not None else None,
        cooldown_until=h.cooldown_until if h is not None else None,
        cooldown_remaining_sec=remaining,
        permanent=h.permanent if h is not None else False,
        active=active,
        binary_found=binary_found,
        last_error=h.last_error if h is not None else "",
        updated_at=h.updated_at if h is not None else None,
    )


@router.get("/health")
async def providers_health(
    state: Annotated[DaemonState, Depends(get_state)],
) -> ProviderHealthList:
    """Yapılandırmadaki her sağlayıcının devre durumu (yapılandırma sırasıyla).

    ``server_time`` havuzla aynı duvar saatinden okunur: UI geri sayımı istemci saatine değil
    buna göre çizer. ``binary_found`` önbellekten gelir (``api/binary_cache.py``: açılışta bir
    kez + en çok 5 dk'da bir arka planda); CLI olmayan sürücülerde None.
    """
    pool = state.hub.pool
    found = await state.binaries.snapshot()
    # Tutarlı anlık görüntü: durum (tembel tick: open → half_open), ``now`` ve
    # ``probe_in_flight`` arada ``await`` OLMADAN okunur ve görünümler flush'tan ÖNCE kurulur;
    # flush sırasında biten bir deneme ya da ilerleyen saat yanıtı karıştırmaz.
    healths = pool.health_all()
    now = _utc(state.now())
    views = [
        _view(name, cfg, pool, healths.get(name), found.get(name), now)
        for name, cfg in state.app_config.providers.items()
    ]
    await pool.flush()  # tick geçişleri kalıcılaşır (en iyi çaba; hata olay + günlük)
    return ProviderHealthList(server_time=now, providers=views)


@router.post("/{provider}/reset")
async def reset_provider(
    provider: str,
    state: Annotated[DaemonState, Depends(get_state)],
) -> ProviderHealthView:
    """Devreyi elle ``closed`` yapar (ör. ``gemini`` girişi düzeltildikten sonra), kalıcılaştırır
    ve güncel görünümü döner. Bilinmeyen sağlayıcı → 404."""
    cfg = state.app_config.providers.get(provider)
    if cfg is None:
        raise ApiException(404, "not_found", f"unknown provider: {provider}")
    pool = state.hub.pool
    found = await state.binaries.snapshot()
    pool.reset(provider)
    # Görünüm sıfırlamayla aynı anda (await olmadan) kurulur; sonra kalıcılaştırılır.
    view = _view(provider, cfg, pool, pool.health(provider), found.get(provider), _utc(state.now()))
    await pool.flush()
    return view
