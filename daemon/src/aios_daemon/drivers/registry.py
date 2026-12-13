"""Sürücü kayıt defteri: ProviderConfig → somut ProviderAdapter, AppConfig → ProviderPool."""

from collections.abc import Callable, Mapping

from aios_daemon.contracts.config import AppConfig, DriverName, ProviderConfig
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter
from aios_daemon.drivers.codex_cli import CodexCliAdapter
from aios_daemon.drivers.local_http import OpenAICompatibleHttpAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import PoolEventCallback, ProviderPool

_Builder = Callable[[str, ProviderConfig, dict[str, str] | None], ProviderAdapter]


class UnknownDriverError(ValueError):
    """Yapılandırmada kayıtlı olmayan bir sürücü adı."""


def _claude(name: str, cfg: ProviderConfig, env: dict[str, str] | None) -> ProviderAdapter:
    return ClaudeCliAdapter(name, binary=cfg.binary or "claude", models=cfg.models, env=env)


def _codex(name: str, cfg: ProviderConfig, env: dict[str, str] | None) -> ProviderAdapter:
    return CodexCliAdapter(name, binary=cfg.binary or "codex", models=cfg.models, env=env)


def _http(name: str, cfg: ProviderConfig, env: dict[str, str] | None) -> ProviderAdapter:
    del env
    if not cfg.base_url:
        raise ValueError(f"sağlayıcı '{name}': openai_compatible_http için base_url zorunlu")
    return OpenAICompatibleHttpAdapter(
        name,
        base_url=cfg.base_url,
        models=cfg.models,
        json_mode=cfg.json_mode != "none",
    )


def _mock(name: str, cfg: ProviderConfig, env: dict[str, str] | None) -> ProviderAdapter:
    del cfg, env
    return MockAdapter(name)


BUILDERS: dict[DriverName, _Builder] = {
    "claude_code_cli": _claude,
    "openai_codex_cli": _codex,
    "openai_compatible_http": _http,
    "mock": _mock,
}


def build_adapter(
    name: str, cfg: ProviderConfig, *, env: Mapping[str, str] | None = None
) -> ProviderAdapter:
    builder = BUILDERS.get(cfg.driver)
    if builder is None:
        raise UnknownDriverError(f"sağlayıcı '{name}': bilinmeyen sürücü '{cfg.driver}'")
    return builder(name, cfg, dict(env) if env is not None else None)


def build_pool(
    app: AppConfig,
    *,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] | None = None,
    on_event: PoolEventCallback | None = None,
) -> ProviderPool:
    adapters = {name: build_adapter(name, cfg, env=env) for name, cfg in app.providers.items()}
    if clock is None:
        return ProviderPool(adapters, app.providers, on_event=on_event)
    return ProviderPool(adapters, app.providers, clock=clock, on_event=on_event)
