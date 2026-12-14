import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config
from aios_daemon.contracts.config import AppConfig, ProviderConfig
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter
from aios_daemon.drivers.codex_cli import CodexCliAdapter
from aios_daemon.drivers.google_cli import GoogleCliAdapter
from aios_daemon.drivers.local_http import OpenAICompatibleHttpAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.registry import (
    UnknownDriverError,
    build_adapter,
    build_health_checks,
    build_pool,
)

TEMPLATE = Path(__file__).parents[2] / "config_templates" / "app.yaml"


def test_claude() -> None:
    cfg = ProviderConfig(driver="claude_code_cli", binary="/x/claude", models={"a": "m"})
    ad = build_adapter("c", cfg, env={"K": "V"})
    assert isinstance(ad, ClaudeCliAdapter)
    assert ad.binary == "/x/claude"
    assert ad.models == {"a": "m"}
    assert ad.env == {"K": "V"}


def test_codex() -> None:
    cfg = ProviderConfig(driver="openai_codex_cli", models={"d": "gpt"})
    ad = build_adapter("x", cfg)
    assert isinstance(ad, CodexCliAdapter)
    assert ad.name == "x"


@pytest.mark.parametrize(("mode", "expected"), [("json_schema", True), ("none", False)])
def test_http(mode: str, expected: bool) -> None:
    cfg = ProviderConfig.model_validate(
        {
            "driver": "openai_compatible_http",
            "base_url": "http://h/v1",
            "json_mode": mode,
            "models": {"f": "m"},
        }
    )
    ad = build_adapter("l", cfg)
    assert isinstance(ad, OpenAICompatibleHttpAdapter)
    assert ad.capabilities.supports_json_schema is expected
    assert ad.capabilities.can_edit_files is False


def test_http_requires_base_url() -> None:
    with pytest.raises(ValueError, match="base_url"):
        build_adapter("l", ProviderConfig(driver="openai_compatible_http", models={}))


def test_mock() -> None:
    assert isinstance(build_adapter("m", ProviderConfig(driver="mock", models={})), MockAdapter)


def test_unknown_driver() -> None:
    cfg = ProviderConfig.model_construct(driver="nope", models={})  # type: ignore[arg-type]
    with pytest.raises(UnknownDriverError, match="nope"):
        build_adapter("z", cfg)


def test_build_pool_from_template() -> None:
    pool = build_pool(load_app_config(TEMPLATE))
    assert set(pool.status()) == {"claude_cli"}


# --- Faz 6C D: google_gemini_cli + build_pool(now=, persistence=) ------------------------------

T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def test_google() -> None:
    cfg = ProviderConfig(
        driver="google_gemini_cli",
        models={"pro": "gemini-2.5-pro"},
        parser_mode="json",
        command_template=["{binary}", "--model={model}", "--output-format={output_format}"],
        gemini_extensions=["ext-a"],
        gemini_mcp_servers=["srv"],
    )
    ad = build_adapter("gem", cfg, env={"K": "V"})
    assert isinstance(ad, GoogleCliAdapter)
    assert ad.name == "gem"
    assert ad.binary == "gemini"  # varsayılan
    assert ad.models == {"pro": "gemini-2.5-pro"}
    assert ad.env == {"K": "V"}
    assert ad.parser_mode == "json"
    assert ad.command_template == cfg.command_template
    assert ad.gemini_extensions == ["ext-a"]
    assert ad.gemini_mcp_servers == ["srv"]
    assert ad.capabilities.model_family == "google"
    assert ad._home is None  # pyright: ignore[reportPrivateUsage] — home verilmez


def test_google_binary_override() -> None:
    cfg = ProviderConfig(driver="google_gemini_cli", binary="/opt/gemini", models={"f": "m"})
    ad = build_adapter("g", cfg)
    assert isinstance(ad, GoogleCliAdapter) and ad.binary == "/opt/gemini"


class _MemStore:
    def __init__(self, rows: list[ProviderHealth]) -> None:
        self.rows = {h.provider: h for h in rows}
        self.saved: list[ProviderHealth] = []

    def load_provider_health(self) -> list[ProviderHealth]:
        return list(self.rows.values())

    def save_provider_health(self, h: ProviderHealth) -> None:
        self.saved.append(h)
        self.rows[h.provider] = h


def test_build_pool_wires_now_and_persistence() -> None:
    app = AppConfig.model_validate(
        {"version": 1, "providers": {"m": {"driver": "mock", "models": {"x": "mock"}}}}
    )
    expired = ProviderHealth(
        provider="m",
        state="open",
        reason="unavailable",
        cooldown_until=T0 - timedelta(minutes=1),
        consecutive_failures=1,
        opened_at=T0 - timedelta(minutes=2),
        updated_at=T0 - timedelta(minutes=2),
    )
    store = _MemStore([expired])
    pool = build_pool(app, now=lambda: T0, persistence=store)
    pool.load_health(store.load_provider_health())
    asyncio.run(pool.flush())
    assert [(h.state, h.updated_at) for h in store.saved] == [("half_open", T0)]


def test_build_pool_passes_now_to_google_adapter() -> None:
    """Google ``quota_resets_at`` (retryDelay) havuzun devre saatiyle aynı kaynaktan üretilir."""
    app = AppConfig.model_validate(
        {
            "version": 1,
            "providers": {"g": {"driver": "google_gemini_cli", "models": {"x": "gemini-2.5-pro"}}},
        }
    )

    def clock() -> datetime:
        return T0

    pool = build_pool(app, now=clock)
    ad = pool._adapters["g"]  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ad, GoogleCliAdapter)
    assert ad._now is clock  # pyright: ignore[reportPrivateUsage]
    assert pool._now_fn is clock  # pyright: ignore[reportPrivateUsage]
    # build_adapter tek başına: now verilmezse sürücünün kendi duvar saati.
    solo = build_adapter("g", app.providers["g"])
    assert isinstance(solo, GoogleCliAdapter) and solo._now is not clock  # pyright: ignore[reportPrivateUsage]
    assert solo._now().tzinfo is not None  # pyright: ignore[reportPrivateUsage]


def test_build_health_checks_only_cli_drivers() -> None:
    app = AppConfig.model_validate(
        {
            "version": 1,
            "providers": {
                "c": {"driver": "claude_code_cli", "models": {"x": "m"}},
                "x": {"driver": "openai_codex_cli", "models": {"x": "m"}},
                "g": {"driver": "google_gemini_cli", "models": {"x": "gemini-2.5-pro"}},
                "l": {"driver": "openai_compatible_http", "base_url": "http://h/v1", "models": {}},
                "m": {"driver": "mock", "models": {}},
            },
        }
    )
    assert set(build_health_checks(app)) == {"c", "x", "g"}


def test_health_check_missing_binary_is_false(tmp_path: Path) -> None:
    app = AppConfig.model_validate(
        {
            "version": 1,
            "providers": {
                "g": {
                    "driver": "google_gemini_cli",
                    "binary": str(tmp_path / "yok" / "gemini"),
                    "models": {"x": "gemini-2.5-pro"},
                }
            },
        }
    )
    check = build_health_checks(app)["g"]

    async def run() -> bool:
        return await check()

    assert asyncio.run(run()) is False
