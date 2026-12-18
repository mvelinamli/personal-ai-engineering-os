"""Faz 3 kapısı: Mock sürücülerle uçtan uca koşular (gerçek git + gerçek ProviderPool)."""

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.run import (
    EscalationReason,
    ResolveAction,
    ResolveRequest,
    RunState,
    TaskState,
)
from aios_daemon.contracts.workspace import StagingApplyResult
from aios_daemon.core import orchestrator as orchestrator_mod
from aios_daemon.core.reconciler import reconcile_on_startup
from aios_daemon.drivers.mock import MockAdapter, mock_result
from aios_daemon.lab.run_store import RunStore
from aios_daemon.osutil.proc import ProcResult
from aios_daemon.workspace.git import GitError

from .helpers import (
    Harness,
    contract,
    make_harness,
    run_async,
    sh_git,
    triage_result,
    verifier_step,
    worker_step,
)

APPROVE_PLAN = ResolveRequest(action=ResolveAction.APPROVE_PLAN)
APPROVE_MERGE = ResolveRequest(action=ResolveAction.APPROVE_MERGE)
ABORT = ResolveRequest(action=ResolveAction.ABORT)
NEW_A = "def a():\n    return 42\n"


async def _merge_and_finish(h: Harness, run_id: str) -> None:
    await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_MERGE)
    await h.orch.wait_for_state(run_id, RunState.COMPLETED)
    await h.orch.join(run_id)


