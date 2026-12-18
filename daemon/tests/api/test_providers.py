"""Faz 6C D: sağlayıcı sağlığı REST uçları, açılış bağlaması ve binary_found önbelleği (ADR-006
D7, D9). Sahte duvar saati; gerçek CLI'ye istem gönderilmez (`--version` sahte betiğe gider)."""

import asyncio
import json
import sqlite3
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import create_app
from aios_daemon.api.binary_cache import BinaryCache
from aios_daemon.api.deps import DaemonState
from aios_daemon.context.ast_indexer import default_cache_dir
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.lab.run_store import RunStore
from tests.api.conftest import BASE_URL, Daemon, empty_env, make_settings

T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@dataclass
class Clock:
    t: datetime = T0

    def __call__(self) -> datetime:
        return self.t


def _fake_gemini(tmp_path: Path, *, ok: bool = True) -> Path:
    """Yalnız `--version`'a yanıt veren sahte ikili (ağ yok, istem yok)."""
    b = tmp_path / "bin" / ("gemini.cmd" if sys.platform == "win32" else "gemini")
    b.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":  # shebang yok: .cmd betiği (ADR-014)
        b.write_text("@echo 0.0.0-fake\r\n" if ok else "@exit /b 3\r\n", encoding="utf-8")
        return b
    b.write_text("#!/bin/sh\necho 0.0.0-fake\n" if ok else "#!/bin/sh\nexit 3\n", encoding="utf-8")
    b.chmod(0o755)
    return b


def _write_config(tmp_path: Path, gemini_binary: Path) -> None:
    """conftest yapılandırması (claude/codex/local mock) + Google CLI sağlayıcısı `gem`."""
    providers: dict[str, Any] = {
        name: {"driver": "mock", "models": {"m": "mock"}} for name in ("claude", "codex", "local")
    }
    providers["gem"] = {
        "driver": "google_gemini_cli",
        "binary": str(gemini_binary),
        "models": {"pro": "gemini-2.5-pro"},
    }
    (tmp_path / ".aios" / "config.yaml").write_text(
        json.dumps({"version": 1, "providers": providers}), encoding="utf-8"
    )


@contextmanager
def provider_daemon(
    tmp_path: Path,
    clock: Clock,
    *,
    seed: list[ProviderHealth] | None = None,
    gemini_ok: bool = True,
    gemini_binary: Path | None = None,
) -> Generator[Daemon]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    settings = make_settings(tmp_path)
    _write_config(tmp_path, gemini_binary or _fake_gemini(tmp_path, ok=gemini_ok))
    if seed:
        with RunStore(Path(settings.runs_db_path)) as store:
            for h in seed:
                store.save_provider_health(h)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    app = create_app(
        settings,
        config_path=tmp_path / ".aios" / "config.yaml",
        env_factory=empty_env,  # varsayılan havuz fabrikası: registry.build_pool (gerçek bağlama)
        now=clock,
        aios_home=tmp_path / ".aios",
        home=home,
    )
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(client=client, app=app, tmp_path=tmp_path)


def _get(d: Daemon) -> dict[str, Any]:
    r = d.client.get("/api/providers/health", headers=d.auth)
    assert r.status_code == 200, r.text
    return r.json()


def _row(body: dict[str, Any], provider: str) -> dict[str, Any]:
    (row,) = [p for p in body["providers"] if p["provider"] == provider]
    return row


def _db_rows(d: Daemon) -> dict[str, ProviderHealth]:
    return {h.provider: h for h in d.state.run_store.load_provider_health()}


def _open_quota(until: datetime) -> ProviderHealth:
    return ProviderHealth(
        provider="gem",
        state="open",
        reason="quota_limit",
        quota_scope="rate",
        cooldown_until=until,
        consecutive_failures=1,
        last_error="429 RESOURCE_EXHAUSTED",
        opened_at=T0 - timedelta(seconds=30),
        updated_at=T0 - timedelta(seconds=30),
    )


# --- GET /api/providers/health ------------------------------------------------------------------


