"""Açılış çöp toplayıcı (Invariant 6).

Yarım kalan koşuları INTERRUPTED yapar; worktree'leri yalnızca sahipsizse siler. INTERRUPTED ve
ESCALATED koşuların worktree'leri sürdürülebilirlik için KORUNUR. Silinen: hiçbir kayıtlı koşuya
ait olmayan ya da terminal (COMPLETED/ABORTED) koşulara ait worktree'ler.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from aios_daemon.contracts.run import RunSnapshot, RunState, TaskState
from aios_daemon.core.state_machine import (
    can_transition_run,
    can_transition_task,
    is_terminal_run,
    is_terminal_task,
)
from aios_daemon.lab.run_store import RunStore
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.worktree import WorktreeManager

# İnsan kararı bekleyen ya da zaten kesilmiş koşular/görevler olduğu gibi bırakılır.
_KEEP_RUN = frozenset({RunState.ESCALATED, RunState.INTERRUPTED})
_KEEP_TASK = frozenset({TaskState.ESCALATED, TaskState.INTERRUPTED})


class ReconcileReport(BaseModel):
    interrupted_runs: list[str] = Field(default_factory=list[str])
    removed_worktrees: list[str] = Field(default_factory=list[str])  # yollar
    skipped_dirty: list[str] = Field(default_factory=list[str])  # "kirli, dokunulmadı" yolları


def _needs_interrupt(state: RunState) -> bool:
    return (
        not is_terminal_run(state)
        and state not in _KEEP_RUN
        and can_transition_run(state, RunState.INTERRUPTED)
    )


def _interrupt(store: RunStore, snap: RunSnapshot) -> None:
    previous = snap.state
    # tasks tablosu kaynak; snapshot'taki (olası bayat) kopyalar tablodakilerle değiştirilir.
    tasks = {t.task_id: t for t in snap.tasks}
    tasks.update({t.task_id: t for t in store.load_tasks(snap.run_id)})
    for t in tasks.values():
        if (
            not is_terminal_task(t.state)
            and t.state not in _KEEP_TASK
            and can_transition_task(t.state, TaskState.INTERRUPTED)
        ):
            t.state = TaskState.INTERRUPTED
            store.upsert_task(snap.run_id, t)
    snap.tasks = sorted(tasks.values(), key=lambda t: t.task_id)
    snap.state = RunState.INTERRUPTED
    snap.updated_at = datetime.now(UTC)
    seq = store.append_event(snap.run_id, "run.interrupted", {"previous_state": previous.value})
    snap.last_seq_id = seq
    store.save_snapshot(snap)


async def reconcile_on_startup(store: RunStore, wt: WorktreeManager) -> ReconcileReport:
    report = ReconcileReport()
    for snap in store.list_runs():
        if _needs_interrupt(snap.state):
            _interrupt(store, snap)
            report.interrupted_runs.append(snap.run_id)

    # Terminal olmayan her kayıtlı koşunun (INTERRUPTED/ESCALATED dahil) worktree'si korunur.
    keep = {s.run_id for s in store.list_runs() if not is_terminal_run(s.state)}
    for orphan in await wt.find_orphans(keep):
        try:
            await wt.remove(orphan, force=False)
        except GitError:
            report.skipped_dirty.append(orphan.path)
        else:
            report.removed_worktrees.append(orphan.path)
    return report
