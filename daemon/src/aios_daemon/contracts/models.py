"""Model kataloğu şemaları (ADR-012 D1): ``GET /api/models``. Yalnız Pydantic + saf yardımcılar.

Katalog yapılandırılmış sağlayıcı × modelleri (abonelik CLI'ları ve ``local_http`` yerel
sunucuları) sağlayıcıya göre gruplar; yerel sunucuların ``/models`` listesi canlı okunur
(``source="discovered"``).
LLM çağrısı yoktur (0 token).
"""

from typing import Literal

from pydantic import BaseModel, Field

from aios_daemon.contracts.config import DriverName
from aios_daemon.contracts.drivers import ModelFamily

ProviderKind = Literal["subscription", "local"]
# ok: devre kapalı; degraded: half_open; open: devre açık (kota/hata); offline: ikili yok ya da
# yerel sunucu yanıt vermiyor; unknown: sürücü havuzda yok.
CatalogHealth = Literal["ok", "degraded", "open", "offline", "unknown"]
ModelSource = Literal["config", "discovered"]

# Yerel OpenAI uyumlu HTTP sürücüsü (Ollama / LM Studio): canlı model keşfi yalnız bunda.
LOCAL_HTTP_DRIVER: DriverName = "openai_compatible_http"
# ``read_only`` kipinde dosya okuma aracı sunan sürücüler (ADR-012 D1 ``read_project``). ``mock``
# testlerde CLI sürücülerini temsil eder. ``openai_compatible_http``: araç yok, yalnız AST dilimi.
FILE_TOOL_DRIVERS: frozenset[str] = frozenset(
    {
        "claude_code_cli",
        "openai_codex_cli",
        "google_gemini_cli",
        "google_antigravity_cli",
        "mock",
    }
)


# Gerçek metin akışı (token/parça ``message_delta``) veren sürücüler (ADR-008 U9/D10). codex
# ``--json`` tam öğe verir, antigravity (``agy``) tam mesaj verir → tek "delta" (degrade): akış yok.
# gemini yalnız ``parser_mode="stream_json"`` iken delta alır. ``mock`` testlerde delta üretir.
_STREAMING_DRIVERS: frozenset[str] = frozenset(
    {"claude_code_cli", "openai_compatible_http", "mock"}
)


def streams_text(driver: str, parser_mode: str = "stream_json") -> bool:
    """Katalog ``capabilities.stream``: sürücü yanıtı gerçekten parça parça akıtıyor mu?"""
    if driver == "google_gemini_cli":
        return parser_mode == "stream_json"
    return driver in _STREAMING_DRIVERS


def provider_kind(driver: str) -> ProviderKind:
    """``local_http`` → ``local``; diğer (CLI) sürücüler → ``subscription``."""
    return "local" if driver == LOCAL_HTTP_DRIVER else "subscription"


def has_file_tools(driver: str) -> bool:
    return driver in FILE_TOOL_DRIVERS


class ModelCapabilities(BaseModel):
    read_project: bool  # proje bağlıyken salt okunur dosya araçlarıyla repoyu okur
    stream: bool  # yanıt akışlı gelir (message_delta)
    json_schema: bool  # yapılandırılmış çıktı desteği


class ModelOption(BaseModel):
    alias: str  # oturumda ``model`` olarak gönderilecek değer (discovered: = model_id)
    model_id: str  # somut model kimliği
    label: str
    source: ModelSource
    default: bool = False  # ``chat_default`` profilinin (yoksa varsayılan zincirin) modeli


class ProviderModels(BaseModel):
    provider: str
    driver: DriverName
    family: ModelFamily
    kind: ProviderKind
    health: CatalogHealth
    capabilities: ModelCapabilities
    models: list[ModelOption] = Field(default_factory=list[ModelOption])
    error: str | None = None  # yerel keşif hatası (sunucu kapalı vb.)


class ModelCatalog(BaseModel):
    providers: list[ProviderModels] = Field(default_factory=list[ProviderModels])
