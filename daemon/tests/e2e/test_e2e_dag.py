"""Faz 6B G: tam DAG yürütücüsü + ephemeral staging — DoD uçtan uca senaryoları (ADR-005).

Her senaryo plan onayından birleştirmeye (ya da iptale) kadar koşar ve üç yerden doğrular:
yayınlanan olaylar, runs.db'deki kalıcı durum (`RunStore`) ve git sonucu (hedef dal, staging dalı,
worktree/dal temizliği). Bağlamanın tek tek eşlemeleri `test_e2e_staging_wiring.py`'dedir; burada
tekrarlanmaz.

Belirlenimcilik: sıralamaya bağlı senaryolarda işçi, gerekli olay görülene dek
`Orchestrator.wait_until` ile bekler (zamanlayıcı süresine dayanılmaz).
"""

import asyncio
import itertools
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.run import (
    DependencyEdge,
    EscalationReason,
    ResolveAction,
    ResolveRequest,
    RunSnapshot,
    RunState,
    TaskState,
)
from aios_daemon.contracts.workspace import StagingApplyResult
from aios_daemon.core import orchestrator as orchestrator_mod
from aios_daemon.core.orchestrator import abort_detached
from aios_daemon.core.reconciler import reconcile_on_startup
from aios_daemon.drivers.mock import MockStep
from aios_daemon.lab.run_store import RunStore
from aios_daemon.osutil.winargv import quote_arg

from .helpers import (
    ABORT,
    APPROVE_PLAN,
    Harness,
    WorkerAction,
    assert_clean,
    contract,
    make_harness,
    merge_and_finish,
    retry,
    run_async,
    sh_git,
    skip,
    task_id_of,
    transitions,
    triage_result,
    worker_step,
)

NEW_A = "def a():\n    return 42\n"


# --- yardımcılar --------------------------------------------------------------------------------


class Gate:
    """İşçinin beklediği koşulu `run_id` bilinince değerlendiren paylaşılan tutucu."""

    def __init__(self) -> None:
        self.h: Harness | None = None
        self.run_id = ""

    async def until(self, pred: Callable[[RunSnapshot], bool]) -> None:
        assert self.h is not None and self.run_id
        await self.h.orch.wait_until(self.run_id, pred)

    async def task_state(self, tid: str, *states: TaskState) -> None:
        await self.until(lambda s: any(t.task_id == tid and t.state in states for t in s.tasks))


def gated_worker(
    plan: dict[str, list[WorkerAction]],
    *,
    waits: dict[str, Any] | None = None,
    seen: dict[str, dict[str, str | None]] | None = None,
    watch: tuple[str, ...] = (),
) -> MockStep:
    """`worker_step` + görev başına ilk denemeden önce beklenecek koşul (`waits[tid]`: async
    çağrılabilir) + işçinin açıldığı ağaçta `watch` dosyalarının içeriğini kaydetme (`seen`)."""
    inner = worker_step(plan)
    pending = dict(waits or {})

    async def step(req: InvokeRequest) -> dict[str, Any]:
        tid = task_id_of(req)
        if (wait := pending.pop(tid, None)) is not None:
            await wait()
        if seen is not None and tid not in seen:
            seen[tid] = {
                rel: (req.workdir / rel).read_text(encoding="utf-8")
                if (req.workdir / rel).exists()
                else None
                for rel in watch
            }
        return call_step(inner, req)

    return step


def call_step(step: MockStep, req: InvokeRequest) -> dict[str, Any]:
    """Eşzamanlı `worker_step` adımını çağırır (sonucu sözlüktür)."""
    assert callable(step)
    out = step(req)
    assert isinstance(out, dict)
    return out


def by_id(snap: RunSnapshot) -> dict[str, Any]:
    return {t.task_id: t for t in snap.tasks}


def stored_tasks(h: Harness, run_id: str) -> dict[str, Any]:
    return {t.task_id: t for t in h.run_store.load_tasks(run_id)}


def main_files(h: Harness) -> set[str]:
    return set(sh_git(h.repo, "ls-tree", "-r", "--name-only", "main").splitlines())


def worker_prompts(h: Harness) -> list[str]:
    return [c.prompt for c in h.adapters["claude"].calls if c.mode == "workspace_write"]


def staging_gates(h: Harness, run_id: str) -> list[Any]:
    return [
        e
        for e in h.events
        if e.run_id == run_id
        and e.event_type == "gate.completed"
        and e.payload.get("scope") == "staging"
    ]


