"""Faz 7 S (ADR-007 D3): orkestratör kancası — terminal görev gölgeye önerilir, gölge yalnız
koşu kullanıcı kararı beklerken (boşta) çalışır, yeni koşu gelince önalınır. Tam DoD senaryosu
G adımındadır (`test_e2e_shadow.py`); burada yalnız bağlama doğrulanır."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aios_daemon.contracts.config import LabExperiments, ModelRef, ProviderConfig
from aios_daemon.contracts.drivers import InvokeRequest, ModelFamily
from aios_daemon.contracts.lab import ShadowExperimentRecord
from aios_daemon.contracts.run import RunState
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.core.shadow_runner import REASON_PREEMPTED, ShadowRunner
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.worktree import WorktreeManager

from .helpers import (
    ABORT,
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


class _Setup:
    def __init__(self, tmp_path: Path, *, shadow_gate: asyncio.Event | None = None) -> None:
        self.repo = make_repo(tmp_path)
        self.wt = WorktreeManager(self.repo, tmp_path / "aios-worktrees", "demo")
        primary_worker = worker_step({"T1": [{"src/a.py": NEW_A}]})

        async def claude(req: InvokeRequest) -> Any:
            if req.model == "claude-opus" and shadow_gate is not None:
                await shadow_gate.wait()  # gölge işçisi "uzun" sürer
            return primary_worker(req)  # type: ignore[operator]

        families: dict[str, ModelFamily] = {"local": "local", "codex": "openai"}
        self.adapters: dict[str, MockAdapter] = {
            "local": MockAdapter(
                "local",
                families["local"],
                script=[triage_result(fast=True)],
                can_edit=False,
            ),
            "claude": MockAdapter("claude", "anthropic", script=[claude]),
            "codex": MockAdapter("codex", "openai", script=[verifier_step()], can_edit=False),
        }
        configs = {
            name: ProviderConfig(driver="mock", max_concurrency=2, models={"m": f"{name}-model"})
            for name in self.adapters
        }
        configs["claude"] = ProviderConfig(
            driver="mock", max_concurrency=2, models={"m": "claude-model", "opus": "claude-opus"}
        )
        self.pool = ProviderPool(dict[str, ProviderAdapter](self.adapters), configs)
        self.run_store = RunStore(tmp_path / "runs.db")
        self.lab = LabStore(tmp_path / "lab.db")
        policy = make_policy().model_copy(
            update={
                "lab_experiments": LabExperiments(
                    shadow_enabled=True,
                    shadow_sample_rate=1.0,
                    shadow_categories=["feature"],
                    shadow_max_per_day=5,
                    candidates=[OPUS],
                )
            }
        )
        self.shadow = ShadowRunner(self.pool, self.lab, policy=lambda: self.orch.policy, salt="s")
        self.events: list[Any] = []
        self.orch = Orchestrator(
            self.pool,
            policy,
            make_project(),
            wt=self.wt,
            run_store=self.run_store,
            lab_store=self.lab,
            on_event=self.events.append,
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


def _shadow_claude_calls(s: _Setup) -> list[InvokeRequest]:
    return [c for c in s.adapters["claude"].calls if c.model == "claude-opus"]


def test_terminal_task_offered_and_runs_while_awaiting_merge(tmp_path: Path) -> None:
    run_async(lambda: _offered(tmp_path))


async def _offered(tmp_path: Path) -> None:
    s = _Setup(tmp_path)
    try:
        assert not s.orch.is_busy()
        run_id = await s.orch.start_run("a() 42 döndürsün", s.repo)
        assert s.orch.is_busy()
        await s.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        rec = await s.wait_record(lambda r: r.finished_at is not None)
        assert rec.status == "completed" and rec.run_id == run_id and rec.task_id == "T1"
        assert rec.candidate_model == "opus" and rec.primary_model == "m"
        assert rec.policy_revision == "e2e" and rec.llm_calls in (1, 2)
        assert len(_shadow_claude_calls(s)) == 1
        kinds: list[Any] = []
        for _ in range(500):  # kayıt temizlikten önce yazılır; bitiş olayı kısa süre sonra gelir
            kinds = [
                e.payload.get("kind")
                for e in s.events
                if e.event_type == "task.progress" and e.run_id == run_id
            ]
            if "shadow_finished" in kinds:
                break
            await asyncio.sleep(0.02)
        assert "shadow_started" in kinds and "shadow_finished" in kinds
        # Birincil koşu gölgeden etkilenmez: birleştirilir, iz bırakmaz.
        await merge_and_finish(s_h(s), run_id)
        assert sh_git(s.repo, "for-each-ref", "refs/aios/") == ""
        assert sh_git(s.repo, "branch", "--list", "aios/*") == ""
    finally:
        await s.close()


def test_new_run_preempts_running_shadow(tmp_path: Path) -> None:
    run_async(lambda: _preempts(tmp_path))


async def _preempts(tmp_path: Path) -> None:
    gate = asyncio.Event()
    s = _Setup(tmp_path, shadow_gate=gate)
    try:
        run1 = await s.orch.start_run("a() 42 döndürsün", s.repo)
        await s.orch.wait_for_state(run1, RunState.AWAITING_MERGE_APPROVAL)
        for _ in range(500):
            if _shadow_claude_calls(s):
                break
            await asyncio.sleep(0.02)
        assert s.shadow.running is not None
        # Yeni üretim işi: gölge hemen çekilir (K1 b).
        run2 = await s.orch.start_run("ikinci istek", s.repo)
        rec = await s.wait_record(lambda r: r.status == "preempted")
        assert rec.run_id == run1 and rec.status_reason == REASON_PREEMPTED
        assert rec.llm_calls == 1
        await s.orch.wait_for_state(run2, RunState.AWAITING_MERGE_APPROVAL)
        for run_id in (run1, run2):
            await s.orch.resolve(run_id, ABORT)
            await s.orch.join(run_id)
    finally:
        gate.set()
        await s.close()


def s_h(s: _Setup) -> Any:
    """`merge_and_finish` yalnız `orch` alanını kullanır."""

    class _H:
        orch: Orchestrator = s.orch

    return _H()
