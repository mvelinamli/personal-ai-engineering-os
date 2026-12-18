"""Oturum API testleri için ortak düzenek (ADR-008 D): mock sürücülü havuz, politika, yardımcılar.

Gerçek LLM yok: ``claude`` (anthropic) sohbet/sıkıştırma, ``codex`` (google) eleştirmen rolündedir.
Her şey tmp_path altında (sessions.db, drafts, repo); ~/.aios'a yazılmaz.
"""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.contracts.config import AppConfig, ModelRef, Profile, SessionLimits
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from tests.api.conftest import BASE_URL, Daemon, empty_env, make_settings
from tests.e2e.helpers import make_policy

LEDGER_JSON: dict[str, Any] = {
    "decided_items": ["SQLite kullan"],
    "rejected_ideas": ["Postgres"],
    "open_questions": ["Kimlik doğrulama?"],
    "revised_decisions": [],
    "active_spec_markdown": "# Spec\nSQLite ile başla",
}
CRITIQUE_JSON: dict[str, Any] = {
    "summary": "özet",
    "findings": [
        {"severity": "critical", "title": "Tek nokta hatası", "detail": "yedek yok"},
        {"severity": "simplification", "title": "Kuyruğu kaldır", "detail": "gereksiz"},
    ],
}
DELTAS = ("Mer", "haba", " dünya")


def text_result(provider: str, text: str) -> InvokeResult:
    return InvokeResult(
        provider=provider,
        model="m",
        raw_output=text,
        exit_code=0,
        duration_ms=3,
        tokens_in=10,
        tokens_out=5,
    )


class Brain:
    """``claude`` mock davranışı: sıkıştırma isteği → defter JSON'u, aksi halde sohbet yanıtı.

    ``hold``: set EDİLMEDİKÇE sohbet turu bekler (uçuş/iptal/WS testleri); delta'lar bekleme
    öncesi yayınlanır (MockAdapter delta'ları ``invoke`` başında üretir)."""

    def __init__(self) -> None:
        self.hold = threading.Event()
        self.hold.set()
        self.chat_calls = 0
        self.prompts: list[str] = []

    async def __call__(self, req: InvokeRequest) -> InvokeResult:
        if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
            return text_result("claude", json.dumps(LEDGER_JSON))
        self.chat_calls += 1
        self.prompts.append(req.prompt)
        while not self.hold.is_set():
            await asyncio.sleep(0.01)
        return text_result("claude", f"yanıt-{self.chat_calls}")


def session_policy_json(**limits: object) -> str:
    policy = make_policy()
    policy.profiles["design_critic"] = Profile(primary=ModelRef(provider="codex", model="m"))
    policy.profiles["ledger_compressor"] = Profile(primary=ModelRef(provider="claude", model="m"))
    policy = policy.model_copy(
        update={"sessions": SessionLimits.model_validate({"ledger_every_n_turns": 1, **limits})}
    )
    return json.dumps(policy.model_dump(mode="json"))


def build_session_app(
    tmp_path: Path, brain: Brain, *, deltas: tuple[str, ...] = DELTAS, **limits: object
) -> FastAPI:
    settings = make_settings(tmp_path)
    Path(settings.routing_policy_path).write_text(session_policy_json(**limits), encoding="utf-8")

    def pool_factory(
        app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring
    ) -> ProviderPool:
        del env
        adapters: dict[str, ProviderAdapter] = {
            "claude": MockAdapter("claude", "anthropic", script=[brain], deltas=deltas),
            "codex": MockAdapter(
                "codex",
                "google",
                script=[lambda req: text_result("codex", json.dumps(CRITIQUE_JSON))],
            ),
            "local": MockAdapter("local", "local"),
        }
        return ProviderPool(
            adapters, app_cfg.providers, now=wiring.now, persistence=wiring.persistence
        )

    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return create_app(
        settings,
        config_path=tmp_path / ".aios" / "config.yaml",
        pool_factory=pool_factory,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
    )


def start_daemon(tmp_path: Path, brain: Brain, **kw: Any) -> tuple[TestClient, Daemon]:
    app = build_session_app(tmp_path, brain, **kw)
    client = TestClient(app, base_url=BASE_URL)
    return client, Daemon(client=client, app=app, tmp_path=tmp_path)


def wait_until(cond: Callable[[], bool], timeout: float = 5.0, what: str = "koşul") -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError(f"zaman aşımı: {what}")
        time.sleep(0.01)