async def start_planned(h: Harness, gate: Gate | None) -> str:
    run_id = await h.orch.start_run("dag", h.repo)
    if gate is not None:
        gate.h, gate.run_id = h, run_id
    await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_PLAN)
    return run_id


def _plan(*tasks: dict[str, Any]) -> list[MockStep]:
    return [{"summary": "dag", "tasks": list(tasks)}]


DIAMOND = (
    contract("W1", "src/a.py"),
    contract("W2", "src/b.py", depends_on=["W1"]),
    contract("W3", "src/c.py", depends_on=["W1"]),
    contract("W4", "src/d.py", depends_on=["W2", "W3"]),
)
B_BASE = "def b():\n    return 2\n"  # `make_repo` tabanındaki src/b.py
B2 = "def b():\n    return 7\n"
C3 = "def c():\n    return 3\n"
D4 = "def d():\n    return 4\n"
E5 = "def e():\n    return 5\n"


# --- (a) elmas tam başarı: plan onayı → merge -----------------------------------------------


def test_a_diamond_end_to_end(tmp_path: Path) -> None:
    seen: dict[str, dict[str, str | None]] = {}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*DIAMOND),
        worker=gated_worker(
            {
                "W1": [{"src/a.py": NEW_A}],
                "W2": [{"src/b.py": B2}],
                "W3": [{"src/c.py": C3}],
                "W4": [{"src/d.py": D4}],
            },
            seen=seen,
            watch=("src/a.py", "src/b.py", "src/c.py"),
        ),
    )

    async def scenario() -> None:
        try:
            base = sh_git(h.repo, "rev-parse", "main")
            run_id = await start_planned(h, None)
            await merge_and_finish(h, run_id)
            # Olaylar: plan → yürütme → entegrasyon → onay → tamam.
            types = h.event_types(run_id)
            for ev in ("plan.proposed", "run.ready_to_merge", "run.completed"):
                assert ev in types, ev
            ready = next(e for e in h.events if e.event_type == "run.ready_to_merge")
            assert ready.payload["applied_tasks"] == ["W1", "W2", "W3", "W4"]
            # Ata görülür: W2/W3 W1'in staging commit'ini, W4 W2+W3'ünkini görür.
            assert seen["W2"]["src/a.py"] == NEW_A and seen["W3"]["src/a.py"] == NEW_A
            # W2/W3 aynı staging HEAD'inden (W1'in commit'i) açılır: W3 b.py'nin taban hâlini görür.
            assert seen["W2"]["src/c.py"] is None and seen["W3"]["src/b.py"] == B_BASE
            assert seen["W4"] == {"src/a.py": NEW_A, "src/b.py": B2, "src/c.py": C3}
            # runs.db: koşu COMPLETED, görevler APPROVED + staged_commit; staging_head = merge.
            run = h.run_store.load_run(run_id)
            assert run is not None and run.state is RunState.COMPLETED
            assert run.staging_head == run.merge_head
            rec = stored_tasks(h, run_id)
            assert all(t.state is TaskState.APPROVED and t.staged_commit for t in rec.values())
            assert rec["W1"].base_commit == base
            assert rec["W2"].base_commit == rec["W3"].base_commit == rec["W1"].staged_commit
            # git: hedef dalda tüm değişiklikler; ana dal staging_head'e ff edildi.
            assert sh_git(h.repo, "rev-parse", "main") == run.merge_head
            assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
            for rel, body in (("src/b.py", B2), ("src/c.py", C3), ("src/d.py", D4)):
                assert sh_git(h.repo, "show", f"main:{rel}") + "\n" == body
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (b) W1 düşer → yalnız soy BLOCKED; SKIP W1 → soy SKIPPED, W5 dahil merge -----------------


