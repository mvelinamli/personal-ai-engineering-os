"""Faz 6B D: DAG + staging'in çekirdeğe bağlanması (ADR-005) — uçtan uca bağlama testleri.

Kapsamlı DoD senaryoları (SKIP/RETRY devamları, birlikte-kırmızı sonrası yeniden deneme, ABORT,
restart …) G adımındadır; burada bağlamanın kendisi doğrulanır: elmas başarı, ESCALATED ata →
yalnız alt görevler BLOCKED_UPSTREAM, `_stage` sonuç eşlemeleri, D9 yeniden açılış, kapının izlenen
dosya değişikliğinin geri alınması ve slot sınırı.
"""

import sys
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.errors import RunNotResumable
from aios_daemon.contracts.events import OSEvent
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
from aios_daemon.osutil.proc import ProcResult
from aios_daemon.osutil.winargv import quote_arg
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.integrator import StagingError
from aios_daemon.workspace.worktree import TreeSnapshotError, WorkCommitError

from .helpers import (
    APPROVE_MERGE,
    APPROVE_PLAN,
    assert_clean,
    contract,
    make_harness,
    merge_and_finish,
    retry,
    run_async,
    sh_git,
    transitions,
    triage_result,
    worker_step,
)

NEW_A = "def a():\n    return 42\n"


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
        w1 = [(p["from"], p["to"]) for p in transitions(h, "W1")]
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
        assert_clean(h)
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
            blocked = [p for p in transitions(h, tid) if p["to"] == "BLOCKED_UPSTREAM"]
            assert blocked and blocked[0]["from"] == "PENDING"
            assert blocked[0]["blocked_by"] == ["W1"]
        assert snap.escalation_reason is EscalationReason.BLOCKED
        # Engelli görevlerin işçisi hiç çağrılmadı.
        prompts = [c.prompt for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
        assert not any(f"Task {t}:" in p for t in ("W2", "W3", "W4") for p in prompts)

        await h.orch.resolve(run_id, retry("W1"))
        await merge_and_finish(h, run_id)
        final = h.orch.snapshot(run_id)
        assert final is not None
        assert all(t.state is TaskState.APPROVED for t in final.tasks)
        assert all(t.blocked_by == [] for t in final.tasks)
        for tid in ("W2", "W3", "W4"):
            unblocked = [
                p
                for p in transitions(h, tid)
                if p["from"] == "BLOCKED_UPSTREAM" and p["to"] == "PENDING"
            ]
            assert len(unblocked) == 1 and unblocked[0]["blocked_by"] == [], tid
        files = sh_git(h.repo, "ls-tree", "-r", "--name-only", "main").splitlines()
        assert {"src/a.py", "src/b.py", "src/c.py", "src/d.py", "src/e.py"} <= set(files)
        assert_clean(h)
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
            esc = [p for p in transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["from"] == "STAGING" and "ebeveyn" in esc[-1]["summary"]
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            await h.orch.join(run_id)
            assert_clean(h)  # _staging remove_daemon_owned ile kaldırıldı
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
            esc = [p for p in transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["conflict_files"] == ["src/a.py"]
            old_path, old_commit = t1.worktree_path, calls[0]
            assert old_path and old_commit

            await h.orch.resolve(run_id, retry("T1"))
            await merge_and_finish(h, run_id)
            final = h.orch.snapshot(run_id)
            assert final is not None and final.tasks[0].state is TaskState.APPROVED
            reopened = [p for p in transitions(h, "T1") if p.get("reopened")]
            assert len(reopened) == 1 and reopened[0]["from"] == "ESCALATED"
            worker_calls = [c for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
            assert (
                "is kept in the working tree" in worker_calls[1].prompt
            )  # FixPacket: eski iş taşındı
            # Eski commit (taşındı) + ikinci denemenin işi birlikte indi.
            assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
            assert sh_git(h.repo, "show", "main:src/b.py").endswith("return 9")
            assert_clean(h)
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
            assert "STAGING" not in [p["to"] for p in transitions(h, "T1")]
            wt = Path(t1.worktree_path or "")
            assert (wt / "src/a.py").read_text(encoding="utf-8") == NEW_A  # ağaç olduğu gibi
        finally:
            h.close()

    run_async(scenario)


# --- kapının izlenen dosya değişikliği geri alınır (ADR-005 D4) ------------------------------

_TOUCH = (
    "import pathlib\np = pathlib.Path('README.md')\n"
    "p.write_text(p.read_text(encoding='utf-8') + 'kapı yazdı\\n', encoding='utf-8')\n"
)
_PY = quote_arg(sys.executable)
TOUCH_GATE = GateSpec(name="lint", command=f"{_PY} -c {quote_arg(_TOUCH)}")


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
            await merge_and_finish(h, run_id)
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
            assert_clean(h)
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
            esc = [p for p in transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["from"] == "GATE_CHECKING" and "snapshot" in esc[-1]["summary"]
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
            await merge_and_finish(h, run_id)
            assert h.adapters["claude"].max_active == 1
            snap = h.orch.snapshot(run_id)
            assert snap is not None
            rec = {t.task_id: t for t in snap.tasks}
            # T2, T1 indikten sonra başladı → onun staged commit'inden dallandı, ff ile indi.
            assert rec["T2"].base_commit == rec["T1"].staged_commit
            assert_clean(h)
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
STAGING_ONLY_RED = GateSpec(name="lint", command=f"{_PY} -c {quote_arg(_STAGING_ONLY_RED)}")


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
                await h.orch.resolve(run_id, retry("T1"))
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            done = h.orch.snapshot(run_id)
            assert done is not None and done.state is RunState.ABORTED
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- D denetimi bulguları (G adımı) -----------------------------------------------------------


@pytest.mark.parametrize("fail_at", ["carry_over", "baseline"])
def test_reopen_keeps_pending_carry_when_baseline_or_carry_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at: str
) -> None:
    """MINOR-1 (ADR-005 D9): yeniden açılıştan sonra baseline ya da `carry_over` düşerse görev
    ESCALATED(infra) olur ama eski commit taşınmayı bekler; sonraki RETRY onu yeniden taşır
    (eski iş yalnız checkpoint ref'inde kalıp kaybolmaz)."""
    real_apply = orchestrator_mod.apply_to_staging
    applies: list[str | None] = []

    async def first_conflicts(staging: Any, head: str, base: str, commit: Any) -> Any:
        applies.append(commit)
        if len(applies) == 1:
            return StagingApplyResult(status="conflict", head=head, conflict_files=["src/x.py"])
        return await real_apply(staging, head, base, commit)

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", first_conflicts)
    real_carry = task_runner_mod.carry_over
    carried: list[str] = []

    async def carry(info: Any, commit: str) -> list[str]:
        carried.append(commit)
        if fail_at == "carry_over" and len(carried) == 1:
            raise OSError("taşıma sırasında disk hatası")
        return await real_carry(info, commit)

    monkeypatch.setattr(task_runner_mod, "carry_over", carry)
    real_snap = task_runner_mod.snapshot_tree
    events: list[OSEvent] = []  # `h.events` (harness kurulunca bağlanır)
    snap_failed: list[Path] = []

    async def snap(cwd: Path) -> str:
        # Çağrı sayısına değil koşula bağlı: yeniden açılış (`reopened`) yayınlandıktan sonraki
        # ilk görüntü — yeni ağacın baseline'ı — bir kez düşer.
        reopened = any(
            e.event_type == "task.state_changed" and e.payload.get("reopened") for e in events
        )
        if fail_at == "baseline" and reopened and not snap_failed:
            snap_failed.append(cwd)
            raise TreeSnapshotError("write-tree başarısız")
        return await real_snap(cwd)

    monkeypatch.setattr(task_runner_mod, "snapshot_tree", snap)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}, {"src/b.py": "def b():\n    return 9\n"}]}),
    )
    events = h.events

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap1 = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            assert snap1.tasks[0].escalation_reason is EscalationReason.INTEGRATION_CONFLICT
            old_commit = applies[0]
            assert old_commit is not None

            await h.orch.resolve(run_id, retry("T1"))
            snap2 = await h.orch.wait_until(
                run_id,
                lambda s: (
                    s.state is RunState.ESCALATED
                    and s.tasks[0].escalation_reason is EscalationReason.INFRA
                ),
            )
            assert snap2.tasks[0].state is TaskState.ESCALATED
            esc = [p for p in transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert esc[-1]["from"] == "WORKTREE_READY" and esc[-1]["source"] == "infra"
            assert len([p for p in transitions(h, "T1") if p.get("reopened")]) == 1
            if fail_at == "baseline":  # düşen görüntü yeniden açılan ağacınkiydi
                reopen = next(p for p in transitions(h, "T1") if p.get("reopened"))
                assert [str(p) for p in snap_failed] == [reopen["worktree"]]
            # Eski commit checkpoint ref'inde duruyor; işçi bu arada çağrılmadı.
            assert old_commit in sh_git(h.repo, "for-each-ref", "--format=%(objectname)")
            workers = [c for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
            assert len(workers) == 1

            await h.orch.resolve(run_id, retry("T1"))
            await merge_and_finish(h, run_id)
            # Taşıma yeniden denendi (yeniden açılış bir daha yapılmadı) ve başarılı oldu.
            tries = 2 if fail_at == "carry_over" else 1
            assert carried == [old_commit] * tries
            assert len([p for p in transitions(h, "T1") if p.get("reopened")]) == 1
            workers = [c for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
            assert (
                "is kept in the working tree" in workers[1].prompt
            )  # FixPacket: staging digest'i korundu
            assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A  # eski iş kaybolmadı
            assert sh_git(h.repo, "show", "main:src/b.py").endswith("return 9")
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


@pytest.mark.parametrize("exc_kind", ["git", "os"])
def test_raw_commit_error_escalates_task_infra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc_kind: str
) -> None:
    """MINOR-2 (ADR-005 D3): `commit_work`'ten ham GitError/OSError → görev coroutine'i çökmez;
    görev STAGING'e girmeden ESCALATED(infra), koşu INTERRUPTED olmaz."""
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def broken(*_a: Any, **_kw: Any) -> str | None:
        if exc_kind == "git":
            raise GitError(ProcResult(("git", "commit"), 128, "", "index.lock var", 0))
        raise OSError("disk dolu")

    monkeypatch.setattr(h.wt, "commit_work", broken)

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            t1 = snap.tasks[0]
            assert t1.state is TaskState.ESCALATED
            assert t1.escalation_reason is EscalationReason.INFRA
            stored = h.run_store.load_tasks(run_id)
            assert [t.state for t in stored] == [TaskState.ESCALATED]
            assert "STAGING" not in [p["to"] for p in transitions(h, "T1")]
            esc = [p for p in transitions(h, "T1") if p["to"] == "ESCALATED"]
            assert "could not write task commit" in esc[-1]["summary"]
            assert (Path(t1.worktree_path or "") / "src/a.py").read_text(encoding="utf-8") == NEW_A
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            await h.orch.join(run_id)
        finally:
            h.close()

    run_async(scenario)


def test_half_open_staging_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """NIT-3: staging açılışı yarıda kalırsa (ağaç/dal oluştu, sonra hata) yarım ağaç hemen
    `remove_daemon_owned` ile kaldırılır; koşu ESCALATED(infra)."""
    real_open = orchestrator_mod.open_staging

    async def half_open(mgr: Any, run_id: str, base: str) -> Any:
        await real_open(mgr, run_id, base)
        raise OSError("açılış sonrası hata")

    monkeypatch.setattr(orchestrator_mod, "open_staging", half_open)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            assert snap.escalation_reason is EscalationReason.INFRA
            assert snap.staging_branch is None
            assert sh_git(h.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
            assert sh_git(h.repo, "branch", "--list", "aios/*") == ""
            await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
            await h.orch.join(run_id)
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)
