import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aios_daemon.contracts.run import RunSnapshot, RunState, TaskRecord, TaskState
from aios_daemon.core.reconciler import reconcile_on_startup
from aios_daemon.lab.run_store import RunStore
from aios_daemon.workspace.worktree import WorktreeManager

from .conftest import sh_git


def _run(run_id: str, state: RunState) -> RunSnapshot:
    now = datetime.now(UTC)
    return RunSnapshot(
        run_id=run_id, state=state, request="x", base_commit="main", created_at=now, updated_at=now
    )


def test_interrupts_and_keeps_resumable_worktrees(mgr: WorktreeManager, tmp_path: Path) -> None:
    asyncio.run(_interrupts(mgr, tmp_path))


async def _interrupts(mgr: WorktreeManager, tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as store:
        store.create_run(_run("r1", RunState.EXECUTING_TASKS))
        store.create_run(_run("esc", RunState.ESCALATED))
        store.create_run(_run("done", RunState.COMPLETED))
        store.create_run(_run("gone", RunState.ABORTED))
        store.upsert_task("r1", TaskRecord(task_id="t1", state=TaskState.WORKING))
        store.upsert_task("r1", TaskRecord(task_id="t2", state=TaskState.APPROVED))
        store.upsert_task("esc", TaskRecord(task_id="t1", state=TaskState.ESCALATED))
        kept = await mgr.create("r1", "t1", "main")
        kept_esc = await mgr.create("esc", "t1", "main")
        orphan_done = await mgr.create("done", "t1", "main")
        orphan_gone = await mgr.create("gone", "t1", "main")
        orphan_unknown = await mgr.create("unknown", "t1", "main")

        report = await reconcile_on_startup(store, mgr)

        assert report.interrupted_runs == ["r1"]
        assert sorted(report.removed_worktrees) == sorted(
            [orphan_done.path, orphan_gone.path, orphan_unknown.path]
        )
        assert report.skipped_dirty == []
        assert Path(kept.path).exists() and Path(kept_esc.path).exists()
        snap = store.load_run("r1")
        assert snap is not None and snap.state is RunState.INTERRUPTED
        states = {t.task_id: t.state for t in store.load_tasks("r1")}
        assert states == {"t1": TaskState.INTERRUPTED, "t2": TaskState.APPROVED}
        assert [e.event_type for e in store.events_since("r1", 0)] == ["run.interrupted"]
        esc = store.load_run("esc")
        assert esc is not None and esc.state is RunState.ESCALATED
        assert store.load_tasks("esc")[0].state is TaskState.ESCALATED
        done = store.load_run("done")
        assert done is not None and done.state is RunState.COMPLETED
        assert sorted(w.run_id for w in await mgr.list_managed()) == ["esc", "r1"]

        # İkinci açılış: INTERRUPTED koşu yeniden kesilmez, worktree'si yine korunur.
        again = await reconcile_on_startup(store, mgr)
        assert again.interrupted_runs == [] and again.removed_worktrees == []
        assert Path(kept.path).exists()
        await mgr.cleanup_run("r1", [kept])
        await mgr.cleanup_run("esc", [kept_esc])


def test_dirty_orphan_preserved(mgr: WorktreeManager, tmp_path: Path) -> None:
    asyncio.run(_dirty(mgr, tmp_path))


async def _dirty(mgr: WorktreeManager, tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as store:
        store.create_run(_run("done", RunState.COMPLETED))
        info = await mgr.create("done", "t1", "main")
        (Path(info.path) / "dirty.txt").write_text("kaydedilmemiş\n", encoding="utf-8")

        report = await reconcile_on_startup(store, mgr)

        assert report.interrupted_runs == []
        assert report.skipped_dirty == [info.path]
        assert report.removed_worktrees == []
        assert Path(info.path).exists()
        (Path(info.path) / "dirty.txt").unlink()  # test temizliği (--force yok)
        await mgr.remove(info)


def test_orphan_daemon_owned_trees_are_force_removed(mgr: WorktreeManager, tmp_path: Path) -> None:
    """ADR-005 D10: sahipsiz `_staging` / `_baseline` kirli olsa da `remove_daemon_owned` ile
    kaldırılır; daemon desenine uymayan run_id'li ağaç (ValueError) dokunulmadan raporlanır."""
    asyncio.run(_daemon_owned(mgr, tmp_path))


async def _daemon_owned(mgr: WorktreeManager, tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as store:
        store.create_run(_run("done", RunState.COMPLETED))
        staging = await mgr.create("done", "_staging", "main")
        baseline = await mgr.create("unknown", "_baseline", "main")
        odd = await mgr.create("Odd", "_staging", "main")  # büyük harf: daemon üretimi değil
        Path(staging.path, "src", "a.py").write_text(
            "kapı yan ürünü\n", encoding="utf-8"
        )  # izlenen değişiklik
        Path(baseline.path, "artefakt.txt").write_text("x\n", encoding="utf-8")

        report = await reconcile_on_startup(store, mgr)

        assert sorted(report.removed_worktrees) == sorted([staging.path, baseline.path])
        assert report.skipped_dirty == [odd.path]
        assert not Path(staging.path).exists() and not Path(baseline.path).exists()
        assert [w.path for w in await mgr.list_managed()] == [odd.path]
        await mgr.remove(odd)


def test_prunes_lab_worktrees_and_refs(mgr: WorktreeManager, tmp_path: Path) -> None:
    asyncio.run(_prunes_lab(mgr, tmp_path))


async def _prunes_lab(mgr: WorktreeManager, tmp_path: Path) -> None:
    """ADR-007 D2: yarım kalmış gölge ağaçları (kirli olsa da, `--force` daemon'a ait olduğu için
    serbest) ve artık `refs/aios/lab/*` ref'leri açılışta budanır; koşu ağaçlarına dokunulmaz."""
    with RunStore(tmp_path / "runs.db") as store:
        store.create_run(_run("r1", RunState.ESCALATED))
        kept = await mgr.create("r1", "t1", "main")
        await mgr.pin_lab_ref("exp1", "main")
        await mgr.pin_lab_ref("exp2", "main")  # ağacı hiç açılmamış (kuyrukta kalmış) deney
        lab = await mgr.create_lab("exp1")
        (Path(lab.path) / "src" / "a.py").write_text(
            "def a():\n    return 42\n", encoding="utf-8"
        )  # kirli
        bl = await mgr.create("_lab", "exp1-bl", "main", run_hooks=False)  # gölge baseline ağacı
        assert {w.run_id for w in await mgr.list_managed()} == {"r1", "_lab"}

        report = await reconcile_on_startup(store, mgr)

        assert sorted(report.removed_worktrees) == sorted([lab.path, bl.path])
        assert report.skipped_dirty == []
        assert sorted(report.pruned_lab_refs) == ["refs/aios/lab/exp1", "refs/aios/lab/exp2"]
        assert not Path(lab.path).exists() and Path(kept.path).exists()
        assert [w.run_id for w in await mgr.list_managed()] == ["r1"]
        assert await mgr.list_lab_refs() == []
        branches = sh_git(mgr.repo, "branch", "--list", "aios/_lab/*")
        assert branches == ""
        await mgr.cleanup_run("r1", [kept])


def test_remove_lab_rejects_foreign_paths(mgr: WorktreeManager) -> None:
    asyncio.run(_rejects(mgr))


async def _rejects(mgr: WorktreeManager) -> None:
    task = await mgr.create("r1", "t1", "main")
    try:
        with pytest.raises(ValueError):
            await mgr.remove_lab(task)  # koşu ağacı: gölge değil
        bogus = mgr.lab_info("exp9").model_copy(update={"path": task.path})
        with pytest.raises(ValueError):
            await mgr.remove_lab(bogus)  # yol beklenen _lab/<id> değil
        with pytest.raises(ValueError):
            mgr.lab_info("../evil")
        assert Path(task.path).exists()
    finally:
        await mgr.cleanup_run("r1", [task])
