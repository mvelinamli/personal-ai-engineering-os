"""ProviderPool: sağlayıcı başına eşzamanlılık sınırı, devre kesici ve yedek zinciri."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import (
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    ModelFamily,
)
from aios_daemon.drivers.base import EventCallback, ProviderAdapter

PoolEvent = dict[str, Any]
PoolEventCallback = Callable[[PoolEvent], None]

UNAVAILABLE_COOLDOWN_SEC = 60.0
_FALLBACK_KINDS: frozenset[ErrorKind] = frozenset({"quota_limit", "auth_error", "unavailable"})


@dataclass
class _Circuit:
    open_until: float | None = None  # clock() değeri; None → kapalı
    permanent: bool = False
    reason: str = ""


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    open: bool
    permanent: bool
    cooldown_remaining_sec: float
    active: int
    reason: str


class ProviderPool:
    def __init__(
        self,
        adapters: dict[str, ProviderAdapter],
        provider_configs: dict[str, ProviderConfig],
        clock: Callable[[], float] = time.monotonic,
        on_event: PoolEventCallback | None = None,
    ) -> None:
        self._adapters = adapters
        self._configs = provider_configs
        self._clock = clock
        self._on_event = on_event
        self._sems = {
            name: asyncio.Semaphore(cfg.max_concurrency) for name, cfg in provider_configs.items()
        }
        self._active: dict[str, int] = dict.fromkeys(provider_configs, 0)
        self._circuits: dict[str, _Circuit] = {name: _Circuit() for name in provider_configs}

    # --- devre kesici -------------------------------------------------------------------------

    def _emit(self, event: PoolEvent, extra: PoolEventCallback | None) -> None:
        if self._on_event is not None:
            self._on_event(event)
        if extra is not None:
            extra(event)

    def _circuit(self, provider: str) -> _Circuit:
        return self._circuits.setdefault(provider, _Circuit())

    def is_open(self, provider: str) -> bool:
        c = self._circuit(provider)
        if c.permanent:
            return True
        if c.open_until is None:
            return False
        if self._clock() >= c.open_until:
            c.open_until = None
            c.reason = ""
            return False
        return True

    def family_of(self, provider: str) -> ModelFamily | None:
        """Sağlayıcının model ailesi; tanımlı değilse None (telemetri / çapraz aile için)."""
        adapter = self._adapters.get(provider)
        return adapter.capabilities.model_family if adapter is not None else None

    def model_id(self, ref: ModelRef) -> str | None:
        """Takma adın somut model kimliği (InvokeResult.model ile eşleştirmek için)."""
        cfg = self._configs.get(ref.provider)
        return cfg.models.get(ref.model) if cfg is not None else None

    def reset(self, provider: str) -> None:
        """Devreyi elle kapatır (auth düzeltildikten sonra)."""
        self._circuits[provider] = _Circuit()

    def _open_circuit(
        self, provider: str, result: InvokeResult, extra: PoolEventCallback | None
    ) -> None:
        kind = result.error_kind
        c = self._circuit(provider)
        if kind == "auth_error":
            c.permanent = True
            c.open_until = None
            cooldown: float | None = None
        else:
            if kind == "quota_limit":
                cooldown = float(self._configs[provider].cooldown_on_quota_sec)
                if result.quota_resets_at is not None:
                    resets = result.quota_resets_at
                    if resets.tzinfo is None:
                        resets = resets.replace(tzinfo=UTC)
                    until_reset = (resets - datetime.now(UTC)).total_seconds()
                    cooldown = max(cooldown, until_reset)
            else:
                cooldown = UNAVAILABLE_COOLDOWN_SEC
            c.open_until = self._clock() + cooldown
            c.permanent = False
        c.reason = kind
        self._emit(
            {
                "type": "quota.circuit_opened" if kind == "quota_limit" else "pool.circuit_opened",
                "provider": provider,
                "reason": kind,
                "detail": result.error_detail,
                "cooldown_sec": cooldown,
                "permanent": c.permanent,
            },
            extra,
        )

    def status(self) -> dict[str, ProviderStatus]:
        out: dict[str, ProviderStatus] = {}
        for name in self._configs:
            is_open = self.is_open(name)
            c = self._circuit(name)
            remaining = 0.0
            if is_open and c.open_until is not None:
                remaining = max(0.0, c.open_until - self._clock())
            out[name] = ProviderStatus(
                provider=name,
                open=is_open,
                permanent=c.permanent,
                cooldown_remaining_sec=remaining,
                active=self._active.get(name, 0),
                reason=c.reason if is_open else "",
            )
        return out

    # --- çağrı --------------------------------------------------------------------------------

    def _skip_reason(
        self,
        ref: ModelRef,
        require_edit: bool,
        exclude_families: set[ModelFamily] | frozenset[ModelFamily],
    ) -> str | None:
        adapter = self._adapters.get(ref.provider)
        cfg = self._configs.get(ref.provider)
        if adapter is None or cfg is None:
            return "sağlayıcı tanımlı değil"
        if ref.model not in cfg.models:
            return f"bilinmeyen model takma adı '{ref.model}'"
        if self.is_open(ref.provider):
            return f"devre açık ({self._circuit(ref.provider).reason})"
        if require_edit and not adapter.capabilities.can_edit_files:
            return "dosya düzenleyemiyor"
        if adapter.capabilities.model_family in exclude_families:
            return f"aile dışlandı ({adapter.capabilities.model_family})"
        return None

    async def invoke(
        self,
        profile: Profile,
        req: InvokeRequest,
        *,
        require_edit: bool = False,
        exclude_families: set[ModelFamily] | frozenset[ModelFamily] = frozenset(),
        on_event: PoolEventCallback | None = None,
        on_adapter_event: EventCallback | None = None,
    ) -> InvokeResult:
        # workspace_write dosya düzenleyebilen aday ister; yetenek reddi devre AÇMAZ.
        require_edit = require_edit or req.mode == "workspace_write"
        skipped: list[str] = []
        last: InvokeResult | None = None
        for ref in profile.chain():
            reason = self._skip_reason(ref, require_edit, exclude_families)
            if reason is not None:
                skipped.append(f"{ref.provider}/{ref.model}: {reason}")
                self._emit(
                    {
                        "type": "pool.skipped",
                        "provider": ref.provider,
                        "model": ref.model,
                        "reason": reason,
                    },
                    on_event,
                )
                continue
            cfg = self._configs[ref.provider]
            adapter = self._adapters[ref.provider]
            call = req.model_copy(update={"model": cfg.models[ref.model]})
            async with self._sems[ref.provider]:
                # Semafor beklerken başka çağrı devreyi açmış olabilir.
                if self.is_open(ref.provider):
                    reason = f"devre açık ({self._circuit(ref.provider).reason})"
                    skipped.append(f"{ref.provider}/{ref.model}: {reason}")
                    self._emit(
                        {
                            "type": "pool.skipped",
                            "provider": ref.provider,
                            "model": ref.model,
                            "reason": reason,
                        },
                        on_event,
                    )
                    continue
                self._active[ref.provider] += 1
                try:
                    result = await adapter.invoke(call, on_adapter_event)
                finally:
                    self._active[ref.provider] -= 1
            if result.error_kind not in _FALLBACK_KINDS:
                return result
            self._open_circuit(ref.provider, result, on_event)
            self._emit(
                {
                    "type": "pool.fallback",
                    "provider": ref.provider,
                    "model": ref.model,
                    "reason": result.error_kind,
                },
                on_event,
            )
            last = result
        if last is not None:
            return last
        detail = "uygun aday yok: " + ("; ".join(skipped) if skipped else "zincir boş")
        return InvokeResult(
            provider="",
            model=req.model,
            raw_output="",
            exit_code=None,
            duration_ms=0,
            error_kind="unavailable",
            error_detail=detail,
        )
