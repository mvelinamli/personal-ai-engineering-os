"""Faz 6B D: DAG + staging'in çekirdeğe bağlanması (ADR-005) — uçtan uca bağlama testleri.

Kapsamlı DoD senaryoları (SKIP/RETRY devamları, birlikte-kırmızı sonrası yeniden deneme, ABORT,
restart …) G adımındadır; burada bağlamanın kendisi doğrulanır: elmas başarı, ESCALATED ata →
yalnız alt görevler BLOCKED_UPSTREAM, `_stage` sonuç eşlemeleri, D9 yeniden açılış, kapının izlenen
dosya değişikliğinin geri alınması ve slot sınırı.
"""

import shlex
import sys
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.errors import RunNotResumable
from aios_daemon.contracts.run import (
    EscalationReason,
    ResolveAction,
    ResolveRequest,
    RunState,
    TaskState,
)
from aios_daemon.contracts.workspace import StagingApplyResult, WorktreeInfo
from aios_daemon.core import orchestrator as orchestrator_mod
from aios_daemon.core import task_runner as task_runner_mod
from aios_daemon.workspace.integrator import StagingError
from aios_daemon.workspace.worktree import TreeSnapshotError, WorkCommitError

from .helpers import (
    Harness,
    contract,
    make_harness,
    run_async,
    sh_git,
    triage_result,
    worker_step,
)

APPROVE_PLAN = ResolveRequest(action=ResolveAction.APPROVE_PLAN)
APPROVE_MERGE = ResolveRequest(action=ResolveAction.APPROVE_MERGE)
NEW_A = "def a():\n    return 42\n"


def _retry(tid: str) -> ResolveRequest:
    return ResolveRequest(action=ResolveAction.RETRY_ESCALATED, task_id=tid)


async def _merge_and_finish(h: Harness, run_id: str) -> None:
    await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_MERGE)
    await h.orch.wait_for_state(run_id, RunState.COMPLETED)
    await h.orch.join(run_id)


def _assert_clean(h: Harness) -> None:
    assert sh_git(h.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert sh_git(h.repo, "for-each-ref", "refs/aios/") == ""
    assert sh_git(h.repo, "branch", "--list", "aios/*") == ""


def _transitions(h: Harness, tid: str) -> list[dict[str, Any]]:
    return [
        e.payload for e in h.events if e.event_type == "task.state_changed" and e.task_id == tid
    ]


# --- elmas başarı ------------------------------------------------------------------------------


def test_diamond_tasks_branch_from_verified_staging_head(tmp_path: Path) -> None:
    run_async(lambda: _diamond(tmp_path))


async def _diamond(tmp_path: Path) -> None:
    plan = {
        "summary": "elmas",
        "tasks": [
            contract("W1", "src/a.py"),
            contract("W2", "src/b.py", depends_on=["W1"]),
            contract("W3", "src/c.py", depends_on=["W1"]),
            contract("W4", "src/d.py", depends_on=["W2", "W3"]),
        ],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "W1": [{"src/a.py": NEW_A}],
                "W2": [{"src/b.py": "def b():\n    return 7\n"}],
                "W3": [{"src/c.py": "def c():\n    return 3\n"}],
                "W4": [{"src/d.py": "def d():\n    return 4\n"}],
            }
        ),
        worker_delay=0.2,
    )
    try:
        run_id = await h.orch.start_run("elmas", h.repo)
        snap = await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        assert snap.auto_edges == []
        proposed = [e for e in h.events if e.event_type == "plan.proposed"]
        assert proposed[-1].payload["auto_edges"] == []  # boşsa da her zaman bulunur
        base = snap.base_commit
        await h.orch.resolve(run_id, APPROVE_PLAN)
        snap = await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        rec = {t.task_id: t for t in snap.tasks}
        assert all(t.state is TaskState.APPROVED for t in rec.values())
        assert snap.staging_branch == f"aios/{run_id}/_staging"
        # D2: kökler koşu tabanından; W2/W3 W1'in indiği SHA'dan; W4 ikisi indikten sonra.
        assert rec["W1"].base_commit == base
        assert rec["W2"].base_commit == rec["W3"].base_commit == rec["W1"].staged_commit
        w4_base = rec["W4"].base_commit
        assert w4_base is not None
        for tid in ("W2", "W3"):
            staged = rec[tid].staged_commit
            assert staged is not None
            sh_git(h.repo, "merge-base", "--is-ancestor", staged, w4_base)
        # Her görev dalında yalnız kendi tek commit'i; diff yalnız kendi işi.
        for tid, path in (("W1", "src/a.py"), ("W2", "src/b.py"), ("W3", "src/c.py")):
            r = rec[tid]
            assert r.base_commit and r.branch
            count = sh_git(h.repo, "rev-list", "--count", f"{r.base_commit}..{r.branch}")
            assert count == "1", tid
            info = WorktreeInfo(
                run_id=run_id,
                task_id=tid,
                path=r.worktree_path or "",
                branch=r.branch,
                base_commit=r.base_commit,
            )
            diff = await h.wt.read_only_diff(info, 100_000)
            assert [f.path for f in diff.files] == [path], tid
        # W2/W3'ten ikinci inen cherry-pick edildi → görevli staging kapısı; W4 ff.
        staged_gates = [
            e
            for e in h.events
            if e.event_type == "gate.completed" and e.payload.get("scope") == "staging"
        ]
        assert [e.task_id is None for e in staged_gates] == [False, True]
        assert staged_gates[0].task_id in ("W2", "W3") and staged_gates[0].payload["passed"]
        assert rec["W4"].staged_commit == snap.staging_head == snap.merge_head
        # Onay başına gerçek STAGING ara durumu (çift state_changed).
        w1 = [(p["from"], p["to"]) for p in _transitions(h, "W1")]
        assert w1[-2:] == [("GATE_CHECKING", "STAGING"), ("STAGING", "APPROVED")] or w1[-2:] == [
            ("VERIFYING", "STAGING"),
            ("STAGING", "APPROVED"),
        ]
        await h.orch.resolve(run_id, APPROVE_MERGE)
        await h.orch.wait_for_state(run_id, RunState.COMPLETED)
        await h.orch.join(run_id)
        log = sh_git(h.repo, "log", "--format=%s", "main").splitlines()
        for tid in ("W1", "W2", "W3", "W4"):
            assert sum(1 for m in log if m.startswith(f"aios: {tid}")) == 1
        _assert_clean(h)
    finally:
        h.close()


