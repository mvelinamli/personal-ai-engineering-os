"""Koşu orkestratörü: RunState makinesi (ARCHITECTURE.md §5.A, §8b).

INTAKE → TRIAGING → (FAST_PATH | PLANNING → AWAITING_PLAN_APPROVAL → EXECUTING_TASKS)
→ INTEGRATING (sıralı cherry-pick + TAM kapı) → AWAITING_MERGE_APPROVAL → COMPLETED.

Ana ajan "kirli işe" girmez: kod yazma ve denetim `TaskRunner` içindeki taze alt ajanlardadır.
Kullanıcı kararları `resolve()` ile gelir; otomatik rebase yapılmaz (base_moved → insan).
Havuz dışarıdan enjekte edilir; somut sürücü import edilmez.
"""

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import ProjectConfig, RoutingPolicy
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import (
    EscalationReason,
    PlanProposal,
    ResolveAction,
    ResolveRequest,
    RunSnapshot,
    RunState,
    TaskRecord,
    TaskState,
    TriageResult,
)
from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.core.agents import AgentRunner
from aios_daemon.core.gate_runner import BaselineCache, GateBaseline, run_gates
from aios_daemon.core.router import Role, UnknownProfile, select_profile, should_fast_path
from aios_daemon.core.state_machine import (
    can_transition_run,
    is_terminal_run,
    is_terminal_task,
    transition_run,
)
from aios_daemon.core.task_runner import TaskDeps, TaskOutcome, TaskRunner
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.git import GitError, git_out
from aios_daemon.workspace.globs import normalize_pattern
from aios_daemon.workspace.integrator import IntegrationOutcome, integrate, merge_into_base
from aios_daemon.workspace.scope_guard import enforce_disjoint
from aios_daemon.workspace.worktree import WorktreeManager

OSEventSink = Callable[[OSEvent], None]

FAST_PATH_TASK_ID = "T1"
_REPO_SUMMARY_FILES = 200
_TASK_ACTIONS = frozenset(
    {ResolveAction.RETRY_ESCALATED, ResolveAction.SWITCH_PROFILE_RETRY, ResolveAction.SKIP_TASK}
)
# Hangi durumda hangi kullanıcı kararı beklenir (ABORT her durumda geçerlidir).
_ACCEPTS: dict[RunState, frozenset[ResolveAction]] = {
    RunState.AWAITING_PLAN_APPROVAL: frozenset(
        {ResolveAction.APPROVE_PLAN, ResolveAction.REVISE_PLAN, ResolveAction.REJECT_PLAN}
    ),
    RunState.AWAITING_MERGE_APPROVAL: frozenset({ResolveAction.APPROVE_MERGE}),
    RunState.ESCALATED: _TASK_ACTIONS,
}


class PlanError(ValueError):
    """Planlayıcı çıktısı yürütülemez (yinelenen kimlik, bilinmeyen/döngüsel bağımlılık)."""