def _assert_clean(h: Harness) -> None:
    assert sh_git(h.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert sh_git(h.repo, "for-each-ref", "refs/aios/") == ""
    assert sh_git(h.repo, "branch", "--list", "aios/*") == ""


# (a) -------------------------------------------------------------------------------------------


def test_a_fast_path_success_and_merge(tmp_path: Path) -> None:
    run_async(lambda: _fast_path(tmp_path))


async def _fast_path(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        await _merge_and_finish(h, run_id)

        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.state is RunState.COMPLETED
        assert [t.state for t in snap.tasks] == [TaskState.APPROVED]
        assert snap.tasks[0].attempt == 1
        assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
        assert (h.repo / "src/a.py").read_text(
            encoding="utf-8"
        ) == NEW_A  # ff-merge çalışma ağacına da yansır
        # Çapraz aile: işçi anthropic, denetçi openai (codex).
        assert len(h.adapters["codex"].calls) == 1
        assert h.adapters["codex"].calls[0].mode == "read_only"
        roles = sorted(t.role for t in h.lab.fetch(run_id))
        assert roles == ["triage", "verifier", "worker"]
        worker_tel = next(t for t in h.lab.fetch(run_id) if t.role == "worker")
        assert worker_tel.gate_passed is True and worker_tel.lines_added >= 1
        types = h.event_types(run_id)
        assert "run.ready_to_merge" in types and types[-1] == "run.completed"
        seqs = [e.seq_id for e in h.events]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
        stored = h.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.COMPLETED
        _assert_clean(h)
    finally:
        h.close()


# (b) -------------------------------------------------------------------------------------------


def test_b_two_parallel_tasks_plan_integrate_merge(tmp_path: Path) -> None:
    run_async(lambda: _parallel(tmp_path))


async def _parallel(tmp_path: Path) -> None:
    plan = {
        "summary": "iki dosya",
        "tasks": [contract("T1", "src/a.py"), contract("T2", "src/b.py")],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {"T1": [{"src/a.py": NEW_A}], "T2": [{"src/b.py": "def b():\n    return 7\n"}]}
        ),
        worker_delay=0.3,
    )
    try:
        run_id = await h.orch.start_run("a ve b değişsin", h.repo)
        snap = await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        assert snap.plan is not None and [t.task_id for t in snap.plan.tasks] == ["T1", "T2"]
        assert "plan.proposed" in h.event_types(run_id)
        await h.orch.resolve(run_id, APPROVE_PLAN)
        await _merge_and_finish(h, run_id)

        snap = h.orch.snapshot(run_id)
        assert snap is not None
        assert {t.task_id: t.state for t in snap.tasks} == {
            "T1": TaskState.APPROVED,
            "T2": TaskState.APPROVED,
        }
        assert h.adapters["claude"].max_active == 2  # iki işçi gerçekten paralel koştu
        assert sh_git(h.repo, "show", "main:src/b.py").endswith("return 7")
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 42")
        log = sh_git(h.repo, "log", "--format=%s", "main")
        assert "aios: T1" in log and "aios: T2" in log
        integ = [e for e in h.events if e.event_type == "gate.completed" and e.task_id is None]
        assert integ and integ[-1].payload["passed"] is True
        assert integ[-1].payload["scope"] == "staging"  # son kapı (ADR-005 D6)
        # İkinci inen görev cherry-pick edildi → staging kapısı görevin task_id'siyle koştu.
        staged = [
            e
            for e in h.events
            if e.event_type == "gate.completed"
            and e.payload.get("scope") == "staging"
            and e.task_id
        ]
        assert len(staged) == 1 and staged[0].payload["passed"] is True
        assert snap.staging_head == sh_git(h.repo, "rev-parse", "main")
        assert all(t.staged_commit for t in snap.tasks)
        _assert_clean(h)
    finally:
        h.close()


# (c) -------------------------------------------------------------------------------------------


def test_c_verifier_reject_then_fresh_worker_approved(tmp_path: Path) -> None:
    run_async(lambda: _reject_then_approve(tmp_path))


async def _reject_then_approve(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": "def a():\n    return 0\n"}, {"src/a.py": NEW_A}]}),
        verifier=verifier_step({"T1": [False, True]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await _merge_and_finish(h, run_id)

        snap = h.orch.snapshot(run_id)
        assert snap is not None
        rec = snap.tasks[0]
        assert rec.state is TaskState.APPROVED and rec.attempt == 2
        assert len(rec.fingerprints) == 1
        worker_calls = [c for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
        assert len(worker_calls) == 2
        # Ölü İşçi: ikinci işçi yalnızca FixPacket alır (bulgular + özet).
        assert "FIX attempt (2)" in worker_calls[1].prompt
        assert "returns wrong value" in worker_calls[1].prompt
        assert "FIX attempt" not in worker_calls[0].prompt
        # K5: ikinci denetim delta modunda ve kademe düşmez (full).
        vcalls = h.adapters["codex"].calls
        assert len(vcalls) == 2 and "DELTA review" in vcalls[1].prompt
        assert "Full review" in vcalls[1].prompt
        tags = [t.failure_tag for t in h.lab.fetch(run_id) if t.role == "verifier"]
        assert sorted(tags) == ["none", "verifier_reject"]
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 42")
        _assert_clean(h)
    finally:
        h.close()


# (d) -------------------------------------------------------------------------------------------


def test_d_repeated_fingerprint_escalates(tmp_path: Path) -> None:
    run_async(lambda: _repeated(tmp_path))


async def _repeated(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step(
            {
                "T1": [
                    {"src/a.py": "def a():\n    return 1  # BUG v1\n"},
                    {"src/a.py": "def a():\n    return 2  # BUG v2\n"},
                ]
            }
        ),
    )
    try:
        run_id = await h.orch.start_run("a() düzelt", h.repo)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        rec = snap.tasks[0]
        assert rec.state is TaskState.ESCALATED
        assert rec.escalation_reason is EscalationReason.REPEATED_FINGERPRINT
        assert rec.attempt == 2 and len(rec.fingerprints) == 2
        assert rec.fingerprints[0] == rec.fingerprints[1]
        assert snap.escalation_reason is EscalationReason.REPEATED_FINGERPRINT
        assert h.adapters["codex"].calls == []  # kapı kırmızı: denetçiye hiç gidilmedi
        assert "run.escalation_needed" in h.event_types(run_id)
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 1")

        await h.orch.resolve(run_id, ABORT)
        final = h.orch.snapshot(run_id)
        assert final is not None and final.state is RunState.ABORTED
    finally:
        h.close()


# (e) -------------------------------------------------------------------------------------------


def test_e_primary_quota_falls_back(tmp_path: Path) -> None:
    run_async(lambda: _quota(tmp_path))


async def _quota(tmp_path: Path) -> None:
    exhausted = MockAdapter(
        "claude_main",
        "anthropic",
        script=[mock_result("claude_main", error_kind="quota_limit", detail="usage limit")],
    )
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
        worker_chain=("claude_main", "claude"),
        extra={"claude_main": exhausted},
    )
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await _merge_and_finish(h, run_id)

        assert len(exhausted.calls) == 1
        assert h.pool.status()["claude_main"].open
        worker_tel = [t for t in h.lab.fetch(run_id) if t.role == "worker"]
        assert [t.provider for t in worker_tel] == ["claude"]
        assert worker_tel[0].failure_tag == "none"
        assert "quota.circuit_opened" in h.event_types(run_id)
        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.tasks[0].attempt == 1
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 42")
        _assert_clean(h)
    finally:
        h.close()


# (f) -------------------------------------------------------------------------------------------


def test_f_abort_cancels_running_task(tmp_path: Path) -> None:
    run_async(lambda: _abort(tmp_path))


async def _abort(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
        worker_delay=60.0,
    )
    try:
        run_id = await h.orch.start_run("uzun iş", h.repo)
        await h.wait_task(run_id, "T1", TaskState.WORKING)
        started = time.monotonic()
        await h.orch.resolve(run_id, ABORT)
        assert time.monotonic() - started < 5

        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.state is RunState.ABORTED
        assert snap.tasks[0].state is TaskState.INTERRUPTED
        stored = h.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.ABORTED
        assert h.adapters["claude"].active == 0
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 1")
        _assert_clean(h)  # işçi henüz yazmamıştı: worktree temiz, force'suz silindi
    finally:
        h.close()


# (g) -------------------------------------------------------------------------------------------


def test_g_base_moved_before_merge_escalates(tmp_path: Path) -> None:
    run_async(lambda: _base_moved(tmp_path))


async def _base_moved(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        # Kullanıcı koşu sürerken ana dala commit attı.
        (h.repo / "README.md").write_text("# demo\nyeni\n", encoding="utf-8")
        sh_git(h.repo, "commit", "-qam", "user change")
        moved_tip = sh_git(h.repo, "rev-parse", "main")

        await h.orch.resolve(run_id, APPROVE_MERGE)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)

        assert snap.state is RunState.ESCALATED
        assert snap.escalation_reason is EscalationReason.BASE_MOVED
        await h.orch.join(run_id)
        with pytest.raises(ValueError):  # koşu karar beklemiyor: bayat karar reddedilir
            await h.orch.resolve(run_id, APPROVE_MERGE)
        assert h.orch.snapshot(run_id).state is RunState.ESCALATED  # type: ignore[union-attr]
        esc = [e for e in h.events if e.event_type == "run.escalation_needed"]
        assert esc and esc[-1].payload["reason"] == "base_moved"
        assert sh_git(h.repo, "rev-parse", "main") == moved_tip  # otomatik rebase yok
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 1")

        await h.orch.resolve(run_id, ABORT)
        final = h.orch.snapshot(run_id)
        assert final is not None and final.state is RunState.ABORTED
        _assert_clean(h)
    finally:
        h.close()


# (h) -------------------------------------------------------------------------------------------


def test_h_half_run_reconcile_keeps_worktree(tmp_path: Path) -> None:
    run_async(lambda: _half_run(tmp_path))


async def _half_run(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
        worker_delay=60.0,
    )
    try:
        run_id = await h.orch.start_run("uzun iş", h.repo)
        snap = await h.wait_task(run_id, "T1", TaskState.WORKING)
        wt_path = snap.tasks[0].worktree_path
        assert wt_path is not None
        await h.orch.shutdown()  # daemon çöktü / kapandı: durum değiştirilmez

        stored = h.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.FAST_PATH

        # Yeniden açılış: yeni depo bağlantısı + açılış çöp toplayıcı.
        with RunStore(tmp_path / "runs.db") as store2:
            report = await reconcile_on_startup(store2, h.wt)
            assert report.interrupted_runs == [run_id]
            assert report.removed_worktrees == []
            again = store2.load_run(run_id)
            assert again is not None and again.state is RunState.INTERRUPTED
            assert [t.state for t in store2.load_tasks(run_id)] == [TaskState.INTERRUPTED]
        assert Path(wt_path).exists()  # sürdürülebilirlik: worktree korunur
        managed = await h.wt.list_managed()
        # Staging de korunur (koşu INTERRUPTED: yalnız ABORT ile temizlenir).
        assert sorted(w.task_id for w in managed) == ["T1", "_staging"]
        assert next(w.path for w in managed if w.task_id == "T1") == wt_path
        await h.wt.cleanup_run(run_id, managed)  # test temizliği (force yok)
        _assert_clean(h)
    finally:
        h.close()


# Ek senaryolar: plan revizyonu/ret, çakışan görevlerin sıralanması, ESCALATED görevin çözümü ----


def test_plan_revise_then_reject(tmp_path: Path) -> None:
    run_async(lambda: _revise_reject(tmp_path))


async def _revise_reject(tmp_path: Path) -> None:
    plan1 = {"summary": "p1", "tasks": [contract("T1", "src/a.py")]}
    plan2 = {"summary": "p2", "tasks": [contract("T9", "src/b.py")]}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan1, plan2],
        worker=worker_step({}),
    )
    try:
        run_id = await h.orch.start_run("iş", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(
            run_id, ResolveRequest(action=ResolveAction.REVISE_PLAN, feedback="b.py olsun")
        )
        snap = await h.orch.wait_until(
            run_id,
            lambda s: (
                s.state is RunState.AWAITING_PLAN_APPROVAL
                and s.plan is not None
                and s.plan.summary == "p2"
            ),
        )
        planner_calls = [c for c in h.adapters["claude"].calls if c.mode == "read_only"]
        assert len(planner_calls) == 2 and "b.py olsun" in planner_calls[1].prompt
        assert snap.tasks == []
        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.REJECT_PLAN))
        await h.orch.join(run_id)
        final = h.orch.snapshot(run_id)
        assert final is not None and final.state is RunState.ABORTED
        assert [c for c in h.adapters["claude"].calls if c.mode == "workspace_write"] == []
        _assert_clean(h)
    finally:
        h.close()


def test_overlapping_tasks_run_sequentially_and_integrate(tmp_path: Path) -> None:
    run_async(lambda: _overlap(tmp_path))


async def _overlap(tmp_path: Path) -> None:
    plan = {
        "summary": "aynı dosya",
        "tasks": [contract("T1", "src/a.py"), contract("T2", "src/a.py")],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "T1": [{"src/a.py": "def a():\n    return 10\n"}],
                "T2": [{"src/a.py": "def a():\n    return 20\n"}],
            }
        ),
        worker_delay=0.1,
    )
    try:
        run_id = await h.orch.start_run("a iki adımda", h.repo)
        snap = await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        assert snap.plan is not None and snap.plan.tasks[1].depends_on == ["T1"]
        await h.orch.resolve(run_id, APPROVE_PLAN)
        await _merge_and_finish(h, run_id)
        assert h.adapters["claude"].max_active == 1  # Invariant 4: sıralı
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 20")
        _assert_clean(h)
    finally:
        h.close()


