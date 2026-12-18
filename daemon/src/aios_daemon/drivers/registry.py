"""Sürücü kayıt defteri: ProviderConfig → somut ProviderAdapter, AppConfig → ProviderPool."""

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime

from aios_daemon.contracts.config import AppConfig, DriverName, ProviderConfig
from aios_daemon.drivers.antigravity_cli import AntigravityCliAdapter
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.circuit import HealthPersistence
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter
from aios_daemon.drivers.codex_cli import CodexCliAdapter
from aios_daemon.drivers.google_cli import GoogleCliAdapter
from aios_daemon.drivers.local_http import OpenAICompatibleHttpAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import PoolEventCallback, ProviderPool

NowFn = Callable[[], datetime]
# (ad, yapılandırma, ortam, duvar saati) → bağdaştırıcı. Saat yalnız `quota_resets_at` hesaplayan
# sürücülerde kullanılır (Google: `retryDelay`); havuzla aynı saat olsun diye build_pool geçirir.
_Builder = Callable[[str, ProviderConfig, dict[str, str] | None, NowFn | None], ProviderAdapter]
HealthCheck = Callable[[], Awaitable[bool]]

# Yerel CLI ikilisi çalıştıran sürücüler: `health_check()` = `{binary} --version` (ağ/istem yok).
# Diğerlerinde (HTTP, mock) `binary_found` anlamsızdır → REST'te None (ADR-006 D9).
CLI_DRIVERS: frozenset[DriverName] = frozenset(
    {"claude_code_cli", "openai_codex_cli", "google_gemini_cli", "google_antigravity_cli"}
)


class UnknownDriverError(ValueError):
    """Yapılandırmada kayıtlı olmayan bir sürücü adı."""


def _claude(
    name: str, cfg: ProviderConfig, env: dict[str, str] | None, now: NowFn | None
) -> ProviderAdapter:
    del now
    return ClaudeCliAdapter(name, binary=cfg.binary or "claude", models=cfg.models, env=env)


def _codex(
    name: str, cfg: ProviderConfig, env: dict[str, str] | None, now: NowFn | None
) -> ProviderAdapter:
    del now
    return CodexCliAdapter(name, binary=cfg.binary or "codex", models=cfg.models, env=env)


def _google(
    name: str, cfg: ProviderConfig, env: dict[str, str] | None, now: NowFn | None
) -> ProviderAdapter:
    # `home` verilmez: yalnız testler içindir (None → Path.home(); ADR-006 D1).
    return GoogleCliAdapter(
        name,
        binary=cfg.binary or "gemini",
        models=cfg.models,
        env=env,
        command_template=cfg.command_template,
        parser_mode=cfg.parser_mode,
        gemini_extensions=cfg.gemini_extensions,
        gemini_mcp_servers=cfg.gemini_mcp_servers,
        # `retryDelay` → `quota_resets_at = now + N`: havuzun devre saatiyle aynı kaynak.
        now=now,
    )


def _antigravity(
    name: str, cfg: ProviderConfig, env: dict[str, str] | None, now: NowFn | None
) -> ProviderAdapter:
    return AntigravityCliAdapter(
        name,
        binary=cfg.binary or "agy",
        models=cfg.models,
        env=env,
        command_template=cfg.command_template,
        parser_mode=cfg.parser_mode,
        now=now,
    )


def _http(
    name: str, cfg: ProviderConfig, env: dict[str, str] | None, now: NowFn | None
) -> ProviderAdapter:
    del env, now
    if not cfg.base_url:
        raise ValueError(f"provider '{name}': base_url is required for openai_compatible_http")
    return OpenAICompatibleHttpAdapter(
        name,
        base_url=cfg.base_url,
        models=cfg.models,
        thinking=cfg.thinking,
        max_tokens=cfg.max_tokens,
        json_mode=cfg.json_mode != "none",
    )


def _mock(
    name: str, cfg: ProviderConfig, env: dict[str, str] | None, now: NowFn | None
) -> ProviderAdapter:
    del cfg, env, now
    return MockAdapter(name)


BUILDERS: dict[DriverName, _Builder] = {
    "claude_code_cli": _claude,
    "openai_codex_cli": _codex,
    "google_gemini_cli": _google,
    "google_antigravity_cli": _antigravity,
    "openai_compatible_http": _http,
    "mock": _mock,
}


def build_adapter(
    name: str,
    cfg: ProviderConfig,
    *,
    env: Mapping[str, str] | None = None,
    now: NowFn | None = None,
) -> ProviderAdapter:
    """``now``: sürücünün ``quota_resets_at`` hesabında kullandığı UTC duvar saati (``None`` →
    sürücünün varsayılanı ``datetime.now(UTC)``)."""
    builder = BUILDERS.get(cfg.driver)
    if builder is None:
        raise UnknownDriverError(f"provider '{name}': unknown driver '{cfg.driver}'")
    return builder(name, cfg, dict(env) if env is not None else None, now)


def _wall_now() -> datetime:
    return datetime.now(UTC)


def build_pool(
    app: AppConfig,
    *,
    env: Mapping[str, str] | None = None,
    now: Callable[[], datetime] | None = None,
    persistence: HealthPersistence | None = None,
    on_event: PoolEventCallback | None = None,
) -> ProviderPool:
    """Havuz. ``now``: UTC duvar saati (varsayılan ``datetime.now(UTC)``; testlerde sahte saat);
    ``persistence``: devre durumunun yazıldığı depo (``RunStore``; ADR-006 D7)."""
    clock = now or _wall_now
    # Aynı saat bağdaştırıcılara da geçer: Google `quota_resets_at` (retryDelay) havuzun devre
    # hesabıyla aynı saatten üretilir (sahte saatte tutarlı; ADR-006 D5).
    adapters = {
        name: build_adapter(name, cfg, env=env, now=clock) for name, cfg in app.providers.items()
    }
    return ProviderPool(
        adapters,
        app.providers,
        now=clock,
        on_event=on_event,
        persistence=persistence,
    )


def build_health_checks(
    app: AppConfig, *, env: Mapping[str, str] | None = None
) -> dict[str, HealthCheck]:
    """CLI sürücülü sağlayıcılar için ``health_check`` çağrılabilirleri (``binary_found``).

    Havuzdaki örneklerle aynı yapılandırma ve ortamla kurulan ayrı bağdaştırıcılardır
    (``health_check`` durumsuzdur; havuzun iç bağdaştırıcılarına erişilmez). Kurmak hiçbir
    süreç başlatmaz; yalnız çağrı ``{binary} --version`` çalıştırır.
    """
    return {
        name: build_adapter(name, cfg, env=env).health_check
        for name, cfg in app.providers.items()
        if cfg.driver in CLI_DRIVERS
    }