@dataclass
class _Run:
    snap: RunSnapshot
    repo: Path
    agents: AgentRunner
    decisions: asyncio.Queue[ResolveRequest] = field(default_factory=asyncio.Queue[ResolveRequest])
    changed: asyncio.Event = field(default_factory=asyncio.Event)  # her olayda yenilenir
    runners: dict[str, TaskRunner] = field(default_factory=dict[str, TaskRunner])
    task: asyncio.Task[None] | None = None
    integration: WorktreeInfo | None = None
    merge_head: str | None = None
    aborting: bool = False
    baseline_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Orchestrator:
    def __init__(
        self,
        pool: ProviderPool,
        policy: RoutingPolicy,
        project: ProjectConfig,
        *,
        wt: WorktreeManager,
        run_store: RunStore,
        lab_store: LabStore | None,
        on_event: OSEventSink | None = None,
    ) -> None:
        self.pool = pool
        self.policy = policy
        self.project = project
        self.wt = wt
        self.run_store = run_store
        self.lab_store = lab_store
        self.on_event = on_event
        self.baselines = BaselineCache()
        self._runs: dict[str, _Run] = {}

    # --- genel API ----------------------------------------------------------------------------

    async def start_run(self, request: str, repo: Path) -> str:
        """Koşuyu kaydeder ve arka planda başlatır; `run_id` döner."""
        repo = repo.expanduser().resolve()
        if repo != self.wt.repo:
            raise ValueError(f"repo WorktreeManager ile uyuşmuyor: {repo} != {self.wt.repo}")
        base = await self.wt.resolve_commit(self.project.base_branch)
        run_id = uuid4().hex[:12]
        now = datetime.now(UTC)
        snap = RunSnapshot(
            run_id=run_id,
            state=RunState.INTAKE,
            request=request,
            base_commit=base,
            created_at=now,
            updated_at=now,
        )
        self.run_store.create_run(snap)
        ctx = _Run(snap=snap, repo=repo, agents=self._agents(run_id))
        self._runs[run_id] = ctx
        ctx.task = asyncio.create_task(self._drive(ctx), name=f"aios-run-{run_id}")
        return run_id

    def snapshot(self, run_id: str) -> RunSnapshot | None:
        ctx = self._runs.get(run_id)
        if ctx is not None:
            return ctx.snap.model_copy(deep=True)
        snap = self.run_store.load_run(run_id)
        if snap is not None:
            tasks = self.run_store.load_tasks(run_id)
            if tasks:
                snap.tasks = tasks
        return snap

    async def resolve(self, run_id: str, req: ResolveRequest) -> None:
        """Kullanıcı kararı. Beklenmeyen durumda `ValueError`."""
        ctx = self._runs.get(run_id)
        if ctx is None:
            raise KeyError(run_id)
        state = ctx.snap.state
        if req.action is ResolveAction.ABORT:
            await self._abort(ctx)
            return
        if not ctx.decisions.empty():
            # Önceki karar henüz işlenmedi: aynı/bayat karar koşuyu bozmasın, çağırana dönsün.
            raise ValueError("önceki karar henüz işlenmedi")
        if ctx.task is None or ctx.task.done():
            raise ValueError(f"koşu karar beklemiyor ({state.value})")
        if req.action not in _ACCEPTS.get(state, frozenset()):
            raise ValueError(f"{state.value} durumunda '{req.action.value}' beklenmiyor")
        if req.profile_override is not None and req.profile_override not in self.policy.profiles:
            raise ValueError(f"profil tanımlı değil: {req.profile_override}")
        if req.action in _TASK_ACTIONS:
            runner = ctx.runners.get(req.task_id or "")
            if runner is None or runner.record.state is not TaskState.ESCALATED:
                raise ValueError(f"ESCALATED görev bulunamadı: {req.task_id}")
        await ctx.decisions.put(req)

    async def wait_until(
        self, run_id: str, predicate: Callable[[RunSnapshot], bool], timeout: float = 30.0
    ) -> RunSnapshot:
        """Test/API yardımcısı: koşu görüntüsü koşulu sağlayana dek bekler."""
        ctx = self._runs[run_id]

        async def loop() -> RunSnapshot:
            while not predicate(ctx.snap):
                await ctx.changed.wait()
            return ctx.snap.model_copy(deep=True)

        return await asyncio.wait_for(loop(), timeout)

    async def wait_for_state(
        self, run_id: str, *states: RunState, timeout: float = 30.0
    ) -> RunSnapshot:
        """Koşu verilen durumlardan birine gelene dek; başka terminal durumda RuntimeError."""
        targets = set(states)
        snap = await self.wait_until(
            run_id, lambda s: s.state in targets or is_terminal_run(s.state), timeout
        )
        if snap.state not in targets:
            raise RuntimeError(f"koşu {snap.state.value} durumunda bitti")
        return snap

    async def join(self, run_id: str) -> None:
        ctx = self._runs[run_id]
        if ctx.task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await ctx.task

    async def shutdown(self) -> None:
        """Daemon kapanışı: koşular durum değiştirmeden kesilir (açılışta reconcile eder)."""
        tasks = [c.task for c in self._runs.values() if c.task is not None and not c.task.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- olay / durum -------------------------------------------------------------------------

    def _agents(self, run_id: str) -> AgentRunner:
        def sink(event_type: str, payload: dict[str, Any]) -> None:
            ctx = self._runs.get(run_id)
            if ctx is not None:
                self._emit(ctx, event_type, payload)

        return AgentRunner(
            self.pool,
            self.policy,
            on_event=sink,
            run_id=run_id,
            project_name=self.project.project_name,
            project_lang=self.project.primary_language,
        )

    def _emit(self, ctx: _Run, event_type: str, payload: dict[str, Any]) -> None:
        snap = ctx.snap
        task_id = payload.get("task_id")
        # Doğrulama yazmadan ÖNCE: geçersiz olay run_store'a asla girmez.
        event = OSEvent.model_validate(
            {
                "seq_id": snap.last_seq_id + 1,
                "timestamp": datetime.now(UTC),
                "run_id": snap.run_id,
                "task_id": task_id if isinstance(task_id, str) else None,
                "event_type": event_type,
                "payload": payload,
            }
        )
        seq = self.run_store.append_event(snap.run_id, event_type, payload)
        snap.last_seq_id = seq
        snap.updated_at = datetime.now(UTC)
        self.run_store.save_snapshot(snap)
        ctx.changed.set()
        ctx.changed = asyncio.Event()
        if self.on_event is not None:
            event = event.model_copy(update={"seq_id": seq, "timestamp": snap.updated_at})
            with contextlib.suppress(Exception):
                self.on_event(event)

    async def _set_state(self, ctx: _Run, target: RunState, **extra: Any) -> None:
        source = ctx.snap.state
        ctx.snap.state = transition_run(source, target)
        self._emit(ctx, "run.state_changed", {"from": source.value, "to": target.value, **extra})

    def _sync_task(self, ctx: _Run, record: TaskRecord) -> None:
        tasks = {t.task_id: t for t in ctx.snap.tasks}
        tasks[record.task_id] = record.model_copy(deep=True)
        order = [t.task_id for t in ctx.snap.plan.tasks] if ctx.snap.plan else []
        ctx.snap.tasks = sorted(
            tasks.values(),
            key=lambda t: (order.index(t.task_id) if t.task_id in order else len(order), t.task_id),
        )

    async def _escalate(
        self, ctx: _Run, reason: EscalationReason, detail: str, **extra: Any
    ) -> None:
        ctx.snap.escalation_reason = reason
        await self._set_state(ctx, RunState.ESCALATED, reason=reason.value)
        self._emit(
            ctx,
            "run.escalation_needed",
            {"reason": reason.value, "detail": detail, **extra},
        )

    # --- ana akış -----------------------------------------------------------------------------

    async def _drive(self, ctx: _Run) -> None:
        try:
            await self._flow(ctx)
        except asyncio.CancelledError:
            if not ctx.aborting:
                raise  # daemon kapanışı: durum korunur, açılışta INTERRUPTED olur
            await self._finish_abort(ctx)
        except Exception as exc:  # beklenmeyen altyapı hatası → insan
            if can_transition_run(ctx.snap.state, RunState.ESCALATED):
                await self._escalate(ctx, EscalationReason.INFRA, f"{type(exc).__name__}: {exc}")
            else:
                self._emit(ctx, "run.escalation_needed", {"reason": "infra", "detail": str(exc)})

    async def _flow(self, ctx: _Run) -> None:
        await self._set_state(ctx, RunState.TRIAGING)
        triage = await self._triage(ctx)
        if should_fast_path(triage, self.policy):
            contract = self._fast_path_contract(ctx, triage)
            ctx.snap.plan = PlanProposal(summary="Fast Path: tek görev", tasks=[contract])
            await self._set_state(ctx, RunState.FAST_PATH)
            tasks = [contract]
        else:
            tasks = await self._plan_until_approved(ctx, triage)
            if tasks is None:
                return
            await self._set_state(ctx, RunState.EXECUTING_TASKS)

        outcomes = await self._execute(ctx, tasks)
        if outcomes is None:
            return
        if not await self._integrate(ctx, tasks, outcomes):
            return
        await self._merge_loop(ctx)

    # --- triage / plan ------------------------------------------------------------------------

    async def _triage(self, ctx: _Run) -> TriageResult:
        call = await ctx.agents.triage(
            ctx.snap.request,
            profile=self._role_profile("triage"),
            workdir=ctx.repo,
        )
        self._record(call.telemetry)
        if call.parsed is not None:
            return call.parsed
        # Triage yalnız bir kısayoldur: başarısızsa güvenli taraf (planlama) seçilir.
        return TriageResult(
            category="feature",
            complexity="moderate",
            fast_path_eligible=False,
            estimated_files=0,
            rationale=f"triage başarısız: {call.result.error_kind}"[:400],
        )

    def _role_profile(self, role: Role) -> str:
        try:
            return select_profile(self.policy, "", role)
        except UnknownProfile:
            return str(role)

    def _fast_path_contract(self, ctx: _Run, triage: TriageResult) -> TaskContract:
        try:
            profile = select_profile(self.policy, triage.category, "worker")
        except UnknownProfile:
            profile = "coder_standard"
        return TaskContract(
            task_id=FAST_PATH_TASK_ID,
            title=ctx.snap.request.strip().splitlines()[0][:80] if ctx.snap.request.strip() else "",
            objective=ctx.snap.request,
            context_files=[],
            allowed_paths=["**"],  # korumalı yollar scope_guard'da yine engellenir
            acceptance_criteria=[ctx.snap.request],
            task_category=triage.category,
            assigned_profile=profile,
        )

    async def _repo_summary(self, ctx: _Run) -> str:
        try:
            files = (await git_out(ctx.repo, "ls-files")).splitlines()
        except GitError:
            return ""
        more = len(files) - _REPO_SUMMARY_FILES
        lines = files[:_REPO_SUMMARY_FILES] + ([f"... (+{more} dosya)"] if more > 0 else [])
        return "\n".join(lines)

    def _validate_plan(self, plan: PlanProposal) -> list[TaskContract]:
        ids = [t.task_id for t in plan.tasks]
        if not ids:
            raise PlanError("plan boş")
        if len(set(ids)) != len(ids):
            raise PlanError("yinelenen task_id")
        known = set(ids)
        for t in plan.tasks:
            missing = set(t.depends_on) - known
            if missing or t.task_id in t.depends_on:
                raise PlanError(f"{t.task_id}: geçersiz bağımlılık {sorted(missing)}")
        _topo_order(plan.tasks)  # döngü varsa PlanError
        for t in plan.tasks:  # mutlak / kökten kaçan / boş desenler kapsamı delebilir
            for pat in t.allowed_paths:
                try:
                    normalize_pattern(pat)
                except ValueError as e:
                    raise PlanError(f"{t.task_id}: geçersiz allowed_paths: {e}") from e
        out: list[TaskContract] = []
        for t in plan.tasks:
            if t.assigned_profile not in self.policy.profiles:
                try:
                    name = select_profile(self.policy, t.task_category, "worker")
                except UnknownProfile:
                    name = t.assigned_profile
                t = t.model_copy(update={"assigned_profile": name})
            out.append(t)
        # Invariant 4: yazma alanı çakışan bağımsız görevler sıralı bağımlılığa çevrilir.
        return enforce_disjoint(out)

    async def _plan_until_approved(
        self, ctx: _Run, triage: TriageResult
    ) -> list[TaskContract] | None:
        request = ctx.snap.request
        summary = await self._repo_summary(ctx)
        while True:
            await self._set_state(ctx, RunState.PLANNING)
            call = await ctx.agents.plan(
                request, triage, summary, profile=self._role_profile("planner"), workdir=ctx.repo
            )
            self._record(call.telemetry)
            if call.parsed is None:
                await self._escalate(
                    ctx, EscalationReason.INFRA, f"planlayıcı başarısız: {call.result.error_kind}"
                )
                return None
            try:
                tasks = self._validate_plan(call.parsed)
            except PlanError as exc:
                await self._escalate(ctx, EscalationReason.PLAN_INVALID, f"plan geçersiz: {exc}")
                return None
            ctx.snap.plan = call.parsed.model_copy(update={"tasks": tasks})
            await self._set_state(ctx, RunState.AWAITING_PLAN_APPROVAL)
            self._emit(ctx, "plan.proposed", {"plan": ctx.snap.plan.model_dump(mode="json")})
            decision = await ctx.decisions.get()
            if decision.action is ResolveAction.APPROVE_PLAN:
                if decision.profile_override is not None:
                    tasks = [
                        t.model_copy(update={"assigned_profile": decision.profile_override})
                        if decision.task_id in (None, t.task_id)
                        else t
                        for t in tasks
                    ]
                    ctx.snap.plan = ctx.snap.plan.model_copy(update={"tasks": tasks})
                return tasks
            if decision.action is ResolveAction.REJECT_PLAN:
                await self._set_state(ctx, RunState.ABORTED, reason="plan reddedildi")
                return None
            # REVISE_PLAN: ana ajana geri bildirimle yeniden planlat (Ölü İşçi: taze çağrı).
            request = f"{ctx.snap.request}\n\nRevision feedback:\n{decision.feedback or ''}"

    # --- yürütme ------------------------------------------------------------------------------

    async def _baseline(self, ctx: _Run, workdir: Path) -> GateBaseline:
        async with ctx.baseline_lock:
            return await self.baselines.get_or_compute(
                ctx.snap.base_commit, workdir, self.project.gates
            )

    def _deps(self, ctx: _Run) -> TaskDeps:
        def emit(event_type: str, payload: dict[str, Any]) -> None:
            task_id = payload.get("task_id")
            runner = ctx.runners.get(task_id) if isinstance(task_id, str) else None
            if runner is not None and event_type == "task.state_changed":
                self._sync_task(ctx, runner.record)
            self._emit(ctx, event_type, payload)

        async def baseline(workdir: Path) -> GateBaseline:
            return await self._baseline(ctx, workdir)

        return TaskDeps(
            agents=ctx.agents,
            pool=self.pool,
            policy=self.policy,
            project=self.project,
            wt=self.wt,
            run_store=self.run_store,
            lab_store=self.lab_store,
            baseline=baseline,
            emit=emit,
        )

    async def _execute(self, ctx: _Run, tasks: list[TaskContract]) -> dict[str, TaskOutcome] | None:
        """depends_on sırasına göre paralel; ESCALATED görev → koşu ESCALATED → kullanıcı."""
        deps = self._deps(ctx)
        by_id = {t.task_id: t for t in tasks}
        outcomes: dict[str, TaskOutcome] = {}
        for t in tasks:
            runner = TaskRunner(ctx.snap.run_id, t, deps)
            ctx.runners[t.task_id] = runner
            self._sync_task(ctx, runner.record)
            self.run_store.upsert_task(ctx.snap.run_id, runner.record)
        phase = ctx.snap.state  # FAST_PATH ya da EXECUTING_TASKS
        pending = [t.task_id for t in tasks]
        resumes: dict[str, str | None] = {}  # task_id → profile_override
        running: dict[asyncio.Task[TaskOutcome], str] = {}
        try:
            while True:
                self._skip_orphaned(ctx, by_id, pending, outcomes)
                for tid in list(pending):
                    if self._deps_done(by_id[tid], outcomes):
                        pending.remove(tid)
                        running[asyncio.create_task(self._start(ctx, by_id[tid], outcomes))] = tid
                for tid, override in list(resumes.items()):
                    del resumes[tid]
                    coro = ctx.runners[tid].resume(profile_override=override)
                    running[asyncio.create_task(coro)] = tid
                if running:
                    done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                    for fut in done:
                        tid = running.pop(fut)
                        try:
                            outcomes[tid] = fut.result()
                        except Exception:
                            # Görev coroutine'i çöktü: kalan görevler kesilir, INTERRUPTED olur;
                            # koşu _drive'da INFRA ile ESCALATED olur.
                            await self._interrupt_running(ctx, running)
                            ctx.runners[tid].mark(TaskState.INTERRUPTED)
                            raise
                    continue
                escalated = [
                    tid for tid, o in outcomes.items() if o.record.state is TaskState.ESCALATED
                ]
                if not escalated:
                    break
                # Bekleyen başka iş yok: insan kararı.
                first = outcomes[escalated[0]].record
                await self._escalate(
                    ctx,
                    first.escalation_reason or EscalationReason.INFRA,
                    f"görev {first.task_id} ESCALATED",
                    tasks=escalated,
                )
                decision = await ctx.decisions.get()
                tid = decision.task_id or ""
                while (
                    decision.action not in _TASK_ACTIONS
                    or (r := ctx.runners.get(tid)) is None
                    or r.record.state is not TaskState.ESCALATED
                ):
                    # resolve() doğrular; buraya bayat karar düşerse koşu bozulmaz, yok sayılır.
                    self._emit(
                        ctx,
                        "task.progress",
                        {
                            "kind": "warning",
                            "summary": f"bayat karar yok sayıldı: {decision.action}",
                        },
                    )
                    decision = await ctx.decisions.get()
                    tid = decision.task_id or ""
                if decision.action is ResolveAction.SKIP_TASK:
                    ctx.runners[tid].mark(TaskState.SKIPPED)
                    outcomes[tid] = ctx.runners[tid].outcome()
                else:
                    override = (
                        decision.profile_override
                        if decision.action is ResolveAction.SWITCH_PROFILE_RETRY
                        else None
                    )
                    resumes[tid] = override
                ctx.snap.escalation_reason = None
                await self._set_state(ctx, phase)
        finally:
            for fut in running:
                fut.cancel()
            if running:
                await asyncio.gather(*running, return_exceptions=True)
        if not any(o.record.state is TaskState.APPROVED for o in outcomes.values()):
            await self._escalate(
                ctx, EscalationReason.NO_APPROVED_TASKS, "onaylanan görev yok (hepsi atlandı)"
            )
            return None
        return outcomes

    @staticmethod
    def _skip_orphaned(
        ctx: _Run,
        by_id: dict[str, TaskContract],
        pending: list[str],
        outcomes: dict[str, TaskOutcome],
    ) -> None:
        """Bağımlılığı SKIPPED olan görev bağımlılık kodu olmadan koşamaz: o da SKIPPED olur
        (zincirleme). ESCALATED bağımlılığı olan görev ise insan kararına dek PENDING bekler."""
        changed = True
        while changed:
            changed = False
            for tid in list(pending):
                if any(
                    (o := outcomes.get(d)) is not None and o.record.state is TaskState.SKIPPED
                    for d in by_id[tid].depends_on
                ):
                    pending.remove(tid)
                    runner = ctx.runners[tid]
                    runner.mark(TaskState.SKIPPED)
                    outcomes[tid] = runner.outcome()
                    changed = True

    @staticmethod
    async def _interrupt_running(ctx: _Run, running: dict[asyncio.Task[TaskOutcome], str]) -> None:
        for fut in running:
            fut.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        for tid in running.values():
            ctx.runners[tid].mark(TaskState.INTERRUPTED)
        running.clear()

    @staticmethod
    def _deps_done(task: TaskContract, outcomes: dict[str, TaskOutcome]) -> bool:
        return all(
            d in outcomes and is_terminal_task(outcomes[d].record.state) for d in task.depends_on
        )

    async def _start(
        self, ctx: _Run, task: TaskContract, outcomes: dict[str, TaskOutcome]
    ) -> TaskOutcome:
        """Bağımlı görev, onaylanan bağımlılık dal(lar)ının üstünden açılır (ADR-002 §4)."""
        branches = [
            o.info.branch
            for d in task.depends_on
            if (o := outcomes.get(d)) is not None
            and o.record.state is TaskState.APPROVED
            and o.info is not None
        ]
        base = branches[0] if branches else ctx.snap.base_commit
        return await ctx.runners[task.task_id].run(base, branches[1:])

    # --- entegrasyon / birleştirme ------------------------------------------------------------

    async def _integrate(
        self, ctx: _Run, tasks: list[TaskContract], outcomes: dict[str, TaskOutcome]
    ) -> bool:
        await self._set_state(ctx, RunState.INTEGRATING)
        ordered = [
            info
            for t in _topo_order(tasks)
            if (o := outcomes[t.task_id]).record.state is TaskState.APPROVED
            and (info := o.info) is not None
        ]
        result, integ = await integrate(self.wt, ctx.snap.run_id, ctx.snap.base_commit, ordered)
        ctx.integration = integ
        if isinstance(result, IntegrationOutcome) and result.skipped_empty:
            self._emit(ctx, "integration.skipped_empty", {"tasks": result.skipped_empty})
        if result.status == "conflict":
            await self._escalate(
                ctx,
                EscalationReason.INTEGRATION_CONFLICT,
                f"entegrasyon çakışması: {result.conflict_task}",
                conflict_files=result.conflict_files,
            )
            return False
        # Invariant 5: son birleşik hâl üzerinde TAM kapı (baseline düşülür).
        gate = await run_gates(
            Path(integ.path),
            self.project.gates,
            baseline=await self._baseline(ctx, Path(integ.path)),
        )
        self._emit(
            ctx,
            "gate.completed",
            {
                "scope": "integration",
                "passed": gate.passed,
                "failed_gate": gate.failed_gate,
                "summary": gate.digest.summary if gate.digest else "",
            },
        )
        if not gate.passed:
            reason = (
                EscalationReason.INFRA if gate.infra else EscalationReason.INTEGRATION_GATE_FAILED
            )
            await self._escalate(ctx, reason, f"entegrasyon kapısı kırmızı: {gate.failed_gate}")
            return False
        ctx.merge_head = result.head_commit
        await self._set_state(ctx, RunState.AWAITING_MERGE_APPROVAL)
        minors = [
            {"task_id": tid, **f.model_dump()}
            for tid, o in outcomes.items()
            for f in o.minor_findings
        ]
        self._emit(
            ctx,
            "run.ready_to_merge",
            {
                "head": result.head_commit,
                "applied_tasks": result.applied_tasks,
                "minor_findings": minors,
            },
        )
        return True

    async def _merge_loop(self, ctx: _Run) -> None:
        while True:
            decision = await ctx.decisions.get()
            if decision.action is not ResolveAction.APPROVE_MERGE or ctx.merge_head is None:
                continue
            res = await merge_into_base(
                ctx.repo, self.project.base_branch, ctx.snap.base_commit, ctx.merge_head
            )
            if res.status == "merged":
                await self._set_state(ctx, RunState.COMPLETED, head=res.new_head)
                self._emit(ctx, "run.completed", {"head": res.new_head})
                await self._cleanup(ctx)
                return
            reason = (
                EscalationReason.BASE_MOVED
                if res.status == "base_moved"
                else EscalationReason.WORKTREE_DIRTY
            )
            # Otomatik rebase yok (§8b): AWAITING_MERGE_APPROVAL → ESCALATED, karar kullanıcının.
            await self._escalate(ctx, reason, res.detail)
            return

    # --- iptal / temizlik ---------------------------------------------------------------------

    async def _abort(self, ctx: _Run) -> None:
        if is_terminal_run(ctx.snap.state):
            return
        ctx.aborting = True
        task = ctx.task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        else:
            await self._finish_abort(ctx)

    async def _finish_abort(self, ctx: _Run) -> None:
        for runner in ctx.runners.values():
            if not is_terminal_task(runner.record.state):
                runner.mark(TaskState.INTERRUPTED)
        if not is_terminal_run(ctx.snap.state):
            await self._set_state(ctx, RunState.ABORTED, reason="kullanıcı iptali")
        await self._cleanup(ctx)

    async def _cleanup(self, ctx: _Run) -> None:
        """Worktree + dal + checkpoint ref'leri; `--force` yok: kirli worktree korunur."""
        infos = [r.info for r in ctx.runners.values() if r.info is not None]
        if ctx.integration is not None:
            infos.append(ctx.integration)
        kept: list[str] = []
        for info in infos:
            try:
                await self.wt.remove(info, force=False)
            except GitError:
                kept.append(info.path)
        if kept:
            self._emit(ctx, "task.progress", {"kind": "warning", "kept_worktrees": kept})
            return  # checkpoint ref'leri kurtarma için kalır
        try:
            await self.wt.cleanup_run(ctx.snap.run_id, [])
        except GitError as exc:
            # Temizlik hatası koşu sonucunu değiştirmez; olay olarak raporlanır (force yok).
            self._emit(
                ctx, "task.progress", {"kind": "warning", "summary": f"temizlik hatası: {exc}"}
            )

    def _record(self, tel: ExecutionTelemetry) -> None:
        if self.lab_store is not None:
            self.lab_store.record(tel)


def _topo_order(tasks: list[TaskContract]) -> list[TaskContract]:
    """Plan sırasını koruyan kararlı topolojik sıra; döngüde PlanError."""
    by_id = {t.task_id: t for t in tasks}
    done: set[str] = set()
    out: list[TaskContract] = []
    remaining = list(tasks)
    while remaining:
        ready = [t for t in remaining if set(t.depends_on) <= done]
        if not ready:
            raise PlanError("bağımlılık döngüsü: " + ", ".join(t.task_id for t in remaining))
        for t in ready:
            out.append(by_id[t.task_id])
            done.add(t.task_id)
        remaining = [t for t in remaining if t.task_id not in done]
    return out