def test_b_failed_root_blocks_lineage_then_skip_merges_independent(tmp_path: Path) -> None:
    tasks = (*DIAMOND, contract("W5", "src/e.py"))
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*tasks),
        worker=worker_step(
            {
                "W1": ["bilgi eksik"],
                "W2": [{"src/b.py": B2}],
                "W3": [{"src/c.py": C3}],
                "W4": [{"src/d.py": D4}],
                "W5": [{"src/e.py": E5}],
            }
        ),
    )

    async def scenario() -> None:
        try:
            run_id = await start_planned(h, None)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            rec, db = by_id(snap), stored_tasks(h, run_id)
            assert rec["W1"].state is TaskState.ESCALATED
            assert rec["W5"].state is TaskState.APPROVED
            for tid in ("W2", "W3", "W4"):
                assert db[tid].state is TaskState.BLOCKED_UPSTREAM, tid
                assert db[tid].blocked_by == ["W1"], tid
            assert h.run_store.load_run(run_id).staging_head == rec["W5"].staged_commit  # type: ignore[union-attr]

            await h.orch.resolve(run_id, skip("W1"))
            await merge_and_finish(h, run_id)
            db = stored_tasks(h, run_id)
            assert {t: r.state for t, r in db.items()} == {
                "W1": TaskState.SKIPPED,
                "W2": TaskState.SKIPPED,
                "W3": TaskState.SKIPPED,
                "W4": TaskState.SKIPPED,
                "W5": TaskState.APPROVED,
            }
            assert all(r.blocked_by == [] for r in db.values())
            for tid in ("W2", "W3", "W4"):
                assert [(p["from"], p["to"]) for p in transitions(h, tid)][-1] == (
                    "BLOCKED_UPSTREAM",
                    "SKIPPED",
                )
            ready = next(e for e in h.events if e.event_type == "run.ready_to_merge")
            assert ready.payload["applied_tasks"] == ["W5"]
            assert not any(f"Task {t}:" in p for t in ("W2", "W3", "W4") for p in worker_prompts(h))
            files = main_files(h)
            assert "src/e.py" in files and not {"src/c.py", "src/d.py"} & files
            assert sh_git(h.repo, "show", "main:src/a.py").endswith("return 1")
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (c) RETRY devamı: engel yeniden deneme boyunca sürer, APPROVED'da kalkar ----------------


def test_c_retry_keeps_block_until_approved_then_chain_completes(tmp_path: Path) -> None:
    gate = Gate()
    release = asyncio.Event()
    tasks = (
        contract("W1", "src/a.py"),
        contract("W2", "src/b.py", depends_on=["W1"]),
        contract("W3", "src/c.py", depends_on=["W2"]),
    )
    base_worker = worker_step(
        {
            "W1": ["bilgi eksik", {"src/a.py": NEW_A}],
            "W2": [{"src/b.py": B2}],
            "W3": [{"src/c.py": C3}],
        }
    )
    calls = {"W1": 0}

    async def worker(req: InvokeRequest) -> dict[str, Any]:
        tid = task_id_of(req)
        if tid == "W1":
            calls["W1"] += 1
            if calls["W1"] == 2:
                await release.wait()  # yeniden deneme sürerken alt görevlere bakılır
        return call_step(base_worker, req)

    h = make_harness(
        tmp_path, triage=triage_result(fast=False), planner=_plan(*tasks), worker=worker
    )

    async def scenario() -> None:
        try:
            run_id = await start_planned(h, gate)
            await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            db = stored_tasks(h, run_id)
            assert db["W2"].blocked_by == ["W1"] and db["W3"].blocked_by == ["W1"]  # kök ata

            await h.orch.resolve(run_id, retry("W1"))
            await h.wait_task(run_id, "W1", TaskState.WORKING)
            # D8: engelleyici yeniden denenirken soy BLOCKED_UPSTREAM'de kalır (runs.db dahil).
            db = stored_tasks(h, run_id)
            assert db["W2"].state is db["W3"].state is TaskState.BLOCKED_UPSTREAM
            assert h.orch.snapshot(run_id).state is RunState.EXECUTING_TASKS  # type: ignore[union-attr]
            release.set()

            await merge_and_finish(h, run_id)
            db = stored_tasks(h, run_id)
            assert all(r.state is TaskState.APPROVED and r.blocked_by == [] for r in db.values())
            for tid in ("W2", "W3"):
                pairs = [(p["from"], p["to"]) for p in transitions(h, tid)]
                assert pairs.count(("BLOCKED_UPSTREAM", "PENDING")) == 1, tid
            # Zincir sırası: W2 W1'in, W3 W2'nin staging commit'inden açıldı.
            assert db["W2"].base_commit == db["W1"].staged_commit
            assert db["W3"].base_commit == db["W2"].staged_commit
            assert {"src/b.py", "src/c.py"} <= main_files(h)
            assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (d) elmasın ortasında hata: W2 düşer, W3 iner, W4 BLOCKED(W2) ------------------------------