def test_requires_token(tmp_path: Path) -> None:
    with provider_daemon(tmp_path, Clock()) as d:
        assert d.client.get("/api/providers/health").status_code == 401
        assert d.client.post("/api/providers/gem/reset").status_code == 401


def test_health_lists_every_configured_provider_clean(tmp_path: Path) -> None:
    with provider_daemon(tmp_path, Clock()) as d:
        body = _get(d)
        assert datetime.fromisoformat(body["server_time"]) == T0
        assert body["server_time"].endswith(("Z", "+00:00"))  # tz bilgili
        assert [p["provider"] for p in body["providers"]] == ["claude", "codex", "local", "gem"]
        gem = _row(body, "gem")
        assert gem == {
            "provider": "gem",
            "driver": "google_gemini_cli",
            "model_family": "google",
            "state": "closed",
            "reason": "none",
            "quota_scope": None,
            "cooldown_until": None,
            "cooldown_remaining_sec": None,
            "permanent": False,
            "active": True,
            "binary_found": True,
            "last_error": "",
            "updated_at": None,
        }
        # CLI olmayan sürücüde binary_found None
        assert _row(body, "claude")["binary_found"] is None
        assert _row(body, "claude")["driver"] == "mock"


def test_binary_found_false_when_missing_or_failing(tmp_path: Path) -> None:
    with provider_daemon(tmp_path / "a", Clock(), gemini_binary=tmp_path / "yok" / "gemini") as d:
        assert _row(_get(d), "gem")["binary_found"] is False
    with provider_daemon(tmp_path / "b", Clock(), gemini_ok=False) as d:
        assert _row(_get(d), "gem")["binary_found"] is False


def test_open_circuit_from_db_counts_down_then_half_open_persisted(tmp_path: Path) -> None:
    clock = Clock()
    seed = [_open_quota(T0 + timedelta(seconds=90))]
    with provider_daemon(tmp_path, clock, seed=seed) as d:
        gem = _row(_get(d), "gem")
        assert gem["state"] == "open" and gem["reason"] == "quota_limit"
        assert gem["quota_scope"] == "rate"
        assert gem["cooldown_remaining_sec"] == 90
        assert gem["active"] is False and gem["permanent"] is False
        assert datetime.fromisoformat(gem["cooldown_until"]) == T0 + timedelta(seconds=90)
        clock.t = T0 + timedelta(seconds=30, milliseconds=500)
        assert _row(_get(d), "gem")["cooldown_remaining_sec"] == 60  # yukarı yuvarlanır
        clock.t = T0 + timedelta(seconds=100)
        gem = _row(_get(d), "gem")
        assert gem["state"] == "half_open"
        assert gem["active"] is True and gem["cooldown_remaining_sec"] is None
        assert datetime.fromisoformat(gem["updated_at"]) == clock.t
        # GET'teki tembel tick runs.db'ye yazıldı (flush)
        assert _db_rows(d)["gem"].state == "half_open"


def test_half_open_with_probe_in_flight_is_not_active(tmp_path: Path) -> None:
    seed = [_open_quota(T0 - timedelta(seconds=1))]  # süresi geçmiş → açılışta half_open
    with provider_daemon(tmp_path, Clock(), seed=seed) as d:
        assert _row(_get(d), "gem")["active"] is True
        d.state.hub.pool._probing.add("gem")  # pyright: ignore[reportPrivateUsage]
        gem = _row(_get(d), "gem")
        assert gem["state"] == "half_open" and gem["active"] is False


