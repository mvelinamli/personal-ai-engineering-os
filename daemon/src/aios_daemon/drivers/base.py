"""ProviderAdapter soyut tabanı ve sürücüler arası ortak yardımcılar."""

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from aios_daemon.contracts.drivers import (
    AdapterCapabilities,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
)

EventCallback = Callable[[NormalizedEvent], None]

_FENCE_RE = re.compile(r"```(?:json|JSON)?[ \t]*\r?\n?(.*?)```", re.DOTALL)
_QUOTA_RE = re.compile(
    r"rate limit|rate_limit|usage limit|quota|too many requests|limit reached|\b429\b",
    re.IGNORECASE,
)
_AUTH_RE = re.compile(
    r"not logged in|/login|unauthorized|authentication|invalid api key|\b401\b",
    re.IGNORECASE,
)


class ProviderAdapter(ABC):
    """Bir sağlayıcıya (CLI / yerel sunucu) açılan tek kapı.

    Sözleşme: ``invoke`` sağlayıcı hatalarında istisna YÜKSELTMEZ; hatayı
    ``InvokeResult.error_kind`` değerine çevirir (ikili yok / bağlantı reddi
    → "unavailable").
    """

    name: str
    capabilities: AdapterCapabilities

    @abstractmethod
    async def health_check(self) -> bool: ...

    @abstractmethod
    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult: ...

    def auth_headers(self) -> dict[str, str]:
        """Sağlayıcı sunucusuna giden isteklerin kimlik başlıkları (yalnız HTTP sürücüleri; model
        kataloğu keşfi aynı kaynağı kullanır — ADR-012 P1-F F5). Asla günlüğe yazılmaz."""
        return {}

    def workspace_refusal(self, workdir: Path) -> str | None:
        """Sağlayıcı bu çalışma dizininde çağrılmamalıysa nedeni; varsayılan ``None``.

        ``ProviderPool`` ön-uçta sorar: ``None`` değilse aday çağrılmadan atlanır, devre durumu
        ve ``half_open`` deneme hakkı değişmez (ADR-006 D4). Hızlı ve yan etkisiz olmalıdır.
        """
        del workdir
        return None


def _loads_dict(text: str) -> dict[str, Any] | None:
    try:
        value: Any = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    return cast("dict[str, Any]", value) if isinstance(value, dict) else None


def _first_balanced_object(text: str) -> str | None:
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        escaped = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : i + 1]
                    if _loads_dict(candidate) is not None:
                        return candidate
                    break
        start = text.find("{", start + 1)
    return None


def extract_json(text: str) -> dict[str, Any] | None:
    """Metinden bir JSON nesnesi çıkarır; yalnızca dict döner."""
    whole = _loads_dict(text.strip())
    if whole is not None:
        return whole
    for m in _FENCE_RE.finditer(text):
        inner = _loads_dict(m.group(1).strip())
        if inner is not None:
            return inner
    candidate = _first_balanced_object(text)
    return _loads_dict(candidate) if candidate is not None else None


def missing_required(schema: dict[str, Any], data: dict[str, Any]) -> list[str]:
    """Şemanın üst düzey ``required`` anahtarlarından ``data``da eksik olanlar."""
    required = cast("list[Any]", schema.get("required") or [])
    return [str(k) for k in required if k not in data]


def classify_error_text(text: str) -> ErrorKind | None:
    if _QUOTA_RE.search(text):
        return "quota_limit"
    if _AUTH_RE.search(text):
        return "auth_error"
    return None


def apply_schema_check(result: InvokeResult, req: InvokeRequest) -> InvokeResult:
    if req.output_schema is None or not result.ok:
        return result
    parsed = result.parsed_json or extract_json(result.raw_output)
    if parsed is None:
        return result.model_copy(
            update={
                "error_kind": "schema_error",
                "error_detail": "could not parse a JSON object from the output",
            }
        )
    missing = missing_required(req.output_schema, parsed)
    if missing:
        return result.model_copy(
            update={
                "error_kind": "schema_error",
                "error_detail": "missing required fields: " + ", ".join(missing),
            }
        )
    return result.model_copy(update={"parsed_json": parsed})