def test_d_mid_diamond_failure_blocks_only_join(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*DIAMOND),
        worker=worker_step(
            {
                "W1": [{"src/a.py": NEW_A}],
                "W2": ["bilgi eksik"],
                "W3": [{"src/c.py": C3}],
                "W4": [{"src/d.py": D4}],
            }
        ),
    )

    async def scenario() -> None:
        try:
            run_id = await start_planned(h, None)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            assert snap.escalation_reason is EscalationReason.BLOCKED
            db = stored_tasks(h, run_id)
            assert db["W1"].state is TaskState.APPROVED
            assert db["W2"].state is TaskState.ESCALATED
            assert db["W3"].state is TaskState.APPROVED  # kardeş dal sürdü ve indi
            assert db["W4"].state is TaskState.BLOCKED_UPSTREAM
            assert db["W4"].blocked_by == ["W2"]
            blocked = [p for p in transitions(h, "W4") if p["to"] == "BLOCKED_UPSTREAM"]
            assert blocked[0]["blocked_by"] == ["W2"]
            run = h.run_store.load_run(run_id)
            assert run is not None and run.staging_head == db["W3"].staged_commit
            assert run.staging_branch == f"aios/{run_id}/_staging"
            assert sh_git(h.repo, "rev-parse", f"aios/{run_id}/_staging") == run.staging_head

            await h.orch.resolve(run_id, skip("W2"))
            await merge_and_finish(h, run_id)
            db = stored_tasks(h, run_id)
            assert db["W4"].state is TaskState.SKIPPED
            files = main_files(h)
            assert "src/c.py" in files and "src/d.py" not in files
            assert sh_git(h.repo, "show", "main:src/b.py").endswith("return 2")
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (e) birlikte-kırmızı staging kapısı → ESCALATED; RETRY D9 ile staging_head'den -------------

_COMBO = (
    "import pathlib, sys\n"
    "b, c = pathlib.Path('src/b.py'), pathlib.Path('src/c.py')\n"
    "if b.exists() and c.exists() and 'FLAG_B' in b.read_text() and 'FLAG_C' in c.read_text():\n"
    "    print('FAILED tests/test_combo.py::test_combo - AssertionError: birlikte kırmızı')\n"
    "    sys.exit(1)\n"
)
_PY = quote_arg(sys.executable)
COMBO_GATE = GateSpec(name="build", command=f"{_PY} -c {quote_arg(_COMBO)}")


def test_e_combined_red_staging_gate_then_retry_reopens_from_staging_head(tmp_path: Path) -> None:
    gate = Gate()
    tasks = (contract("W2", "src/b.py"), contract("W3", "src/c.py"))
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*tasks),
        worker=gated_worker(
            {
                "W2": [{"src/b.py": "FLAG_B = True\n"}],
                "W3": [{"src/c.py": "FLAG_C = True\n"}, {"src/c.py": "C_FIXED = 0\n"}],
            },
            # W3, W2 staging'e indikten sonra biter → W3 `picked` + staging kapısı.
            waits={"W3": lambda: gate.task_state("W2", TaskState.APPROVED)},
        ),
        extra_gates=[COMBO_GATE],
    )

    async def scenario() -> None:
        try:
            base = sh_git(h.repo, "rev-parse", "main")
            run_id = await start_planned(h, gate)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            assert snap.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
            db = stored_tasks(h, run_id)
            w2_staged = db["W2"].staged_commit
            assert db["W2"].state is TaskState.APPROVED and w2_staged
            assert db["W3"].state is TaskState.ESCALATED
            assert db["W3"].escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
            assert db["W3"].base_commit == base  # W2 inmeden açıldı
            # Kapı yalnız staging'de (birleşik hâl) kırmızı: görev kapıları yeşildi.
            task_gates = [
                e for e in h.events if e.event_type == "gate.completed" and "scope" not in e.payload
            ]
            assert task_gates and all(e.payload["passed"] for e in task_gates)
            sg = staging_gates(h, run_id)
            assert [(e.task_id, e.payload["passed"]) for e in sg] == [("W3", False)]
            # staging_head ne geri sarıldı ne ilerledi; staging dalı da ona geri alındı.
            run = h.run_store.load_run(run_id)
            assert run is not None and run.staging_head == w2_staged
            assert sh_git(h.repo, "rev-parse", f"aios/{run_id}/_staging") == w2_staged

            await h.orch.resolve(run_id, retry("W3"))
            await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
            db = stored_tasks(h, run_id)
            reopened = [p for p in transitions(h, "W3") if p.get("reopened")]
            assert len(reopened) == 1 and reopened[0]["base_commit"] == w2_staged  # D9
            assert db["W3"].base_commit == w2_staged and db["W3"].state is TaskState.APPROVED
            count = sh_git(h.repo, "rev-list", "--count", f"{w2_staged}..{db['W3'].branch}")
            assert count == "1"  # görev dalında yalnız kendi tek commit'i
            await merge_and_finish(h, run_id)
            assert (
                "is kept in the working tree" in worker_prompts(h)[-1]
            )  # FixPacket staging digest'iyle
            # İkinci deneme ff ile indi: yeni staging kapısı yok, yalnız son kapı (task_id'siz).
            assert [(e.task_id, e.payload["passed"]) for e in staging_gates(h, run_id)] == [
                ("W3", False),
                (None, True),
            ]
            assert sh_git(h.repo, "show", "main:src/b.py") == "FLAG_B = True"
            assert sh_git(h.repo, "show", "main:src/c.py") == "C_FIXED = 0"
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (f) çoklu engelleyici: blocked_by değişimi from == to olayı --------------------------------


