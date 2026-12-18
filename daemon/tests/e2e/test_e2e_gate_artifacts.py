"""Faz 5 gerçek koşu bulgusu: gitignore'suz depoda kapı (`compileall`) `.pyc` yan ürünü.

Eski davranış: baseline'ı (koşu başına bir kez, önbellekli) İLK görev kendi worktree'sinde,
işçiden ve ilk checkpoint'ten önce hesaplıyordu → `.pyc`'ler o görevin diff'ine girdi
(sahte scope_violation → aynı diff → no_progress → ESCALATED). Önbelleği kullanan ikinci
görevde ise `.pyc`'yi kendi K2 kapısı üretti ve görev commit'ine girdi. İkisi de aynı kök
nedendir: kapı/baseline/autofix yan ürünleri çalışma ağacında kalıyordu.
"""

import sys
from pathlib import Path

from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import (
    EscalationReason,
    ResolveAction,
    ResolveRequest,
    RunState,
    TaskState,
)
from aios_daemon.osutil.winargv import quote_arg

from .helpers import contract, make_harness, run_async, sh_git, triage_result, worker_step

COMPILEALL = GateSpec(
    name="build", command=f"{quote_arg(sys.executable)} -m compileall -q src", required=True
)
PLAN = {
    "summary": "iki dosya",
    "tasks": [contract("T1", "src/a.py"), contract("T2", "src/b.py")],
}


def _transitions(events: list[OSEvent], tid: str) -> list[tuple[str, str]]:
    return [
        (e.payload["from"], e.payload["to"])
        for e in events
        if e.event_type == "task.state_changed" and e.task_id == tid
    ]


def test_gate_pyc_artifacts_are_not_scope_violations_nor_committed(tmp_path: Path) -> None:
    run_async(lambda: _parallel_no_gitignore(tmp_path))


async def _parallel_no_gitignore(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[PLAN],
        worker=worker_step(
            {
                "T1": [{"src/a.py": "def a():\n    return 42\n"}],
                "T2": [{"src/b.py": "def b():\n    return 7\n"}],
            }
        ),
        worker_delay=0.2,
        gitignore=False,
        extra_gates=[COMPILEALL],
    )
    try:
        run_id = await h.orch.start_run("a ve b değişsin", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.APPROVE_PLAN))
        await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)

        snap = h.orch.snapshot(run_id)
        assert snap is not None
        for t in snap.tasks:
            # Baseline'ı hesaplayan görev de, önbelleği kullanan da ilk denemede onaylanır.
            assert t.state is TaskState.APPROVED and t.attempt == 1, t
            assert ("PRECHECK", "RETRY_CHECK") not in _transitions(h.events, t.task_id)
            committed = sh_git(h.repo, "show", "--name-only", "--format=", t.branch or "")
            assert "__pycache__" not in committed and committed.strip(), committed
            wt = Path(t.worktree_path or "")
            assert not (wt / "src" / "__pycache__").exists()
            assert sh_git(wt, "status", "--porcelain") == ""

        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.APPROVE_MERGE))
        await h.orch.wait_for_state(run_id, RunState.COMPLETED)
        await h.orch.join(run_id)
        files = sh_git(h.repo, "ls-tree", "-r", "--name-only", "main").splitlines()
        assert not [f for f in files if "__pycache__" in f or f.endswith(".pyc")], files
        # Entegrasyon worktree'si de yan üründen temizlendi: zorlamasız kaldırma başarılı.
        assert sh_git(h.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    finally:
        h.close()


def test_worker_written_artifact_outside_scope_is_still_violation(tmp_path: Path) -> None:
    run_async(lambda: _worker_pyc(tmp_path))


async def _worker_pyc(tmp_path: Path) -> None:
    """İşçinin KENDİSİ allowed_paths dışına yazdığı dosya (ör. `.pyc`) hâlâ ihlaldir."""
    pyc = "src/__pycache__/a.cpython-312.pyc"
    plan = {"summary": "tek", "tasks": [contract("T1", "src/a.py")]}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "T1": [
                    {"src/a.py": "def a():\n    return 5\n", pyc: "x"},
                    {"src/a.py": "def a():\n    return 6\n", pyc: "y"},
                ]
            }
        ),
        gitignore=False,
        extra_gates=[COMPILEALL],
    )
    try:
        run_id = await h.orch.start_run("a() değişsin", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.APPROVE_PLAN))
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        rec = snap.tasks[0]
        assert rec.state is TaskState.ESCALATED and rec.attempt == 2
        assert rec.escalation_reason is EscalationReason.REPEATED_FINGERPRINT
        # İki deneme de kapıya ulaşmadan K0'da (scope) takıldı.
        gates = [e for e in h.events if e.event_type == "gate.completed" and e.task_id == "T1"]
        assert gates == []
        # Eskalasyonda checkpoint'e dönüldü; baseline yan ürünü checkpoint'e girmemişti.
        wt = Path(rec.worktree_path or "")
        assert not (wt / pyc).exists()
        ckpt = f"refs/aios/ckpt/{run_id}/T1/a1"
        assert "__pycache__" not in sh_git(wt, "ls-tree", "-r", "--name-only", ckpt)
        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
        await h.orch.join(run_id)
    finally:
        h.close()
