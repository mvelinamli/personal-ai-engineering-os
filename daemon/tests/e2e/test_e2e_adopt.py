"""Yeniden başlatma sonrası ESCALATED koşunun devralınması (`Orchestrator.adopt_run`, ADR-005
değişiklik 2026-12-16): kalıcı kayıttan yeniden kurulur, karar canlı koşudaki gibi uygulanır."""

import asyncio
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.contracts.api import ProjectInfo
from aios_daemon.contracts.errors import (
    DecisionRejected,
    RunNotResumable,
    RunProjectUnavailable,
    RunWorktreeMissing,
)
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunState, TaskState
from aios_daemon.core import gate_runner
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.core.reconciler import reconcile_on_startup

from .helpers import (
    ABORT,
    APPROVE_MERGE,
    APPROVE_PLAN,
    Harness,
    assert_clean,
    contract,
    make_harness,
    make_policy,
    make_project,
    retry,
    run_async,
    skip,
    triage_result,
    worker_step,
)

NEW_A = "def a():\n    return 42\n"
B2 = "def b():\n    return 7\n"


def _harness(tmp_path: Path) -> Harness:
    tasks = [contract("W1", "src/a.py"), contract("W2", "src/b.py", depends_on=["W1"])]
    return make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[{"summary": "dag", "tasks": tasks}],
        worker=worker_step({"W1": ["bilgi eksik", {"src/a.py": NEW_A}], "W2": [{"src/b.py": B2}]}),
    )


async def _escalated_then_restart(h: Harness) -> tuple[str, Orchestrator]:
    """W1 düşer (W2 BLOCKED_UPSTREAM) → koşu ESCALATED → süreç kapanır, yeni süreç açılış
    uzlaştırmasını yapar ve YENİ bir orkestratör kurar."""
    run_id = await h.orch.start_run("dag", h.repo)
    await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_PLAN)
    await h.orch.wait_for_state(run_id, RunState.ESCALATED)
    await h.orch.shutdown()
    report = await reconcile_on_startup(h.run_store, h.wt)
    assert report.interrupted_runs == []  # ESCALATED olduğu gibi kalır
    fresh = Orchestrator(
        h.pool,
        make_policy(),
        make_project(),
        wt=h.wt,
        run_store=h.run_store,
        lab_store=h.lab,
        on_event=h.events.append,
    )
    assert not fresh.has_run(run_id)
    return run_id, fresh


def test_retry_after_restart_completes_run(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            await fresh.adopt_run(run_id)
            await fresh.adopt_run(run_id)  # idempotent
            assert fresh.has_run(run_id)
            snap = fresh.snapshot(run_id)
            assert snap is not None and snap.state is RunState.ESCALATED
            await fresh.resolve(run_id, retry("W1"))
            await fresh.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            await fresh.resolve(run_id, APPROVE_MERGE)
            await fresh.wait_for_state(run_id, RunState.COMPLETED)
            await fresh.join(run_id)
            states = {t.task_id: t.state for t in h.run_store.load_tasks(run_id)}
            assert states == {"W1": TaskState.APPROVED, "W2": TaskState.APPROVED}
            assert "return 42" in (h.repo / "src/a.py").read_text(encoding="utf-8")
            assert_clean(h)
            assert not (h.wt.root / run_id).exists()
        finally:
            h.close()

    run_async(scenario)


def test_skip_after_restart_and_approved_tasks_untouched(tmp_path: Path) -> None:
    tasks = [contract("W1", "src/a.py"), contract("W5", "src/b.py")]
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[{"summary": "dag", "tasks": tasks}],
        worker=worker_step({"W1": ["bilgi eksik"], "W5": [{"src/b.py": B2}]}),
    )

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            before = {t.task_id: t for t in h.run_store.load_tasks(run_id)}
            assert before["W5"].state is TaskState.APPROVED
            await fresh.adopt_run(run_id)
            await fresh.resolve(run_id, skip("W1"))
            await fresh.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            after = {t.task_id: t for t in h.run_store.load_tasks(run_id)}
            assert after["W5"].staged_commit == before["W5"].staged_commit
            assert after["W1"].state is TaskState.SKIPPED
            await fresh.resolve(run_id, ABORT)
            await fresh.wait_for_state(run_id, RunState.ABORTED)
        finally:
            h.close()

    run_async(scenario)


