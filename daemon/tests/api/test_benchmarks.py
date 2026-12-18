import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from aios_daemon.contracts.config import ProviderConfig
from tests.api.conftest import Daemon

URL = "/api/lab/benchmarks"


def test_benchmarks(daemon: Daemon, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".aios").mkdir(exist_ok=True)
    monkeypatch.setattr(daemon.state.settings, "lab_db_path", "~/.aios/lab.db")
    calls: list[tuple[str, str | int]] = []
    answers = iter(["100", "O(n²)", "wrong"] * 2)

    async def send(
        self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        data = json.loads(request.content or b"{}")
        body: dict[str, Any] = {}
        if request.url.path == "/api/ps":
            body = {"models": []}
        elif request.url.path == "/api/generate":
            calls.append((data["model"], data["keep_alive"]))
        elif request.url.path == "/v1/chat/completions":
            assert data["reasoning_effort"] == "none" and data["max_tokens"] == 256
            body = {"choices": [{"message": {"content": json.dumps({"answer": next(answers)})}}]}
        else:
            assert request.url.path == "/api/show"
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    daemon.state.app_config.providers["local"] = ProviderConfig(
        driver="openai_compatible_http",
        base_url="http://127.0.0.1:11434/v1",
        models={"a": "a:4b", "b": "b:9b", "c": "c:cloud"},
    )
    client = daemon.client
    assert client.get(URL).status_code == 401
    tags = ["a:4b", "b:9b"]
    assert client.get(URL, headers=daemon.auth).json()["models"] == tags
    for invalid in [[], ["c:cloud"], ["a:4b", "a:4b"], ["other"]]:
        assert client.post(URL, json={"models": invalid}, headers=daemon.auth).status_code == 422
    result = client.post(URL, json={"models": tags}, headers=daemon.auth)
    assert result.status_code == 200, result.text
    assert calls == [(m, k) for m in tags for k in ("5m", 0)]
    assert [row["correct"] for row in result.json()["results"]] == [True, True, False] * 2
    assert client.get(URL, headers=daemon.auth).json()["runs"] == [result.json()]
    assert (tmp_path / ".aios" / "benchmarks-v1.json").is_file()
    assert not daemon.state.lab_store.model_stats()


@pytest.mark.parametrize("mode,status", [("remote", 422), ("busy", 409), ("offline", 503)])
def test_benchmark_preflight(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch, mode: str, status: int
) -> None:
    async def send(
        self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        if mode == "offline":
            raise httpx.ConnectError("offline")
        if request.url.path == "/api/show":
            body: dict[str, Any] = {"remote_host": "example.org"} if mode == "remote" else {}
        else:
            assert request.url.path == "/api/ps"
            body = {"models": [{"name": "other"}]}
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    daemon.state.app_config.providers["local"] = ProviderConfig(
        driver="openai_compatible_http", base_url="http://localhost:11434/v1", models={"a": "a:4b"}
    )
    assert (
        daemon.client.post(URL, json={"models": ["a:4b"]}, headers=daemon.auth).status_code
        == status
    )
    assert daemon.client.get(URL, headers=daemon.auth).json()["running"] is False
