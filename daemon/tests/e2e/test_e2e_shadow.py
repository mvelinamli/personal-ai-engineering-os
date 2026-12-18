"""Faz 7 G (ADR-007 DoD 1): gölge A/B uçtan uca — gerçek geçici git reposu, MockAdapter'lı gerçek
ProviderPool ve orkestratör; REST yüzeyi gerçek uygulamada (lifespan, ShadowRunner bağlaması).

Gerçek claude/gemini CLI çağrılmaz. Önalım ve kısmi bağlama ayrıca `test_e2e_shadow_hook.py`'dedir.
"""

import asyncio
import json
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.contracts.config import (
    AppConfig,
    LabExperiments,
    ModelRef,
    ProviderConfig,
    RoutingPolicy,
)
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.lab import SHADOW_REASON_DAILY_CAP, ShadowExperimentRecord
from aios_daemon.contracts.run import RunState
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.core.shadow_runner import REASON_PREEMPTED, ShadowRunner
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.osutil.winargv import quote_arg
from aios_daemon.workspace.worktree import WorktreeManager
from tests.api.conftest import BASE_URL, Daemon, empty_env, make_settings
from tests.e2e.helpers import (
    ABORT,
    CHECK_PY,
    make_policy,
    make_project,
    make_repo,
    merge_and_finish,
    run_async,
    sh_git,
    triage_result,
    verifier_step,
    worker_step,
)

NEW_A = "def a():\n    return 42\n"
OPUS = ModelRef(provider="claude", model="opus")


def _lab_policy(max_per_day: int = 3) -> RoutingPolicy:
    return make_policy().model_copy(
        update={
            "lab_experiments": LabExperiments(
                shadow_enabled=True,
                shadow_sample_rate=1.0,
                shadow_categories=["feature"],
                shadow_max_per_day=max_per_day,
                candidates=[OPUS],
            )
        }
    )


def _adapters(shadow_gate: asyncio.Event | None = None) -> dict[str, MockAdapter]:
    primary_worker = worker_step({"T1": [{"src/a.py": NEW_A}]})

    async def claude(req: InvokeRequest) -> Any:
        if req.model == "claude-opus" and shadow_gate is not None:
            await shadow_gate.wait()  # gölge işçisi "uzun" sürer
        return primary_worker(req)  # type: ignore[operator]

    return {
        "local": MockAdapter("local", "local", script=[triage_result(fast=True)], can_edit=False),
        "claude": MockAdapter("claude", "anthropic", script=[claude]),
        "codex": MockAdapter("codex", "openai", script=[verifier_step()], can_edit=False),
    }


def _provider_configs() -> dict[str, ProviderConfig]:
    configs = {
        n: ProviderConfig(driver="mock", max_concurrency=2, models={"m": f"{n}-model"})
        for n in ("local", "claude", "codex")
    }
    configs["claude"] = ProviderConfig(
        driver="mock", max_concurrency=2, models={"m": "claude-model", "opus": "claude-opus"}
    )
    return configs


