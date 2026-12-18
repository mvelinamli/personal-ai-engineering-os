"""Baseline değişmezi (ADR-001 K2, ADR-002 §10) — uçtan uca.

İki görev ayrı ayrı yeşil, birleşince bir kapı kırılır. İkinci görev staging'e cherry-pick
edildiğinde staging kapısı koşar (ADR-005 D4). O anda baseline önbelleği boşsa baseline birleşik
(staging) ağaçta hesaplanırsa kırık "zaten var" sayılıp maskelenirdi. Doğrusu: baseline
base_commit'ten açılan geçici temiz worktree'de hesaplanır (D5), kırık yakalanır → ikinci görev
ESCALATED / INTEGRATION_GATE_FAILED (yalnız onu bozan görev suçlanır); geçici ağaç kaldırılır.
"""

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.run import (
    EscalationReason,
    ResolveAction,
    ResolveRequest,
    RunSnapshot,
    RunState,
    TaskRecord,
    TaskState,
)
from aios_daemon.core import gate_runner
from aios_daemon.core.gate_runner import GateBaseline
from aios_daemon.core.task_runner import StageResult
from aios_daemon.osutil.winargv import quote_arg
from aios_daemon.workspace.worktree import BASELINE_TASK_ID

from .helpers import contract, make_harness, run_async, triage_result, worker_step

COMBO = (
    "import pathlib,sys\n"
    "a=pathlib.Path('src/a.py').read_text(); b=pathlib.Path('src/b.py').read_text()\n"
    "if 'return 42' in a and 'return 7' in b:\n"
    "    print('FAILED tests/test_combo.py::test_combo - AssertionError: combo'); sys.exit(1)\n"
)
COMBO_GATE = GateSpec(name="lint", command=f"{quote_arg(sys.executable)} -c {quote_arg(COMBO)}")
APPROVE_PLAN = ResolveRequest(action=ResolveAction.APPROVE_PLAN)


def _git(cwd: Path, *a: str) -> str:
    return subprocess.run(
        ["git", *a], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace"
    ).stdout.strip()