def test_f_multiple_blockers_update_blocked_by(tmp_path: Path) -> None:
    gate = Gate()
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*DIAMOND),
        worker=gated_worker(
            {
                "W1": [{"src/a.py": NEW_A}],
                "W2": ["bilgi eksik", {"src/b.py": B2}],
                "W3": ["bilgi eksik"],
                "W4": [{"src/d.py": D4}],
            },
            waits={"W3": lambda: gate.task_state("W2", TaskState.ESCALATED)},
        ),
    )

    def blocked_events() -> list[tuple[str, str, list[str]]]:
        return [
            (p["from"], p["to"], p["blocked_by"])
            for p in transitions(h, "W4")
            if p["to"] == "BLOCKED_UPSTREAM"
        ]

    async def scenario() -> None:
        try:
            run_id = await start_planned(h, gate)
            await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            assert stored_tasks(h, run_id)["W4"].blocked_by == ["W2", "W3"]
            assert blocked_events() == [
                ("PENDING", "BLOCKED_UPSTREAM", ["W2"]),
                ("BLOCKED_UPSTREAM", "BLOCKED_UPSTREAM", ["W2", "W3"]),
            ]
            esc = [e for e in h.events if e.event_type == "run.escalation_needed"]
            assert esc[-1].payload["tasks"] == ["W2", "W3"]

            # W2 yeniden denenip inince listeden düşer; W3 kaldıkça W4 engelli kalır.
            await h.orch.resolve(run_id, retry("W2"))
            await h.orch.wait_until(
                run_id,
                lambda s: (
                    s.state is RunState.ESCALATED and by_id(s)["W2"].state is TaskState.APPROVED
                ),
            )
            assert blocked_events()[-1] == ("BLOCKED_UPSTREAM", "BLOCKED_UPSTREAM", ["W3"])
            db = stored_tasks(h, run_id)
            assert db["W4"].state is TaskState.BLOCKED_UPSTREAM and db["W4"].blocked_by == ["W3"]

            await h.orch.resolve(run_id, skip("W3"))
            await merge_and_finish(h, run_id)
            db = stored_tasks(h, run_id)
            assert db["W4"].state is TaskState.SKIPPED and db["W3"].state is TaskState.SKIPPED
            files = main_files(h)
            assert "src/d.py" not in files and "src/c.py" not in files
            assert sh_git(h.repo, "show", "main:src/b.py") + "\n" == B2
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (g) otomatik kenar: kesişen allowed_paths → görünür kenar + sıralı yürütme ----------------


def test_g_overlapping_paths_get_visible_auto_edge_and_run_sequentially(tmp_path: Path) -> None:
    t1 = contract("T1", "src/a.py")
    t2 = {**contract("T2", "src/b.py"), "allowed_paths": ["src/*.py"]}
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(t1, t2),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}], "T2": [{"src/b.py": B2}]}),
        worker_delay=0.1,
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("örtüşen", h.repo)
            snap = await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
            assert len(snap.auto_edges) == 1
            edge = snap.auto_edges[0]
            assert (edge.from_task, edge.to_task) == ("T1", "T2") and edge.patterns
            proposed = next(e for e in h.events if e.event_type == "plan.proposed")
            assert [DependencyEdge(**d) for d in proposed.payload["auto_edges"]] == [edge]
            assert snap.plan is not None and snap.plan.tasks[1].depends_on == ["T1"]
            stored = h.run_store.load_run(run_id)
            assert stored is not None and stored.auto_edges == [edge]

            await h.orch.resolve(run_id, APPROVE_PLAN)
            await merge_and_finish(h, run_id)
            assert h.adapters["claude"].max_active == 1  # sıralı
            db = stored_tasks(h, run_id)
            assert db["T2"].base_commit == db["T1"].staged_commit
            started = [
                e.task_id
                for e in h.events
                if e.event_type == "task.state_changed" and e.payload["to"] == "WORKTREE_READY"
            ]
            assert started == ["T1", "T2"]
            t1_approved = next(
                i
                for i, e in enumerate(h.events)
                if e.task_id == "T1"
                and e.event_type == "task.state_changed"
                and e.payload["to"] == "APPROVED"
            )
            t2_ready = next(
                i
                for i, e in enumerate(h.events)
                if e.task_id == "T2"
                and e.event_type == "task.state_changed"
                and e.payload["to"] == "WORKTREE_READY"
            )
            assert t1_approved < t2_ready
            assert {"src/a.py", "src/b.py"} <= main_files(h)
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (h) ABORT koşu ortasında: staging + görev ağaçları temizlenir, hedef dal değişmez --------


