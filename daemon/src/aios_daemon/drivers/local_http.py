"""OpenAI uyumlu yerel HTTP sunucusu (Ollama / LM Studio) sürücüsü."""

import contextlib
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx

from aios_daemon.contracts.drivers import (
    AdapterCapabilities,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
)
from aios_daemon.drivers.base import (
    EventCallback,
    ProviderAdapter,
    apply_schema_check,
    extract_json,
)


def _parse_sse(lines: list[str], on_event: EventCallback | None) -> tuple[str, dict[str, Any]]:
    """OpenAI uyumlu SSE akışı → (tam metin, usage). Her ``delta.content`` bir ``message_delta``."""
    parts: list[str] = []
    usage: dict[str, Any] = {}
    offset = 0
    for line in lines:
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        chunk = cast("dict[str, Any]", json.loads(data))
        u = chunk.get("usage")
        if isinstance(u, dict):
            usage = cast("dict[str, Any]", u)
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        first = cast("dict[str, Any]", choices[0])
        piece = cast("dict[str, Any]", first.get("delta") or {}).get("content")
        if not isinstance(piece, str) or not piece:
            continue
        parts.append(piece)
        if on_event is not None:
            with contextlib.suppress(Exception):
                on_event(
                    NormalizedEvent(
                        kind="message_delta", summary=piece, raw_meta={"offset": offset}
                    )
                )
        offset += len(piece)
    return "".join(parts), usage


class OpenAICompatibleHttpAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        *,
        base_url: str,
        models: dict[str, str],
        json_mode: bool,
        api_key: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self._base_url = base_url.rstrip("/")
        self._models = models
        self._json_mode = json_mode
        self._api_key = api_key
        self._transport = transport
        self.capabilities = AdapterCapabilities(
            can_edit_files=False,
            supports_readonly_sandbox=True,
            supports_json_schema=json_mode,
            reports_exact_tokens=True,
            model_family="local",
        )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=timeout)

    async def health_check(self) -> bool:
        try:
            async with self._client(5.0) as client:
                resp = await client.get(f"{self._base_url}/models", headers=self._headers())
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def _fail(
        self,
        model: str,
        start: float,
        kind: ErrorKind,
        detail: str,
        *,
        exit_code: int | None = 1,
        resets: datetime | None = None,
    ) -> InvokeResult:
        return InvokeResult(
            provider=self.name,
            model=model,
            raw_output="",
            exit_code=exit_code,
            duration_ms=int((time.monotonic() - start) * 1000),
            error_kind=kind,
            error_detail=detail,
            quota_resets_at=resets,
        )

    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult:
        start = time.monotonic()
        try:
            return await self._invoke(req, on_event, start)
        except Exception as exc:  # sözleşme: invoke asla raise etmez
            model = self._models.get(req.model, req.model)
            return self._fail(model, start, "crash", f"{type(exc).__name__}: {exc}")

    async def _invoke(
        self, req: InvokeRequest, on_event: EventCallback | None, start: float
    ) -> InvokeResult:
        model = self._models.get(req.model, req.model)
        if req.mode == "workspace_write":
            # Yetenek reddi görev/yönlendirme hatasıdır; "unavailable" olsaydı havuz devreyi açardı.
            return self._fail(model, start, "crash", "yerel model dosya düzenleyemez")

        messages: list[dict[str, str]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        messages.append({"role": "user", "content": req.prompt})
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": req.stream_text}
        if self._json_mode:
            if req.output_schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "output", "schema": req.output_schema},
                }
            else:
                payload["response_format"] = {"type": "json_object"}

        sse_lines: list[str] = []
        try:
            async with self._client(float(req.timeout_sec)) as client:
                if req.stream_text:
                    async with client.stream(
                        "POST",
                        f"{self._base_url}/chat/completions",
                        json=payload,
                        headers=self._headers(),
                    ) as sresp:
                        if sresp.status_code < 400:
                            sse_lines = [ln async for ln in sresp.aiter_lines()]
                            resp = httpx.Response(
                                sresp.status_code, headers=sresp.headers, content=b""
                            )
                        else:
                            await sresp.aread()
                            resp = sresp
                else:
                    resp = await client.post(
                        f"{self._base_url}/chat/completions", json=payload, headers=self._headers()
                    )
        except httpx.ConnectError as e:
            return self._fail(model, start, "unavailable", f"bağlantı kurulamadı: {e}")
        except httpx.ConnectTimeout as e:
            return self._fail(model, start, "unavailable", f"bağlantı zaman aşımı: {e}")
        except httpx.TimeoutException as e:
            return self._fail(model, start, "timeout", f"zaman aşımı: {e}", exit_code=None)
        except httpx.HTTPError as e:
            return self._fail(model, start, "crash", f"HTTP hatası: {e}")

        code = resp.status_code
        if code == 429:
            resets: datetime | None = None
            retry = resp.headers.get("Retry-After")
            if retry is not None and retry.strip().isdigit():
                resets = datetime.now(UTC) + timedelta(seconds=int(retry))
            return self._fail(model, start, "quota_limit", "HTTP 429", resets=resets)
        if code in (401, 403):
            return self._fail(model, start, "auth_error", f"HTTP {code}")
        if code >= 500:
            return self._fail(model, start, "unavailable", f"HTTP {code}")
        if code >= 400:
            return self._fail(model, start, "crash", f"HTTP {code}: {resp.text[:200]}")

        content: Any
        try:
            if req.stream_text:
                content, usage = _parse_sse(sse_lines, on_event)
            else:
                body = cast("dict[str, Any]", resp.json())
                content = body["choices"][0]["message"]["content"]
                usage = cast("dict[str, Any]", body.get("usage") or {})
            tin = usage.get("prompt_tokens")
            tout = usage.get("completion_tokens")
            tokens_in = tin if isinstance(tin, int) else None
            tokens_out = tout if isinstance(tout, int) else None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return self._fail(model, start, "crash", "bozuk yanıt gövdesi")
        if not isinstance(content, str):
            return self._fail(model, start, "crash", "bozuk yanıt gövdesi")

        if on_event is not None:
            with contextlib.suppress(Exception):  # callback hatası sonucu bozmaz
                on_event(NormalizedEvent(kind="message", summary=content[:200]))
        result = InvokeResult(
            provider=self.name,
            model=model,
            raw_output=content,
            parsed_json=extract_json(content),
            exit_code=0,
            duration_ms=int((time.monotonic() - start) * 1000),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        return apply_schema_check(result, req)
