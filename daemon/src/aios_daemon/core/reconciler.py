"""Açılış çöp toplayıcı (Invariant 6).

Yarım kalan koşuları INTERRUPTED yapar; worktree'leri yalnızca sahipsizse siler. INTERRUPTED ve
ESCALATED koşuların worktree'leri sürdürülebilirlik için KORUNUR. Silinen: hiçbir kayıtlı koşuya
ait olmayan ya da terminal (COMPLETED/ABORTED) koşulara ait worktree'ler. Daemon'a ait sahipsiz
ağaçlar (`_staging`, `_baseline`) `remove_daemon_owned` ile (gerekirse `--force`, ADR-005 D10)
kaldırılır; görev worktree'lerinde `--force` yoktur. Gölge deney ağaçları (`_lab/<deney>`,
ADR-007 D2) `remove_lab` ile kaldırılır ve artık `refs/aios/lab/*` ref'leri budanır (açılışta
çalışan deney yoktur; bellekteki gölge kuyruğu yeniden başlatmada zaten kaybolur).
"""

import logging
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
from aios_daemon.workspace.git import GitError, git
from aios_daemon.workspace.worktree import DAEMON_OWNED, LAB_RUN_ID, WorktreeManager

logger = logging.getLogger(__name__)

# İnsan kararı bekleyen ya da zaten kesilmiş koşular/görevler olduğu gibi bırakılır.
_KEEP_RUN = frozenset({RunState.ESCALATED, RunState.INTERRUPTED})
_KEEP_TASK = frozenset({TaskState.ESCALATED, TaskState.INTERRUPTED})


class ReconcileReport(BaseModel):
    interrupted_runs: list[str] = Field(default_factory=list[str])
    completed_runs: list[str] = Field(default_factory=list[str])  # açılışta birleşmiş bulunan
    removed_worktrees: list[str] = Field(default_factory=list[str])  # yollar
    skipped_dirty: list[str] = Field(default_factory=list[str])  # "kirli, dokunulmadı" yolları
    pruned_lab_refs: list[str] = Field(default_factory=list[str])  # refs/aios/lab/* (ADR-007 D2.2)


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


def interrupt_half_runs(store: RunStore) -> list[str]:
    """Projeden bağımsız: yarım kalan tüm koşuları INTERRUPTED yapar; kimliklerini döner."""
    interrupted: list[str] = []
    for snap in store.list_runs():
        if _needs_interrupt(snap.state):
            _interrupt(store, snap)
            interrupted.append(snap.run_id)
    return interrupted


def _complete(store: RunStore, snap: RunSnapshot, head: str) -> None:
    previous = snap.state
    snap.state = RunState.COMPLETED
    snap.escalation_reason = None
    for event_type, payload in (
        (
            "run.state_changed",
            {
                "from": previous.value,
                "to": RunState.COMPLETED.value,
                "head": head,
                "reason": "reconciled at startup: base branch contains the integration commit",
            },
        ),
        ("run.completed", {"head": head, "reconciled": True}),
    ):
        snap.last_seq_id = store.append_event(snap.run_id, event_type, payload)
    snap.updated_at = datetime.now(UTC)
    store.save_snapshot(snap)


async def settle_merged_runs(
    store: RunStore, wt: WorktreeManager, base_branch: str, run_ids: list[str]
) -> list[str]:
    """Birleştirme sürerken/onay beklerken kesilmiş koşular: base dal kaydedilmiş entegrasyon
    commit'ini (`merge_head`) içeriyorsa birleştirme gerçekleşmiştir → COMPLETED + olay.

    `interrupt_half_runs`'tan ÖNCE çağrılır (aksi hâlde koşu INTERRUPTED olur). `merge_head`
    base_commit'e eşitse (boş entegrasyon) ata ilişkisi kanıt sayılmaz; dokunulmaz.
    Tamamlanan koşu kimliklerini döner.
    """
    settled: list[str] = []
    for run_id in run_ids:
        snap = store.load_run(run_id)
        if (
            snap is None
            or snap.state is not RunState.AWAITING_MERGE_APPROVAL
            or not snap.merge_head
            or snap.merge_head == snap.base_commit
        ):
            continue
        res = await git(
            wt.repo,
            "merge-base",
            "--is-ancestor",
            snap.merge_head,
            f"refs/heads/{base_branch}",
            check=False,
        )
        if res.exit_code != 0:  # 1: içermiyor; diğerleri (bilinmeyen nesne/dal): kanıt yok
            continue
        _complete(store, snap, snap.merge_head)
        settled.append(run_id)
    return settled


async def reconcile_on_startup(store: RunStore, wt: WorktreeManager) -> ReconcileReport:
    report = ReconcileReport(interrupted_runs=interrupt_half_runs(store))
    await collect_orphan_worktrees(store, wt, report)
    return report


async def collect_orphan_worktrees(
    store: RunStore,
    wt: WorktreeManager,
    report: ReconcileReport,
    *,
    keep_experiments: frozenset[str] = frozenset(),
) -> None:
    """Proje başına worktree GC; sonuçlar `report`'a eklenir.

    `keep_experiments`: çalışan gölge deneyleri (açılışta boş → tüm `_lab` ağaçları ve
    `refs/aios/lab/*` ref'leri artıktır)."""
    # Terminal olmayan her kayıtlı koşunun (INTERRUPTED/ESCALATED dahil) worktree'si korunur.
    keep = {s.run_id for s in store.list_runs() if not is_terminal_run(s.state)}
    keep.discard(LAB_RUN_ID)  # savunma: gölge ağaçları deney kimliğine göre korunur
    for orphan in await wt.find_orphans(keep):
        if orphan.run_id == LAB_RUN_ID:
            if orphan.task_id in keep_experiments:
                continue
            try:
                await wt.remove_lab(orphan)
            except (GitError, ValueError, OSError) as exc:
                logger.warning("could not remove leftover shadow tree: %s (%s)", orphan.path, exc)
                report.skipped_dirty.append(orphan.path)
            else:
                report.removed_worktrees.append(orphan.path)
            continue
        if orphan.task_id in DAEMON_OWNED:
            try:
                await wt.remove_daemon_owned(orphan)
            except (GitError, ValueError, OSError) as exc:
                # Ör. run_id daemon desenine uymuyor ya da yol/dal birebir eşleşmiyor: dokunulmaz.
                logger.warning("could not remove orphaned daemon tree: %s (%s)", orphan.path, exc)
                report.skipped_dirty.append(orphan.path)
            else:
                report.removed_worktrees.append(orphan.path)
            continue
        try:
            await wt.remove(orphan, force=False)
        except GitError:
            report.skipped_dirty.append(orphan.path)
        else:
            report.removed_worktrees.append(orphan.path)
    try:
        report.pruned_lab_refs.extend(await wt.prune_lab_refs(keep_experiments))
    except (GitError, OSError) as exc:
        logger.warning("could not prune leftover shadow refs (%s)", exc)
