"""Proje başına bir `Orchestrator`; koşu → proje eşlemesi ve olay yayını.

`Orchestrator` kurucusu bir `ProjectConfig` ve repoya bağlı bir `WorktreeManager` ister ve
`start_run` başka repoyu reddeder; bu yüzden orkestratör proje başınadır. Havuz (`ProviderPool`),
`RoutingPolicy`, `RunStore` ve `LabStore` tüm projelerde paylaşılır. Orkestratörler ilk
ihtiyaçta (`orchestrator()`) kurulur: `<repo>/.aios/project.yaml` o anda okunur.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Callable
from pathlib import Path

from aios_daemon.config.loader import ConfigError, load_project_config
from aios_daemon.contracts.config import RoutingPolicy
from aios_daemon.contracts.errors import (
    DecisionRejected,
    ProjectNotFound,
    RunNotFound,
    RunNotResumable,
    RunProjectUnavailable,
)
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunSnapshot, RunState
from aios_daemon.core.orchestrator import Orchestrator, abort_detached
from aios_daemon.core.reconciler import (
    ReconcileReport,
    collect_orphan_worktrees,
    interrupt_half_runs,
    settle_merged_runs,
)
from aios_daemon.core.shadow_runner import ShadowRunner
from aios_daemon.core.state_machine import is_terminal_run
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.worktree import WorktreeManager

PROJECT_CONFIG_REL = Path(".aios") / "project.yaml"

_TASK_DECISIONS = frozenset(
    {ResolveAction.RETRY_ESCALATED, ResolveAction.SWITCH_PROFILE_RETRY, ResolveAction.SKIP_TASK}
)

EventListener = Callable[[OSEvent], None]

logger = logging.getLogger(__name__)


class OrchestratorHub:
    def __init__(
        self,
        *,
        pool: ProviderPool,
        policy: RoutingPolicy,
        run_store: RunStore,
        lab_store: LabStore | None,
        worktree_root: Path,
        context_cache_dir: Path | None = None,
        shadow: ShadowRunner | None = None,
    ) -> None:
        """`context_cache_dir`: mimar çağrısındaki AST dilimleyicinin disk önbelleği
        (`context.ast_indexer.default_cache_dir(aios_home)`, 0700; ADR-004); None → önbelleksiz.
        `shadow`: daemon düzeyi gölge çalıştırıcısı (ADR-007 D3); her orkestratöre verilir. None →
        gölge kapalı (yaşam döngüsü ve tuz dosyası D adımında `api/app.py`'de bağlanır)."""
        self.pool = pool
        self.policy = policy
        self.run_store = run_store
        self.lab_store = lab_store
        self.worktree_root = worktree_root.expanduser()
        self.context_cache_dir = context_cache_dir
        self.shadow = shadow
        self._orchestrators: dict[str, Orchestrator] = {}
        self._listeners: list[EventListener] = []
        self._project_locks: dict[str, asyncio.Lock] = {}
        self._detached_aborts: set[str] = set()
        self._adopt_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    # --- olaylar ------------------------------------------------------------------------------

    def subscribe(self, listener: EventListener) -> Callable[[], None]:
        """Tüm projelerin canlı olaylarını dinler; dönen fonksiyon aboneliği bırakır.

        Dinleyici olay döngüsünde senkron çağrılır; bloklamamalı (ör. `queue.put_nowait`).
        """
        self._listeners.append(listener)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._listeners.remove(listener)

        return unsubscribe

    def _dispatch(self, event: OSEvent) -> None:
        for listener in list(self._listeners):
            with contextlib.suppress(Exception):
                listener(event)

    # --- orkestratörler -----------------------------------------------------------------------

    def set_policy(self, policy: RoutingPolicy) -> None:
        """Onaylanan politikayı etkinleştirir (ADR-007 D10.7, K6 a): YENİ koşular bunu alır;
        süren koşular başladıkları anlık görüntüyle (`_Run.policy`) biter.
        YALNIZ olay döngüsünden çağrılır (orkestratör sözlüğü orada değişir; bkz. `_on_applied`).
        `self.policy` önce atanır: yeni kurulan orkestratör güncel politikayı alır."""
        self.policy = policy
        for orch in list(self._orchestrators.values()):
            orch.policy = policy

    def worktrees(self, project_id: str) -> WorktreeManager:
        project = self.run_store.get_project(project_id)
        if project is None:
            raise ProjectNotFound(project_id)
        return WorktreeManager(Path(project.path), self.worktree_root, project_id)

    def orchestrator(self, project_id: str) -> Orchestrator:
        """Kayıtlı projenin orkestratörü.

        Kayıtsız → ProjectNotFound; project.yaml hatalı → ConfigError."""
        orch = self._orchestrators.get(project_id)
        if orch is not None:
            return orch
        wt = self.worktrees(project_id)
        project_cfg = load_project_config(wt.repo / PROJECT_CONFIG_REL)
        orch = Orchestrator(
            self.pool,
            self.policy,
            project_cfg,
            wt=wt,
            run_store=self.run_store,
            lab_store=self.lab_store,
            on_event=self._dispatch,
            context_cache_dir=self.context_cache_dir,
            shadow=self.shadow,
        )
        self._orchestrators[project_id] = orch
        return orch

    def orchestrator_for_run(self, run_id: str) -> Orchestrator:
        """Koşunun ait olduğu projenin orkestratörü; bilinmeyen koşu → RunNotFound."""
        project_id = self.run_store.project_of_run(run_id)
        if project_id is None:
            raise RunNotFound(run_id)
        return self.orchestrator(project_id)

    def project_lock(self, project_id: str) -> asyncio.Lock:
        """Koşu başlatma ile proje silme arasındaki yarışı önler (aynı proje için sıralı)."""
        return self._project_locks.setdefault(project_id, asyncio.Lock())

    def forget(self, project_id: str) -> None:
        """Proje kaydı silindiğinde (etkin koşu yokken) önbellekteki orkestratörü bırakır."""
        orch = self._orchestrators.pop(project_id, None)
        if orch is not None:
            orch.detach_shadow()

    # --- komutlar -----------------------------------------------------------------------------

    async def start_run(self, project_id: str, request: str) -> str:
        """Yalnız kayıtlı proje kimliğiyle koşu başlatır (serbest repo yolu yok).

        Proje kilidi altında: başlatma sürerken (`resolve_commit` await'i) DELETE projeyi silemez;
        silme önce gelirse burada `ProjectNotFound`.
        """
        async with self.project_lock(project_id):
            orch = self.orchestrator(project_id)
            run_id = await orch.start_run(request, orch.wt.repo)
            self.run_store.set_run_project(run_id, project_id)
            return run_id

    def snapshot(self, run_id: str) -> RunSnapshot:
        """Bellekteki ya da runs.db'deki görüntü; bilinmeyen koşu → RunNotFound."""
        project_id = self.run_store.project_of_run(run_id)
        snap = (
            self.orchestrator(project_id).snapshot(run_id)
            if project_id is not None and project_id in self._orchestrators
            else None
        )
        if snap is None:
            snap = self.run_store.load_run(run_id)
            if snap is not None and (tasks := self.run_store.load_tasks(run_id)):
                snap.tasks = tasks
        if snap is None:
            raise RunNotFound(run_id)
        return snap

    async def resolve(self, run_id: str, req: ResolveRequest) -> None:
        """Kullanıcı kararı. Bilinmeyen koşu → RunNotFound; uygunsuz → DecisionRejected.

        Bu süreçte yürümeyen koşu (yeniden başlatma sonrası ESCALATED/INTERRUPTED): ABORT runs.db
        üzerinden iptal edip temizler. Görev eskalasyonlu ESCALATED koşuda görev kararları
        (retry/switch_profile_retry/skip) için koşu kalıcı kayıttan yeniden devralınır
        (`Orchestrator.adopt_run`) ve karar canlı koşudaki gibi uygulanır; devralınamayan
        durumlar → RunNotResumable (worktree yok → RunWorktreeMissing, proje yok →
        RunProjectUnavailable; hepsi 409).
        """
        project_id = self.run_store.project_of_run(run_id)
        if project_id is None:
            raise RunNotFound(run_id)
        if run_id in self._adopt_locks:
            # Devralma/ayrık iptal sürüyor: bitmesini bekle (yarım kurulu koşuya karar sızmasın).
            async with self._run_lock(run_id):
                pass
        orch = self._orchestrators.get(project_id)
        if orch is not None and orch.has_run(run_id):
            await orch.resolve(run_id, req)
            return
        snap = self.run_store.load_run(run_id)
        if snap is None:
            raise RunNotFound(run_id)
        if is_terminal_run(snap.state):
            raise DecisionRejected(f"run finished ({snap.state.value})")
        if req.action is ResolveAction.ABORT:
            await self._abort_detached(run_id, project_id)
            return
        if snap.state is not RunState.ESCALATED or req.action not in _TASK_DECISIONS:
            raise RunNotResumable(
                f"run is not executing in this process ({snap.state.value}); can only be cancelled"
            )
        await self._adopt_and_resolve(run_id, project_id, req)

    @contextlib.asynccontextmanager
    async def _run_lock(self, run_id: str) -> AsyncGenerator[None]:
        """Koşu başına kilit (devralma ve ayrık iptal aynı kilidi kullanır); son kullanıcı
        çıkınca kayıt silinir (sızıntı yok)."""
        lock, users = self._adopt_locks.get(run_id) or (asyncio.Lock(), 0)
        self._adopt_locks[run_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._adopt_locks[run_id]
            if users <= 1:
                del self._adopt_locks[run_id]
            else:
                self._adopt_locks[run_id] = (lock, users - 1)

    async def _adopt_and_resolve(self, run_id: str, project_id: str, req: ResolveRequest) -> None:
        """ESCALATED koşuyu devralıp kararı uygular; koşu başına kilit altında (iptal ile aynı
        kilit: çift tıklama ve retry/cancel yarışı güvenli). Karar devralmadan önce doğrulanır;
        devralındıktan sonra reddedilirse koşu bellekten çıkarılır."""
        project = self.run_store.get_project(project_id)
        if project is None or not Path(project.path).is_dir():
            raise RunProjectUnavailable("the run's project is not registered or its repo is gone")
        async with self._run_lock(run_id):
            if run_id in self._detached_aborts:
                raise DecisionRejected("cancellation in progress")
            orch = self.orchestrator(project_id)
            adopted_here = not orch.has_run(run_id)
            if adopted_here:
                await orch.adopt_run(run_id, req)
            try:
                await orch.resolve(run_id, req)
            except BaseException:
                if adopted_here:
                    await orch.release_adopted(run_id)
                raise

    async def _abort_detached(self, run_id: str, project_id: str) -> None:
        async with self._run_lock(run_id):
            if run_id in self._detached_aborts:
                raise DecisionRejected("cancellation in progress")
            orch = self._orchestrators.get(project_id)
            if orch is not None and orch.has_run(run_id):
                await orch.resolve(run_id, ResolveRequest(action=ResolveAction.ABORT))
                return  # arada devralınmış: canlı koşu yolu
            self._detached_aborts.add(run_id)
            try:
                wt: WorktreeManager | None = None
                project = self.run_store.get_project(project_id)
                if project is not None and Path(project.path).is_dir():
                    wt = self.worktrees(project_id)
                await abort_detached(self.run_store, wt, run_id, on_event=self._dispatch)
            finally:
                self._detached_aborts.discard(run_id)

    # --- yaşam döngüsü ------------------------------------------------------------------------

    async def reconcile_all(self) -> ReconcileReport:
        """Açılış: önce birleştirme onayı/birleştirme sırasında kesilmiş ama base dala zaten
        girmiş koşuları COMPLETED kapat; sonra yarım koşuları projeden bağımsız bir kez kes
        (kayıtlı proje olmasa da); en son her kayıtlı proje için sahipsiz worktree'leri temizle
        (toplu rapor)."""
        completed = await self._settle_merged()
        report = ReconcileReport(
            interrupted_runs=interrupt_half_runs(self.run_store), completed_runs=completed
        )
        for project in self.run_store.list_projects():
            if not Path(project.path).is_dir():
                continue  # repo taşınmış/silinmiş: kayıt kalır, kullanıcı kaldırabilir
            try:
                await collect_orphan_worktrees(self.run_store, self.worktrees(project.id), report)
            except (GitError, OSError, ValueError):
                # bozuk bir proje daemon açılışını engellemez
                logger.warning("worktree GC failed: project %s", project.id, exc_info=True)
        for run_id in completed:  # worktree'ler yukarıdaki GC'de gitti; checkpoint ref'leri
            project_id = self.run_store.project_of_run(run_id)
            if project_id is None:
                continue
            try:
                await self.worktrees(project_id).cleanup_run(run_id, [])
            except (GitError, OSError, ValueError, ProjectNotFound):
                logger.warning("run %s: checkpoint cleanup failed", run_id, exc_info=True)
        return report

    async def _settle_merged(self) -> list[str]:
        pending: dict[str, list[str]] = {}
        for snap in self.run_store.list_runs({RunState.AWAITING_MERGE_APPROVAL}):
            project_id = self.run_store.project_of_run(snap.run_id)
            if project_id is not None and snap.merge_head:
                pending.setdefault(project_id, []).append(snap.run_id)
        settled: list[str] = []
        for project_id, run_ids in pending.items():
            project = self.run_store.get_project(project_id)
            if project is None or not Path(project.path).is_dir():
                continue
            try:
                wt = self.worktrees(project_id)
                base_branch = load_project_config(wt.repo / PROJECT_CONFIG_REL).base_branch
                settled += await settle_merged_runs(self.run_store, wt, base_branch, run_ids)
            except (ConfigError, GitError, OSError, ValueError):
                logger.warning("merge reconciliation failed: %s", project_id, exc_info=True)
        return settled

    async def shutdown(self) -> None:
        for orch in list(self._orchestrators.values()):
            await orch.shutdown()
        self._listeners.clear()