def test_h_abort_mid_run_removes_staging_and_keeps_target(tmp_path: Path) -> None:
    gate = Gate()
    tasks = (contract("W1", "src/a.py"), contract("W2", "src/b.py", depends_on=["W1"]))
    never = asyncio.Event()

    async def hang() -> None:
        await never.wait()

    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*tasks),
        worker=gated_worker(
            {"W1": [{"src/a.py": NEW_A}], "W2": [{"src/b.py": B2}]}, waits={"W2": hang}
        ),
    )

    async def scenario() -> None:
        try:
            base = sh_git(h.repo, "rev-parse", "main")
            run_id = await start_planned(h, gate)
            await h.wait_task(run_id, "W2", TaskState.WORKING)
            run = h.run_store.load_run(run_id)
            assert run is not None and run.staging_head != base  # W1 staging'e indi
            assert sh_git(h.repo, "branch", "--list", f"aios/{run_id}/_staging")

            await h.orch.resolve(run_id, ABORT)
            await h.orch.join(run_id)
            run = h.run_store.load_run(run_id)
            assert run is not None and run.state is RunState.ABORTED
            db = stored_tasks(h, run_id)
            assert db["W1"].state is TaskState.APPROVED
            assert db["W2"].state is TaskState.INTERRUPTED
            # Son olay koşunun ABORTED geçişi; temizlik uyarısı (`task.progress`) yok.
            last = [e for e in h.events if e.run_id == run_id][-1]
            assert (last.event_type, last.task_id) == ("run.state_changed", None)
            assert last.payload == {
                "from": "EXECUTING_TASKS",
                "to": "ABORTED",
                "reason": "aborted by user",
            }
            assert sh_git(h.repo, "rev-parse", "main") == base  # hedef dal değişmedi
            assert not (h.wt.root / run_id).exists()
            assert_clean(h)  # _staging, görev ağaçları, aios/<run>/* dalları, ckpt ref'leri
        finally:
            h.close()

    run_async(scenario)


# --- (i) yeniden başlatma: STAGING'deki görev INTERRUPTED; sahipsiz _staging GC ---------------


def test_i_restart_interrupts_staging_task_and_collects_orphan_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hang = asyncio.Event()

    async def stuck_apply(*_a: Any, **_kw: Any) -> StagingApplyResult:
        await hang.wait()  # daemon STAGING'deyken kapanır
        raise AssertionError("erişilmez")

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", stuck_apply)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def scenario() -> None:
        try:
            base = sh_git(h.repo, "rev-parse", "main")
            run_id = await h.orch.start_run("a() 42", h.repo)
            await h.wait_task(run_id, "T1", TaskState.STAGING)
            await h.orch.shutdown()  # çökme/kapanış: durum değiştirilmez
            assert [t.state for t in h.run_store.load_tasks(run_id)] == [TaskState.STAGING]

            with RunStore(tmp_path / "runs.db") as store2:
                report = await reconcile_on_startup(store2, h.wt)
                assert report.interrupted_runs == [run_id]
                assert report.removed_worktrees == []  # koşu terminal değil: staging korunur
                again = store2.load_run(run_id)
                assert again is not None and again.state is RunState.INTERRUPTED
                assert [t.state for t in store2.load_tasks(run_id)] == [TaskState.INTERRUPTED]
                managed = sorted(w.task_id for w in await h.wt.list_managed())
                assert managed == ["T1", "_staging"]

                # Proje kaydı yokken iptal: durum ABORTED, ağaçlar kalır → sahipsiz.
                aborted = await abort_detached(store2, None, run_id)
                assert aborted.state is RunState.ABORTED
                # Daemon'a ait staging kirli olsa da (D10) GC onu --force ile kaldırır.
                staging = h.wt.root / run_id / "_staging"
                (staging / "kirli.txt").write_text("x\n", encoding="utf-8")
                report2 = await reconcile_on_startup(store2, h.wt)
                assert str(staging) in report2.removed_worktrees
                assert report2.skipped_dirty == []
            assert await h.wt.list_managed() == []
            assert sh_git(h.repo, "branch", "--list", "aios/*") == ""
            assert sh_git(h.repo, "rev-parse", "main") == base
            await h.wt.cleanup_run(run_id, [])  # GC ckpt ref'lerine dokunmaz (bugün de)
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