def test_escalated_task_retry_resolves(tmp_path: Path) -> None:
    run_async(lambda: _retry_escalated(tmp_path))


async def _retry_escalated(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": ["bilgi eksik", {"src/a.py": NEW_A}]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        assert snap.tasks[0].escalation_reason is EscalationReason.BLOCKED
        assert snap.tasks[0].attempt == 1  # K0: blocked → deneme harcanmadan insana
        retry = ResolveRequest(action=ResolveAction.RETRY_ESCALATED, task_id="T1")
        await h.orch.resolve(run_id, retry)
        with pytest.raises(ValueError):  # aynı karar ikinci kez: reddedilir, koşu bozulmaz
            await h.orch.resolve(run_id, retry)
        await _merge_and_finish(h, run_id)
        final = h.orch.snapshot(run_id)
        assert final is not None and final.tasks[0].state is TaskState.APPROVED
        assert final.tasks[0].attempt == 2
        with pytest.raises(ValueError):  # tamamlanmış koşuya bayat karar
            await h.orch.resolve(run_id, retry)
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 42")
        _assert_clean(h)
    finally:
        h.close()


# Denetim düzeltmeleri (FixPacket) ------------------------------------------------------------


def test_diamond_dependency_integrates_and_merges(tmp_path: Path) -> None:
    run_async(lambda: _diamond(tmp_path))


async def _diamond(tmp_path: Path) -> None:
    plan = {
        "summary": "elmas",
        "tasks": [
            contract("T1", "src/a.py"),
            contract("T2", "src/b.py"),
            contract("T3", "src/c.py", depends_on=["T1", "T2"]),
        ],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "T1": [{"src/a.py": NEW_A}],
                "T2": [{"src/b.py": "def b():\n    return 7\n"}],
                "T3": [{"src/c.py": "def c():\n    return 3\n"}],
            }
        ),
    )
    try:
        run_id = await h.orch.start_run("elmas bağımlılık", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_PLAN)
        await _merge_and_finish(h, run_id)
        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.state is RunState.COMPLETED
        assert {t.task_id: t.state for t in snap.tasks} == dict.fromkeys(
            ["T1", "T2", "T3"], TaskState.APPROVED
        )
        log = sh_git(h.repo, "log", "--format=%s", "main").splitlines()
        assert sum(1 for m in log if m.startswith("aios: T2")) == 1  # yinelenmedi
        assert sh_git(h.repo, "show", "main:src/c.py").endswith("return 3")
        assert sh_git(h.repo, "show", "main:src/b.py").endswith("return 7")
        _assert_clean(h)
    finally:
        h.close()


