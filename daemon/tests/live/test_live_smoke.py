"""Canlı smoke testleri: gerçek CLI/yerel model çağırır. Yalnızca AIOS_LIVE=1 ile, `-m live`."""

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter
from aios_daemon.drivers.codex_cli import CodexCliAdapter
from aios_daemon.drivers.google_cli import GoogleCliAdapter
from aios_daemon.drivers.local_http import OpenAICompatibleHttpAdapter

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("AIOS_LIVE") != "1", reason="AIOS_LIVE=1 gerekli"),
]

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def _ask(adapter: ProviderAdapter, model: str) -> InvokeResult:
    with tempfile.TemporaryDirectory() as d:
        req = InvokeRequest(
            prompt='What is 2+2? Reply as JSON {"answer": "<number>"}.',
            workdir=Path(d),
            mode="text_only",
            model=model,
            output_schema=SCHEMA,
            timeout_sec=120,
        )
        return asyncio.run(adapter.invoke(req))


def _check(res: InvokeResult) -> None:
    assert res.ok, res.error_detail
    assert res.parsed_json is not None
    assert "4" in str(res.parsed_json["answer"])
    assert res.tokens_in is not None
    assert res.tokens_in > 0


def test_claude_live() -> None:
    if shutil.which("claude") is None:
        pytest.skip("claude PATH'te yok")
    _check(_ask(ClaudeCliAdapter("claude", models={"haiku": "claude-haiku-5-5"}), "haiku"))


def test_codex_live() -> None:
    if shutil.which("codex") is None:
        pytest.skip("codex PATH'te yok")
    model = os.environ.get("AIOS_LIVE_CODEX_MODEL", "gpt-5.3-codex")
    _check(_ask(CodexCliAdapter("codex", models={"default": model}), "default"))


def test_google_live() -> None:
    # ADR-006 G: varsayılan şablonun (-p + stdin, stream-json, google_enforced_args()) canlı
    # doğrulaması. Abonelik kotası harcar; yalnız AIOS_LIVE=1 ile.
    if shutil.which("gemini") is None:
        pytest.skip("gemini PATH'te yok")
    model = os.environ.get("AIOS_LIVE_GEMINI_MODEL", "gemini-2.5-flash")
    _check(_ask(GoogleCliAdapter("google", models={"default": model}), "default"))


def test_local_live() -> None:
    base = os.environ.get("AIOS_LIVE_LOCAL_URL", "http://127.0.0.1:11434/v1")
    model = os.environ.get("AIOS_LIVE_LOCAL_MODEL", "qwen2.5-coder:7b")
    adapter = OpenAICompatibleHttpAdapter(
        "local", base_url=base, models={"fast": model}, json_mode=True
    )
    if not asyncio.run(adapter.health_check()):
        pytest.skip("yerel sunucu erişilemiyor")
    _check(_ask(adapter, "fast"))