def test_i_abort_detached_after_restart_removes_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Yeniden başlatma sonrası INTERRUPTED koşu (bu süreçte yok) `abort_detached` ile iptal:
    kirli `_staging` `remove_daemon_owned` ile, temiz görev ağacı force'suz kaldırılır."""
    hang = asyncio.Event()

    async def stuck_apply(*_a: Any, **_kw: Any) -> StagingApplyResult:
        await hang.wait()
        raise AssertionError("erişilmez")

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", stuck_apply)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def scenario() -> None:
        try:
            run_id = await h.orch.start_run("a() 42", h.repo)
            await h.wait_task(run_id, "T1", TaskState.STAGING)
            await h.orch.shutdown()
            with RunStore(tmp_path / "runs.db") as store2:
                await reconcile_on_startup(store2, h.wt)
                (h.wt.root / run_id / "_staging" / "kirli.txt").write_text("x\n", encoding="utf-8")
                events: list[Any] = []
                snap = await abort_detached(store2, h.wt, run_id, on_event=events.append)
                assert snap.state is RunState.ABORTED
                assert [t.state for t in store2.load_tasks(run_id)] == [TaskState.INTERRUPTED]
                assert not [e for e in events if e.event_type == "task.progress"]  # uyarı yok
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (j) slot sınırı: max_parallel=1 elmas; max_parallel=2 en çok 2 aktif ---------------------


def _max_active_from_events(h: Harness, run_id: str) -> int:
    """`task.state_changed` akışından aynı anda aktif (worktree açık → terminal/engelli) görev."""
    inactive = {"APPROVED", "SKIPPED", "ESCALATED", "BLOCKED_UPSTREAM", "INTERRUPTED", "PENDING"}
    active: set[str] = set()
    peak = 0
    for e in h.events:
        if e.run_id != run_id or e.event_type != "task.state_changed" or e.task_id is None:
            continue
        if e.payload["to"] in inactive:
            active.discard(e.task_id)
        else:
            active.add(e.task_id)
        peak = max(peak, len(active))
    return peak


def test_j_max_parallel_one_diamond_is_serial(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*DIAMOND),
        worker=worker_step(
            {
                "W1": [{"src/a.py": NEW_A}],
                "W2": [{"src/b.py": B2}],
                "W3": [{"src/c.py": C3}],
                "W4": [{"src/d.py": D4}],
            }
        ),
        worker_delay=0.1,
    )
    h.orch.project = h.orch.project.model_copy(update={"max_parallel_tasks": 1})

    async def scenario() -> None:
        try:
            run_id = await start_planned(h, None)
            await merge_and_finish(h, run_id)
            assert h.adapters["claude"].max_active == 1
            assert _max_active_from_events(h, run_id) == 1
            db = stored_tasks(h, run_id)
            order = [
                e.task_id or ""
                for e in h.events
                if e.event_type == "task.state_changed" and e.payload["to"] == "WORKTREE_READY"
            ]
            assert order == ["W1", "W2", "W3", "W4"]  # kararlı topolojik sıra
            # Seri: her görev bir öncekinin indiği commit'ten açıldı → hepsi ff, staging kapısı yok.
            for prev, cur in itertools.pairwise(order):
                assert db[cur].base_commit == db[prev].staged_commit, cur
            assert [e.task_id for e in staging_gates(h, run_id)] == [None]  # yalnız son kapı
            assert {"src/b.py", "src/c.py", "src/d.py"} <= main_files(h)
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