def test_scope_violation_restored_then_retry_approves(tmp_path: Path) -> None:
    run_async(lambda: _scope_retry(tmp_path))


async def _scope_retry(tmp_path: Path) -> None:
    bad1 = {".env": "SECRET=1\n", "src/a.py": "def a():\n    return 5\n"}
    bad2 = {".env": "SECRET=2\n", "src/a.py": "def a():\n    return 6\n"}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [bad1, bad2, {"src/a.py": NEW_A}]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        rec = snap.tasks[0]
        assert rec.state is TaskState.ESCALATED and rec.attempt == 2
        assert rec.escalation_reason is EscalationReason.REPEATED_FINGERPRINT
        assert snap.escalation_reason is EscalationReason.REPEATED_FINGERPRINT
        wt = Path(rec.worktree_path or "")
        # Eskalasyondan önce son checkpoint'e dönüldü: kapsam dışı/yarım düzenleme kalmadı.
        assert not (wt / ".env").exists()
        assert (wt / "src/a.py").read_text(encoding="utf-8").endswith("return 1\n")
        states = [
            (e.payload["from"], e.payload["to"])
            for e in h.events
            if e.event_type == "task.state_changed"
        ]
        assert ("PRECHECK", "RETRY_CHECK") in states and ("RETRY_CHECK", "WORKING") in states

        await h.orch.resolve(
            run_id, ResolveRequest(action=ResolveAction.RETRY_ESCALATED, task_id="T1")
        )
        await _merge_and_finish(h, run_id)
        final = h.orch.snapshot(run_id)
        assert final is not None and final.tasks[0].state is TaskState.APPROVED
        assert final.tasks[0].attempt == 3
        files = sh_git(h.repo, "ls-tree", "-r", "--name-only", "main").splitlines()
        assert ".env" not in files
        assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 42")
        _assert_clean(h)
    finally:
        h.close()


