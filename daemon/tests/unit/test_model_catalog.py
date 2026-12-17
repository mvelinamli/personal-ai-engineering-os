"""ADR-012 D1/D2: model kataloğu (yerel keşif önbelleği, sağlık eşlemesi) ve havuzda keşfedilen
yerel modelin çağrılabilmesi. Ağ yok: sahte ``LocalModelLister``/``HttpProbe``."""

import asyncio
from collections.abc import Awaitable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aios_daemon.api.model_catalog import (
    HttpLocalModelLister,
    LocalModelListError,
    ModelCatalogService,
)
from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.system.ports import HttpResponse, ProbeError

T0 = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _run[T](coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> datetime:
        return self.t


class FakeLister:
    def __init__(self, ids: list[str] | None = None) -> None:
        self.ids = ids if ids is not None else ["qwen2.5-coder:7b", "llama3:8b"]
        self.calls = 0
        self.fail: str | None = None

    async def list_models(self, base_url: str, *, timeout: float) -> list[str]:
        assert timeout == 2.0
        assert base_url == "http://127.0.0.1:11434/v1"
        self.calls += 1
        if self.fail is not None:
            raise LocalModelListError(self.fail)
        return list(self.ids)


PROVIDERS: dict[str, ProviderConfig] = {
    "claude": ProviderConfig(driver="claude_code_cli", models={"sonnet": "claude-sonnet"}),
    "ollama": ProviderConfig(
        driver="openai_compatible_http",
        base_url="http://127.0.0.1:11434/v1",
        models={"coder": "qwen2.5-coder:7b"},
    ),
}


def _pool(providers: Mapping[str, ProviderConfig] = PROVIDERS) -> ProviderPool:
    adapters: dict[str, ProviderAdapter] = {
        "claude": MockAdapter("claude", "anthropic"),
        "ollama": MockAdapter("ollama", "local", json_schema=False),
    }
    return ProviderPool(adapters, dict(providers))


def _svc(lister: FakeLister, clock: Clock, pool: ProviderPool | None = None) -> ModelCatalogService:
    return ModelCatalogService(
        providers=PROVIDERS,
        pool=pool or _pool(),
        lister=lister,
        now=clock,
        default_model=lambda: ("ollama", "llama3:8b"),
    )


def test_catalog_groups_kinds_capabilities_and_discovered_models() -> None:
    lister, clock = FakeLister(), Clock()
    svc = _svc(lister, clock)
    cat = _run(svc.catalog({"claude": True}))
    claude, ollama = cat.providers
    assert (claude.kind, claude.family, claude.health) == ("subscription", "anthropic", "ok")
    assert claude.capabilities.read_project is True and claude.capabilities.stream is True
    assert [m.alias for m in claude.models] == ["sonnet"]
    assert (
        claude.models[0].source == "config" and claude.models[0].label == "sonnet (claude-sonnet)"
    )
    assert (ollama.kind, ollama.family, ollama.health, ollama.error) == (
        "local",
        "local",
        "ok",
        None,
    )
    assert ollama.capabilities.read_project is False  # araç yok, yalnız AST dilimi
    assert ollama.capabilities.json_schema is False
    # yapılandırmadaki kimlik tekrar "discovered" olarak gelmez; yeni kimlik alias = model_id
    assert [(m.alias, m.source, m.default) for m in ollama.models] == [
        ("coder", "config", False),
        ("llama3:8b", "discovered", True),
    ]
    assert svc.is_discovered("ollama", "llama3:8b")
    assert not svc.is_discovered("claude", "llama3:8b")


def test_local_discovery_cached_for_60s_then_refreshed() -> None:
    lister, clock = FakeLister(), Clock()
    svc = _svc(lister, clock)
    _run(svc.catalog())
    clock.t = T0 + timedelta(seconds=59)
    _run(svc.catalog())
    assert lister.calls == 1
    clock.t = T0 + timedelta(seconds=60)
    lister.ids = ["yeni:1b"]
    cat = _run(svc.catalog())
    assert lister.calls == 2
    assert [m.alias for m in cat.providers[1].models] == ["coder", "yeni:1b"]
    assert svc.is_discovered("ollama", "llama3:8b")  # daha önce görülen kimlik hatırlanır


def test_offline_local_server_does_not_break_catalog() -> None:
    lister, clock = FakeLister(), Clock()
    lister.fail = "unreachable (ConnectError)"
    cat = _run(_svc(lister, clock).catalog())
    claude, ollama = cat.providers
    assert claude.health == "ok"
    assert ollama.health == "offline"
    assert ollama.error is not None and "ConnectError" in ollama.error
    assert [m.alias for m in ollama.models] == ["coder"]  # yapılandırılmış takma ad yine listede


def test_slow_lister_times_out_as_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    import aios_daemon.api.model_catalog as mc

    monkeypatch.setattr(mc, "LOCAL_LIST_TIMEOUT_SEC", 0.01)

    class Slow(FakeLister):
        async def list_models(self, base_url: str, *, timeout: float) -> list[str]:
            await asyncio.sleep(5)
            return []

    svc = ModelCatalogService(providers=PROVIDERS, pool=_pool(), lister=Slow(), now=Clock())
    cat = _run(svc.catalog())
    assert cat.providers[1].health == "offline"


def test_health_mapping_open_half_open_binary_missing_unknown() -> None:
    from aios_daemon.drivers import circuit

    pool = _pool()
    lister, clock = FakeLister(), Clock()
    svc = _svc(lister, clock, pool)
    assert _run(svc.catalog({"claude": False})).providers[0].health == "offline"
    h = circuit.new_health("claude", datetime.now(UTC))
    pool._health["claude"] = h.model_copy(  # pyright: ignore[reportPrivateUsage]
        update={"state": "open", "cooldown_until": datetime.now(UTC) + timedelta(hours=1)}
    )
    assert _run(svc.catalog()).providers[0].health == "open"
    pool._health["claude"] = h.model_copy(  # pyright: ignore[reportPrivateUsage]
        update={"state": "half_open"}
    )
    assert _run(svc.catalog()).providers[0].health == "degraded"
    extra = {**PROVIDERS, "ghost": ProviderConfig(driver="mock", models={"m": "m"})}
    svc2 = ModelCatalogService(providers=extra, pool=pool, lister=lister, now=clock)
    ghost = _run(svc2.catalog()).providers[2]
    assert ghost.health == "unknown" and ghost.capabilities.stream is False


def test_pool_runtime_model_only_for_local_http(tmp_path: Path) -> None:
    pool = _pool()
    req = InvokeRequest(prompt="p", workdir=tmp_path, mode="text_only")
    prof = Profile(primary=ModelRef(provider="ollama", model="llama3:8b"))
    res = _run(pool.invoke(prof, req))
    assert not res.ok  # takma ad yok: atlanır
    assert pool.allow_runtime_model("claude", "x") is False
    assert pool.allow_runtime_model("ollama", "llama3:8b") is True
    assert pool.model_id(ModelRef(provider="ollama", model="llama3:8b")) == "llama3:8b"
    assert pool.model_id(ModelRef(provider="ollama", model="coder")) == "qwen2.5-coder:7b"
    seen: list[str] = []

    class Rec(MockAdapter):
        async def invoke(self, req: InvokeRequest, on_event=None):  # type: ignore[no-untyped-def,override]
            seen.append(req.model)
            return await super().invoke(req, on_event)

    pool2 = ProviderPool({"ollama": Rec("ollama", "local")}, {"ollama": PROVIDERS["ollama"]})
    pool2.allow_runtime_model("ollama", "llama3:8b")
    assert _run(pool2.invoke(prof, req)).ok
    assert seen == ["llama3:8b"]
    caps = pool.capabilities("ollama")
    assert caps is not None and caps.model_family == "local"
    assert pool.capabilities("yok") is None


class FakeHttp:
    def __init__(self, resp: HttpResponse | Exception) -> None:
        self.resp = resp
        self.urls: list[str] = []

    async def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        self.urls.append(url)
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def test_http_lister_parses_openai_and_ollama_shapes() -> None:
    http = FakeHttp(HttpResponse(200, '{"data":[{"id":"b"},{"id":"a"}]}'))
    assert _run(HttpLocalModelLister(http).list_models("http://h/v1/", timeout=2)) == ["a", "b"]
    assert http.urls == ["http://h/v1/models"]
    http2 = FakeHttp(HttpResponse(200, '{"models":[{"name":"q:7b"}]}'))
    assert _run(HttpLocalModelLister(http2).list_models("http://h", timeout=2)) == ["q:7b"]
    for bad in (HttpResponse(500, ""), HttpResponse(200, "nope"), ProbeError("ConnectError")):
        with pytest.raises(LocalModelListError):
            _run(HttpLocalModelLister(FakeHttp(bad)).list_models("http://h", timeout=2))