class _Setup:
    def __init__(
        self,
        tmp_path: Path,
        *,
        shadow_gate: asyncio.Event | None = None,
        max_per_day: int = 3,
    ) -> None:
        self.repo = make_repo(tmp_path)
        self.wt = WorktreeManager(self.repo, tmp_path / "aios-worktrees", "demo")
        self.lab_root = tmp_path / "aios-worktrees"
        self.adapters = _adapters(shadow_gate)
        self.pool = ProviderPool(dict[str, ProviderAdapter](self.adapters), _provider_configs())
        self.run_store = RunStore(tmp_path / "runs.db")
        self.lab = LabStore(tmp_path / "lab.db")
        policy = _lab_policy(max_per_day)
        self.shadow = ShadowRunner(self.pool, self.lab, policy=lambda: self.orch.policy, salt="s")
        self.orch = Orchestrator(
            self.pool,
            policy,
            make_project(),
            wt=self.wt,
            run_store=self.run_store,
            lab_store=self.lab,
            on_event=lambda _e: None,
            shadow=self.shadow,
        )
        self.shadow.start()

    async def wait_record(
        self, pred: Callable[[ShadowExperimentRecord], bool], timeout: float = 20.0
    ) -> ShadowExperimentRecord:
        async def loop() -> ShadowExperimentRecord:
            while True:
                for r in self.lab.query_shadow_experiments().items:
                    if pred(r):
                        return r
                await asyncio.sleep(0.02)

        return await asyncio.wait_for(loop(), timeout)

    async def close(self) -> None:
        await self.shadow.aclose()
        self.run_store.close()
        self.lab.close()

    def shadow_calls(self) -> list[InvokeRequest]:
        return [c for c in self.adapters["claude"].calls if c.model == "claude-opus"]

    def primary_state(self) -> dict[str, str]:
        """Gölgeden bağımsız repo durumu: base dalı, `aios/*` dalları, `refs/aios/*` (lab hariç)."""
        refs = [
            ln
            for ln in sh_git(self.repo, "for-each-ref", "refs/aios/").splitlines()
            if "refs/aios/lab/" not in ln
        ]
        branches = [
            b
            for b in sh_git(
                self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/aios/"
            ).splitlines()
            if not b.startswith("refs/heads/aios/_lab/")
        ]
        return {
            "main": sh_git(self.repo, "rev-parse", "main"),
            "refs": "\n".join(refs),
            "branches": "\n".join(branches),
        }

    def lab_artifacts(self) -> dict[str, Any]:
        lab_dir = self.lab_root / "demo" / "_lab"
        trees = sorted(p.name for p in lab_dir.glob("*")) if lab_dir.exists() else []
        return {
            "trees": trees,
            "refs": sh_git(self.repo, "for-each-ref", "refs/aios/lab/"),
            "branches": sh_git(self.repo, "branch", "--list", "aios/_lab/*"),
        }


async def _wait_until(pred: Callable[[], bool], timeout: float = 20.0) -> None:
    async def loop() -> None:
        while not pred():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(loop(), timeout)


def _h(s: _Setup) -> Any:
    class _H:
        orch: Orchestrator = s.orch

    return _H()


# --- 7A: yan etkisizlik, çağrı bütçesi, telemetri ------------------------------------------------


def test_shadow_runs_idle_side_effect_free_and_records(tmp_path: Path) -> None:
    run_async(lambda: _side_effect_free(tmp_path))


async def _side_effect_free(tmp_path: Path) -> None:
    gate = asyncio.Event()
    s = _Setup(tmp_path, shadow_gate=gate)
    try:
        run_id = await s.orch.start_run("a() 42 döndürsün", s.repo)
        await s.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        await _wait_until(lambda: bool(s.shadow_calls()))  # gölge işçisi içeride bekliyor
        assert s.shadow.running is not None
        # Gölge sürerken: _lab ağacı + ref var; birincil durum anlık görüntüsünü al.
        during = s.lab_artifacts()
        assert len(during["trees"]) == 1 and during["refs"] and during["branches"]
        state_before = s.primary_state()
        gate.set()
        rec = await s.wait_record(lambda r: r.finished_at is not None)
        await _wait_until(lambda: s.shadow.running is None)
        assert rec.status == "completed" and rec.run_id == run_id
        assert rec.candidate_model == "opus" and rec.primary_model == "m"
        # staging/main hiçbir şey almadı; _lab ağacı/dalı/ref kalmadı
        assert s.primary_state() == state_before
        assert s.lab_artifacts() == {"trees": [], "refs": "", "branches": ""}
        assert sh_git(s.repo, "show", "main:src/a.py") != NEW_A  # ana dal değişmedi
        # çağrı bütçesi: ≤2 (işçi + aynı denetçi; skip kademede yalnız işçi)
        assert 1 <= rec.llm_calls <= 2 and len(s.shadow_calls()) == 1
        # kademe full: işçi + aynı denetçi (skip → 1 çağrı: integration/test_shadow_runner)
        assert rec.verify_tier == "full" and rec.llm_calls == 2
        assert len(s.adapters["codex"].calls) >= 2  # birincil + gölge denetçisi (aynı profil)
        # telemetri: gölge satırları lane="shadow" + experiment_id; birincil satırlar primary
        rows = s.lab.fetch()
        shadow_rows = [t for t in rows if t.lane == "shadow"]
        assert shadow_rows and all(t.experiment_id == rec.experiment_id for t in shadow_rows)
        assert len(shadow_rows) == rec.llm_calls
        assert {t.role for t in shadow_rows} <= {"worker", "verifier"}
        assert any(t.lane == "primary" and t.role == "worker" for t in rows)
        # birincil koşu gölgeden etkilenmeden birleşir
        await merge_and_finish(_h(s), run_id)
        assert sh_git(s.repo, "show", "main:src/a.py") + "\n" == NEW_A
        assert sh_git(s.repo, "for-each-ref", "refs/aios/") == ""
        assert sh_git(s.repo, "branch", "--list", "aios/*") == ""
    finally:
        gate.set()
        await s.close()