def test_driver_error_retries_with_fallback_profile(tmp_path: Path) -> None:
    run_async(lambda: _fallback(tmp_path))


async def _fallback(tmp_path: Path) -> None:
    broken = MockAdapter(
        "claude_main",
        "anthropic",
        script=[mock_result("claude_main", error_kind="timeout", detail="zaman aşımı")],
    )
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
        worker_chain=("claude_main", "claude"),
        extra={"claude_main": broken},
    )
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await _merge_and_finish(h, run_id)
        assert len(broken.calls) == 1  # ikinci deneme yedeğe gitti, birincil tekrar denenmedi
        assert not h.pool.status()["claude_main"].open  # timeout devre açmaz: K6 kararı
        worker_tel = sorted(
            (t for t in h.lab.fetch(run_id) if t.role == "worker"), key=lambda t: t.attempt
        )
        assert [t.provider for t in worker_tel] == ["claude_main", "claude"]
        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.tasks[0].attempt == 2
        assert snap.tasks[0].state is TaskState.APPROVED
        working = [
            e.payload
            for e in h.events
            if e.event_type == "task.state_changed" and e.payload["to"] == "WORKING"
        ]
        assert [p["fallback"] for p in working] == [False, True]
        assert ("WORKING", "RETRY_CHECK") in [
            (e.payload["from"], e.payload["to"])
            for e in h.events
            if e.event_type == "task.state_changed"
        ]
        _assert_clean(h)
    finally:
        h.close()


