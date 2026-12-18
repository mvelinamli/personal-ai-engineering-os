"""Sağlayıcı tespiti/denetimi (ADR-011 D3): sahte portlar; ağ/alt süreç/LLM yok."""

import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.contracts.system import ProviderUpsert
from aios_daemon.system.ports import CommandResult, HttpResponse, ProbeError
from aios_daemon.system.providers import (
    Probe,
    ProviderConfigError,
    build_provider_config,
    check_provider,
    detect_providers,
    expand_models,
    is_loopback_url,
    make_probe,
    model_alias,
    parse_model_lines,
    routing_snippet,
)


class Runner:
    def __init__(
        self, login_code: int = 0, models: str = "gemini-4-neon-high\ngemini-4-neon-low\n"
    ) -> None:
        self.calls: list[list[str]] = []
        self.login_code = login_code
        self.models = models

    async def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        self.calls.append([Path(argv[0]).name, *argv[1:]])
        if list(argv[1:]) == ["login", "--status"]:
            return CommandResult(self.login_code, "", "")
        if list(argv[1:]) == ["models"]:
            return CommandResult(0, self.models, "")
        return CommandResult(0, f"{Path(argv[0]).name} 1.2.3\n", "")


class Http:
    def __init__(self, routes: dict[str, HttpResponse | Exception]) -> None:
        self.routes = routes
        self.urls: list[str] = []

    async def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        self.urls.append(url)
        r = self.routes.get(url, ProbeError("ConnectError"))
        if isinstance(r, Exception):
            raise r
        return r


async def _login_env() -> dict[str, str]:
    return {"PATH": "/login/bin"}


def probe_of(runner: Runner, http: Http, installed: frozenset[str], home: Path) -> Probe:
    def which(name: str, path: str | None = None) -> str | None:
        return f"/fake/{name}" if name in installed else None

    return asyncio.run(
        make_probe(
            home=home,
            env={"PATH": "/usr/bin"},
            runner=runner,
            http=http,
            which=which,
            login_env_resolver=_login_env,
        )
    )


OLLAMA = HttpResponse(200, json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]}))
LMSTUDIO = HttpResponse(200, json.dumps({"data": [{"id": "llama-3"}, {"id": "phi"}]}))


def test_detect_clis_and_local_servers(tmp_path: Path) -> None:
    runner = Runner()
    http = Http(
        {"http://127.0.0.1:11434/v1/models": OLLAMA, "http://127.0.0.1:1234/v1/models": LMSTUDIO}
    )
    probe = probe_of(runner, http, frozenset({"claude", "agy"}), tmp_path)
    configured = {
        "my_ollama": ProviderConfig.model_validate(
            {
                "driver": "openai_compatible_http",
                "base_url": "http://127.0.0.1:11434/v1/",
                "models": {"a": "qwen2.5-coder:7b"},
            }
        )
    }
    det = asyncio.run(detect_providers(probe, configured))
    clis = {c.id: c for c in det.clis}
    assert clis["claude"].installed and clis["claude"].version == "claude 1.2.3"
    assert not clis["codex"].installed and clis["codex"].version is None
    agy = clis["agy"]
    assert agy.auth == "signed_in" and agy.available_models == [
        "gemini-4-neon-high",
        "gemini-4-neon-low",
    ]
    assert "agy login" in agy.login_hint
    expected = (
        "https://antigravity.google/cli, then: agy login"
        if sys.platform == "win32"
        else "curl -fsSL https://antigravity.google/cli/install.sh"
    )
    assert expected in agy.install_hint
    assert not clis["gemini"].installed
    assert clis["gemini"].note and "agy" in clis["gemini"].note
    servers = {s.id: s for s in det.local_servers}
    assert servers["ollama"].reachable and servers["ollama"].models == ["qwen2.5-coder:7b"]
    assert servers["ollama"].configured_as == ["my_ollama"]
    assert servers["lmstudio"].models == ["llama-3", "phi"]
    assert not servers["llamacpp"].reachable
    # yalnız yerel adreslere GET; LLM yolu yok
    assert all(u.startswith("http://127.0.0.1:") and u.endswith("/models") for u in http.urls)
    assert ["claude", "--version"] in runner.calls


def test_detect_agy_signed_out_skips_models(tmp_path: Path) -> None:
    runner = Runner(login_code=1)
    probe = probe_of(runner, Http({}), frozenset({"agy"}), tmp_path)
    agy = next(c for c in asyncio.run(detect_providers(probe, {})).clis if c.id == "agy")
    assert agy.auth == "signed_out" and agy.available_models == []
    assert ["agy", "models"] not in runner.calls


def test_detect_custom_scan_loopback_only(tmp_path: Path) -> None:
    http = Http({"http://localhost:9999/v1/models": LMSTUDIO})
    probe = probe_of(Runner(), http, frozenset(), tmp_path)
    det = asyncio.run(
        detect_providers(probe, {}, ["http://localhost:9999/v1", "http://evil.example/v1"])
    )
    custom = [s for s in det.local_servers if s.id.startswith("custom")]
    assert [s.base_url for s in custom] == ["http://localhost:9999/v1"]
    assert custom[0].reachable
    assert not any("evil.example" in u for u in http.urls)


