"""Model kataloğu (ADR-012 D1, D2): yapılandırılmış sağlayıcı × modeller + yerel canlı keşif.

``local_http`` (``openai_compatible_http``) sağlayıcılarında sunucunun ``GET {base_url}/models``
listesi enjekte edilen ``LocalModelLister`` portuyla okunur (2 sn zaman aşımı, 60 sn bellek
önbelleği, saat enjekte). Hata → grup ``health="offline"`` + ``error``; panel bozulmaz.
Keşfedilen kimlikler süreç boyunca hatırlanır (``is_discovered``: ``session/ports.ModelDiscovery``;
oturum model doğrulaması bunları kabul eder). LLM çağrısı yok (0 token). Yapılandırmaya yazılmaz
(K4).

Katman: ``api/`` (``system/`` yardımcılarını kullanabilir; ``session/`` bunu yalnız port olarak
görür).
"""

import asyncio
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from aios_daemon.contracts.config import GOOGLE_MODEL_ID_RE, ProviderConfig
from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.contracts.models import (
    LOCAL_HTTP_DRIVER,
    CatalogHealth,
    ModelCapabilities,
    ModelCatalog,
    ModelOption,
    ProviderModels,
    has_file_tools,
    provider_kind,
    streams_text,
)
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.system.ports import HttpProbe, HttpxProbe, ProbeError
from aios_daemon.system.providers import MODELS_MAX, model_ids

log = logging.getLogger(__name__)

LOCAL_LIST_TIMEOUT_SEC = 2.0
LOCAL_CACHE_TTL = timedelta(seconds=60)
ERROR_MAX_CHARS = 200
MODEL_ID_MAX_CHARS = 200

# Havuzda bağdaştırıcısı olmayan sağlayıcı için aile tahmini (routes_providers ile aynı tablo).
_DRIVER_FAMILY: dict[str, ModelFamily] = {
    "claude_code_cli": "anthropic",
    "openai_codex_cli": "openai",
    "google_gemini_cli": "google",
    "google_antigravity_cli": "google",
    "openai_compatible_http": "local",
    "mock": "local",
}


def valid_model_ids(ids: Iterable[str]) -> list[str]:
    """N2: sunucudan gelen kimlikler model kimliği doğrulayıcısından geçer
    (``GOOGLE_MODEL_ID_RE``: harf/rakamla başlar, ``-`` ile başlamaz, boşluk/denetim karakteri
    yok; en çok ``MODEL_ID_MAX_CHARS``); geçersizler katalogdan atılır. Sıra korunur, tekrarlar
    atılır."""
    out: list[str] = []
    seen: set[str] = set()
    for mid in ids:
        if mid not in seen and len(mid) <= MODEL_ID_MAX_CHARS and GOOGLE_MODEL_ID_RE.fullmatch(mid):
            seen.add(mid)
            out.append(mid)
    return out


class LocalModelListError(Exception):
    """Yerel sunucu model listesi okunamadı (bağlantı/HTTP/JSON)."""