def test_get_snapshot_is_consistent_across_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET: ``now``, durum ve ``probe_in_flight`` flush'tan ÖNCE birlikte okunur; flush sırasında
    ilerleyen saat ya da başlayan deneme yanıtı karıştırmaz."""
    clock = Clock()
    seed = [_open_quota(T0 - timedelta(seconds=1))]  # açılışta half_open
    with provider_daemon(tmp_path, clock, seed=seed) as d:
        pool = d.state.hub.pool
        real_flush = pool.flush

        async def racing_flush(extra: Any = None) -> None:
            clock.t = T0 + timedelta(hours=1)
            pool._probing.add("gem")  # pyright: ignore[reportPrivateUsage]
            await real_flush(extra)

        monkeypatch.setattr(pool, "flush", racing_flush)
        body = _get(d)
        assert datetime.fromisoformat(body["server_time"]) == T0
        gem = _row(body, "gem")
        assert gem["state"] == "half_open" and gem["active"] is True


def test_startup_loads_and_flushes_auth_row_as_half_open(tmp_path: Path) -> None:
    """K3 (b): süresiz açık auth satırı açılışta half_open yüklenir ve hemen kalıcılaşır."""
    auth = ProviderHealth(
        provider="gem",
        state="open",
        reason="auth_error",
        last_error="giriş gerekli",
        consecutive_failures=1,
        opened_at=T0 - timedelta(hours=5),
        updated_at=T0 - timedelta(hours=5),
    )
    stale = ProviderHealth(provider="eski", updated_at=T0)  # yapılandırmada yok → yok sayılır
    with provider_daemon(tmp_path, Clock(), seed=[auth, stale]) as d:
        rows = _db_rows(d)  # GET'ten ÖNCE: açılış flush'ı yazdı
        assert rows["gem"].state == "half_open" and rows["gem"].updated_at == T0
        assert "eski" in rows  # silinmez
        gem = _row(_get(d), "gem")
        assert gem["state"] == "half_open" and gem["reason"] == "auth_error"
        assert gem["permanent"] is False and gem["last_error"] == "giriş gerekli"
        assert "eski" not in [p["provider"] for p in _get(d)["providers"]]


# --- POST /api/providers/{p}/reset ---------------------------------------------------------------


def test_reset_closes_and_persists(tmp_path: Path) -> None:
    clock = Clock()
    seed = [_open_quota(T0 + timedelta(minutes=10))]
    with provider_daemon(tmp_path, clock, seed=seed) as d:
        clock.t = T0 + timedelta(seconds=5)
        r = d.client.post("/api/providers/gem/reset", headers=d.auth)
        assert r.status_code == 200, r.text
        view = r.json()
        assert view["provider"] == "gem" and view["state"] == "closed"
        assert view["active"] is True and view["cooldown_remaining_sec"] is None
        assert view["cooldown_until"] is None and view["quota_scope"] is None
        assert view["binary_found"] is True
        assert datetime.fromisoformat(view["updated_at"]) == clock.t
        row = _db_rows(d)["gem"]
        assert row.state == "closed" and row.consecutive_failures == 0
        assert _row(_get(d), "gem")["state"] == "closed"


def test_reset_clean_provider_is_noop_view(tmp_path: Path) -> None:
    with provider_daemon(tmp_path, Clock()) as d:
        r = d.client.post("/api/providers/claude/reset", headers=d.auth)
        assert r.status_code == 200
        assert r.json()["state"] == "closed" and r.json()["updated_at"] is None
        assert "claude" not in _db_rows(d)


def test_reset_unknown_provider_404(tmp_path: Path) -> None:
    with provider_daemon(tmp_path, Clock()) as d:
        r = d.client.post("/api/providers/yok/reset", headers=d.auth)
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"


# --- açılış bağlaması ve OpenAPI ----------------------------------------------------------------


def test_hub_gets_context_cache_dir(tmp_path: Path) -> None:
    with provider_daemon(tmp_path, Clock()) as d:
        expected = default_cache_dir(str(tmp_path / ".aios"))
        assert d.state.hub.context_cache_dir == expected


def test_openapi_exposes_provider_models(tmp_path: Path) -> None:
    with provider_daemon(tmp_path, Clock()) as d:
        spec = d.app.openapi()
        assert "/api/providers/health" in spec["paths"]
        assert "/api/providers/{provider}/reset" in spec["paths"]
        schemas = spec["components"]["schemas"]
        assert {"ProviderHealthList", "ProviderHealthView"} <= set(schemas)


# --- BinaryCache ---------------------------------------------------------------------------------


class _Counter:
    def __init__(self, result: bool | Exception = True) -> None:
        self.calls = 0
        self.result = result

    async def __call__(self) -> bool:
        self.calls += 1
        await asyncio.sleep(0)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_binary_cache_ttl_and_background_refresh() -> None:
    async def scenario() -> None:
        t = [0.0]
        check = _Counter(True)
        cache = BinaryCache({"g": check}, ttl_sec=300, clock=lambda: t[0])
        cache.start()
        assert await cache.snapshot() == {"g": True}  # ilk tur beklenir
        assert check.calls == 1
        t[0] = 299.0
        assert await cache.snapshot() == {"g": True}
        assert check.calls == 1  # TTL dolmadı → CLI çalıştırılmaz
        t[0] = 300.0
        check.result = False
        assert await cache.snapshot() == {"g": True}  # eski değer hemen döner
        assert await cache.snapshot() == {"g": True}  # tur sürerken ikinci tur başlamaz
        for _ in range(200):  # Windows zamanlayıcı çözünürlüğü (~15 ms): sabit uyku yerine yokla
            if check.calls >= 2:
                break
            await asyncio.sleep(0.01)
        assert check.calls == 2
        for _ in range(200):
            if await cache.snapshot() == {"g": False}:
                break
            await asyncio.sleep(0.01)
        assert await cache.snapshot() == {"g": False}
        await cache.aclose()

    asyncio.run(scenario())


def test_binary_cache_check_error_is_false_and_empty_is_noop() -> None:
    async def scenario() -> None:
        cache = BinaryCache({"g": _Counter(TimeoutError("yavaş"))})
        assert await cache.snapshot() == {"g": False}
        await cache.aclose()
        empty = BinaryCache({})
        empty.start()
        assert await empty.snapshot() == {}
        await empty.aclose()

    asyncio.run(scenario())


# --- kapanış: adımlar birbirinden bağımsız --------------------------------------------------------


def test_shutdown_steps_run_even_if_hub_shutdown_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hub.shutdown patlasa da flush, binaries.aclose, remove_token ve iki depo kapanışı çalışır;
    ilk hata en sonda yükselir."""
    from aios_daemon.api import hub as hub_mod

    async def boom(self: object) -> None:
        raise RuntimeError("hub kapanmadı")

    clock = Clock()
    seed = [_open_quota(T0 + timedelta(minutes=10))]
    seen: list[DaemonState] = []
    with (
        pytest.raises(RuntimeError, match="hub kapanmadı"),
        provider_daemon(tmp_path, clock, seed=seed) as d,
    ):
        seen.append(d.state)
        assert Path(d.state.settings.token_path).exists()
        monkeypatch.setattr(hub_mod.OrchestratorHub, "shutdown", boom)
        clock.t = T0 + timedelta(seconds=5)
        d.state.hub.pool.reset("gem")  # kirli bırakılır: yalnız kapanış flush'ı yazar
    (state,) = seen
    assert not Path(state.settings.token_path).exists()  # remove_token çalıştı
    assert state.binaries._task is None  # pyright: ignore[reportPrivateUsage] — aclose çalıştı
    for store in (state.run_store, state.lab_store):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            store._db.execute("SELECT 1")  # pyright: ignore[reportPrivateUsage]
    with RunStore(Path(state.settings.runs_db_path)) as store:
        (row,) = [h for h in store.load_provider_health() if h.provider == "gem"]
    assert row.state == "closed" and row.updated_at == clock.t  # pool.flush çalıştı


def test_run_shutdown_steps_collects_errors() -> None:
    from aios_daemon.api.app import run_shutdown_steps

    ran: list[str] = []

    def ok(name: str) -> Callable[[], None]:
        return lambda: ran.append(name)

    def bad(name: str) -> Callable[[], Any]:
        async def run() -> None:
            ran.append(name)
            raise OSError(f"{name} patladı")

        return run

    async def scenario() -> None:
        with pytest.raises(OSError, match="a patladı") as ei:
            await run_shutdown_steps([("a", bad("a")), ("b", ok("b")), ("c", bad("c"))])
        assert ran == ["a", "b", "c"]
        assert any("c patladı" in n for n in ei.value.__notes__)
        ran.clear()
        await run_shutdown_steps([("x", ok("x"))])
        assert ran == ["x"]

    asyncio.run(scenario())
