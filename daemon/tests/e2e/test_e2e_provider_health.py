"""Faz 6C G — kalıcı devre kesici uçtan uca (ADR-006 DoD 2–3, D5–D9, K3).

Gerçek ``create_app`` (lifespan: kilit → yapılandırma → RunStore → ``registry.build_pool`` →
``load_health`` → REST) iki kez aynı ``aios_home``/runs.db ile açılır; Gemini sahte ikilidir
(``fake_gemini_ctl``), saat sahtedir (``create_app(now=…)`` → havuz + Google sürücüsü +
``server_time`` aynı kaynak). Çağrılar daemon'un kendi olay döngüsünde (``TestClient.portal``)
gerçek havuzdan yapılır: ``gem`` (google_gemini_cli) birincil, ``claude`` (mock) yedek.
"""

import asyncio
import functools
import json
import logging
import sqlite3
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.contracts.config import AppConfig, ModelRef, Profile
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.drivers.pool import HALF_OPEN_BUSY, ProviderPool
from aios_daemon.drivers.registry import build_pool
from aios_daemon.lab.run_store import RunStore
from tests.api.conftest import BASE_URL, empty_env, make_settings

from .fake_gemini_ctl import PRO, FakeGemini, pin_home, stream_ok, stream_quota

T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
PROFILE = Profile(
    primary=ModelRef(provider="gem", model="pro"),
    fallback=[ModelRef(provider="claude", model="m")],
)

# Kota metinleri (D4 sınıflandırması; DOĞRULANMADI gemini metinleri).
RATE = "[API Error: 429 RESOURCE_EXHAUSTED] Quota exceeded for metric requests per minute"
WINDOW = "[API Error: 429 RESOURCE_EXHAUSTED] You have exhausted your daily quota on this model."
UNKNOWN = "[API Error: 429 RESOURCE_EXHAUSTED] quota exceeded"