def test_skipped_dependency_skips_dependent(tmp_path: Path) -> None:
    run_async(lambda: _skip_cascade(tmp_path))


async def _skip_cascade(tmp_path: Path) -> None:
    plan = {
        "summary": "zincir",
        "tasks": [
            contract("T1", "src/a.py"),
            contract("T2", "src/c.py", depends_on=["T1"]),
            contract("T3", "src/b.py"),
        ],
    }
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[plan],
        worker=worker_step(
            {
                "T1": ["bilgi eksik"],
                "T2": [{"src/c.py": "def c():\n    return 3\n"}],
                "T3": [{"src/b.py": "def b():\n    return 7\n"}],
            }
        ),
    )
    try:
        run_id = await h.orch.start_run("zincir", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_PLAN)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        states = {t.task_id: t.state for t in snap.tasks}
        # ADR-005 D8: ESCALATED atanın alt görevi açık durumla bekler.
        assert states["T1"] is TaskState.ESCALATED and states["T2"] is TaskState.BLOCKED_UPSTREAM
        assert states["T3"] is TaskState.APPROVED  # bağımsız dal sürdü
        assert next(t for t in snap.tasks if t.task_id == "T2").blocked_by == ["T1"]
        await h.orch.resolve(run_id, ResolveRequest(action=ResolveAction.SKIP_TASK, task_id="T1"))
        await _merge_and_finish(h, run_id)
        final = h.orch.snapshot(run_id)
        assert final is not None
        assert {t.task_id: t.state for t in final.tasks} == {
            "T1": TaskState.SKIPPED,
            "T2": TaskState.SKIPPED,
            "T3": TaskState.APPROVED,
        }
        worker_tids = [c.prompt for c in h.adapters["claude"].calls if c.mode == "workspace_write"]
        assert not any("Task T2:" in p for p in worker_tids)  # bağımlılıksız koşmadı
        files = sh_git(h.repo, "ls-tree", "-r", "--name-only", "main").splitlines()
        assert "src/c.py" not in files
        _assert_clean(h)
    finally:
        h.close()