class LocalModelLister(Protocol):
    async def list_models(
        self, base_url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> list[str]:
        """``GET {base_url}/models`` kimlikleri; hata → ``LocalModelListError``. ``headers``:
        sürücünün kimlik başlıkları (yalnız yapılandırmadaki ``base_url``'ye; asla günlüğe/
        hata iletisine yazılmaz)."""
        ...


class HttpLocalModelLister:
    """Gerçek lister: ``system.ports.HttpxProbe`` (yönlendirme izlenmez, proxy yok, gövde sınırlı)
    + ``system.providers.model_ids`` (OpenAI ``data[].id`` ve Ollama ``models[].name``)."""

    def __init__(self, http: HttpProbe | None = None) -> None:
        self._http = http or HttpxProbe()

    async def list_models(
        self, base_url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> list[str]:
        url = base_url.rstrip("/") + "/models"
        try:
            resp = await self._http.get(url, timeout=timeout, headers=headers)
        except ProbeError as exc:
            raise LocalModelListError(f"unreachable ({exc})") from exc
        if resp.status != 200:
            raise LocalModelListError(f"HTTP {resp.status}")
        try:
            ids = sorted(model_ids(json.loads(resp.body)))
        except ValueError as exc:
            raise LocalModelListError("not valid JSON") from exc
        return ids[:MODELS_MAX]


@dataclass(frozen=True)
class _Cached:
    at: datetime
    ids: tuple[str, ...]
    error: str | None


def _health(
    h: ProviderHealth | None, pool: ProviderPool, provider: str, binary_found: bool | None
) -> CatalogHealth:
    if pool.capabilities(provider) is None:
        return "unknown"
    if binary_found is False:
        return "offline"
    state = h.state if h is not None else "closed"
    if state == "open":
        return "open"
    if state == "half_open":
        return "degraded"
    return "ok"


class ModelCatalogService:
    """``GET /api/models`` iş mantığı + ``ModelDiscovery`` portu."""

    def __init__(
        self,
        *,
        providers: Mapping[str, ProviderConfig],
        pool: ProviderPool,
        lister: LocalModelLister,
        now: Callable[[], datetime],
        default_model: Callable[[], tuple[str, str]] | None = None,
    ) -> None:
        self._providers = providers
        self._pool = pool
        self._lister = lister
        self._now = now
        self._default = default_model
        self._cache: dict[str, _Cached] = {}
        self._seen: dict[str, set[str]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    # --- ModelDiscovery ------------------------------------------------------------------------

    def is_discovered(self, provider: str, model_id: str) -> bool:
        return model_id in self._seen.get(provider, set())

    # --- keşif ---------------------------------------------------------------------------------

    async def _discover(self, provider: str, base_url: str) -> _Cached:
        """``base_url`` yalnız yapılandırmadandır; sürücünün kimlik başlıkları (F5) ona gider."""
        lock = self._locks.setdefault(provider, asyncio.Lock())
        async with lock:  # aynı sağlayıcıya eşzamanlı ikinci istek önbelleği bekler
            now = self._now()
            hit = self._cache.get(provider)
            if hit is not None and now - hit.at < LOCAL_CACHE_TTL:
                return hit
            try:
                raw = await asyncio.wait_for(
                    self._lister.list_models(
                        base_url,
                        timeout=LOCAL_LIST_TIMEOUT_SEC,
                        headers=self._pool.auth_headers(provider),
                    ),
                    timeout=LOCAL_LIST_TIMEOUT_SEC + 0.5,
                )
                ids = valid_model_ids(raw)
                entry = _Cached(now, tuple(ids), None)
                self._seen.setdefault(provider, set()).update(ids)
            except (LocalModelListError, TimeoutError) as exc:
                detail = str(exc) or type(exc).__name__
                entry = _Cached(now, (), f"local server unavailable: {detail}"[:ERROR_MAX_CHARS])
            except Exception as exc:  # beklenmeyen: katalog bozulmaz
                log.warning("local model discovery failed (%s): %s", provider, type(exc).__name__)
                entry = _Cached(now, (), f"local server unavailable: {type(exc).__name__}")
            self._cache[provider] = entry
            return entry

    # --- katalog -------------------------------------------------------------------------------

    async def catalog(self, binary_found: Mapping[str, bool | None] | None = None) -> ModelCatalog:
        found = binary_found or {}
        default = self._default() if self._default is not None else None
        healths = self._pool.health_all()
        names = list(self._providers)
        local = [
            n
            for n in names
            if self._providers[n].driver == LOCAL_HTTP_DRIVER and self._providers[n].base_url
        ]
        results = await asyncio.gather(
            *(self._discover(n, self._providers[n].base_url or "") for n in local)
        )
        discovered = dict(zip(local, results, strict=True))
        groups: list[ProviderModels] = []
        for name in names:
            cfg = self._providers[name]
            caps = self._pool.capabilities(name)
            health = _health(healths.get(name), self._pool, name, found.get(name))
            models = [
                ModelOption(
                    alias=alias,
                    model_id=mid,
                    label=alias if alias == mid else f"{alias} ({mid})",
                    source="config",
                    default=default == (name, alias),
                )
                for alias, mid in cfg.models.items()
            ]
            error: str | None = None
            entry = discovered.get(name)
            if entry is not None:
                if entry.error is not None:
                    health, error = "offline", entry.error
                else:
                    known = set(cfg.models) | set(cfg.models.values())
                    models.extend(
                        ModelOption(
                            alias=mid,
                            model_id=mid,
                            label=mid,
                            source="discovered",
                            default=default == (name, mid),
                        )
                        for mid in entry.ids
                        if mid not in known
                    )
            readonly = caps.supports_readonly_sandbox if caps is not None else False
            groups.append(
                ProviderModels(
                    provider=name,
                    driver=cfg.driver,
                    family=self._pool.family_of(name) or _DRIVER_FAMILY.get(cfg.driver, "local"),
                    kind=provider_kind(cfg.driver),
                    health=health,
                    capabilities=ModelCapabilities(
                        read_project=readonly and has_file_tools(cfg.driver),
                        stream=caps is not None and streams_text(cfg.driver, cfg.parser_mode),
                        json_schema=caps.supports_json_schema if caps is not None else False,
                    ),
                    models=models,
                    error=error,
                )
            )
        return ModelCatalog(providers=groups)


__all__ = [
    "HttpLocalModelLister",
    "LocalModelListError",
    "LocalModelLister",
    "ModelCatalogService",
    "valid_model_ids",
]
