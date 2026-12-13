"""Koşu orkestratörü: RunState makinesi (ARCHITECTURE.md §5.A, §8b).

INTAKE → TRIAGING → (FAST_PATH | PLANNING → AWAITING_PLAN_APPROVAL → EXECUTING_TASKS)
→ INTEGRATING (sıralı cherry-pick + TAM kapı) → AWAITING_MERGE_APPROVAL → COMPLETED.

Ana ajan "kirli işe" girmez: kod yazma ve denetim `TaskRunner` içindeki taze alt ajanlardadır.
Kullanıcı kararları `resolve()` ile gelir; otomatik rebase yapılmaz (base_moved → insan).
Havuz dışarıdan enjekte edilir; somut sürücü import edilmez.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import ProjectConfig, RoutingPolicy
from aios_daemon.contracts.errors import (
    BaseBranchNotFound,
    DecisionRejected,
    RunNotFound,
    RunNotResumable,
)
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
from aios_daemon.contracts.workspace import MergeResult, WorktreeInfo
from aios_daemon.core.agents import AgentRunner
from aios_daemon.core.gate_runner import BaselineCache, GateBaseline, run_gates
from aios_daemon.core.router import Role, UnknownProfile, select_profile, should_fast_path
from aios_daemon.core.state_machine import (
    can_transition_run,
    can_transition_task,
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
from aios_daemon.workspace.worktree import (
    BASELINE_TASK_ID,
    RESERVED_TASK_PREFIX,
    WorktreeManager,
)

OSEventSink = Callable[[OSEvent], None]

logger = logging.getLogger(__name__)

FAST_PATH_TASK_ID = "T1"
_REPO_SUMMARY_FILES = 200
# Kapanışta yürüyen birleştirmenin bitmesi için en çok bu kadar beklenir (index.lock kalmasın).
MERGE_GRACE_S = 30.0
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
    merging: bool = False  # APPROVE_MERGE kabul edildi, birleştirme sonuçlanmadı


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
        branch = self.project.base_branch
        try:
            base = await self.wt.resolve_commit(f"refs/heads/{branch}")
        except GitError as exc:
            # Birleştirme yalnız yerel dala yapılır (merge_into_base): yoksa koşu başlamaz.
            raise BaseBranchNotFound(f"base dal repoda bulunamadı: {branch}") from exc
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

    def has_run(self, run_id: str) -> bool:
        """Koşu bu süreçte (bellekte) mi? Değilse yalnız `abort_detached` ile iptal edilir."""
        return run_id in self._runs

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
        """Kullanıcı kararı.

        Bellekte olmayan koşu → `RunNotFound` (çağıran `abort_detached`'e yönlenir); terminal
        koşu ya da uygunsuz karar → `DecisionRejected`; akışı bitmiş ama terminal olmayan koşu
        (ör. base_moved sonrası ESCALATED) → `RunNotResumable` (yalnız iptal edilebilir).
        """
        ctx = self._runs.get(run_id)
        if ctx is None:
            raise RunNotFound(run_id)
        state = ctx.snap.state
        if is_terminal_run(state):
            raise DecisionRejected(f"koşu bitti ({state.value})")
        live = ctx.task is not None and not ctx.task.done()
        if ctx.merging and live:
            # Bayrak yalnız akış yaşarken anlamlıdır; akış bitince (_drive finally) temizlenir.
            raise DecisionRejected("birleştirme sürüyor")
        if req.action is ResolveAction.ABORT:
            await self._abort(ctx)
            return
        if not live:
            raise RunNotResumable(f"koşu karar beklemiyor ({state.value}); yalnız iptal edilebilir")
        if not ctx.decisions.empty():
            # Önceki karar henüz işlenmedi: aynı/bayat karar koşuyu bozmasın, çağırana dönsün.
            raise DecisionRejected("önceki karar henüz işlenmedi")
        if req.action not in _ACCEPTS.get(state, frozenset()):
            raise DecisionRejected(f"{state.value} durumunda '{req.action.value}' beklenmiyor")
        if req.profile_override is not None and req.profile_override not in self.policy.profiles:
            raise DecisionRejected(f"profil tanımlı değil: {req.profile_override}")
        if req.action in _TASK_ACTIONS:
            runner = ctx.runners.get(req.task_id or "")
            if runner is None or runner.record.state is not TaskState.ESCALATED:
                raise DecisionRejected(f"ESCALATED görev bulunamadı: {req.task_id}")
        if req.action is ResolveAction.APPROVE_MERGE:
            ctx.merging = True  # ikinci merge/iptal birleştirme sonuçlanana dek 409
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
        event = _persist_event(self.run_store, ctx.snap, event_type, payload)
        ctx.changed.set()
        ctx.changed = asyncio.Event()
        if self.on_event is not None:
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
        finally:
            # Akış hangi yoldan biterse bitsin (istisna, iptal, kapanış) birleştirme bayrağı ve
            # işlenmemiş kararlar sızmaz: aksi hâlde koşu kalıcı 409 "birleştirme sürüyor" verir.
            ctx.merging = False
            while not ctx.decisions.empty():
                ctx.decisions.get_nowait()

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
        if reserved := sorted(i for i in ids if i.startswith(RESERVED_TASK_PREFIX)):
            # `_baseline` / `_integration` daemon'un kendi worktree'leri: çakışma yolu/dalı bozar.
            raise PlanError(f"ayrılmış task_id ('{RESERVED_TASK_PREFIX}' öneki): {reserved}")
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

    async def _baseline(self, ctx: _Run, workdir: Path | None) -> GateBaseline:
        """K2 baseline (ADR-001 K2, ADR-002 §10): yalnız `base_commit`'te temiz ağaçta hesaplanır.

        `workdir` uygunsa (yeni açılmış görev worktree'si) orada; değilse ya da verilmediyse
        (entegrasyon) `base_commit`'ten geçici worktree açılır ve iş bitince kaldırılır.
        Kilit `BaselineCache` içinde `(base_sha, gates_hash)` anahtarı başınadır."""
        base = ctx.snap.base_commit
        return await self.baselines.get_or_compute(
            base,
            workdir,
            self.project.gates,
            isolated=lambda: self.wt.temporary(ctx.snap.run_id, BASELINE_TASK_ID, base),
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
        # Invariant 5: son birleşik hâl üzerinde TAM kapı (baseline düşülür). Birleşik ağaç asla
        # baseline kaynağı değildir: ıskada base_commit'ten geçici temiz worktree kullanılır.
        baseline = await self._baseline(ctx, None)
        gate = await run_gates(Path(integ.path), self.project.gates, baseline=baseline)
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
        # runs.db'ye birleştirmeden ÖNCE yazılır: kesilen birleştirme açılışta uzlaştırılabilsin.
        ctx.snap.merge_head = result.head_commit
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
                ctx.merging = False
                continue
            try:
                res = await self._merge_shielded(ctx, ctx.merge_head)
            finally:
                ctx.merging = False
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

    async def _merge_shielded(self, ctx: _Run, head: str) -> MergeResult:
        """İptal (daemon kapanışı) birleştirmeyi yarıda kesmez: yarım git işlemi kullanıcının
        ana reposunda index.lock bırakabilir. Bitmesi en çok `MERGE_GRACE_S` beklenir; başarılıysa
        COMPLETED kaydedilir, sonra iptal yeniden yükseltilir."""
        merge = asyncio.ensure_future(
            merge_into_base(ctx.repo, self.project.base_branch, ctx.snap.base_commit, head)
        )
        try:
            return await asyncio.shield(merge)
        except asyncio.CancelledError:
            await _wait_ignoring_cancel(merge, MERGE_GRACE_S)
            if not merge.done():
                # Süre doldu: sonuç açılıştaki uzlaştırmada (merge_head ⊂ base?) kaydedilir.
                logger.warning("koşu %s: birleştirme kapanışta bitmedi", ctx.snap.run_id)
                merge.add_done_callback(_log_late_merge_error)
            elif merge.cancelled():
                logger.warning("koşu %s: birleştirme iptal edildi", ctx.snap.run_id)
            elif (exc := merge.exception()) is not None:
                logger.error(
                    "koşu %s: kapanış sırasında birleştirme başarısız",
                    ctx.snap.run_id,
                    exc_info=exc,
                )
            else:
                res = merge.result()
                if res.status == "merged":
                    await self._set_state(ctx, RunState.COMPLETED, head=res.new_head)
                    self._emit(ctx, "run.completed", {"head": res.new_head})
            raise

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
        warning = await _cleanup_worktrees(self.wt, ctx.snap.run_id, infos)
        if warning is not None:
            self._emit(ctx, "task.progress", warning)

    def _record(self, tel: ExecutionTelemetry) -> None:
        if self.lab_store is not None:
            self.lab_store.record(tel)


# --- süreç dışı koşular / yardımcılar -------------------------------------------------------------


async def abort_detached(
    run_store: RunStore,
    wt: WorktreeManager | None,
    run_id: str,
    *,
    on_event: OSEventSink | None = None,
) -> RunSnapshot:
    """Bu süreçte yürümeyen (yeniden başlatma sonrası ESCALATED/INTERRUPTED) koşuyu iptal eder.

    runs.db'de ABORTED + olay yazılır, sonra worktree temizliği `--force` OLMADAN yapılır: git
    reddederse worktree bırakılır ve `task.progress` uyarısı yazılır. `wt=None` (proje kaydı
    silinmiş) → yalnız durum değişir. Bilinmeyen → `RunNotFound`; terminal → `DecisionRejected`.
    """
    snap = run_store.load_run(run_id)
    if snap is None:
        raise RunNotFound(run_id)
    if is_terminal_run(snap.state):
        raise DecisionRejected(f"koşu bitti ({snap.state.value})")
    tasks = {t.task_id: t for t in snap.tasks}
    tasks.update({t.task_id: t for t in run_store.load_tasks(run_id)})
    for t in tasks.values():
        if not is_terminal_task(t.state) and can_transition_task(t.state, TaskState.INTERRUPTED):
            t.state = TaskState.INTERRUPTED
            run_store.upsert_task(run_id, t)
    snap.tasks = sorted(tasks.values(), key=lambda t: t.task_id)
    source = snap.state
    snap.state = transition_run(source, RunState.ABORTED)

    def emit(event_type: str, payload: dict[str, Any]) -> None:
        event = _persist_event(run_store, snap, event_type, payload)
        if on_event is not None:
            with contextlib.suppress(Exception):
                on_event(event)

    emit(
        "run.state_changed",
        {"from": source.value, "to": RunState.ABORTED.value, "reason": "kullanıcı iptali"},
    )
    warning: dict[str, Any] | None
    if wt is None:
        warning = {"kind": "warning", "summary": "proje kaydı yok: worktree temizlenmedi"}
    else:
        try:
            infos = [w for w in await wt.list_managed() if w.run_id == run_id]
        except (GitError, OSError) as exc:
            warning = {"kind": "warning", "summary": f"temizlik hatası: {exc}"}
        else:
            warning = await _cleanup_worktrees(wt, run_id, infos)
    if warning is not None:
        emit("task.progress", warning)
    return snap


def _persist_event(
    run_store: RunStore, snap: RunSnapshot, event_type: str, payload: dict[str, Any]
) -> OSEvent:
    """Olayı doğrular, runs.db'ye ekler, snapshot'ı (seq/updated_at) kaydeder; olayı döner."""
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
    seq = run_store.append_event(snap.run_id, event_type, payload)
    snap.last_seq_id = seq
    snap.updated_at = datetime.now(UTC)
    run_store.save_snapshot(snap)
    return event.model_copy(update={"seq_id": seq, "timestamp": snap.updated_at})


async def _cleanup_worktrees(
    wt: WorktreeManager, run_id: str, infos: list[WorktreeInfo]
) -> dict[str, Any] | None:
    """`--force` olmadan worktree + dal sil, sonra `cleanup_run` (checkpoint ref'leri).

    Kirli worktree kalırsa checkpoint ref'leri kurtarma için bırakılır. Uyarı yükü ya da None.
    """
    kept: list[str] = []
    for info in infos:
        try:
            await wt.remove(info, force=False)
        except GitError:
            kept.append(info.path)
    if kept:
        return {"kind": "warning", "kept_worktrees": kept}
    try:
        await wt.cleanup_run(run_id, [])
    except GitError as exc:
        # Temizlik hatası koşu sonucunu değiştirmez; olay olarak raporlanır (force yok).
        return {"kind": "warning", "summary": f"temizlik hatası: {exc}"}
    return None


def _log_late_merge_error(fut: asyncio.Future[MergeResult]) -> None:
    if not fut.cancelled() and (exc := fut.exception()) is not None:
        logger.error("geç biten birleştirme başarısız", exc_info=exc)


async def _wait_ignoring_cancel(fut: asyncio.Future[Any], timeout: float) -> None:
    """`fut` bitene ya da süre dolana dek bekler; bu arada gelen iptaller yutulur (çağıran
    zaten iptal yolundadır ve sonra yeniden yükseltir)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not fut.done():
        remaining = deadline - loop.time()
        if remaining <= 0:
            return
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait({fut}, timeout=remaining)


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