def test_task_crash_interrupts_siblings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_async(lambda: _crash(tmp_path, monkeypatch))


async def _crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "summary": "iki",
        "tasks": [contract("T1", "src/a.py"), contract("T2", "src/b.py")],
    }
    write = worker_step({"T1": [{"src/a.py": NEW_A}], "T2": [{"src/b.py": "x = 1\n"}]})

    async def worker(req: InvokeRequest) -> dict[str, Any]:
        if "Task T1:" in req.prompt:
            await asyncio.sleep(60)
        return write(req)  # type: ignore[return-value, operator]

    h = make_harness(tmp_path, triage=triage_result(fast=False), planner=[plan], worker=worker)
    real = h.wt.diff_stats

    async def broken(wt: Any, since: str | None = None) -> Any:
        if wt.task_id == "T2":
            raise RuntimeError("disk okunamadı")
        return await real(wt, since)

    monkeypatch.setattr(h.wt, "diff_stats", broken)
    try:
        run_id = await h.orch.start_run("iki", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_PLAN)
        snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED, timeout=10)
        assert snap.escalation_reason is EscalationReason.INFRA
        await h.orch.join(run_id)
        snap = h.orch.snapshot(run_id)
        assert snap is not None
        assert {t.task_id: t.state for t in snap.tasks} == {
            "T1": TaskState.INTERRUPTED,
            "T2": TaskState.INTERRUPTED,
        }
        assert h.adapters["claude"].active == 0  # uyuyan T1 işçisi iptal edildi
        await h.orch.resolve(run_id, ABORT)
    finally:
        h.close()


def test_cleanup_git_error_is_reported_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_async(lambda: _cleanup_error(tmp_path, monkeypatch))


async def _cleanup_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def failing(run_id: str, worktrees: Any, *, force: bool = False) -> None:
        raise GitError(ProcResult(("git", "update-ref"), 1, "", "kilitli", 0))

    monkeypatch.setattr(h.wt, "cleanup_run", failing)
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await _merge_and_finish(h, run_id)
        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.state is RunState.COMPLETED
        warn = [
            e
            for e in h.events
            if e.event_type == "task.progress" and "cleanup error" in str(e.payload)
        ]
        assert warn
    finally:
        h.close()


def test_skipped_empty_event_reaches_on_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_async(lambda: _skipped_empty(tmp_path, monkeypatch))


async def _skipped_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Boş pick meşru yolla (aynı değişikliği taşıyan iki bağımsız görev) planlayıcıda sıralanır;
    # staging sonucu `empty` olarak enjekte edilir (ADR-005 D3: uyarı olayı + APPROVED).
    real_apply = orchestrator_mod.apply_to_staging

    async def fake_apply(staging: Any, head: str, task_base: str, commit: Any) -> Any:
        await real_apply(staging, head, task_base, None)  # temizlik yine yapılır
        return StagingApplyResult(status="empty", head=head)

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", fake_apply)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=[{"summary": "tek görev", "tasks": [contract("W1", "src/a.py")]}],
        worker=worker_step({"W1": [{"src/a.py": NEW_A}]}),
    )
    try:
        run_id = await h.orch.start_run("a değişsin", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        base = sh_git(h.repo, "rev-parse", "main")
        await h.orch.resolve(run_id, APPROVE_PLAN)
        await _merge_and_finish(h, run_id)
        skipped = [e for e in h.events if e.event_type == "integration.skipped_empty"]
        assert len(skipped) == 1 and skipped[0].payload["tasks"] == ["W1"]
        assert skipped[0].task_id == "W1"
        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.tasks[0].state is TaskState.APPROVED
        assert snap.tasks[0].staged_commit is None
        assert sh_git(h.repo, "rev-parse", "main") == base  # staging'e hiçbir şey inmedi
        _assert_clean(h)
    finally:
        h.close()