# --- günlük tavan ---------------------------------------------------------------------------


def test_daily_cap_drops_fourth_experiment(tmp_path: Path) -> None:
    run_async(lambda: _daily_cap(tmp_path))


async def _daily_cap(tmp_path: Path) -> None:
    s = _Setup(tmp_path, max_per_day=3)
    try:
        for n in range(1, 5):
            run_id = await s.orch.start_run("a() 42 döndürsün", s.repo)
            await s.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            if n <= 3:
                await _wait_until(
                    lambda n=n: (
                        len([r for r in s.lab.query_shadow_experiments().items if r.finished_at])
                        >= n
                    )
                )
            else:  # 4. deney: tavan dolu → örnekleme kararı "daily_cap", kuyruğa girmez
                await _wait_until(lambda: s.shadow.last_skip_reason == "daily_cap")
            await _wait_until(lambda: s.shadow.running is None and s.shadow.queue_len == 0)
            await s.orch.resolve(run_id, ABORT)
            await s.orch.join(run_id)
        items = s.lab.query_shadow_experiments().items
        assert [r.status for r in items] == ["completed"] * 3  # 4. deney hiç başlamadı
        assert len(s.shadow_calls()) == 3
        assert s.lab_artifacts() == {"trees": [], "refs": "", "branches": ""}
    finally:
        await s.close()


def test_cap_lowered_before_start_records_dropped_daily_cap(tmp_path: Path) -> None:
    run_async(lambda: _dropped_cap(tmp_path))


async def _dropped_cap(tmp_path: Path) -> None:
    """Kuyruktaki iş başlarken canlı politikada tavan dolmuşsa: `dropped`/`daily_cap`, 0 çağrı."""
    s = _Setup(tmp_path, max_per_day=3)
    try:
        run_id = await s.orch.start_run("a() 42 döndürsün", s.repo)  # koşu anlık görüntüsü: tavan 3
        s.orch.policy = s.orch.policy.model_copy(
            update={
                "lab_experiments": s.orch.policy.lab_experiments.model_copy(
                    update={"shadow_max_per_day": 0}
                )
            }
        )  # K6: canlı politika değişti (örn. politika uygulandı)
        await s.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        rec = await s.wait_record(lambda r: r.status == "dropped")
        assert rec.status_reason == SHADOW_REASON_DAILY_CAP and rec.llm_calls == 0
        assert not s.shadow_calls()
        assert s.lab_artifacts() == {"trees": [], "refs": "", "branches": ""}
        await s.orch.resolve(run_id, ABORT)
        await s.orch.join(run_id)
    finally:
        await s.close()


# --- önalım ---------------------------------------------------------------------------------


def test_new_primary_run_preempts_shadow_and_cleans_up(tmp_path: Path) -> None:
    run_async(lambda: _preempt(tmp_path))


async def _preempt(tmp_path: Path) -> None:
    gate = asyncio.Event()
    s = _Setup(tmp_path, shadow_gate=gate)
    try:
        run1 = await s.orch.start_run("a() 42 döndürsün", s.repo)
        await s.orch.wait_for_state(run1, RunState.AWAITING_MERGE_APPROVAL)
        await _wait_until(lambda: bool(s.shadow_calls()))
        assert s.shadow.running is not None
        run2 = await s.orch.start_run("ikinci istek", s.repo)  # yeni üretim işi
        rec = await s.wait_record(lambda r: r.status == "preempted")
        assert rec.run_id == run1 and rec.status_reason == REASON_PREEMPTED
        await _wait_until(lambda: s.shadow.running is None)
        assert s.lab_artifacts() == {"trees": [], "refs": "", "branches": ""}
        # Önalım sonrası ikinci koşu normal ilerler; gölge kapısı hâlâ kapalıdır (gölge iptal
        # edildi, bitmesi beklenmedi). Not: "yuva için bekleme yok" garantisi BURADA kanıtlanmaz
        # (tek gölge işi + max_concurrency=2 ile PrioritySemaphore regresyonu da geçerdi; deneyle
        # doğrulandı). Bekleme garantisi tests/unit/test_priority.py ve test_pool.py'dedir.
        await s.orch.wait_for_state(run2, RunState.AWAITING_MERGE_APPROVAL)
        assert not gate.is_set()
        gate.set()
        for rid in (run1, run2):
            await s.orch.resolve(rid, ABORT)
            await s.orch.join(rid)
    finally:
        gate.set()
        await s.close()