def test_check_cli_states(tmp_path: Path) -> None:
    cfg = ProviderConfig.model_validate(
        {"driver": "google_antigravity_cli", "models": {"pro": "gemini-4-neon-high"}}
    )
    ok = asyncio.run(
        check_provider(probe_of(Runner(), Http({}), frozenset({"agy"}), tmp_path), "a", cfg)
    )
    assert ok.status == "ok" and ok.models_found == ["gemini-4-neon-high"]
    out = asyncio.run(
        check_provider(
            probe_of(Runner(login_code=1), Http({}), frozenset({"agy"}), tmp_path), "a", cfg
        )
    )
    assert out.status == "warn" and out.hint == "agy login"
    gone = asyncio.run(
        check_provider(probe_of(Runner(), Http({}), frozenset(), tmp_path), "a", cfg)
    )
    assert gone.status == "fail" and gone.hint and "antigravity.google" in gone.hint
    miss = asyncio.run(
        check_provider(
            probe_of(Runner(models="other-model\n"), Http({}), frozenset({"agy"}), tmp_path),
            "a",
            cfg,
        )
    )
    assert miss.status == "warn" and miss.models_missing == ["gemini-4-neon-high"]


def test_check_local(tmp_path: Path) -> None:
    cfg = ProviderConfig.model_validate(
        {
            "driver": "openai_compatible_http",
            "base_url": "http://127.0.0.1:11434/v1",
            "models": {"q": "qwen2.5-coder:7b", "z": "absent"},
        }
    )
    http = Http({"http://127.0.0.1:11434/v1/models": OLLAMA})
    res = asyncio.run(check_provider(probe_of(Runner(), http, frozenset(), tmp_path), "o", cfg))
    assert res.status == "warn" and res.models_missing == ["absent"]
    down = asyncio.run(
        check_provider(probe_of(Runner(), Http({}), frozenset(), tmp_path), "o", cfg)
    )
    assert down.status == "fail"


def test_build_provider_config_local_and_cli() -> None:
    body = ProviderUpsert(
        name="lm",
        kind="local",
        base_url="http://127.0.0.1:1234/v1",
        model_ids=["Llama-3:8b", "phi"],
    )
    cfg = build_provider_config(expand_models(body))
    assert cfg.driver == "openai_compatible_http"
    assert cfg.models == {"llama_3_8b": "Llama-3:8b", "phi": "phi"}
    agy = build_provider_config(
        ProviderUpsert(name="agy1", kind="cli", driver="google_antigravity_cli")
    )
    assert agy.parser_mode == "json" and agy.models


@pytest.mark.parametrize(
    "body",
    [
        ProviderUpsert(
            name="x", kind="local", base_url="http://10.0.0.5:1234/v1", models={"a": "b"}
        ),
        ProviderUpsert(name="x", kind="local", base_url="http://127.0.0.1:1/v1"),
        ProviderUpsert(name="x", kind="cli", driver="openai_compatible_http"),
        ProviderUpsert(name="x", kind="cli", driver="mock"),
        ProviderUpsert(name="x", kind="cli", driver="claude_code_cli", binary="rel/claude"),
        ProviderUpsert(name="x", kind="cli", driver="google_antigravity_cli", models={"a": "-bad"}),
    ],
)
def test_build_provider_config_rejects(body: ProviderUpsert) -> None:
    with pytest.raises(ProviderConfigError):
        build_provider_config(body)


def test_helpers() -> None:
    assert parse_model_lines("* gemini-4-neon-high (default)\n\n- flash-2\nweird line\n")[:2] == [
        "gemini-4-neon-high",
        "flash-2",
    ]
    assert model_alias("a", {"a"}) == "a_2"
    assert not is_loopback_url("ftp://127.0.0.1/")
    cfg = ProviderConfig.model_validate({"driver": "google_antigravity_cli", "models": {"p": "m"}})
    snippet = routing_snippet("agy1", cfg)
    assert snippet and 'provider: "agy1"' in snippet and snippet.startswith("#")


@pytest.mark.parametrize(
    "url",
    [
        "http://user:pw@127.0.0.1:1234/v1",
        "http://user@127.0.0.1/v1",
        "http://evil.com\\@127.0.0.1/v1",
        "http://127.0.0.1\\@evil.com/v1",
        "http://:pw@localhost/v1",
        "http://127.0.0.1 /v1",
    ],
)
def test_loopback_rejects_userinfo_and_backslash(url: str) -> None:
    assert not is_loopback_url(url)
    with pytest.raises(ProviderConfigError):
        build_provider_config(
            ProviderUpsert(name="x", kind="local", base_url=url, models={"a": "b"})
        )
    assert is_loopback_url("http://127.0.0.1:1234/v1")


def test_binary_must_be_bare_or_detected() -> None:
    def body(binary: str) -> ProviderUpsert:
        return ProviderUpsert(name="x", kind="cli", driver="claude_code_cli", binary=binary)

    assert build_provider_config(body("claude")).binary == "claude"
    for bad in ("/tmp/evil", "../claude", "..", "a b", "c/d"):
        with pytest.raises(ProviderConfigError) as ei:
            build_provider_config(body(bad))
        assert ei.value.code == "invalid_binary"
    assert build_provider_config(body("/opt/bin/claude"), {"/opt/bin/claude"}).binary == (
        "/opt/bin/claude"
    )


def test_detect_default_providers() -> None:
    from aios_daemon.system.providers import detect_default_providers

    async def go(login_code: int, present: tuple[str, ...]) -> list[str]:
        def which(name: str, path: str | None = None) -> str | None:
            return f"/fake/{name}" if name in present else None

        async def login_env() -> dict[str, str]:
            return {"PATH": "/x"}

        probe = await make_probe(
            home=Path("/"),
            env={"PATH": "/usr/bin"},
            runner=Runner(login_code=login_code),
            http=Http({}),
            which=which,
            login_env_resolver=login_env,
        )
        return await detect_default_providers(probe)

    assert asyncio.run(go(0, ("claude",))) == []
    assert asyncio.run(go(0, ("claude", "codex", "agy"))) == ["codex_cli", "antigravity_cli"]
    assert asyncio.run(go(1, ("agy", "codex"))) == ["codex_cli"]  # agy oturumu kapalı → dışarıda