@dataclass
class Clock:
    t: datetime = T0

    def __call__(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


@dataclass
class Env:
    tmp: Path
    clock: Clock = field(default_factory=Clock)
    gemini: FakeGemini = field(init=False)

    def __post_init__(self) -> None:
        self.gemini = FakeGemini(self.tmp)
        self.settings = make_settings(self.tmp)
        providers: dict[str, Any] = {
            n: {"driver": "mock", "models": {"m": "mock"}} for n in ("claude", "codex", "local")
        }
        providers["gem"] = {
            "driver": "google_gemini_cli",
            "binary": str(self.gemini.binary),
            "models": {"pro": PRO},
        }
        self.config = self.tmp / ".aios" / "config.yaml"
        self.config.write_text(json.dumps({"version": 1, "providers": providers}), encoding="utf-8")
        self.work = self.tmp / "work"
        self.work.mkdir(exist_ok=True)
        (self.tmp / "home").mkdir(exist_ok=True)

    @property
    def runs_db(self) -> Path:
        return Path(self.settings.runs_db_path)

    def db_row(self, provider: str = "gem") -> ProviderHealth | None:
        with RunStore(self.runs_db) as store:
            rows = {h.provider: h for h in store.load_provider_health()}
        return rows.get(provider)


def _pool_factory(home: Path):
    def make(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
        # Gerçek kayıt defteri bağlaması (now + persistence); yalnız Google ev dizini tmp'ye.
        pool = build_pool(app_cfg, env=env, now=wiring.now, persistence=wiring.persistence)
        pin_home(pool, "gem", home)
        return pool

    return make


@dataclass
class Daemon:
    env: Env
    client: TestClient
    events: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    @property
    def pool(self) -> ProviderPool:
        return self.client.app.state.aios.hub.pool  # type: ignore[attr-defined]

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.client.app.state.aios.token}"}  # type: ignore[attr-defined]

    def invoke(self) -> InvokeResult:
        """Gerçek havuz çağrısı, daemon'un olay döngüsünde (gem → claude yedeği)."""
        req = InvokeRequest(prompt="selam", workdir=self.env.work, mode="read_only", timeout_sec=30)
        call = functools.partial(self.pool.invoke, PROFILE, req, on_event=self.events.append)
        portal = self.client.portal
        assert portal is not None
        return portal.call(call)

    def invoke_concurrently(self) -> tuple[InvokeResult, InvokeResult]:
        req = InvokeRequest(prompt="selam", workdir=self.env.work, mode="read_only", timeout_sec=30)

        async def both() -> tuple[InvokeResult, InvokeResult]:
            a, b = await asyncio.gather(
                self.pool.invoke(PROFILE, req, on_event=self.events.append),
                self.pool.invoke(PROFILE, req, on_event=self.events.append),
            )
            return a, b

        portal = self.client.portal
        assert portal is not None
        return portal.call(both)

    def gem(self) -> dict[str, Any]:
        r = self.client.get("/api/providers/health", headers=self.auth)
        assert r.status_code == 200, r.text
        body = r.json()
        assert datetime.fromisoformat(body["server_time"]) == self.env.clock.t
        (row,) = [p for p in body["providers"] if p["provider"] == "gem"]
        return row

    def reset(self) -> dict[str, Any]:
        r = self.client.post("/api/providers/gem/reset", headers=self.auth)
        assert r.status_code == 200, r.text
        return r.json()


@contextmanager
def daemon(env: Env) -> Generator[Daemon]:
    app = create_app(
        env.settings,
        config_path=env.config,
        pool_factory=_pool_factory(env.tmp),
        env_factory=empty_env,
        now=env.clock,
        aios_home=env.tmp / ".aios",
        home=env.tmp / "home",
    )
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(env, client)


def _until(view: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(view["cooldown_until"])


# --- (a) kalıcılık: window kotası yeniden başlatmada korunur --------------------------------------


def test_a_window_cooldown_survives_restart_with_same_countdown(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.gemini.queue(stream_quota(WINDOW))
    with daemon(env) as d:
        res = d.invoke()
        assert res.ok and res.provider == "claude"  # yedeğe geçildi
        gem = d.gem()
        assert (gem["state"], gem["reason"], gem["quota_scope"]) == (
            "open",
            "quota_limit",
            "window",
        )
        assert _until(gem) == T0 + timedelta(seconds=900)  # cooldown_on_quota_sec
        assert gem["cooldown_remaining_sec"] == 900 and gem["active"] is False
    stored = env.db_row()
    assert stored is not None and stored.cooldown_until == T0 + timedelta(seconds=900)

    env.clock.advance(300)  # daemon kapalıyken zaman geçti
    with daemon(env) as d:
        gem = d.gem()
        assert gem["state"] == "open" and _until(gem) == T0 + timedelta(seconds=900)
        assert gem["cooldown_remaining_sec"] == 600  # aynı geri sayım (sunucu saatine göre)
        assert len(env.gemini.calls()) == 1
        res = d.invoke()  # açıkken gemini çalıştırılmaz
        assert res.provider == "claude" and len(env.gemini.calls()) == 1
        env.clock.advance(600)
        assert d.gem()["state"] == "half_open"
    stored = env.db_row()
    assert stored is not None and stored.state == "half_open"  # GET'in tick'i yazıldı


# --- (b) yarı açık: tek deneme, eşzamanlı ikinci çağrı yedeğe; başarı → closed --------------------


def test_b_half_open_single_probe_then_closed(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.gemini.queue(stream_quota(RATE))
    with daemon(env) as d:
        d.invoke()
        assert _until(d.gem()) == T0 + timedelta(seconds=60)
        env.clock.advance(60)
        assert d.gem()["state"] == "half_open"
        env.gemini.queue({**stream_ok('{"ok": true}'), "delay": 0.3})
        a, b = d.invoke_concurrently()
        assert sorted([a.provider, b.provider]) == ["claude", "gem"]
        assert a.ok and b.ok
        assert len(env.gemini.calls()) == 2  # deneme tek: ikinci çağrı gemini'yi çalıştırmadı
        busy = [
            e
            for e in d.events
            if e.get("type") == "pool.skipped" and e.get("reason") == HALF_OPEN_BUSY
        ]
        assert len(busy) == 1
        gem = d.gem()
        assert gem["state"] == "closed" and gem["cooldown_until"] is None
        assert gem["active"] is True
    stored = env.db_row()
    assert stored is not None and stored.state == "closed"
    assert stored.consecutive_failures == 0 and stored.updated_at == T0 + timedelta(seconds=60)


def _cycle(d: Daemon, env: Env, step: dict[str, Any], expected: list[int]) -> None:
    """``closed``'dan başlayıp her denemede ``step`` hatası: n. açılışın bekleme süresi."""
    env.gemini.queue(step)
    for n, sec in enumerate(expected, start=1):
        if n > 1:
            env.clock.t = _until(d.gem())  # süre doldu
            assert d.gem()["state"] == "half_open"
        res = d.invoke()
        assert res.provider == "claude"
        gem = d.gem()
        assert gem["state"] == "open", (n, gem)
        assert _until(gem) - env.clock.t == timedelta(seconds=sec), (n, gem)
        assert gem["cooldown_remaining_sec"] == sec
        stored = env.db_row()
        assert stored is not None and stored.consecutive_failures == n
        assert stored.cooldown_until == _until(gem)


def test_b_probe_failure_reopens_with_backoff_formulas(tmp_path: Path) -> None:
    env = Env(tmp_path)
    with daemon(env) as d:
        # rate: 60 → 120 → tavan 120 (K4)
        _cycle(d, env, stream_quota(RATE), [60, 120, 120])
        assert d.reset()["state"] == "closed"  # (d) REST reset: sayaç baştan
        # tür belirsiz (K5 b): 60, 120, 240, 480, 900, 900
        _cycle(d, env, stream_quota(UNKNOWN), [60, 120, 240, 480, 900, 900])
        d.reset()
        # window: her açılışta cooldown_on_quota_sec
        _cycle(d, env, stream_quota(WINDOW), [900, 900])
        d.reset()
        # quota_resets_at alt sınır: rate + "retry in 300s" → max(60, 300); window + 3600 s
        _cycle(d, env, stream_quota(RATE + " Please retry in 300s."), [300, 300])
        d.reset()
        _cycle(d, env, {"scenario": "stream_quota_daily"}, [3600])
        # fikstürdeki retryDelay (23 s) geri çekilmeden kısa → geri çekilme kazanır
        d.reset()
        _cycle(d, env, {"scenario": "stream_quota_rpm"}, [60, 120])
    gem_row = env.db_row()
    assert gem_row is not None and gem_row.quota_scope == "rate"


# --- (c) auth: süresiz açık → yeniden başlatma → half_open (K3) → tek deneme ----------------------


def test_c_auth_permanent_then_restart_half_open_single_probe(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.gemini.queue({"scenario": "stream_auth"})
    with daemon(env) as d:
        d.invoke()
        gem = d.gem()
        assert gem["state"] == "open" and gem["permanent"] is True
        assert gem["reason"] == "auth_error" and gem["cooldown_until"] is None
        assert gem["cooldown_remaining_sec"] is None
        env.clock.advance(86_400)
        assert d.gem()["state"] == "open"  # süresiz: zamanla açılmaz
        d.invoke()
        assert len(env.gemini.calls()) == 1

    with daemon(env) as d:  # K3 (b): yeniden başlatmada half_open, deneme hakkı bir
        gem = d.gem()
        assert gem["state"] == "half_open" and gem["permanent"] is False
        assert gem["reason"] == "auth_error" and gem["active"] is True
        stored = env.db_row()
        assert stored is not None and stored.state == "half_open"  # açılışta yazıldı
        d.invoke()  # deneme yine auth → süresiz open, n+1
        gem = d.gem()
        assert gem["state"] == "open" and gem["permanent"] is True
        assert len(env.gemini.calls()) == 2
    stored = env.db_row()
    assert stored is not None and stored.consecutive_failures == 2 and stored.permanent

    with daemon(env) as d:
        env.gemini.queue({**stream_ok('{"ok": true}'), "delay": 0.3})
        a, b = d.invoke_concurrently()
        assert sorted([a.provider, b.provider]) == ["claude", "gem"]
        assert len(env.gemini.calls()) == 3
        assert d.gem()["state"] == "closed"
    stored = env.db_row()
    assert stored is not None and stored.state == "closed" and stored.consecutive_failures == 0


# --- (d) REST reset → closed, runs.db güncel, yeniden başlatmada closed ---------------------------


def test_d_rest_reset_closes_and_persists_across_restart(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.gemini.queue({"scenario": "stream_auth"})
    with daemon(env) as d:
        d.invoke()
        assert d.gem()["permanent"] is True
        env.clock.advance(5)
        view = d.reset()
        assert view["state"] == "closed" and view["permanent"] is False
        assert view["reason"] == "auth_error"  # son neden UI için kalır
        assert datetime.fromisoformat(view["updated_at"]) == env.clock.t
        stored = env.db_row()
        assert stored is not None and stored.state == "closed"
        assert stored.updated_at == env.clock.t
        env.gemini.queue(stream_ok('{"ok": true}'))
        assert d.invoke().provider == "gem"  # sıfırlamadan sonra doğrudan gemini
    with daemon(env) as d:
        assert d.gem()["state"] == "closed"


# --- (g) bozuk provider_health satırı açılışı engellemez ------------------------------------------


def test_g_corrupt_row_does_not_block_startup(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    env = Env(tmp_path)
    good = ProviderHealth(
        provider="claude",
        state="open",
        reason="unavailable",
        cooldown_until=T0 + timedelta(seconds=30),
        consecutive_failures=1,
        opened_at=T0,
        updated_at=T0,
    )
    with RunStore(env.runs_db) as store:  # şema (göç 3) + geçerli satır
        store.save_provider_health(good)
    with sqlite3.connect(env.runs_db) as conn:
        conn.execute(
            "INSERT INTO provider_health (provider, state, reason, cooldown_until, updated_at) "
            "VALUES ('gem', 'open', 'none', 'dün', 'bozuk-tarih')"
        )
    conn.close()
    with caplog.at_level(logging.WARNING, logger="aios_daemon.lab.run_store"), daemon(env) as d:
        gem = d.gem()
        assert gem["state"] == "closed" and gem["updated_at"] is None  # temiz başladı
        r = d.client.get("/api/providers/health", headers=d.auth)
        (claude,) = [p for p in r.json()["providers"] if p["provider"] == "claude"]
        assert claude["state"] == "open"  # geçerli satır yüklendi
        assert any("provider_health row ignored (gem)" in m for m in caplog.messages)
        env.gemini.queue(stream_quota(RATE))
        d.invoke()  # ilk geçiş bozuk satırın üzerine yazar
    stored = env.db_row()
    assert stored is not None and stored.state == "open" and stored.quota_scope == "rate"
