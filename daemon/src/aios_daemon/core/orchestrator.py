"""Koşu orkestratörü: RunState makinesi (ARCHITECTURE.md §5.A, §8b).

INTAKE → TRIAGING → (FAST_PATH | PLANNING → AWAITING_PLAN_APPROVAL → EXECUTING_TASKS)
→ INTEGRATING (staging HEAD'inde son TAM kapı) → AWAITING_MERGE_APPROVAL → COMPLETED.

DAG yürütücüsü (ADR-005): görevler saf `core/dag.schedule` adımlarıyla başlatılır / engellenir /
atlanır; onaylanan her görev commit'i koşunun kalıcı staging dalına tek kilit altında uygulanır
(ff ya da cherry-pick + staging kapısı) ve yeni görevler doğrulanmış `staging_head`'den açılır.

Ana ajan "kirli işe" girmez: kod yazma ve denetim `TaskRunner` içindeki taze alt ajanlardadır.
Kullanıcı kararları `resolve()` ile gelir; otomatik rebase yapılmaz (base_moved → insan).
Havuz dışarıdan enjekte edilir; somut sürücü import edilmez.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from aios_daemon.context.ast_indexer import AstIndexer, IndexCache
from aios_daemon.context.slicer import slice_repo
from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import ARCHITECT_PROFILE, ProjectConfig, RoutingPolicy
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.contracts.errors import (
    BaseBranchNotFound,
    DecisionRejected,
    RunNotFound,
    RunNotResumable,
    RunWorktreeMissing,
)
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.health import CircuitState, ProviderHealth
from aios_daemon.contracts.lab import CircuitEvent
from aios_daemon.contracts.run import (
    DependencyEdge,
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
from aios_daemon.core.dag import PlanError as PlanError  # ADR-005 D7: yeniden export
from aios_daemon.core.dag import TaskGraph, schedule, validate_plan, with_auto_edges
from aios_daemon.core.failure_digest import fingerprint
from aios_daemon.core.gate_runner import (
    BaselineCache,
    BaselineTreeError,
    GateBaseline,
    GateOutcome,
    run_gates,
)
from aios_daemon.core.prompts import clip_repo_map
from aios_daemon.core.router import (
    Role,
    UnknownProfile,
    select_planner_profile,
    select_profile,
    should_fast_path,
)
from aios_daemon.core.shadow_runner import ShadowOffer, ShadowRunner
from aios_daemon.core.state_machine import (
    can_transition_run,
    can_transition_task,
    is_terminal_run,
    is_terminal_task,
    transition_run,
)
from aios_daemon.core.task_runner import StageResult, TaskDeps, TaskOutcome, TaskRunner
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.git import GitError, git_out
from aios_daemon.workspace.globs import matches_any
from aios_daemon.workspace.integrator import (
    StagingError,
    apply_to_staging,
    merge_into_base,
    open_staging,
    reset_staging,
)
from aios_daemon.workspace.worktree import (
    BASELINE_TASK_ID,
    DAEMON_OWNED,
    STAGING_TASK_ID,
    WorktreeManager,
)

OSEventSink = Callable[[OSEvent], None]

logger = logging.getLogger(__name__)

FAST_PATH_TASK_ID = "T1"
_REPO_SUMMARY_FILES = 200
# Terminal geçiş öncesi temizliğin toplam süre sınırı (aşılırsa uyarı; artıklar açılış GC'sine).
CLEANUP_TIMEOUT_S = 60.0
# Mimar dilimleyicisinin süre sınırı (ADR-004 "Açık işler": aşımda iş parçacığı arka planda biter).
ARCHITECT_SLICE_TIMEOUT_SEC = 120.0
# Repo haritasına (0. halka tam içerik dahil) HİÇ girmeyen yaygın gizli dosya adları; proje
# `protected_paths`'ine ek olarak, büyük/küçük harf duyarsız, her dizin derinliğinde (ADR-006 D10).
REPO_MAP_SECRET_GLOBS: tuple[str, ...] = (
    "**/.env*",
    "**/*.pem",
    "**/*.key",
    "**/id_rsa*",
    "**/id_ed25519*",
    "**/id_ecdsa*",
    "**/id_dsa*",
    "**/.npmrc",
    "**/.pypirc",
    "**/.netrc",
    "**/.git-credentials",
    "**/credentials*",
    "**/*.p12",
    "**/*.pfx",
    "**/*.keystore",
    "**/*.jks",
)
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
# Gölge deneyler için "meşgul" koşu durumları (ADR-007 D3.2); kullanıcı onayı bekleyen koşular
# (plan/merge onayı, ESCALATED) boşta sayılır.
_BUSY_RUN_STATES = frozenset(
    {
        RunState.INTAKE,
        RunState.TRIAGING,
        RunState.PLANNING,
        RunState.FAST_PATH,
        RunState.EXECUTING_TASKS,
        RunState.INTEGRATING,
    }
)


# Devralınabilir ESCALATED koşuda görevlerin olabileceği durumlar (çalışan görev yoktur).
_ADOPTABLE_TASK_STATES = frozenset(
    {
        TaskState.PENDING,
        TaskState.BLOCKED_UPSTREAM,
        TaskState.ESCALATED,
        TaskState.APPROVED,
        TaskState.SKIPPED,
    }
)
# Görevin staging'de düştüğünü kesin gösteren nedenler (D9 yeniden açılışı için).
_STAGING_REASONS = frozenset(
    {EscalationReason.INTEGRATION_CONFLICT, EscalationReason.INTEGRATION_GATE_FAILED}
)
FAST_PATH_PLAN_SUMMARY = "Fast Path: single task"


def _phase_of(snap: RunSnapshot) -> RunState:
    """ESCALATED'dan karar sonrası dönülecek yürütme aşaması (koşunun yolu plandan bellidir)."""
    plan = snap.plan
    if plan is not None and plan.summary == FAST_PATH_PLAN_SUMMARY and len(plan.tasks) == 1:
        return RunState.FAST_PATH
    return RunState.EXECUTING_TASKS