# --- REST yüzeyi (gerçek uygulama) -------------------------------------------------------------


@pytest.fixture
def rest(tmp_path: Path) -> Iterator[tuple[Daemon, Path, dict[str, MockAdapter]]]:
    repo = make_repo(tmp_path)
    aios_dir = repo / ".aios"
    aios_dir.mkdir()
    (aios_dir / "project.yaml").write_text(
        yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
            {
                "project_name": "demo",
                "primary_language": "python",
                "base_branch": "main",
                "gates": [{"name": "test", "command": f"{quote_arg(sys.executable)} check.py"}],
            }
        ),
        encoding="utf-8",
    )
    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "aios project")
    assert (repo / "check.py").read_text(encoding="utf-8") == CHECK_PY
    settings = make_settings(tmp_path)
    cfg_path = tmp_path / ".aios" / "config.yaml"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["providers"]["claude"]["models"] = {"m": "claude-model", "opus": "claude-opus"}
    for prov in cfg["providers"].values():
        prov["max_concurrency"] = 2  # gölge yuvası: max_concurrency-1 ≥ 1 (D3.4)
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    Path(settings.routing_policy_path).write_text(
        json.dumps(_lab_policy().model_dump(mode="json")), encoding="utf-8"
    )
    adapters = _adapters()

    def factory(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
        del env
        return ProviderPool(
            dict[str, ProviderAdapter](adapters),
            app_cfg.providers,
            now=wiring.now,
            persistence=wiring.persistence,
        )

    home = tmp_path / "home"
    home.mkdir()
    app = create_app(
        settings,
        config_path=cfg_path,
        pool_factory=factory,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
    )
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(client=client, app=app, tmp_path=tmp_path), repo, adapters


def test_rest_shadow_endpoints_show_completed_experiment(
    rest: tuple[Daemon, Path, dict[str, MockAdapter]],
) -> None:
    d, repo, adapters = rest
    r = d.client.post("/api/projects", json={"path": str(repo)}, headers=d.auth)
    assert r.status_code == 201, r.text
    run = d.client.post(
        "/api/runs", json={"project_id": r.json()["id"], "request": "a() 42"}, headers=d.auth
    )
    run_id = run.json()["run_id"]
    deadline = time.monotonic() + 30
    page: dict[str, Any] = {}
    while time.monotonic() < deadline:
        page = d.client.get("/api/lab/shadow", headers=d.auth).json()
        if page["items"] and page["items"][0]["status"] == "completed":
            break
        time.sleep(0.05)
    assert page["total"] == 1, page
    item = page["items"][0]
    assert item["status"] == "completed" and item["run_id"] == run_id
    assert 1 <= item["llm_calls"] <= 2 and item["candidate_model"] == "opus"
    # sistem boşalınca durum: çalışan/kuyruk yok, bugünkü sayaç 1
    st: dict[str, Any] = {}
    while time.monotonic() < deadline:
        st = d.client.get("/api/lab/shadow/status", headers=d.auth).json()
        if st["running"] is None and st["queue_len"] == 0:
            break
        time.sleep(0.05)
    assert st["enabled"] is True and st["max_per_day"] == 3
    assert st["today_count"] == 1 and st["running"] is None and st["queue_len"] == 0
    assert st["today_llm_calls"] == item["llm_calls"]
    # gölge satırları birincil yürütme listesinde görünmez (lane süzgeci varsayılan primary)
    prim: list[dict[str, Any]] = d.client.get("/api/lab/executions", headers=d.auth).json()["items"]
    assert prim and all(x["lane"] == "primary" for x in prim)
    srows: list[dict[str, Any]] = d.client.get(
        "/api/lab/executions", headers=d.auth, params={"lane": "shadow"}
    ).json()["items"]
    assert srows and all(x["lane"] == "shadow" for x in srows)
    d.client.post(f"/api/runs/{run_id}/abort", headers=d.auth)
    assert sh_git(repo, "branch", "--list", "aios/_lab/*") == ""
    assert adapters["claude"].calls  # birincil + gölge işçisi çağrıldı (mock)
