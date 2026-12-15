"""Faz 3 orkestratör testleri için 0 tokenlık sahte sürücü."""

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from aios_daemon.contracts.drivers import (
    AdapterCapabilities,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    ModelFamily,
    NormalizedEvent,
)
from aios_daemon.drivers.base import EventCallback, ProviderAdapter

MockStep = (
    InvokeResult
    | dict[str, Any]
    | Callable[
        [InvokeRequest],
        InvokeResult | dict[str, Any] | Awaitable[InvokeResult | dict[str, Any]],
    ]
)


def mock_result(
    provider: str,
    data: dict[str, Any] | None = None,
    *,
    error_kind: ErrorKind = "none",
    detail: str = "",
    model: str = "mock",
) -> InvokeResult:
    return InvokeResult(
        provider=provider,
        model=model,
        raw_output=json.dumps(data) if data is not None else "",
        parsed_json=data,
        exit_code=0 if error_kind == "none" else 1,
        duration_ms=0,
        error_kind=error_kind,
        error_detail=detail,
    )


class MockAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        family: ModelFamily = "local",
        *,
        script: Sequence[MockStep] = (),
        can_edit: bool = True,
        readonly_sandbox: bool = True,
        json_schema: bool = True,
        delay: float = 0.0,
        healthy: bool = True,
        deltas: Sequence[str] = (),
    ) -> None:
        self.name = name
        self.capabilities = AdapterCapabilities(
            can_edit_files=can_edit,
            supports_readonly_sandbox=readonly_sandbox,
            supports_json_schema=json_schema,
            reports_exact_tokens=False,
            model_family=family,
        )
        self._script = list(script)
        self._delay = delay
        self._healthy = healthy
        self._deltas = tuple(deltas)
        self._index = 0
        self.calls: list[InvokeRequest] = []
        self.active = 0
        self.max_active = 0

    async def health_check(self) -> bool:
        return self._healthy

    def _next_step(self) -> MockStep:
        if not self._script:
            return {}
        step = self._script[min(self._index, len(self._script) - 1)]
        self._index += 1
        return step

    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult:
        self.calls.append(req)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if on_event is not None:
                on_event(NormalizedEvent(kind="message", summary=f"{self.name}: mock çağrı"))
            if self._delay > 0:
                await asyncio.sleep(self._delay)
            if on_event is not None and req.stream_text:
                offset = 0
                for chunk in self._deltas:
                    on_event(
                        NormalizedEvent(
                            kind="message_delta", summary=chunk, raw_meta={"offset": offset}
                        )
                    )
                    offset += len(chunk)
            step = self._next_step()
            if callable(step):
                out: Any = step(req)
                if inspect.isawaitable(out):
                    out = await out
                step = out
            if isinstance(step, InvokeResult):
                result = step
            else:
                result = mock_result(self.name, step, model=req.model or "mock")
            return result.model_copy(update={"provider": self.name, "model": req.model})
        finally:
            self.active -= 1