@dataclass
class _Run:
    snap: RunSnapshot
    repo: Path
    # Koşunun politika anlık görüntüsü (ADR-007 D10.7, K6 a): `Orchestrator.policy` sonradan
    # değişse de (hub.set_policy) süren koşu başladığı politikayla biter; telemetri/görev sonucu
    # `policy_revision`'ı buradan.
    policy: RoutingPolicy
    agents: AgentRunner
    decisions: asyncio.Queue[ResolveRequest] = field(default_factory=asyncio.Queue[ResolveRequest])
    changed: asyncio.Event = field(default_factory=asyncio.Event)  # her olayda yenilenir
    runners: dict[str, TaskRunner] = field(default_factory=dict[str, TaskRunner])
    task: asyncio.Task[None] | None = None
    # Kalıcı staging worktree'si ve onu koruyan koşu başına tek kilit (ADR-005 D1–D3).
    staging: WorktreeInfo | None = None
    staging_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # `schedule().start` ile başlatılanlar (slot, M1) ve ESCALATED'dan yeniden denenenler (D8).
    started: set[str] = field(default_factory=set[str])
    retrying: set[str] = field(default_factory=set[str])
    merge_head: str | None = None
    aborting: bool = False
    merging: bool = False  # APPROVE_MERGE kabul edildi, birleştirme sonuçlanmadı
    # Gölge önerisi yapılmış görevler (görev başına en çok bir kez; ADR-007 D3.1).
    shadow_offered: set[str] = field(default_factory=set[str])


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
        context_cache_dir: Path | None = None,
        shadow: ShadowRunner | None = None,
    ) -> None:
        """`shadow`: daemon düzeyi gölge çalıştırıcısı (ADR-007 D3); None → gölge kapalı. Verilirse
        orkestratör meşguliyet yoklayıcısını kaydeder, terminal görevi `offer` eder ve yeni
        üretim işinde `preempt`, boşta kalınca `poke` çağırır.

        `context_cache_dir`: mimar çağrısındaki AST dilimleyicinin disk önbelleği
        (`context.ast_indexer.default_cache_dir(aios_home)`); None → önbelleksiz (yalnız bellek).

        `policy` yeni koşuların politikasıdır; her koşu başlarken `_Run.policy`'ye kopyalanır
        (ADR-007 D10.7). Değiştirmek yalnız sonraki koşuları etkiler."""
        self.pool = pool
        self.policy = policy
        self.project = project
        self.wt = wt
        self.run_store = run_store
        self.lab_store = lab_store
        self.on_event = on_event
        self.context_cache_dir = context_cache_dir
        self.architect_slice_timeout_sec = ARCHITECT_SLICE_TIMEOUT_SEC
        self.baselines = BaselineCache()
        self._runs: dict[str, _Run] = {}
        self.shadow = shadow
        self._shadow_unregister = (
            shadow.register_activity(self.is_busy) if shadow is not None else None
        )

    # --- genel API ----------------------------------------------------------------------------

    async def start_run(self, request: str, repo: Path) -> str:
        """Koşuyu kaydeder ve arka planda başlatır; `run_id` döner."""
        repo = repo.expanduser().resolve()
        if repo != self.wt.repo:
            raise ValueError(f"repo does not match WorktreeManager: {repo} != {self.wt.repo}")
        branch = self.project.base_branch
        try:
            base = await self.wt.resolve_commit(f"refs/heads/{branch}")
        except GitError as exc:
            # Birleştirme yalnız yerel dala yapılır (merge_into_base): yoksa koşu başlamaz.
            raise BaseBranchNotFound(f"base branch not found in repo: {branch}") from exc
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
        # Anlık görüntü: koşu boyunca sabit (ADR-007 D10.7). Derin kopya — `self.policy`'nin iç
        # nesneleri (profiller, kurallar) yerinde değiştirilse bile süren koşu etkilenmez.
        policy = self.policy.model_copy(deep=True)
        ctx = _Run(snap=snap, repo=repo, policy=policy, agents=self._agents(run_id, policy))
        self._runs[run_id] = ctx
        # Koşu INTAKE'te kayıtlı (meşgul): çalışan gölge iş hemen çekilir (K1 b, D3.3).
        self._shadow_preempt()
        ctx.task = asyncio.create_task(self._drive(ctx), name=f"aios-run-{run_id}")
        return run_id

    def is_busy(self) -> bool:
        """Gölge için meşguliyet (ADR-007 D3.2): yaşayan bir koşu üretim durumundaysa, birleştirme
        sürüyorsa ya da işlenmemiş kullanıcı kararı varsa (karar işi sürdürecek)."""
        for ctx in self._runs.values():
            if ctx.task is None or ctx.task.done():
                continue
            if ctx.snap.state in _BUSY_RUN_STATES or ctx.merging or not ctx.decisions.empty():
                return True
        return False

    def detach_shadow(self) -> None:
        """Meşguliyet yoklayıcısını gölge çalıştırıcısından kaldırır (proje unutulunca)."""
        if self._shadow_unregister is not None:
            self._shadow_unregister()
            self._shadow_unregister = None

    def _shadow_preempt(self) -> None:
        if self.shadow is not None:
            self.shadow.preempt()

    def _shadow_poke(self) -> None:
        if self.shadow is not None and not self.is_busy():
            self.shadow.poke()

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
            raise DecisionRejected(f"run finished ({state.value})")
        live = ctx.task is not None and not ctx.task.done()
        if ctx.merging and live:
            # Bayrak yalnız akış yaşarken anlamlıdır; akış bitince (_drive finally) temizlenir.
            raise DecisionRejected("merge in progress")
        if req.action is ResolveAction.ABORT:
            await self._abort(ctx)
            return
        if not live:
            raise RunNotResumable(
                f"run is not awaiting a decision ({state.value}); it can only be aborted"
            )
        if not ctx.decisions.empty():
            # Önceki karar henüz işlenmedi: aynı/bayat karar koşuyu bozmasın, çağırana dönsün.
            raise DecisionRejected("previous decision not yet processed")
        if req.action not in _ACCEPTS.get(state, frozenset()):
            raise DecisionRejected(f"'{req.action.value}' is not expected in state {state.value}")
        if req.profile_override is not None and req.profile_override not in ctx.policy.profiles:
            raise DecisionRejected(f"profile not defined: {req.profile_override}")
        if req.action in _TASK_ACTIONS:
            runner = ctx.runners.get(req.task_id or "")
            if runner is None or runner.record.state is not TaskState.ESCALATED:
                raise DecisionRejected(f"ESCALATED task not found: {req.task_id}")
        if req.action is ResolveAction.APPROVE_MERGE:
            ctx.merging = True  # ikinci merge/iptal birleştirme sonuçlanana dek 409
        await ctx.decisions.put(req)
        self._shadow_preempt()  # karar üretim işini sürdürür: gölge çekilir (D3.3)

    async def adopt_run(self, run_id: str, decision: ResolveRequest | None = None) -> None:
        """Yeniden başlatma sonrası kalıcı kayıttan ESCALATED koşuyu bu süreçte yeniden kurar ve
        arka plan akışını başlatır (karar beklemeye hazır). Yalnız en az bir görevi ESCALATED olan
        koşular devralınır; koşu düzeyi eskalasyonlar (base_moved, son kapı vb.) yalnız iptal
        edilebilir → `RunNotResumable`. Worktree diskte yoksa `RunWorktreeMissing`. Bellekte zaten
        varsa no-op (idempotent). Doğrulama başarısızsa hiçbir şey kaydedilmez.

        `decision` verilirse devralmadan ÖNCE doğrulanır (görev var ve ESCALATED, profil tanımlı,
        eylem izinli) → `DecisionRejected`; reddedilen karar koşuyu kaydettirmez. Worktree yolu ve
        dalı runs.db'ye güvenilmeden kanonik `<root>/<run>/<task>` + `aios/<run>/<task>` ile
        doğrulanır; uyuşmazlık → `RunWorktreeMissing`, hiçbir şey kaydedilmez.

        Bellekteki ince durum (son hata özeti, checkpoint, deneme izi) kalıcı değildir: yeniden
        denenen görev taze işçiyle mevcut worktree içeriğinden başlar (FixPacket yok)."""
        if run_id in self._runs:
            return
        snap = self.run_store.load_run(run_id)
        if snap is None:
            raise RunNotFound(run_id)
        if snap.state is not RunState.ESCALATED:
            raise RunNotResumable(
                f"run is not executing in this process ({snap.state.value}); can only be cancelled"
            )
        if snap.plan is None or snap.staging_branch is None or snap.staging_head is None:
            raise RunNotResumable("run has no persisted plan/staging state; can only be cancelled")
        records = {t.task_id: t for t in snap.tasks}
        records.update({t.task_id: t for t in self.run_store.load_tasks(run_id)})
        contracts = snap.plan.tasks
        if any(c.task_id not in records for c in contracts):
            raise RunNotResumable("task records are incomplete; run can only be cancelled")
        if not any(records[c.task_id].state is TaskState.ESCALATED for c in contracts):
            raise RunNotResumable(
                "run-level escalation without an escalated task; run can only be cancelled"
            )
        if any(records[c.task_id].state not in _ADOPTABLE_TASK_STATES for c in contracts):
            raise RunNotResumable("run has tasks in an unexpected state; can only be cancelled")
        if decision is not None:
            self._validate_adopt_decision(decision, records, contracts)
        staging = WorktreeInfo(
            run_id=run_id,
            task_id=STAGING_TASK_ID,
            path=str(self.wt.root / run_id / STAGING_TASK_ID),
            branch=snap.staging_branch,
            base_commit=snap.base_commit,
        )
        self._require_dir(staging.path, "staging")
        policy = self.policy.model_copy(deep=True)
        ctx = _Run(snap=snap, repo=self.wt.repo, policy=policy, agents=self._agents(run_id, policy))
        ctx.staging = staging
        deps = self._deps(ctx)
        for c in contracts:
            rec = records[c.task_id]
            runner = TaskRunner(run_id, c, deps)
            info = self._adopt_info(run_id, c.task_id, rec, snap.base_commit)
            work_commit: str | None = None
            if rec.state is TaskState.ESCALATED:
                if info is None:
                    raise RunWorktreeMissing(f"task {c.task_id}: worktree path not recorded")
                self._require_dir(info.path, f"task {c.task_id}")
                if rec.escalation_reason in _STAGING_REASONS:
                    try:  # D9 yeniden açılışı eski commit'i taşıyabilsin
                        work_commit = await git_out(Path(info.path), "rev-parse", "HEAD")
                    except (GitError, OSError) as exc:
                        raise RunWorktreeMissing(
                            f"task {c.task_id}: worktree is not readable: {exc}"
                        ) from exc
            runner.adopt(rec, info, work_commit=work_commit)
            ctx.runners[c.task_id] = runner
            if rec.state not in (TaskState.PENDING, TaskState.BLOCKED_UPSTREAM):
                ctx.started.add(c.task_id)
        # Yukarıdaki git beklemeleri sırasında koşu iptal edilmiş/devralınmış olabilir: kayıttan
        # hemen önce (arada await yok) yeniden doğrula.
        if run_id in self._runs:
            return
        fresh = self.run_store.load_run(run_id)
        if fresh is None or fresh.state is not RunState.ESCALATED:
            state = "missing" if fresh is None else fresh.state.value
            raise RunNotResumable(f"run changed while adopting ({state}); can only be cancelled")
        self._runs[run_id] = ctx
        ctx.task = asyncio.create_task(
            self._drive(ctx, adopted=True), name=f"aios-run-{run_id}-adopted"
        )
        # Akış ilk adımına ulaşsın: henüz başlamamış görev iptal edilirse `_drive` hiç çalışmaz
        # ve `_finish_abort` (temizlik) atlanırdı.
        await asyncio.sleep(0)

    def _adopt_info(
        self, run_id: str, task_id: str, rec: TaskRecord, base_commit: str
    ) -> WorktreeInfo | None:
        """Kayıtlı worktree varsa kanonik `WorktreeInfo` (runs.db yoluna güvenilmez). Yol
        `<wt.root>/<run>/<task>` ve dal `aios/<run>/<task>` olmak zorunda; değilse
        `RunWorktreeMissing`. Kayıtlı yol yoksa (hiç worktree açılmamış görev) None."""
        if not rec.worktree_path:
            return None
        canonical = (self.wt.root.resolve() / run_id / task_id).resolve()
        if Path(rec.worktree_path).resolve() != canonical:
            raise RunWorktreeMissing(f"task {task_id}: recorded worktree path is outside the run")
        branch = f"aios/{run_id}/{task_id}"
        if rec.branch is not None and rec.branch != branch:
            raise RunWorktreeMissing(f"task {task_id}: unexpected recorded branch: {rec.branch}")
        return WorktreeInfo(
            run_id=run_id,
            task_id=task_id,
            path=str(canonical),
            branch=branch,
            base_commit=rec.base_commit or base_commit,
        )

    def _validate_adopt_decision(
        self,
        req: ResolveRequest,
        records: dict[str, TaskRecord],
        contracts: list[TaskContract],
    ) -> None:
        if req.action not in _ACCEPTS[RunState.ESCALATED]:
            raise DecisionRejected(f"'{req.action.value}' is not expected in state escalated")
        if req.profile_override is not None and req.profile_override not in self.policy.profiles:
            raise DecisionRejected(f"profile not defined: {req.profile_override}")
        rec = records.get(req.task_id or "")
        if (
            rec is None
            or req.task_id not in {c.task_id for c in contracts}
            or rec.state is not TaskState.ESCALATED
        ):
            raise DecisionRejected(f"ESCALATED task not found: {req.task_id}")

    async def release_adopted(self, run_id: str) -> None:
        """Devralınmış ama karar uygulanamamış koşuyu bellekten çıkarır (durum korunur: runs.db'de
        ESCALATED kalır, sonraki karar yeniden devralır)."""
        ctx = self._runs.get(run_id)
        if ctx is None or ctx.aborting:
            return
        task = ctx.task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._runs.pop(run_id, None)

    @staticmethod
    def _require_dir(path: str, what: str) -> None:
        if not Path(path).is_dir():
            raise RunWorktreeMissing(f"{what} worktree is missing on disk: {path}")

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
            raise RuntimeError(f"run ended in state {snap.state.value}")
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

    def _agents(self, run_id: str, policy: RoutingPolicy) -> AgentRunner:
        def sink(event_type: str, payload: dict[str, Any]) -> None:
            ctx = self._runs.get(run_id)
            if ctx is not None:
                self._emit(ctx, event_type, payload)

        return AgentRunner(
            self.pool,
            policy,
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
        if target in _BUSY_RUN_STATES:
            self._shadow_preempt()
        else:
            self._shadow_poke()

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

    async def _drive(self, ctx: _Run, *, adopted: bool = False) -> None:
        try:
            await (self._resume_flow(ctx) if adopted else self._flow(ctx))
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
            # işlenmemiş kararlar sızmaz: aksi hâlde koşu kalıcı 409 "merge in progress" verir.
            ctx.merging = False
            while not ctx.decisions.empty():
                ctx.decisions.get_nowait()
            if self.shadow is not None:
                # Akış bitti (task henüz "done" değil): döngü kuyruğa yeniden baksın.
                asyncio.get_running_loop().call_soon(self._shadow_poke)

    async def _flow(self, ctx: _Run) -> None:
        await self._set_state(ctx, RunState.TRIAGING)
        triage = await self._triage(ctx)
        if should_fast_path(triage, ctx.policy):
            contract = self._fast_path_contract(ctx, triage)
            ctx.snap.plan = PlanProposal(summary=FAST_PATH_PLAN_SUMMARY, tasks=[contract])
            await self._set_state(ctx, RunState.FAST_PATH)
            tasks = [contract]
        else:
            tasks = await self._plan_until_approved(ctx, triage)
            if tasks is None:
                return
            await self._set_state(ctx, RunState.EXECUTING_TASKS)

        if not await self._open_staging(ctx):
            return
        await self._finish_flow(ctx, tasks, await self._execute(ctx, tasks))

    async def _finish_flow(
        self, ctx: _Run, tasks: list[TaskContract], outcomes: dict[str, TaskOutcome] | None
    ) -> None:
        if outcomes is None:
            return
        if not await self._integrate(ctx, tasks, outcomes):
            return
        await self._merge_loop(ctx)

    async def _resume_flow(self, ctx: _Run) -> None:
        """Yeniden başlatma sonrası devralınan ESCALATED koşu (`adopt_run`): triage/plan/staging
        açılışı atlanır (kalıcı kayıttan kuruldu); doğrudan insan kararı beklenir, sonra akış
        canlı koşuyla aynı yoldan sürer."""
        assert ctx.snap.plan is not None
        tasks = ctx.snap.plan.tasks
        await self._finish_flow(ctx, tasks, await self._run_tasks(ctx, tasks, adopted=True))

    # --- triage / plan ------------------------------------------------------------------------

    async def _triage(self, ctx: _Run) -> TriageResult:
        call = await ctx.agents.triage(
            ctx.snap.request,
            profile=self._role_profile(ctx, "triage"),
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
            rationale=f"triage failed: {call.result.error_kind}"[:400],
        )

    @staticmethod
    def _role_profile(ctx: _Run, role: Role) -> str:
        try:
            return select_profile(ctx.policy, "", role)
        except UnknownProfile:
            return str(role)

    def _fast_path_contract(self, ctx: _Run, triage: TriageResult) -> TaskContract:
        try:
            profile = select_profile(ctx.policy, triage.category, "worker")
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
        lines = files[:_REPO_SUMMARY_FILES] + ([f"... (+{more} files)"] if more > 0 else [])
        return "\n".join(lines)

    async def _architect_repo_map(self, ctx: _Run, profile_name: str) -> str | None:
        """Mimar çağrısının geniş bağlamı (ADR-006 D10, K7 a): ana repo kökünde `git ls-files`
        listesiyle `slice_repo(allowed_paths=["**"])`, bütçe = profilin `context_budget_chars`.

        `IndexCache` koşu başına açılır (ADR-004 "Açık işler": her koşu bir budama denetimi
        görür). Dilimleyici ya da `git ls-files` hatası ve `architect_slice_timeout_sec` aşımı
        koşuyu düşürmez: `task.progress` uyarısı yayımlanır ve None döner (çağıran bugünkü dosya
        listesiyle planlar). Boş harita da None'dır.

        Gizli dosyalar (proje `protected_paths` + `REPO_MAP_SECRET_GLOBS`, büyük/küçük harf
        duyarsız) dilimleyiciye hiç verilmez: 0. halka tam içerik taşır (ADR-006 D10).
        """
        profile = ctx.policy.profiles.get(profile_name)
        if profile is None:
            return None
        budget = profile.context_budget_chars
        secret_globs = (*self.project.protected_paths, *REPO_MAP_SECRET_GLOBS)
        try:
            out = await git_out(ctx.repo, "ls-files", "-z")
            files = [
                f
                for f in out.split("\0")
                if f and not matches_any(f, secret_globs, case_insensitive=True)
            ]
            cache = (
                IndexCache(self.context_cache_dir) if self.context_cache_dir is not None else None
            )
            sliced = await asyncio.wait_for(
                asyncio.to_thread(
                    slice_repo,
                    ctx.repo,
                    allowed_paths=["**"],
                    context_files=[],
                    indexer=AstIndexer(cache),
                    max_context_chars=budget,
                    files=files,
                ),
                timeout=self.architect_slice_timeout_sec,
            )
        except Exception as exc:  # en iyi çaba (TimeoutError dahil); planlama dilimsiz sürer
            logger.warning(
                "run %s: could not produce architect slice", ctx.snap.run_id, exc_info=exc
            )
            self._emit(
                ctx,
                "task.progress",
                {
                    "kind": "warning",
                    "role": "planner",
                    "summary": (
                        "could not produce architect context slice; planning with the file list: "
                        f"{type(exc).__name__}: {exc}"
                    )[:500],
                },
            )
            return None
        if not sliced.rendered.strip():
            return None  # boş harita: dosya listesine düş
        return clip_repo_map(sliced.rendered, budget)

    @staticmethod
    def _validate_plan(
        ctx: _Run, plan: PlanProposal
    ) -> tuple[list[TaskContract], list[DependencyEdge]]:
        """Saf doğrulama (`dag.validate_plan`: kimlik deseni, bağımlılık, döngü, desenler) →
        profil seçimi → görünür otomatik kenarlar (`dag.with_auto_edges`, Invariant 4, D7)."""
        validate_plan(plan.tasks)
        out: list[TaskContract] = []
        for t in plan.tasks:
            if t.assigned_profile not in ctx.policy.profiles:
                try:
                    name = select_profile(ctx.policy, t.task_category, "worker")
                except UnknownProfile:
                    name = t.assigned_profile
                t = t.model_copy(update={"assigned_profile": name})
            out.append(t)
        # Invariant 4: yazma alanı çakışan bağımsız görevler sıralı bağımlılığa çevrilir.
        return with_auto_edges(out)

    async def _plan_until_approved(
        self, ctx: _Run, triage: TriageResult
    ) -> list[TaskContract] | None:
        request = ctx.snap.request
        # K6: karmaşık/geniş işte planlayıcı yerine mimar profili; dilim yalnız bu çağrıda (K7).
        profile = select_planner_profile(ctx.policy, triage)
        repo_map: str | None = None
        if profile == ARCHITECT_PROFILE:
            repo_map = await self._architect_repo_map(ctx, profile)
        else:
            profile = self._role_profile(ctx, "planner")
        summary = "" if repo_map is not None else await self._repo_summary(ctx)
        while True:
            await self._set_state(ctx, RunState.PLANNING)
            call = await ctx.agents.plan(
                request, triage, summary, profile=profile, workdir=ctx.repo, repo_map=repo_map
            )
            self._record(call.telemetry)
            if call.parsed is None:
                await self._escalate(
                    ctx, EscalationReason.INFRA, f"planner failed: {call.result.error_kind}"
                )
                return None
            try:
                tasks, edges = self._validate_plan(ctx, call.parsed)
            except PlanError as exc:
                await self._escalate(ctx, EscalationReason.PLAN_INVALID, f"plan invalid: {exc}")
                return None
            ctx.snap.plan = call.parsed.model_copy(update={"tasks": tasks})
            ctx.snap.auto_edges = edges
            await self._set_state(ctx, RunState.AWAITING_PLAN_APPROVAL)
            self._emit(
                ctx,
                "plan.proposed",
                {
                    "plan": ctx.snap.plan.model_dump(mode="json"),
                    # Her zaman bulunur (boşsa []): UI snapshot boşken bu yüke düşer.
                    "auto_edges": [e.model_dump(mode="json") for e in edges],
                },
            )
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
                await self._set_state(ctx, RunState.ABORTED, reason="plan rejected")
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
            if runner is not None:
                # Durum değişmeden kayıt alanı değişebilir (ör. D9 başarısız yeniden açılış).
                self._sync_task(ctx, runner.record)
            self._emit(ctx, event_type, payload)

        async def baseline(workdir: Path) -> GateBaseline:
            return await self._baseline(ctx, workdir)

        async def stage(record: TaskRecord, commit: str | None) -> StageResult:
            return await self._stage(ctx, record, commit)

        async def staging_base() -> str:
            return await self._staging_base(ctx)

        return TaskDeps(
            agents=ctx.agents,
            pool=self.pool,
            policy=ctx.policy,
            project=self.project,
            wt=self.wt,
            run_store=self.run_store,
            lab_store=self.lab_store,
            baseline=baseline,
            emit=emit,
            stage=stage,
            staging_base=staging_base,
        )

    # --- staging (ADR-005 D1–D6) --------------------------------------------------------------

    async def _open_staging(self, ctx: _Run) -> bool:
        """D1: `EXECUTING_TASKS` / `FAST_PATH` girişinde kalıcı staging worktree'si (kancalarla);
        `staging_head = base_commit`. Açılamazsa koşu düzeyinde `infra` eskalasyonu.

        Yarım açılış sızmaz (NIT-3): `ctx.staging` açılıştan ÖNCE beklenen yol/dalla doldurulur
        (açılış sırasında iptal → `_cleanup` onu `remove_daemon_owned` ile kaldırır); açılış
        hata verirse yarım ağaç/dal hemen `remove_daemon_owned` ile temizlenir."""
        run_id = ctx.snap.run_id
        expected = WorktreeInfo(
            run_id=run_id,
            task_id=STAGING_TASK_ID,
            path=str(self.wt.root / run_id / STAGING_TASK_ID),
            branch=f"aios/{run_id}/{STAGING_TASK_ID}",
            base_commit=ctx.snap.base_commit,
        )
        ctx.staging = expected
        try:
            ctx.staging = await open_staging(self.wt, run_id, ctx.snap.base_commit)
        except (GitError, OSError) as exc:
            ctx.staging = None
            try:
                await self.wt.remove_daemon_owned(expected)
            except (GitError, ValueError, OSError) as cleanup_exc:
                logger.warning("run %s: could not remove partial staging (%s)", run_id, cleanup_exc)
            detail = f"could not open staging worktree: {exc}"
            await self._escalate(ctx, EscalationReason.INFRA, detail)
            return False
        ctx.snap.staging_branch = ctx.staging.branch
        ctx.snap.staging_head = ctx.staging.base_commit
        self.run_store.save_snapshot(ctx.snap)
        return True

    async def _staging_base(self, ctx: _Run) -> str:
        """D2: görev tabanının tek kaynağı `staging_head`; kilit altında okunur (kapı sürüyorsa
        sonucu beklenir: taban hem doğrulanmış hem de en güncel olur)."""
        async with ctx.staging_lock:
            return ctx.snap.staging_head or ctx.snap.base_commit

    def _advance_staging(self, ctx: _Run, head: str) -> None:
        ctx.snap.staging_head = head
        self.run_store.save_snapshot(ctx.snap)  # açılışta uzlaştırma ve UI için kalıcı

    async def _reset_staging(self, ctx: _Run) -> None:
        """Doğrulanmamış staging içeriğini `staging_head`'e döndürür; hata yutulur ve loglanır
        (bir sonraki uygulama zaten önce `reset --hard` yapar, D3)."""
        assert ctx.staging is not None and ctx.snap.staging_head is not None
        try:
            await reset_staging(ctx.staging, ctx.snap.staging_head)
        except (GitError, OSError) as exc:
            logger.warning("run %s: could not reset staging (%s)", ctx.snap.run_id, exc)

    def _emit_staging_gate(
        self, ctx: _Run, gate: GateOutcome, task_id: str | None, attempt: int | None
    ) -> None:
        """D4/D6: staging kapısı görevin `task_id`'siyle, son kapı `task_id`'siz; ikisi de
        `scope: "staging"`."""
        payload: dict[str, Any] = {
            "scope": "staging",
            "passed": gate.passed,
            "failed_gate": gate.failed_gate,
            "infra": gate.infra,
            "checks": [
                {"name": r.name, "passed": r.passed, "duration_ms": r.duration_ms}
                for r in gate.results
            ],
            "summary": gate.digest.summary if gate.digest else "",
        }
        if task_id is not None:
            payload["task_id"] = task_id
            payload["attempt"] = attempt
        self._emit(ctx, "gate.completed", payload)

    async def _staging_gate(self, ctx: _Run) -> GateOutcome:
        """Staging ağacında TAM kapı; baseline her zaman `base_commit` (D5). Staging asla
        baseline kaynağı değildir: ıskada geçici temiz `_baseline` ağacı kullanılır."""
        assert ctx.staging is not None
        baseline = await self._baseline(ctx, None)
        return await run_gates(Path(ctx.staging.path), self.project.gates, baseline=baseline)

    async def _stage(self, ctx: _Run, record: TaskRecord, commit: str | None) -> StageResult:
        """`TaskDeps.stage` (D3, D4): koşu başına tek kilit altında uygulama → sonuç eşlemesi.

        `ff` → `staging_head` ilerler; `picked` → staging kapısı (TAM, baseline B(base)): yeşil →
        ilerler, kırmızı → staging geri alınır, `integration_gate_failed` (kapı `infra` ise
        `infra`); `conflict` → `integration_conflict`; `empty` → `integration.skipped_empty`
        uyarısı, onay. Çakışma dışı uygulama hatası (`StagingError`, `GitError`/`OSError`,
        baseline ağacı) → staging geri alınır, `infra`. Hiçbir başarısızlıkta `staging_head`
        değişmez."""
        tid = record.task_id
        async with ctx.staging_lock:
            staging, head = ctx.staging, ctx.snap.staging_head
            assert staging is not None and head is not None
            task_base = record.base_commit or ctx.snap.base_commit
            try:
                res = await apply_to_staging(staging, head, task_base, commit)
            except (StagingError, GitError, OSError) as exc:
                await self._reset_staging(ctx)
                return _stage_infra(tid, f"could not apply to staging: {exc}")
            if res.status == "ff":
                self._advance_staging(ctx, res.head)
                return StageResult(approved=True, staged_commit=res.head)
            if res.status == "empty":
                self._emit(
                    ctx,
                    "integration.skipped_empty",
                    {
                        "task_id": tid,
                        "tasks": [tid],
                        "summary": "nothing to apply to staging (empty pick)",
                    },
                )
                return StageResult(approved=True)
            if res.status == "conflict":
                files = res.conflict_files
                return StageResult(
                    approved=False,
                    reason=EscalationReason.INTEGRATION_CONFLICT,
                    conflict_files=files,
                    failure=FailureDigest(
                        source="gate",
                        fingerprint=fingerprint("gate", ["integration_conflict", *files]),
                        summary=("Conflict while applying to staging: " + ", ".join(files[:10]))[
                            :1500
                        ],
                        focus_files=files[:10],
                    ),
                )
            # picked: doğrulanmamış pick commit'i kimseye taban olmaz (D2); kapı kilit altında.
            try:
                gate = await self._staging_gate(ctx)
            except (BaselineTreeError, GitError, OSError) as exc:
                await self._reset_staging(ctx)
                return _stage_infra(tid, f"could not run staging gate: {exc}")
            self._emit_staging_gate(ctx, gate, tid, record.attempt)
            if gate.passed:
                self._advance_staging(ctx, res.head)
                return StageResult(approved=True, staged_commit=res.head)
            await self._reset_staging(ctx)
            reason = (
                EscalationReason.INFRA if gate.infra else EscalationReason.INTEGRATION_GATE_FAILED
            )
            digest = gate.digest or FailureDigest(
                source="gate",
                fingerprint=fingerprint("gate", ["staging", gate.failed_gate or ""]),
                summary=f"staging gate red: {gate.failed_gate}",
            )
            summary = f"Staging gate (combined state) red:\n{digest.summary}"[:1500]
            return StageResult(
                approved=False,
                reason=reason,
                failure=digest.model_copy(update={"summary": summary}),
            )

    # --- yürütme (ADR-005 D7, D8, D11) --------------------------------------------------------

    async def _execute(self, ctx: _Run, tasks: list[TaskContract]) -> dict[str, TaskOutcome] | None:
        """`dag.schedule` adımlarıyla paralel yürütme. Koşu yalnız çalışan görev kalmadığında ve
        en az bir görev `ESCALATED` iken `ESCALATED` olur → kullanıcı kararı."""
        deps = self._deps(ctx)
        for t in tasks:
            runner = TaskRunner(ctx.snap.run_id, t, deps)
            ctx.runners[t.task_id] = runner
            self._sync_task(ctx, runner.record)
            self.run_store.upsert_task(ctx.snap.run_id, runner.record)
        return await self._run_tasks(ctx, tasks)

    async def _run_tasks(
        self, ctx: _Run, tasks: list[TaskContract], *, adopted: bool = False
    ) -> dict[str, TaskOutcome] | None:
        """`ctx.runners` hazırken zamanlama döngüsü. `adopted`: koşu zaten ESCALATED (yeniden
        başlatma sonrası devralındı); ilk eskalasyon bildirimi yeniden yayınlanmaz, doğrudan
        karar beklenir ve karar sonrası dönülecek aşama plandan türetilir."""
        graph = TaskGraph.from_tasks(tasks)
        phase = (
            _phase_of(ctx.snap)
            if ctx.snap.state is RunState.ESCALATED
            else ctx.snap.state  # FAST_PATH ya da EXECUTING_TASKS
        )
        awaiting = adopted
        running: dict[asyncio.Task[TaskOutcome], str] = {}
        try:
            while True:
                self._apply_schedule(ctx, graph, running)
                if running:
                    done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                    for fut in done:
                        tid = running.pop(fut)
                        try:
                            outcome = fut.result()
                        except Exception:
                            # Görev coroutine'i çöktü: kalan görevler kesilir, INTERRUPTED olur;
                            # koşu _drive'da INFRA ile ESCALATED olur.
                            await self._interrupt_running(ctx, running)
                            ctx.runners[tid].mark(TaskState.INTERRUPTED)
                            raise
                        if outcome.record.state is TaskState.APPROVED:
                            ctx.retrying.discard(tid)
                        if outcome.record.state in (TaskState.APPROVED, TaskState.ESCALATED):
                            await self._offer_shadow(ctx, ctx.runners[tid])
                    continue
                escalated = [
                    t for t in graph.order if ctx.runners[t].record.state is TaskState.ESCALATED
                ]
                if not escalated:
                    break
                # Çalışan görev kalmadı (bağımsız dallar bitti): insan kararı.
                first = ctx.runners[escalated[0]].record
                if awaiting:
                    awaiting = False  # zaten ESCALATED ve olay daha önce yayınlandı
                else:
                    await self._escalate(
                        ctx,
                        first.escalation_reason or EscalationReason.INFRA,
                        f"task {first.task_id} ESCALATED",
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
                            "summary": f"stale decision ignored: {decision.action}",
                        },
                    )
                    decision = await ctx.decisions.get()
                    tid = decision.task_id or ""
                if decision.action is ResolveAction.SKIP_TASK:
                    ctx.runners[tid].mark(TaskState.SKIPPED)
                    ctx.retrying.discard(tid)
                else:
                    override = (
                        decision.profile_override
                        if decision.action is ResolveAction.SWITCH_PROFILE_RETRY
                        else None
                    )
                    # D8: yeniden denenen ata APPROVED olana dek engelleyicidir. D11 (M-a):
                    # yeniden deneme slot sınırını geçici aşabilir; o sırada yeni başlatma olmaz.
                    ctx.retrying.add(tid)
                    ctx.started.add(tid)
                    coro = ctx.runners[tid].resume(profile_override=override)
                    running[asyncio.create_task(coro)] = tid
                ctx.snap.escalation_reason = None
                await self._set_state(ctx, phase)
        finally:
            for fut in running:
                fut.cancel()
            if running:
                await asyncio.gather(*running, return_exceptions=True)
        if unsettled := [
            t for t in graph.order if not is_terminal_task(ctx.runners[t].record.state)
        ]:
            raise RuntimeError(f"scheduler settled but tasks are unfinished: {unsettled}")
        outcomes = {t: ctx.runners[t].outcome() for t in graph.order}
        if not any(o.record.state is TaskState.APPROVED for o in outcomes.values()):
            await self._escalate(
                ctx, EscalationReason.NO_APPROVED_TASKS, "no approved tasks (all were skipped)"
            )
            return None
        return outcomes

    @staticmethod
    def _schedule_states(
        ctx: _Run, graph: TaskGraph, running: dict[asyncio.Task[TaskOutcome], str]
    ) -> dict[str, TaskState]:
        """`schedule`'a verilen durumlar. Yeniden denemesi başlatılmış ama coroutine'i henüz durum
        değiştirmemiş görev (`ESCALATED`) aktif sayılır: slot tutar, engelleyici kalır."""
        active = set(running.values())
        out: dict[str, TaskState] = {}
        for tid in graph.order:
            state = ctx.runners[tid].record.state
            if tid in active and state is TaskState.ESCALATED:
                state = TaskState.WORKING
            out[tid] = state
        return out

    def _apply_schedule(
        self, ctx: _Run, graph: TaskGraph, running: dict[asyncio.Task[TaskOutcome], str]
    ) -> None:
        """`dag.schedule` adımlarını sırayla uygular (skip → block → unblock → start), adım boşalana
        dek. Başlatılan görev `started`'a eklenir (slot, M1)."""
        for _ in range(len(graph.order) + 2):
            blocked_by = {
                tid: r.record.blocked_by
                for tid, r in ctx.runners.items()
                if r.record.state is TaskState.BLOCKED_UPSTREAM
            }
            step = schedule(
                graph,
                self._schedule_states(ctx, graph, running),
                self.project.max_parallel_tasks,
                started=ctx.started,
                retrying=ctx.retrying,
                blocked_by=blocked_by,
            )
            if step.empty:
                return
            for tid in step.skip:
                ctx.runners[tid].skip()
            for tid, roots in step.block.items():
                ctx.runners[tid].block(list(roots))
            for tid in step.unblock:
                ctx.runners[tid].unblock()
            for tid in step.start:
                ctx.started.add(tid)
                running[asyncio.create_task(self._start_task(ctx, tid))] = tid
        raise RuntimeError("scheduler step did not settle")

    async def _start_task(self, ctx: _Run, tid: str) -> TaskOutcome:
        """D2: görev, staging kilidi altında okunan doğrulanmış `staging_head`'den açılır."""
        return await ctx.runners[tid].run(await self._staging_base(ctx))

    @staticmethod
    async def _interrupt_running(ctx: _Run, running: dict[asyncio.Task[TaskOutcome], str]) -> None:
        for fut in running:
            fut.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        for tid in running.values():
            ctx.runners[tid].mark(TaskState.INTERRUPTED)
        running.clear()

    # --- entegrasyon / birleştirme ------------------------------------------------------------

    async def _integrate(
        self, ctx: _Run, tasks: list[TaskContract], outcomes: dict[str, TaskOutcome]
    ) -> bool:
        """D6: cherry-pick yok. `staging_head`'de son TAM kapı (Invariant 5), `merge_head =
        staging_head`. Kırmızıysa suçlanacak görev yoktur: koşu ESCALATED (`infra` /
        `integration_gate_failed`), akış biter → yalnız ABORT."""
        await self._set_state(ctx, RunState.INTEGRATING)
        head = ctx.snap.staging_head
        assert ctx.staging is not None and head is not None
        try:
            # Önceki staging kapısının yan ürünleri (gitignore'suz) son kapıya sızmasın.
            await reset_staging(ctx.staging, head)
            gate = await self._staging_gate(ctx)
        except (BaselineTreeError, GitError, OSError) as exc:
            await self._escalate(ctx, EscalationReason.INFRA, f"could not run final gate: {exc}")
            return False
        self._emit_staging_gate(ctx, gate, None, None)
        if not gate.passed:
            reason = (
                EscalationReason.INFRA if gate.infra else EscalationReason.INTEGRATION_GATE_FAILED
            )
            await self._escalate(ctx, reason, f"final gate (staging) red: {gate.failed_gate}")
            return False
        ctx.merge_head = head
        # runs.db'ye birleştirmeden ÖNCE yazılır: kesilen birleştirme açılışta uzlaştırılabilsin.
        ctx.snap.merge_head = head
        await self._set_state(ctx, RunState.AWAITING_MERGE_APPROVAL)
        order = [t.task_id for t in tasks]
        applied = [
            tid
            for tid in order
            if (o := outcomes.get(tid)) is not None
            and o.record.state is TaskState.APPROVED
            and o.record.staged_commit is not None
        ]
        minors = [
            {"task_id": tid, **f.model_dump()}
            for tid, o in outcomes.items()
            for f in o.minor_findings
        ]
        self._emit(
            ctx,
            "run.ready_to_merge",
            {"head": head, "applied_tasks": applied, "minor_findings": minors},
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
                # Temizlik terminal duruma GEÇMEDEN önce: istemci COMPLETED'ı gördüğünde
                # worktree/dal kaldırılmış olur (yoksa gözlemci yarım temizlikle yarışır).
                # `_cleanup` raise etmez (best-effort, süre sınırlı); iptal gelse de birleştirme
                # inmiştir → COMPLETED yine kaydedilir.
                try:
                    await self._cleanup(ctx)
                finally:
                    await self._set_state(ctx, RunState.COMPLETED, head=res.new_head)
                    self._emit(ctx, "run.completed", {"head": res.new_head})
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
                logger.warning("run %s: merge did not finish at shutdown", ctx.snap.run_id)
                merge.add_done_callback(_log_late_merge_error)
            elif merge.cancelled():
                logger.warning("run %s: merge was cancelled", ctx.snap.run_id)
            elif (exc := merge.exception()) is not None:
                logger.error(
                    "run %s: merge failed during shutdown",
                    ctx.snap.run_id,
                    exc_info=exc,
                )
            else:
                res = merge.result()
                if res.status == "merged":
                    # Kapanış yolu: temizlik yok (açılış GC'si); COMPLETED yine de kaydedilir.
                    await self._set_state(ctx, RunState.COMPLETED, head=res.new_head)
                    self._emit(ctx, "run.completed", {"head": res.new_head})
            raise

    # --- iptal / temizlik ---------------------------------------------------------------------

    async def _abort(self, ctx: _Run) -> None:
        if is_terminal_run(ctx.snap.state) or ctx.aborting:
            return  # yinelenen iptal, süren temizliği iptal edemez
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
        # Temizlik ABORTED yayımlanmadan ÖNCE: terminal durum "worktree/dallar gitti" demektir.
        # `_cleanup` raise etmez; ikinci bir iptal gelse bile (finally) koşu ABORTED olur.
        try:
            await self._cleanup(ctx)
        finally:
            if not is_terminal_run(ctx.snap.state):
                await self._set_state(ctx, RunState.ABORTED, reason="aborted by user")

    async def _cleanup(self, ctx: _Run) -> None:
        """Worktree + dal + checkpoint ref'leri. Görev worktree'lerinde `--force` yok (kirli
        worktree korunur); daemon'a ait `_staging` `remove_daemon_owned` ile (ADR-005 D10).

        Best-effort: `CLEANUP_TIMEOUT_S` ile sınırlı, `Exception` yutulur (log + uyarı olayı);
        terminal geçişi asla engellemez. `CancelledError` yayılır (çağıran finally ile terminal
        durumu yine yazar). Kalan artıklar açılışta GC'ye kalır."""
        infos = [r.info for r in ctx.runners.values() if r.info is not None]
        if ctx.staging is not None:
            infos.append(ctx.staging)
        try:
            warning = await asyncio.wait_for(
                _cleanup_worktrees(self.wt, ctx.snap.run_id, infos), CLEANUP_TIMEOUT_S
            )
        except TimeoutError:
            logger.warning(
                "run %s: cleanup timed out after %ss", ctx.snap.run_id, CLEANUP_TIMEOUT_S
            )
            warning = {
                "kind": "warning",
                "summary": f"cleanup timed out after {CLEANUP_TIMEOUT_S}s",
            }
        except Exception as exc:
            logger.warning("run %s: cleanup failed", ctx.snap.run_id, exc_info=True)
            warning = {"kind": "warning", "summary": f"cleanup error: {type(exc).__name__}: {exc}"}
        if warning is not None:
            self._emit(ctx, "task.progress", warning)

    def _record(self, tel: ExecutionTelemetry) -> None:
        if self.lab_store is not None:
            self.lab_store.record(tel)

    async def _offer_shadow(self, ctx: _Run, runner: TaskRunner) -> None:
        """ADR-007 D3.1: görev ilk kez APPROVED/ESCALATED olunca (1. deneme özeti varsa) gölge
        örnekleme kararı + kuyruk. Hata koşuyu etkilemez (`ShadowRunner.offer` raise etmez)."""
        shadow = self.shadow
        tid = runner.contract.task_id
        if shadow is None or tid in ctx.shadow_offered:
            return
        first = runner.first_attempt
        task_base = runner.record.base_commit
        if first is None or not task_base:
            return
        ctx.shadow_offered.add(tid)
        run_id = ctx.snap.run_id

        def notify(payload: dict[str, Any]) -> None:
            live = self._runs.get(run_id)
            if live is not None and not is_terminal_run(live.snap.state):
                self._emit(live, "task.progress", payload)

        await shadow.offer(
            ShadowOffer(
                run_id=run_id,
                run_base=ctx.snap.base_commit,
                task_base=task_base,
                contract=runner.contract,
                primary=first,
                final_state=runner.record.state,
                attempts=runner.record.attempt,
                policy=ctx.policy,
                project=self.project,
                wt=self.wt,
                baselines=self.baselines,
                notify=notify,
            )
        )


# --- süreç dışı koşular / yardımcılar -------------------------------------------------------------


async def abort_detached(
    run_store: RunStore,
    wt: WorktreeManager | None,
    run_id: str,
    *,
    on_event: OSEventSink | None = None,
) -> RunSnapshot:
    """Bu süreçte yürümeyen (yeniden başlatma sonrası ESCALATED/INTERRUPTED) koşuyu iptal eder.

    runs.db'de ABORTED + olay yazılır, sonra worktree temizliği yapılır: görev worktree'leri
    `--force` OLMADAN kaldırılır (git reddederse worktree bırakılır ve `task.progress` uyarısı
    yazılır); daemon'a ait ağaçlar (`_staging`, kalmış `_baseline`) `remove_daemon_owned` ile
    (gerekirse `--force`, ADR-005 D10). `wt=None` (proje kaydı
    silinmiş) → yalnız durum değişir. Bilinmeyen → `RunNotFound`; terminal → `DecisionRejected`.
    """
    snap = run_store.load_run(run_id)
    if snap is None:
        raise RunNotFound(run_id)
    if is_terminal_run(snap.state):
        raise DecisionRejected(f"run finished ({snap.state.value})")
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
        {"from": source.value, "to": RunState.ABORTED.value, "reason": "aborted by user"},
    )
    warning: dict[str, Any] | None
    if wt is None:
        warning = {"kind": "warning", "summary": "no project record: worktrees not cleaned up"}
    else:
        try:
            infos = [w for w in await wt.list_managed() if w.run_id == run_id]
        except (GitError, OSError) as exc:
            warning = {"kind": "warning", "summary": f"cleanup error: {exc}"}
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

    Daemon'a ait ağaçlar (`_staging`, kalmış `_baseline`) `remove_daemon_owned` ile kaldırılır
    (ADR-005 D10; gerekirse `--force`); hatası (`GitError`/`ValueError`/`OSError`) yutulur ve
    loglanır. Kirli görev worktree'si kalırsa checkpoint ref'leri kurtarma için bırakılır.
    Uyarı yükü ya da None.
    """
    kept: list[str] = []
    for info in infos:
        if info.task_id in DAEMON_OWNED:
            try:
                await wt.remove_daemon_owned(info)
            except (GitError, ValueError, OSError) as exc:
                logger.warning("run %s: could not remove %s (%s)", run_id, info.task_id, exc)
            continue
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
        return {"kind": "warning", "summary": f"cleanup error: {exc}"}
    return None


# --- AI Lab: devre kesici geçmişi (ADR-007 D7, eksik 6) ------------------------------------------

# Havuz olay türü → yeni durum; `from_state` olayda yoksa izlenen son durumdan türetilir.
_CIRCUIT_EVENT_STATES: dict[str, CircuitState] = {
    "pool.circuit_opened": "open",
    "quota.circuit_opened": "open",
    "pool.circuit_half_open": "half_open",
    "pool.circuit_closed": "closed",
}


class CircuitEventRecorder:
    """`ProviderPool` küresel olay aboneliği → lab.db `circuit_events` (salt ekleme; ADR-007 D7).

    Havuz devre olayı yükü (`drivers/pool._set`) yeni durumu (`state`), önceki durumu
    (`from_state`) ve geçiş anını (`updated_at`, ISO-8601) taşır; kayıt bunları kullanır.
    Yedek türetme (alanları taşımayan eski/dış olaylar için):
    - `from_state` yoksa sağlayıcı başına izlenen son durum (açılışta `initial` — runs.db
      `provider_health` — ile tohumlanır); o da yoksa (geçmiş bilinmiyor) makul varsayılan:
      `open` olayında temiz `closed`, `half_open` olayında `open` (yarı açılma yalnız açık devreden
      olur), `closed` olayında `open` (kapanış çoğunlukla elle sıfırlama ya da yarı açık denemenin
      başarısıdır; hangisi olduğu bilinmediğinden "açıktan kapandı" en az yanıltıcı olanıdır).
    - `updated_at` yoksa ya da ayrıştırılamazsa an, enjekte edilen `now`'dan alınır.
    **`open → open` bilinçli olarak kaydedilir:** açık devrede yeni hata soğumayı uzatır
    (`cooldown_until` değişir); bu olay kota baskısının sürdüğünü gösterir (D3.5 "son 6 saatte
    `quota_limit`" kuralı da bunu kullanır). Devre dışı olay türleri yok sayılır. **Yazma hatası
    havuzu etkilemez** (yutulur, günlüğe yazılır). Bağlama (`ProviderPool(on_event=…)` / P adımının
    abonelik noktası) API katmanındadır (D adımı)."""

    def __init__(
        self,
        lab_store: LabStore,
        *,
        now: Callable[[], datetime] | None = None,
        initial: Iterable[ProviderHealth] = (),
    ) -> None:
        self._store = lab_store
        self._now = now or (lambda: datetime.now(UTC))
        self._states: dict[str, CircuitState] = {h.provider: h.state for h in initial}

    def __call__(self, event: dict[str, Any]) -> None:
        try:
            rec = self.to_event(event)
            if rec is not None:
                self._store.record_circuit_event(rec)
        except Exception as exc:
            logger.warning("could not write circuit_events: %s", exc)

    def to_event(self, event: dict[str, Any]) -> CircuitEvent | None:
        """Olayı `CircuitEvent`'e çevirir ve izlenen durumu günceller; devre olayı değilse None."""
        to_state = _CIRCUIT_EVENT_STATES.get(str(event.get("type", "")))
        if to_state is None:
            return None
        provider = str(event["provider"])
        default: CircuitState = "closed" if to_state == "open" else "open"
        raw_from = event.get("from_state")
        from_state = raw_from if raw_from is not None else self._states.get(provider, default)
        self._states[provider] = to_state
        cooldown = event.get("cooldown_until")
        at = self._now()
        raw_at = event.get("updated_at")
        if isinstance(raw_at, str) and raw_at:
            with contextlib.suppress(ValueError):
                parsed = datetime.fromisoformat(raw_at)
                at = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
        return CircuitEvent.model_validate(
            {
                "provider": provider,
                "from_state": from_state,
                "to_state": to_state,
                "reason": event.get("reason") or "none",
                "quota_scope": event.get("quota_scope"),
                "cooldown_until": datetime.fromisoformat(cooldown) if cooldown else None,
                "at": at,
            }
        )


def _log_late_merge_error(fut: asyncio.Future[MergeResult]) -> None:
    if not fut.cancelled() and (exc := fut.exception()) is not None:
        logger.error("late-finishing merge failed", exc_info=exc)


def _stage_infra(task_id: str, detail: str) -> StageResult:
    """Staging'de içerik dışı (altyapı) hata: görev `ESCALATED(infra)`, yeniden deneme yok."""
    return StageResult(
        approved=False,
        reason=EscalationReason.INFRA,
        failure=FailureDigest(
            source="infra",
            fingerprint=fingerprint("infra", ["staging", task_id]),
            summary=detail[:1500],
        ),
    )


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
