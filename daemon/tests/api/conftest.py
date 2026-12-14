"""API test düzeneği: tmp_path altında ayarlar/yapılandırma, MockAdapter havuzu, sabit env.

Hiçbir test gerçek ~/.aios'a yazmaz ve gerçek CLI çağırmaz.
"""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.api.deps import DaemonState
from aios_daemon.contracts.config import AppConfig, DaemonSettings
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from tests.e2e.helpers import make_policy, sh_git

PORT = 7337
BASE_URL = f"http://127.0.0.1:{PORT}"
ALLOWED_ORIGIN = "http://localhost:5173"

PROJECT_YAML = """\
project_name: demo
primary_language: python
base_branch: main
"""


def git_repo(path: Path, *, project_yaml: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "README.md").write_text("# demo\n")
    if project_yaml:
        (path / ".aios").mkdir(exist_ok=True)
        (path / ".aios" / "project.yaml").write_text(PROJECT_YAML)
    sh_git(path, "init", "-q", "-b", "main")
    sh_git(path, "add", "-A")
    sh_git(path, "commit", "-q", "-m", "init")
    return path


def make_settings(tmp_path: Path, **overrides: object) -> DaemonSettings:
    aios = tmp_path / ".aios"
    aios.mkdir(exist_ok=True)
    (aios / "config.yaml").write_text(
        json.dumps(
            {
                "version": 1,
                "providers": {
                    name: {"driver": "mock", "models": {"m": "mock"}}
                    for name in ("claude", "codex", "local")
                },
            }
        )
    )
    (aios / "routing_policy.yaml").write_text(json.dumps(make_policy().model_dump(mode="json")))
    base: dict[str, object] = {
        "host": "127.0.0.1",
        "port": PORT,
        "worktree_root": str(aios / "worktrees"),
        "lab_db_path": str(aios / "lab.db"),
        "runs_db_path": str(aios / "runs.db"),
        "token_path": str(aios / "daemon.token"),
        "routing_policy_path": str(aios / "routing_policy.yaml"),
    }
    base.update(overrides)
    return DaemonSettings.model_validate(base)


def slow_mock_pool(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
    """Her çağrı uzun sürer: başlatılan koşu kapanışa dek TRIAGING'de bekler."""
    del env
    adapters: dict[str, ProviderAdapter] = {
        name: MockAdapter(name, delay=30) for name in app_cfg.providers
    }
    return ProviderPool(adapters, app_cfg.providers, now=wiring.now, persistence=wiring.persistence)


async def empty_env() -> dict[str, str]:
    return {}


def build_app(tmp_path: Path, settings: DaemonSettings | None = None) -> FastAPI:
    s = settings or make_settings(tmp_path)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return create_app(
        s,
        config_path=tmp_path / ".aios" / "config.yaml",
        pool_factory=slow_mock_pool,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
    )


@dataclass
class Daemon:
    client: TestClient
    app: FastAPI
    tmp_path: Path

    @property
    def state(self) -> DaemonState:
        return self.app.state.aios

    @property
    def token(self) -> str:
        return self.state.token

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@pytest.fixture
def daemon(tmp_path: Path) -> Iterator[Daemon]:
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(client=client, app=app, tmp_path=tmp_path)