def test_j_max_parallel_two_caps_active_tasks(tmp_path: Path) -> None:
    files = {"T1": "src/a.py", "T2": "src/b.py", "T3": "src/c.py", "T4": "src/d.py"}
    tasks = [contract(t, p) for t, p in files.items()]
    arrived: list[str] = []
    cond = asyncio.Condition()

    async def pair_up() -> None:
        # Süreye değil olaya bağlı bariyer: işçi çağrısına giren her görev, kendi çiftinin diğer
        # üyesi de çağrıya girene dek bekler (T-i ve T-(i+1); 1.–2. ve 3.–4. varış). Böylece en
        # az bir anda 2 işçi kesin olarak eşzamanlı aktiftir. Zaman aşımı yalnız kilitlenmeye
        # karşı emniyettir (ör. sınır 1'e düşerse bariyer hiç dolmaz → test düşer, asılı kalmaz).
        async with cond:
            arrived.append("x")
            need = (len(arrived) + 1) // 2 * 2
            cond.notify_all()
            await asyncio.wait_for(cond.wait_for(lambda: len(arrived) >= need), timeout=30)

    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*tasks),
        worker=gated_worker(
            {t: [{p: f"{t.lower()} = 1\n"}] for t, p in files.items()},
            waits=dict.fromkeys(files, pair_up),
        ),
    )
    h.orch.project = h.orch.project.model_copy(update={"max_parallel_tasks": 2})

    async def scenario() -> None:
        try:
            run_id = await start_planned(h, None)
            await merge_and_finish(h, run_id)
            # Sınır aşılmadı ve (bekleme sayesinde kesin olarak) en az bir anda 2 görev aktifti.
            assert h.adapters["claude"].max_active == 2  # paralel ama sınırlı
            assert _max_active_from_events(h, run_id) == 2
            db = stored_tasks(h, run_id)
            assert all(r.state is TaskState.APPROVED for r in db.values())
            assert set(files.values()) <= main_files(h)
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)


# --- (k) SWITCH_PROFILE_RETRY ile D9 yeniden açılış ---------------------------------------------


def test_k_switch_profile_retry_reopens_from_current_staging_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = orchestrator_mod.apply_to_staging
    conflicted: list[str] = []

    async def first_pick_conflicts(staging: Any, head: str, base: str, commit: Any) -> Any:
        if head != base and not conflicted:  # ilk `picked` uygulaması (T2) çakışır
            conflicted.append(commit)
            return StagingApplyResult(status="conflict", head=head, conflict_files=["src/b.py"])
        return await real(staging, head, base, commit)

    monkeypatch.setattr(orchestrator_mod, "apply_to_staging", first_pick_conflicts)
    gate = Gate()
    tasks = (
        contract("T1", "src/a.py"),
        {**contract("T2", "src/b.py"), "allowed_paths": ["src/b.py", "src/c.py"]},
    )
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=False),
        planner=_plan(*tasks),
        worker=gated_worker(
            {
                "T1": [{"src/a.py": NEW_A}],
                "T2": [{"src/b.py": B2}, {"src/c.py": C3}],
            },
            waits={"T2": lambda: gate.task_state("T1", TaskState.APPROVED)},
        ),
    )

    async def scenario() -> None:
        try:
            base = sh_git(h.repo, "rev-parse", "main")
            run_id = await start_planned(h, gate)
            snap = await h.orch.wait_for_state(run_id, RunState.ESCALATED)
            assert snap.escalation_reason is EscalationReason.INTEGRATION_CONFLICT
            db = stored_tasks(h, run_id)
            t1_staged = db["T1"].staged_commit
            assert db["T2"].base_commit == base and t1_staged and t1_staged != base

            await h.orch.resolve(
                run_id,
                ResolveRequest(
                    action=ResolveAction.SWITCH_PROFILE_RETRY,
                    task_id="T2",
                    profile_override="coder_light",
                ),
            )
            await merge_and_finish(h, run_id)
            db = stored_tasks(h, run_id)
            t2 = transitions(h, "T2")
            reopened = [p for p in t2 if p.get("reopened")]
            assert len(reopened) == 1 and reopened[0]["base_commit"] == t1_staged
            working = [p for p in t2 if p["to"] == "WORKING"]
            assert working[0]["profile"] == "coder_standard"
            assert working[-1]["profile"] == "coder_light"
            assert db["T2"].base_commit == t1_staged and db["T2"].state is TaskState.APPROVED
            assert "is kept in the working tree" in worker_prompts(h)[-1]
            # Eski iş (b.py) taşındı + yeni deneme (c.py); ikisi de hedef dalda.
            assert sh_git(h.repo, "show", "main:src/b.py") + "\n" == B2
            assert sh_git(h.repo, "show", "main:src/c.py") + "\n" == C3
            assert_clean(h)
        finally:
            h.close()

    run_async(scenario)