# --- ESCALATED ata → yalnız alt görevler BLOCKED_UPSTREAM ------------------------------------


def test_failed_root_blocks_only_downstream_then_retry_unblocks(tmp_path: Path) -> None:
    run_async(lambda: _blocked(tmp_path))


async def _blocked(tmp_path: Path) -> None:
    plan = {
        "summary": "W1 düşer",
        "tasks": [
            contract("W1", "src/a.py"),
            contract("W2", "src/b.py", depends_on=["W1"]),
            contract("W3", "src/c.py", depends_on=["W1"]),
            contract("W4", "src/d.py", depends_on=["W2", "W3"]),
            contract("W5", "src/e.py"),
        ],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "W1": ["bilgi eksik", {"src/a.py": NEW_A}],
                "W2": [{"src/b.py": "b = 2\n"}],
                "W3": [{"src/c.py": "c = 3\n"}],
                "W4": [{"src/d.py": "d = 4\n"}],
                "W5": [{"src/e.py": "e = 5\n"}],
            }
        ),
    )
    try:
        run_id = await h.orch.start_run("zincir", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_PLAN)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        rec = {t.task_id: t for t in snap.tasks}
        assert rec["W1"].state is TaskState.ESCALATED
        assert rec["W5"].state is TaskState.APPROVED  # bağımsız dal sürdü
        for tid in ("W2", "W3", "W4"):
            assert rec[tid].state is TaskState.BLOCKED_UPSTREAM, tid
            assert rec[tid].blocked_by == ["W1"], tid  # kök ata (W4 için de W1)
            blocked = [p for p in _transitions(h, tid) if p["to"] == "BLOCKED_UPSTREAM"]
            assert blocked and blocked[0]["from"] == "PENDING"
            assert blocked[0]["blocked_by"] == ["W1"]
        assert snap.escalation_reason is EscalationReason.BLOCKED
        # Engelli görevlerin işçisi hiç çağrılmadı.
        prompts = [c.prompt for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
        assert not any(f"Task {t}:" in p for t in ("W2", "W3", "W4") for p in prompts)

        await h.orch.resolve(run_id, _retry("W1"))
        await _merge_and_finish(h, run_id)
        final = h.orch.snapshot(run_id)
        assert final is not None
        assert all(t.state is TaskState.APPROVED for t in final.tasks)
        assert all(t.blocked_by == [] for t in final.tasks)
        for tid in ("W2", "W3", "W4"):
            unblocked = [
                p
                for p in _transitions(h, tid)
                if p["from"] == "BLOCKED_UPSTREAM" and p["to"] == "PENDING"
            ]
            assert len(unblocked) == 1 and unblocked[0]["blocked_by"] == [], tid
        files = sh_git(h.repo, "ls-tree", "-r", "--name-only", "main").splitlines()
        assert {"src/a.py", "src/b.py", "src/c.py", "src/d.py", "src/e.py"} <= set(files)
        _assert_clean(h)
    finally:
        h.close()


# --- _stage sonuç eşlemeleri ------------------------------------------------------------------


def test_staging_error_escalates_task_infra_and_keeps_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_a: Any, **_kw: Any) -> StagingApplyResult:
        raise StagingError("ebeveyn uyuşmazlığı")

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", broken)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            t1 = snap.tasks[0]
            assert t1.state is TaskState.ESCALATED
            assert t1.escalation_reason is EscalationReason.INFRA
            assert snap.staging_head == snap.base_commit  # doğrulanmamış hiçbir şey inmedi
            esc = [p for p in _transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["from"] == "STAGING" and "ebeveyn" in esc[-1]["summary"]
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            await h.orch.join(run_id)
            _assert_clean(h)  # _staging remove_daemon_owned ile kaldırıldı
        finally:
            h.close()

    run_async(scenario)


def test_conflict_escalates_then_retry_reopens_from_staging_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D9: integration_conflict → RETRY: eski worktree kaldırılır (commit checkpoint ref'inde),
    güncel staging_head'den yeni worktree; eski commit temiz taşınır ve FixPacket'te belirtilir."""
    real = orchestrator_mod.apply_to_staging
    calls: list[str | None] = []

    async def first_conflicts(staging: Any, head: str, base: str, commit: Any) -> Any:
        calls.append(commit)
        if len(calls) == 1:
            await real(staging, head, base, None)
            return StagingApplyResult(status="conflict", head=head, conflict_files=["src/a.py"])
        return await real(staging, head, base, commit)

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", first_conflicts)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}, {"src/b.py": "def b():\n    return 9\n"}]}),
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            t1 = snap.tasks[0]
            assert t1.escalation_reason is EscalationReason.INTEGRATION_CONFLICT
            esc = [p for p in _transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["conflict_files"] == ["src/a.py"]
            old_path, old_commit = t1.worktree_path, calls[0]
            assert old_path and old_commit

            await h.orch.resolve(run_id, _retry("T1"))
            await _merge_and_finish(h, run_id)
            final = h.orch.snapshot(run_id)
            assert final is not None and final.tasks[0].state is TaskState.APPROVED
            reopened = [p for p in _transitions(h, "T1") if p.get("reopened")]
            assert len(reopened) == 1 and reopened[0]["from"] == "ESCALATED"
            worker_calls = [c for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
            assert "korunuyor" in worker_calls[1].prompt  # FixPacket: eski iş taşındı
            # Eski commit (taşındı) + ikinci denemenin işi birlikte indi.
            assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
            assert sh_git(h.repo, "show", "main:src/b.py").endswith("return 9")
            _assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


def test_work_commit_error_escalates_infra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def refuse(*_a: Any, **_kw: Any) -> str | None:
        raise WorkCommitError("HEAD görev dalında değil")

    monkeypatch.setattr(h.wt, "commit_work", refuse)

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            t1 = snap.tasks[0]
            assert t1.state is TaskState.ESCALATED
            assert t1.escalation_reason is EscalationReason.INFRA
            assert snap.escalation_reason is EscalationReason.INFRA
            assert "STAGING" not in [p["to"] for p in _transitions(h, "T1")]
            wt = Path(t1.worktree_path or "")
            assert (wt / "src/a.py").read_text() == NEW_A  # ağaç olduğu gibi
        finally:
            h.close()

    run_async(scenario)


# --- kapının izlenen dosya değişikliği geri alınır (ADR-005 D4) ------------------------------

_TOUCH = (
    "import pathlib\np = pathlib.Path('README.md')\np.write_text(p.read_text() + 'kapı yazdı\\n')\n"
)
_PY = shlex.quote(sys.executable)
TOUCH_GATE = GateSpec(name="lint", command=f"{_PY} -c {shlex.quote(_TOUCH)}")


def test_gate_modifying_tracked_file_is_reverted_and_warned(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
        extra_gates=[TOUCH_GATE],
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            await _merge_and_finish(h, run_id)
            warns = [
                e
                for e in h.events
                if e.event_type == "task.progress" and "gate_modified_tracked" in e.payload
            ]
            # Baseline (görev ağacında) ve görev kapısı ayrı ayrı uyarır; yük ilk 5 yol.
            assert len(warns) == 2 and all(w.task_id == "T1" for w in warns)
            assert all(w.payload["gate_modified_tracked"] == ["README.md"] for w in warns)
            # Commit'lenen içerik kapının girdisidir: README değişikliği inmedi.
            assert sh_git(h.repo, "show", "main:README.md") == "# demo"
            assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
            _assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


def test_gate_snapshot_failure_is_infra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = task_runner_mod.snapshot_tree
    seen: list[Path] = []

    async def flaky(cwd: Path) -> str:
        seen.append(cwd)
        if len(seen) == 2:  # 1: baseline, 2: görev kapısı
            raise TreeSnapshotError("write-tree başarısız")
        return await real(cwd)

    monkeypatch.setattr(task_runner_mod, "snapshot_tree", flaky)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            t1 = snap.tasks[0]
            assert t1.escalation_reason is EscalationReason.INFRA
            esc = [p for p in _transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["from"] == "GATE_CHECKING" and "anlık görüntü" in esc[-1]["summary"]
            assert h.adapters["codex"].calls == []  # kapı sonucu kullanılmadı
        finally:
            h.close()

    run_async(scenario)


# --- slot sınırı (D11) ------------------------------------------------------------------------


def test_max_parallel_one_runs_independent_tasks_serially(tmp_path: Path) -> None:
    plan = {
        "summary": "iki bağımsız",
        "tasks": [contract("T1", "src/a.py"), contract("T2", "src/b.py")],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step({"T1": [{"src/a.py": NEW_A}], "T2": [{"src/b.py": "b = 1\n"}]}),
        worker_delay=0.2,
    )
    h.orch.project = h.orch.project.model_copy(update={"max_parallel_tasks": 1})

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("sıralı", h.repo)
            await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
            await h.orch.resolve(run_id, APPROVE_PLAN)
            await _merge_and_finish(h, run_id)
            assert h.adapters["claude"].max_active == 1
            snap = h.orch.snapshot(run_id)
            assert snap is not None
            rec = {t.task_id: t for t in snap.tasks}
            # T2, T1 indikten sonra başladı → onun staged commit'inden dallandı, ff ile indi.
            assert rec["T2"].base_commit == rec["T1"].staged_commit
            _assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- son kapı kırmızısı (D6) ------------------------------------------------------------------

_STAGING_ONLY_RED = (
    "import os, sys\n"
    "if os.path.basename(os.getcwd()) == '_staging':\n"
    "    print('FAILED tests/test_env.py::test_env - AssertionError: hermetik değil')\n"
    "    sys.exit(1)\n"
)
STAGING_ONLY_RED = GateSpec(name="lint", command=f"{_PY} -c {shlex.quote(_STAGING_ONLY_RED)}")


def test_final_gate_red_escalates_run_and_accepts_only_abort(tmp_path: Path) -> None:
    """Tek görev ff ile iner (staging kapısı yok); hermetik olmayan kapı yalnız staging'de kırmızı
    → son kapı kırmızı: suçlanacak görev yok, koşu ESCALATED(integration_gate_failed); yalnız
    ABORT kabul edilir."""
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
        extra_gates=[STAGING_ONLY_RED],
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            await h.orch.join(run_id)
            assert snap.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
            assert snap.tasks[0].state is TaskState.APPROVED
            final = [e for e in h.events if e.event_type == "gate.completed" and e.task_id is None]
            assert len(final) == 1 and final[0].payload["scope"] == "staging"
            assert final[0].payload["passed"] is False
            with pytest.raises(RunNotResumable):  # görev düzeyi eylem yok
                await h.orch.resolve(run_id, _retry("T1"))
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            done = h.orch.snapshot(run_id)
            assert done is not None and done.state is RunState.ABORTED
            _assert_clean(h)
        finally:
            h.close()

    run_async(scenario)