def test_missing_worktree_fails_cleanly_and_registers_nothing(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            task = next(t for t in h.run_store.load_tasks(run_id) if t.task_id == "W1")
            assert task.worktree_path is not None
            shutil.rmtree(task.worktree_path)
            with pytest.raises(RunWorktreeMissing):
                await fresh.adopt_run(run_id)
            assert not fresh.has_run(run_id)
            snap = h.run_store.load_run(run_id)
            assert snap is not None and snap.state is RunState.ESCALATED
        finally:
            h.close()

    run_async(scenario)


def test_missing_staging_worktree_fails_cleanly(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            shutil.rmtree(h.wt.root / run_id / "_staging")
            with pytest.raises(RunWorktreeMissing):
                await fresh.adopt_run(run_id)
        finally:
            h.close()

    run_async(scenario)


def test_run_level_escalation_without_task_is_not_resumable(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            for t in h.run_store.load_tasks(run_id):  # görev kararı yok: yalnız koşu düzeyi
                t.state = TaskState.APPROVED
                h.run_store.upsert_task(run_id, t)
            with pytest.raises(RunNotResumable):
                await fresh.adopt_run(run_id)
            assert not fresh.has_run(run_id)
        finally:
            h.close()

    run_async(scenario)


def _hub(
    h: Harness, tmp_path: Path, fresh: Orchestrator, *, repo_exists: bool = True
) -> OrchestratorHub:
    hub = OrchestratorHub(
        pool=h.pool,
        policy=make_policy(),
        run_store=h.run_store,
        lab_store=h.lab,
        worktree_root=tmp_path / "aios-worktrees",
    )
    path = str(h.repo if repo_exists else tmp_path / "gone")
    h.run_store.add_project(
        ProjectInfo(id="demo", name="demo", path=path, added_at=datetime.now(UTC))
    )
    hub._orchestrators["demo"] = fresh  # pyright: ignore[reportPrivateUsage]
    return hub


def test_hub_resolve_adopts_and_double_click_is_safe(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            h.run_store.set_run_project(run_id, "demo")
            hub = _hub(h, tmp_path, fresh)
            results = await asyncio.gather(
                hub.resolve(run_id, retry("W1")),
                hub.resolve(run_id, retry("W1")),
                return_exceptions=True,
            )
            # Biri kabul edilir; ikincisi 409'a eşlenen DecisionRejected olur, çökme yok.
            assert sum(r is None for r in results) == 1
            assert sum(isinstance(r, ValueError) for r in results) == 1
            await fresh.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            await hub.resolve(run_id, ABORT)
            await fresh.wait_for_state(run_id, RunState.ABORTED)
        finally:
            h.close()

    run_async(scenario)


def test_hub_project_removed_gives_specific_error(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            h.run_store.set_run_project(run_id, "demo")
            hub = _hub(h, tmp_path, fresh, repo_exists=False)
            hub._orchestrators.clear()  # pyright: ignore[reportPrivateUsage]
            with pytest.raises(RunProjectUnavailable):
                await hub.resolve(run_id, retry("W1"))
        finally:
            h.close()

    run_async(scenario)


def _skip_harness(tmp_path: Path) -> Harness:
    tasks = [contract("W1", "src/a.py"), contract("W5", "src/b.py")]
    return make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[{"summary": "dag", "tasks": tasks}],
        worker=worker_step({"W1": ["bilgi eksik"], "W5": [{"src/b.py": B2}]}),
    )


def test_adopted_approved_task_worktree_cleaned_on_complete(tmp_path: Path) -> None:
    h = _skip_harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            assert (h.wt.root / run_id / "W5").is_dir()  # APPROVED görevin worktree'si durur
            await fresh.adopt_run(run_id)
            await fresh.resolve(run_id, skip("W1"))
            await fresh.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            await fresh.resolve(run_id, APPROVE_MERGE)
            await fresh.wait_for_state(run_id, RunState.COMPLETED)
            await fresh.join(run_id)
            assert_clean(h)
            assert not (h.wt.root / run_id).exists()
        finally:
            h.close()

    run_async(scenario)


def test_adopted_approved_task_worktree_cleaned_on_live_abort(tmp_path: Path) -> None:
    h = _skip_harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            await fresh.adopt_run(run_id)
            await fresh.resolve(run_id, ABORT)
            await fresh.wait_for_state(run_id, RunState.ABORTED)
            await fresh.join(run_id)
            assert_clean(h)
            assert not (h.wt.root / run_id).exists()
        finally:
            h.close()

    run_async(scenario)


def _tamper(h: Harness, run_id: str, **fields: str) -> None:
    task = next(t for t in h.run_store.load_tasks(run_id) if t.task_id == "W1")
    h.run_store.upsert_task(run_id, task.model_copy(update=fields))


def test_adopt_rejects_paths_and_branches_outside_the_run(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            elsewhere = tmp_path / "elsewhere"
            elsewhere.mkdir()
            good = next(t for t in h.run_store.load_tasks(run_id) if t.task_id == "W1")
            assert good.worktree_path is not None
            for fields in (
                {"worktree_path": str(elsewhere)},
                {"worktree_path": f"{good.worktree_path}/../../../elsewhere"},
                {"worktree_path": str(h.wt.root / run_id / "W2")},
                {"branch": "main"},
                {"branch": f"aios/{run_id}/W2"},
            ):
                _tamper(h, run_id, **fields)
                with pytest.raises(RunWorktreeMissing):
                    await fresh.adopt_run(run_id)
                assert not fresh.has_run(run_id)
                h.run_store.upsert_task(run_id, good)
            await fresh.adopt_run(run_id)  # sağlam kayıt hâlâ devralınır
            assert fresh.has_run(run_id)
        finally:
            h.close()

    run_async(scenario)


def test_adopt_rejects_invalid_decision_before_registering(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            bad = [
                retry("W2"),  # ESCALATED değil (BLOCKED_UPSTREAM)
                retry("nope"),
                ResolveRequest(
                    action=ResolveAction.SWITCH_PROFILE_RETRY,
                    task_id="W1",
                    profile_override="undefined-profile",
                ),
                APPROVE_MERGE,
            ]
            for req in bad:
                with pytest.raises(DecisionRejected):
                    await fresh.adopt_run(run_id, req)
                assert not fresh.has_run(run_id)
        finally:
            h.close()

    run_async(scenario)


def test_hub_rejected_decision_leaves_nothing_registered(tmp_path: Path) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            h.run_store.set_run_project(run_id, "demo")
            hub = _hub(h, tmp_path, fresh)
            with pytest.raises(DecisionRejected):
                await hub.resolve(run_id, retry("W2"))
            assert not fresh.has_run(run_id)
            # Devralındıktan sonra reddedilirse koşu bellekten çıkarılır, durum ESCALATED kalır.
            real = fresh.resolve

            async def refuse(rid: str, req: ResolveRequest) -> None:
                raise DecisionRejected("previous decision not yet processed")

            fresh.resolve = refuse  # type: ignore[method-assign]
            with pytest.raises(DecisionRejected):
                await hub.resolve(run_id, retry("W1"))
            fresh.resolve = real  # type: ignore[method-assign]
            assert not fresh.has_run(run_id)
            snap = h.run_store.load_run(run_id)
            assert snap is not None and snap.state is RunState.ESCALATED
            assert hub._adopt_locks == {}  # pyright: ignore[reportPrivateUsage]
            await hub.resolve(run_id, retry("W1"))  # sonraki karar yeniden devralır
            await fresh.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            await hub.resolve(run_id, ABORT)
            await fresh.wait_for_state(run_id, RunState.ABORTED)
            assert hub._adopt_locks == {}  # pyright: ignore[reportPrivateUsage]
        finally:
            h.close()

    run_async(scenario)


@pytest.mark.parametrize("abort_first", [True, False])
def test_hub_retry_and_abort_race_never_leaves_stale_context(
    tmp_path: Path, abort_first: bool
) -> None:
    h = _harness(tmp_path)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            h.run_store.set_run_project(run_id, "demo")
            hub = _hub(h, tmp_path, fresh)
            calls = [hub.resolve(run_id, retry("W1")), hub.resolve(run_id, ABORT)]
            if abort_first:
                calls.reverse()
            await asyncio.gather(*calls, return_exceptions=True)
            snap = h.run_store.load_run(run_id)
            assert snap is not None
            if fresh.has_run(run_id):  # retry kazandı: canlı koşu; iptal ona uygulandı
                await fresh.wait_for_state(run_id, RunState.ABORTED)
                await fresh.join(run_id)
            snap = h.run_store.load_run(run_id)
            assert snap is not None and snap.state is RunState.ABORTED
            if not fresh.has_run(run_id):
                assert not (h.wt.root / run_id).exists()
            assert_clean(h)
            assert hub._adopt_locks == {}  # pyright: ignore[reportPrivateUsage]
        finally:
            h.close()

    run_async(scenario)


def test_adopted_dirty_worktree_baseline_uses_clean_base_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _harness(tmp_path)
    seen: list[Path] = []
    real = gate_runner.compute_baseline

    async def spy(workdir: Path, gates: object, **kw: object) -> object:
        seen.append(workdir)
        return await real(workdir, gates, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(gate_runner, "compute_baseline", spy)

    async def scenario() -> None:
        try:
            run_id, fresh = await _escalated_then_restart(h)
            task = next(t for t in h.run_store.load_tasks(run_id) if t.task_id == "W1")
            assert task.worktree_path is not None
            wtp = Path(task.worktree_path)
            (wtp / "src/a.py").write_text(
                "def a():\n    return 'DIRTY'\n", encoding="utf-8"
            )  # izlenen kirli düzenleme
            seen.clear()
            await fresh.adopt_run(run_id)
            await fresh.resolve(run_id, retry("W1"))
            await fresh.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            assert seen and wtp not in seen  # kirli ağaçta baseline hesaplanmadı
            assert all(p.name != "W1" for p in seen)
            await fresh.resolve(run_id, ABORT)
            await fresh.wait_for_state(run_id, RunState.ABORTED)
        finally:
            h.close()

    run_async(scenario)