async def _scenario(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, clear_cache: bool
) -> tuple[str, RunSnapshot, list[dict[str, Any]], Path, str]:
    calls: list[dict[str, Any]] = []
    real = gate_runner.compute_baseline

    async def spy(workdir: Path, gates: Sequence[GateSpec], **kw: Any) -> GateBaseline:
        calls.append(
            {
                "workdir": Path(workdir),
                "head": _git(workdir, "rev-parse", "HEAD"),
                "dirty": _git(workdir, "status", "--porcelain", "--untracked-files=all"),
            }
        )
        return await real(workdir, gates, **kw)

    monkeypatch.setattr(gate_runner, "compute_baseline", spy)
    plan = {"summary": "s", "tasks": [contract("T1", "src/a.py"), contract("T2", "src/b.py")]}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "T1": [{"src/a.py": "def a():\n    return 42\n"}],
                "T2": [{"src/b.py": "def b():\n    return 7\n"}],
            }
        ),
        extra_gates=[COMBO_GATE],
    )
    if clear_cache:
        orig = h.orch._stage  # pyright: ignore[reportPrivateUsage]

        async def stage(ctx: Any, record: TaskRecord, commit: str | None) -> StageResult:
            # Kalıcı devam / yeniden başlatma: staging uygulaması anında önbellek boş.
            h.orch.baselines._items.clear()  # pyright: ignore[reportPrivateUsage]
            return await orig(ctx, record, commit)

        monkeypatch.setattr(h.orch, "_stage", stage)
    try:
        run_id = await h.orch.start_run("a ve b", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        first = h.orch.snapshot(run_id)
        assert first is not None
        base = first.base_commit
        await h.orch.resolve(run_id, APPROVE_PLAN)
        snap = await h.orch.wait_for_state(
            run_id, RunState.AWAITING_MERGE_APPROVAL, RunState.ESCALATED
        )
        tmp_tree = h.wt.root / run_id / BASELINE_TASK_ID
        worktrees = _git(h.repo, "worktree", "list", "--porcelain")
        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
        await h.orch.join(run_id)
        return base, snap, calls, tmp_tree, worktrees
    finally:
        h.close()


def _assert_clean_base(calls: list[dict[str, Any]], base: str) -> None:
    for c in calls:
        assert c["head"] == base and not c["dirty"], c


def _assert_only_second_blamed(snap: RunSnapshot) -> None:
    states = sorted(t.state for t in snap.tasks)
    assert states == sorted([TaskState.APPROVED, TaskState.ESCALATED])
    bad = next(t for t in snap.tasks if t.state is TaskState.ESCALATED)
    assert bad.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
    good = next(t for t in snap.tasks if t.state is TaskState.APPROVED)
    assert snap.staging_head == good.staged_commit  # kırmızı pick geri alındı, head ilerlemedi


def test_integration_break_caught_with_warm_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, snap, calls, _, _ = run_async(lambda: _scenario(tmp_path, monkeypatch, clear_cache=False))
    assert len(calls) == 1
    _assert_clean_base(calls, base)
    assert snap.state is RunState.ESCALATED
    assert snap.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
    _assert_only_second_blamed(snap)


def test_integration_break_caught_with_empty_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regresyon: önbellek boşken baseline birleşik ağaçta DEĞİL, geçici temiz ağaçta hesaplanır."""
    base, snap, calls, tmp_tree, worktrees = run_async(
        lambda: _scenario(tmp_path, monkeypatch, clear_cache=True)
    )
    assert len(calls) == 2
    _assert_clean_base(calls, base)
    assert calls[1]["workdir"] == tmp_tree  # staging worktree'si değil
    assert snap.state is RunState.ESCALATED
    assert snap.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
    _assert_only_second_blamed(snap)
    # Geçici baseline ağacı, eskalasyon anında zaten kaldırılmış.
    assert not tmp_tree.exists() and tmp_tree.resolve() not in _worktree_paths(worktrees)


def _worktree_paths(porcelain: str) -> set[Path]:
    """`git worktree list --porcelain` yolları, gerçek yola çözülmüş (macOS /var → /private/var)."""
    return {Path(ln[9:]).resolve() for ln in porcelain.splitlines() if ln.startswith("worktree ")}


def test_dependent_task_baseline_falls_back_to_temporary_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bağımlı görevin worktree'si (HEAD≠base_commit) baseline kaynağı olamaz: önbellek boşsa
    baseline geçici temiz ağaçta hesaplanır, ağaç sonra kaldırılır."""
    calls: list[dict[str, Any]] = []
    real = gate_runner.compute_baseline

    async def spy(workdir: Path, gates: Sequence[GateSpec], **kw: Any) -> GateBaseline:
        calls.append(
            {
                "workdir": Path(workdir),
                "head": _git(workdir, "rev-parse", "HEAD"),
                "dirty": _git(workdir, "status", "--porcelain", "--untracked-files=all"),
            }
        )
        return await real(workdir, gates, **kw)

    monkeypatch.setattr(gate_runner, "compute_baseline", spy)
    plan = {
        "summary": "s",
        "tasks": [contract("T1", "src/a.py"), contract("T2", "src/b.py", depends_on=["T1"])],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "T1": [{"src/a.py": "def a():\n    return 42\n"}],
                "T2": [{"src/b.py": "def b():\n    return 7\n"}],
            }
        ),
    )
    orig = h.orch.baselines.get_or_compute

    async def cold(*a: Any, **kw: Any) -> GateBaseline:
        h.orch.baselines._items.clear()  # pyright: ignore[reportPrivateUsage]
        return await orig(*a, **kw)

    monkeypatch.setattr(h.orch.baselines, "get_or_compute", cold)

    async def scenario() -> tuple[str, str, Path, str]:
        try:
            run_id = await h.orch.start_run("a sonra b", h.repo)
            await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
            first = h.orch.snapshot(run_id)
            assert first is not None
            await h.orch.resolve(run_id, APPROVE_PLAN)
            snap = await h.orch.wait_for_state(
                run_id, RunState.AWAITING_MERGE_APPROVAL, RunState.ESCALATED
            )
            assert snap.state is RunState.AWAITING_MERGE_APPROVAL, snap.escalation_reason
            worktrees = _git(h.repo, "worktree", "list", "--porcelain")
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            await h.orch.join(run_id)
            return first.base_commit, run_id, h.wt.root / run_id, worktrees
        finally:
            h.close()

    base, _, run_root, worktrees = run_async(scenario)
    _assert_clean_base(calls, base)
    used = [c["workdir"] for c in calls]
    assert run_root / "T1" in used  # bağımsız görev: kendi taze worktree'si
    assert run_root / "T2" not in used  # bağımlı görev: HEAD≠base → asla kaynak değil
    tmp_tree = run_root / BASELINE_TASK_ID
    # T1 kendi ağacında; T2 (staging HEAD'inden açıldı) ve son kapı (soğuk önbellek) geçici ağaçta.
    assert used == [run_root / "T1", tmp_tree, tmp_tree]
    assert not tmp_tree.exists() and tmp_tree.resolve() not in _worktree_paths(worktrees)


@pytest.mark.parametrize("tid", [BASELINE_TASK_ID, "_integration", "_x"])
def test_plan_with_reserved_task_id_is_invalid(tmp_path: Path, tid: str) -> None:
    plan = {"summary": "s", "tasks": [contract(tid, "src/a.py")]}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step({tid: [{"src/a.py": "x = 1\n"}]}),
    )

    async def scenario() -> RunSnapshot:
        try:
            run_id = await h.orch.start_run("ayrılmış", h.repo)
            return await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        finally:
            h.close()

    snap = run_async(scenario)
    assert snap.escalation_reason is EscalationReason.PLAN_INVALID
