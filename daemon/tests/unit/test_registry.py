from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config
from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter
from aios_daemon.drivers.codex_cli import CodexCliAdapter
from aios_daemon.drivers.local_http import OpenAICompatibleHttpAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.registry import UnknownDriverError, build_adapter, build_pool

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
