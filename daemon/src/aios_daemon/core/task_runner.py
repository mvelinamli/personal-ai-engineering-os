"""Tek görevin token-optimize kontrol döngüsü: K0–K6 (ARCHITECTURE.md §5.B–C, ADR-001).

worktree → checkpoint → taze işçi → K0 precheck (scope dahil) → K1 autofix → K2 kapı (baseline
düşülür) → K3 sıkıştırma | K4 kademeli denetim → K5/K6 yeniden deneme kararı → onayda tek commit
→ `STAGING` (staging dalına uygulama, `TaskDeps.stage`; ADR-005 D3) → `APPROVED` ya da
`ESCALATED`.

Kapının izlenen dosyalara dokunması geri alınır (ADR-005 D4): kapıdan önce ağacın anlık
görüntüsü alınır, kapıdan sonra (ve commit'ten hemen önce bir kez daha) görüntüye dönülür; böylece
commit'lenen içerik bire bir kapının girdisidir.

Karar mantığı saf `control_loop` / `failure_digest` modüllerindedir; burada yalnızca I/O ve
bağlama yapılır. Her durum değişimi `state_machine.transition_task` ile doğrulanır, `RunStore`'a
yazılır ve olay olarak yayınlanır. Somut sürücü import edilmez; havuz dışarıdan gelir.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from aios_daemon.contracts.blackboard import ReviewFinding, TaskContract, VerifierVerdict
from aios_daemon.contracts.config import ModelRef, Profile, ProjectConfig, RoutingPolicy
from aios_daemon.contracts.control import FailureDigest, FixPacket, VerificationPlan, VerifyTier
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.lab import TERMINAL_TASK_STATES, PrimaryFirstAttempt, is_first_pass
from aios_daemon.contracts.lab import TaskOutcome as LabTaskOutcome
from aios_daemon.contracts.run import EscalationReason, TaskRecord, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry, FailureTag
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.core.agents import AgentRunner
from aios_daemon.core.compressor import compress_failure
from aios_daemon.core.control_loop import (
    blocking_findings,
    build_fix_packet,
    choose_verification,
    decide_after_failure,
    decide_after_verdict,
    precheck,
    worker_invoke_failure,
)
from aios_daemon.core.failure_digest import fingerprint
from aios_daemon.core.gate_runner import GateBaseline, GateOutcome, run_autofix, run_gates
from aios_daemon.core.router import UnknownProfile, select_profile
from aios_daemon.core.state_machine import can_transition_task, transition_task
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.integrator import carry_over
from aios_daemon.workspace.scope_guard import find_violations
from aios_daemon.workspace.worktree import (
    TreeSnapshotError,
    WorkCommitError,
    WorktreeManager,
    restore_tree_if_changed,
    snapshot_tree,
)

# (event_type, payload) — payload `task_id` taşır; orkestratör kalıcılaştırır ve yayınlar.
EventSink = Callable[[str, dict[str, Any]], None]
# Taban commit'in kapı hata kümesi (BaselineCache arkasında, (base_sha, gates_hash) başına bir kez).
BaselineProvider = Callable[[Path], Awaitable[GateBaseline]]


@dataclass(frozen=True)
class StageResult:
    """`TaskDeps.stage` sonucu (ADR-005 D3, D4).

    `approved`: commit staging'e indi (`ff` / yeşil kapılı `picked`) ya da uygulanacak bir şey yoktu
    (`empty`; `staged_commit` None). Aksi hâlde `reason` (`integration_conflict`,
    `integration_gate_failed`, `infra`) ve D9 FixPacket'i için `failure` (staging kapı digest'i ya
    da çakışma özeti) doludur."""

    approved: bool
    staged_commit: str | None = None
    reason: EscalationReason | None = None
    failure: FailureDigest | None = None
    conflict_files: list[str] = field(default_factory=list[str])


# Onaylı görev commit'ini staging'e uygular (koşu başına tek kilit altında; orkestratör).
StageFn = Callable[[TaskRecord, str | None], Awaitable[StageResult]]
# Doğrulanmış güncel staging HEAD'i (`RunSnapshot.staging_head`, staging kilidi altında okunur).
StagingBaseFn = Callable[[], Awaitable[str]]

logger = logging.getLogger(__name__)

_SOURCE_TAG: dict[str, FailureTag] = {
    "blocked": "worker_blocked",
    "no_progress": "no_progress",
    "infra": "infra_error",
    "scope": "scope_violation",
    "gate": "gate_fail",
    "verifier": "verifier_reject",
}
_SOURCE_REASON: dict[str, EscalationReason] = {
    "blocked": EscalationReason.BLOCKED,
    "no_progress": EscalationReason.NO_PROGRESS,
    "infra": EscalationReason.INFRA,
}


@dataclass
class TaskDeps:
    """Bir koşunun görevleri arasında paylaşılan bağımlılıklar."""

    agents: AgentRunner
    pool: ProviderPool
    policy: RoutingPolicy
    project: ProjectConfig
    wt: WorktreeManager
    run_store: RunStore
    lab_store: LabStore | None
    baseline: BaselineProvider
    emit: EventSink
    stage: StageFn
    staging_base: StagingBaseFn


@dataclass
class TaskOutcome:
    record: TaskRecord
    info: WorktreeInfo | None
    commit: str | None = None  # onaylanan işin görev dalındaki commit'i
    minor_findings: list[ReviewFinding] = field(default_factory=list[ReviewFinding])
    last_failure: FailureDigest | None = None
    # Birincil 1. denemenin özeti (ADR-007 D3.1/D6: ShadowJob.primary). 1. deneme hiç koşmadıysa
    # ya da işçi/denetçi ModelRef'i çözülemediyse None.
    first_attempt: PrimaryFirstAttempt | None = None
    # 1. denemenin `contracts.lab.is_first_pass` sonucu; 1. deneme koşmadıysa None.
    first_pass: bool | None = None


@dataclass
class _AttemptTrace:
    """Bir denemenin "ilk denemede geçti" ölçütüne ve gölge karşılaştırmasına giren ham verisi
    (ADR-007 D6). Yalnız 1. deneme saklanır (`TaskRunner._first`)."""

    attempt: int
    worker_chain: list[ModelRef]
    worker_provider: str = ""
    worker_model: str = ""
    precheck_passed: bool = False
    gate_passed: bool | None = None
    verify_tier: VerifyTier | None = None
    verifier_profile: str | None = None
    verifier_provider: str = ""
    verifier_model: str = ""
    blocking_findings: int | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    prompt_chars: int = 0
    duration_ms: int = 0
    lines_changed: int = 0

    @property
    def first_pass(self) -> bool:
        return is_first_pass(
            precheck_passed=self.precheck_passed,
            gate_passed=self.gate_passed,
            verify_tier=self.verify_tier,
            blocking_findings=self.blocking_findings,
        )


def resolve_ref(
    pool: ProviderPool, chain: list[ModelRef], provider: str, model: str
) -> ModelRef | None:
    """Çağrıyı yanıtlayan (sağlayıcı, somut model) → zincirdeki `ModelRef` (takma ad). Somut model
    eşleşmesi önceliklidir; yoksa aynı sağlayıcının ilk adayı; hiçbiri yoksa None."""
    same = [ref for ref in chain if ref.provider == provider]
    exact = [ref for ref in same if pool.model_id(ref) == model]
    hits = exact or same
    return hits[0] if hits else None


def escalation_reason_for(
    failure: FailureDigest, previous: FailureDigest | None
) -> EscalationReason:
    """`decide_after_failure` ile aynı öncelik: erken kaynak → tekrar eden iz → tavan."""
    reason = _SOURCE_REASON.get(failure.source)
    if reason is not None:
        return reason
    if previous is not None and previous.fingerprint == failure.fingerprint:
        return EscalationReason.REPEATED_FINGERPRINT
    return EscalationReason.MAX_ATTEMPTS


def _infra_failure(where: str, exc: BaseException) -> FailureDigest:
    return FailureDigest(
        source="infra",
        fingerprint=fingerprint("infra", [where]),
        summary=f"{where}: {type(exc).__name__}: {exc}"[:1500],
    )


class TaskRunner:
    """Tek görev; `run()` ilk koşu, `resume()` ESCALATED görevi taze işçiyle sürdürür."""

    def __init__(self, run_id: str, contract: TaskContract, deps: TaskDeps) -> None:
        self.run_id = run_id
        self.contract = contract
        self.deps = deps
        self.record = TaskRecord(task_id=contract.task_id, state=TaskState.PENDING)
        self.info: WorktreeInfo | None = None
        self._profile = self._worker_profile(contract.assigned_profile)
        # switch_to_fallback sonrası zincirin kalan kısmı (None → adlandırılmış profil).
        self._profile_spec: Profile | None = None
        self._prev_failure: FailureDigest | None = None
        self._last_failure: FailureDigest | None = None
        self._last_verdict: VerifierVerdict | None = None
        self._last_ckpt: str | None = None
        self._prev_diff_hash: str | None = None
        self._prior_plan: VerificationPlan | None = None
        self._prior_verdict: VerifierVerdict | None = None
        self._minor: list[ReviewFinding] = []
        self._baseline = GateBaseline()
        self._baseline_ready = False
        # Son kapının girdisi (anlık görüntü ağacı); commit'ten hemen önce yeniden karşılaştırılır.
        self._gate_tree: str | None = None
        # Son `commit_work` çıktısı ve görev STAGING'de mi düştü (ADR-005 D9 yeniden açılış).
        self._work_commit: str | None = None
        self._staging_failed = False
        # D9: yeniden açılan ağaca henüz taşınmamış eski commit + o anki staging hatası. Yalnız
        # `carry_over` başarıyla bitince temizlenir; baseline ya da taşıma düşerse sonraki
        # RETRY taşımayı yeniden dener (eski iş yalnız checkpoint ref'inde kalıp kaybolmaz).
        self._pending_carry: tuple[str, FailureDigest | None] | None = None
        # ADR-007 C: süren denemenin ham verisi, 1. denemenin dondurulmuş hâli ve görev en az bir
        # kez staging KAPISINDA düştü mü (yeniden açılışta sıfırlanmaz; task_outcomes).
        self._trace: _AttemptTrace | None = None
        self._first: _AttemptTrace | None = None
        self._first_attempt: PrimaryFirstAttempt | None = None
        self._ever_staging_failed = False

    # --- yardımcılar --------------------------------------------------------------------------

    def _worker_profile(self, name: str) -> str:
        if name in self.deps.policy.profiles:
            return name
        try:
            return select_profile(self.deps.policy, self.contract.task_category, "worker")
        except UnknownProfile:
            return name  # AgentRunner 'unavailable' döner → infra eskalasyonu

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        self.deps.emit(event_type, {"task_id": self.contract.task_id, **payload})

    def _persist(self) -> None:
        self.deps.run_store.upsert_task(self.run_id, self.record)

    def _to(self, target: TaskState, **extra: Any) -> None:
        source = self.record.state
        self.record.state = transition_task(source, target)
        self._persist()
        if target in TERMINAL_TASK_STATES:
            self._record_outcome()
        self._emit(
            "task.state_changed",
            {"from": source.value, "to": target.value, "attempt": self.record.attempt, **extra},
        )

    # --- AI Lab görev sonucu / 1. deneme (ADR-007 D6, D7) --------------------------------------

    @property
    def first_attempt(self) -> PrimaryFirstAttempt | None:
        """Birincil 1. deneme özeti (gölge `ShadowJob.primary`; S adımı tüketir)."""
        return self._first_attempt

    @property
    def first_pass(self) -> bool | None:
        return self._first.first_pass if self._first is not None else None

    def _close_trace(self) -> None:
        """Süren denemeyi kapatır; 1. denemeyse dondurur. Terminal geçişten ÖNCE çağrılır
        (görev sonucu `first_pass`'i okur)."""
        trace, self._trace = self._trace, None
        if trace is None or trace.attempt != 1 or self._first is not None:
            return
        self._first = trace
        self._first_attempt = self._build_first_attempt(trace)

    def _build_first_attempt(self, t: _AttemptTrace) -> PrimaryFirstAttempt | None:
        pool = self.deps.pool
        worker = resolve_ref(pool, t.worker_chain, t.worker_provider, t.worker_model)
        if worker is None:
            return None  # işçi çağrısı hiç sağlayıcıya ulaşmadı: karşılaştırılacak model yok
        verifier: ModelRef | None = None
        profile: str | None = None
        if t.verify_tier in ("light", "full"):
            spec = self.deps.policy.profiles.get(t.verifier_profile or "")
            chain = spec.chain() if spec is not None else []
            verifier = resolve_ref(pool, chain, t.verifier_provider, t.verifier_model)
            if verifier is None:
                return None  # denetçi çağrısı sağlayıcıya ulaşmadı: "aynı denetçi" kurulamaz
            profile = t.verifier_profile
        try:
            return PrimaryFirstAttempt(
                worker=worker,
                model_family=pool.family_of(t.worker_provider) or "",
                model_name=t.worker_model,
                precheck_passed=t.precheck_passed,
                gate_passed=t.gate_passed,
                verify_tier=t.verify_tier,
                verifier=verifier,
                verifier_profile=profile,
                blocking_findings=t.blocking_findings,
                tokens_in=t.tokens_in,
                tokens_out=t.tokens_out,
                prompt_chars=t.prompt_chars,
                duration_ms=t.duration_ms,
                lines_changed=t.lines_changed,
            )
        except ValidationError as exc:  # savunma: ölçüm görevi asla düşürmez
            logger.warning(
                "task %s: could not build first-attempt summary: %s", self.contract.task_id, exc
            )
            return None

    def lab_outcome(self) -> LabTaskOutcome | None:
        """lab.db `task_outcomes` satırı; görev terminal değilse None (ADR-007 D7)."""
        state = self.record.state
        if state not in TERMINAL_TASK_STATES:
            return None
        project = self.deps.project
        return LabTaskOutcome(
            run_id=self.run_id,
            task_id=self.contract.task_id,
            project_name=project.project_name,
            project_lang=project.primary_language,
            task_category=self.contract.task_category,
            assigned_profile=self._profile,
            policy_revision=self.deps.policy.policy_revision,
            final_state=state,
            attempts=self.record.attempt,
            escalation_reason=self.record.escalation_reason,
            first_verify_tier=self._first.verify_tier if self._first is not None else None,
            staging_failed=self._ever_staging_failed,
            first_pass=self.first_pass,
            finished_at=datetime.now(UTC),
        )

    def _record_outcome(self) -> None:
        """Terminal geçişte (ve terminal kalırken sonucu değişince) upsert; yazma hatası görevi
        etkilemez (analitik veri, günlüğe yazılır)."""
        store = self.deps.lab_store
        if store is None:
            return
        try:
            outcome = self.lab_outcome()
            if outcome is not None:
                store.record_task_outcome(outcome)
        except Exception as exc:
            logger.warning("task %s: could not write task_outcomes: %s", self.contract.task_id, exc)

    def _telemetry(self, tel: ExecutionTelemetry) -> None:
        self.record.telemetry_event_ids.append(tel.event_id)
        if self.deps.lab_store is not None:
            self.deps.lab_store.record(tel)

    def _compressor_profile(self) -> tuple[str, Profile] | None:
        try:
            name = select_profile(self.deps.policy, self.contract.task_category, "err_compressor")
        except UnknownProfile:
            return None
        return name, self.deps.policy.profiles[name]

    def adopt(
        self, record: TaskRecord, info: WorktreeInfo | None, *, work_commit: str | None = None
    ) -> None:
        """Yeniden başlatma sonrası kalıcı kayıttan devralma: kayıt ve (ESCALATED görevde) worktree
        bağlanır. `work_commit` verilirse görev staging'de düşmüştür (D9 yeniden açılışı). Bellek
        içi ince durum (son hata, checkpoint) kalıcı olmadığından `resume` FixPacket'siz sürer."""
        self.record = record.model_copy(deep=True)
        self.info = info
        if work_commit is not None:
            self._staging_failed = True
            self._work_commit = work_commit
            self._ever_staging_failed = (
                record.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
            )

    def mark(self, target: TaskState) -> bool:
        """Dışarıdan (abort / skip) durum değişimi; tabloda yoksa False."""
        if not can_transition_task(self.record.state, target):
            return False
        self._to(target)
        return True

    def outcome(self, commit: str | None = None) -> TaskOutcome:
        return TaskOutcome(
            record=self.record,
            info=self.info,
            commit=commit,
            minor_findings=list(self._minor),
            last_failure=self._last_failure,
            first_attempt=self._first_attempt,
            first_pass=self.first_pass,
        )

    def block(self, roots: list[str]) -> None:
        """ADR-005 D8: `PENDING` → `BLOCKED_UPSTREAM` ya da yalnız `blocked_by` değişimi. Durum
        makinesinde öz-geçiş yoktur; liste değişince olay `from == to` ile yeniden yayınlanır."""
        self.record.blocked_by = list(roots)
        if self.record.state is not TaskState.BLOCKED_UPSTREAM:
            self._to(TaskState.BLOCKED_UPSTREAM, blocked_by=list(roots))
            return
        self._persist()
        state = TaskState.BLOCKED_UPSTREAM.value
        self._emit(
            "task.state_changed",
            {"from": state, "to": state, "attempt": self.record.attempt, "blocked_by": list(roots)},
        )

    def unblock(self) -> None:
        """Engelleyicilerin tümü `APPROVED`: `BLOCKED_UPSTREAM` → `PENDING` (`blocked_by: []`)."""
        self.record.blocked_by = []
        self._to(TaskState.PENDING, blocked_by=[])

    def skip(self) -> None:
        """Atası `SKIPPED` olan bekleyen görev (zincirleme atlama)."""
        self.record.blocked_by = []
        self._to(TaskState.SKIPPED)

    # --- worktree -----------------------------------------------------------------------------

    def _bind(self, info: WorktreeInfo) -> None:
        self.info = info
        self.record.worktree_path = info.path
        self.record.branch = info.branch
        self.record.base_commit = info.base_commit  # ADR-005 D2: görevin açıldığı staging HEAD'i

    def _warn_gate_modified(self, paths: list[str], where: str) -> None:
        """ADR-005 D4/M6: kapı (ya da baseline) izlenen/izlenmeyen dosyaları değiştirdi, geri
        alındı. Yük `gate_modified_tracked` (ilk 5 yol; `kept_worktrees` gibi liste alanı)."""
        self._emit(
            "task.progress",
            {
                "kind": "warning",
                "summary": f"{where} modified/produced files; reverted",
                "gate_modified_tracked": paths,
            },
        )

    async def _take_baseline(self) -> FailureDigest | None:
        """K2 baseline işçi dokunmadan önce alınır; (base_sha, gates_hash) başına önbellekli. Bu
        ağaç uygun değilse (HEAD≠base) geçici temiz ağaçta; kirli ağaçta asla. Görev ağacında
        hesaplanırsa kapının değişiklikleri geri alınır (ADR-005 D4); görüntü hatası → infra."""
        assert self.info is not None
        workdir = Path(self.info.path)
        try:
            tree = await snapshot_tree(workdir)
            self._baseline = await self.deps.baseline(workdir)
            changed = await restore_tree_if_changed(workdir, tree)
        except TreeSnapshotError as exc:
            return _infra_failure("baseline snapshot", exc)
        if changed:
            self._warn_gate_modified(changed, "Baseline gate")
        self._baseline_ready = True
        return None

    # --- giriş noktaları ----------------------------------------------------------------------

    async def run(self, base: str) -> TaskOutcome:
        """`base`: görevin açılacağı doğrulanmış staging HEAD'i (ADR-005 D2)."""
        self._persist()
        self._bind(await self.deps.wt.create(self.run_id, self.contract.task_id, base))
        assert self.info is not None
        info = self.info
        self._to(TaskState.WORKTREE_READY, worktree=info.path, base_commit=info.base_commit)
        if (failure := await self._take_baseline()) is not None:
            self._last_failure = failure
            return self._escalate(failure, EscalationReason.INFRA)
        budget = min(self.contract.max_attempts, self.deps.policy.verification.max_attempts)
        return await self._loop(None, budget)

    async def resume(self, *, profile_override: str | None = None) -> TaskOutcome:
        """ESCALATED → taze işçi (Ölü İşçi Kuralı); yeni bir deneme bütçesi açılır.

        Görev `STAGING`'de düştüyse (çakışma / staging kapısı / staging altyapısı) ADR-005 D9:
        worktree güncel `staging_head`'den yeniden açılır, eski commit taşınmaya çalışılır."""
        if self.record.state is not TaskState.ESCALATED or self.info is None:
            raise ValueError(f"task cannot be retried: {self.record.state.value}")
        if profile_override is not None:
            if profile_override not in self.deps.policy.profiles:
                raise ValueError(f"profile not defined: {profile_override}")
            self._profile = profile_override
            self._profile_spec = None
        if self.record.base_commit and self.info.base_commit != self.record.base_commit:
            # Taban kalıcı kayıttan gelir (worktree HEAD'inden değil).
            self.info = self.info.model_copy(update={"base_commit": self.record.base_commit})
        if self._staging_failed:
            if (early := await self._reopen_from_staging()) is not None:
                return early
        elif not self._baseline_ready:
            self._to(TaskState.WORKTREE_READY, worktree=self.info.path)
            if (failure := await self._take_baseline()) is not None:
                self._last_failure = failure
                return self._escalate(failure, EscalationReason.INFRA)
        if self._pending_carry is not None:
            if self.record.state is TaskState.ESCALATED:
                self._to(TaskState.WORKTREE_READY, worktree=self.info.path)
            if (early := await self._carry_pending()) is not None:
                return early
        fix: FixPacket | None = None
        if self._last_failure is not None and self._last_ckpt is not None:
            fix = build_fix_packet(
                self.contract,
                self.record.attempt + 1,
                self._last_failure,
                self._last_ckpt,
                self._last_verdict if self._last_failure.source == "verifier" else None,
                self.deps.policy.verification,
            )
        self._prev_failure = None
        self._prev_diff_hash = None
        self.record.escalation_reason = None
        budget = self.record.attempt + min(
            self.contract.max_attempts, self.deps.policy.verification.max_attempts
        )
        return await self._loop(fix, budget)

    async def _reopen_from_staging(self) -> TaskOutcome | None:
        """ADR-005 D9. Eski commit checkpoint ref'inde saklanır, eski worktree (force'suz) ve dalı
        kaldırılır, güncel `staging_head`'den (staging kilidi altında okunur) yeni worktree
        açılır ve `TaskRecord.base_commit` güncellenir. Eski commit `cherry-pick --no-commit` ile
        temiz uygulanırsa ağaçta kalır (FixPacket staging digest'ini taşır); çakışırsa iş boş
        başlar ve FixPacket'e çakışan dosyalar yazılır. Kaldırma/açma başarısızsa görev ESCALATED
        kalır (uyarı olayı; durum değişmez) ve `TaskOutcome` döner; aksi hâlde None."""
        assert self.info is not None
        wt = self.deps.wt
        old, old_commit = self.info, self._work_commit
        # Sızıntı yok (NIT-1): yeni ağaç eskisiyle AYNI yol (`root/<run>/<task>`) ve dalla
        # (`aios/<run>/<task>`) açılır; kaldırma ile `_bind` arasında iptal olursa `self.info`
        # (eski) yine aynı yolu/dalı gösterir ve `_cleanup` → `remove` (yol yoksa yalnız `prune` +
        # `branch -D`) hem açılmış hem açılmamış ağacı temizler.
        try:
            if old_commit is not None:
                await wt.keep_commit(old, f"staged-a{self.record.attempt}", old_commit)
            await wt.remove(old, force=False)
            base = await self.deps.staging_base()
            info = await wt.create(self.run_id, self.contract.task_id, base)
        except (GitError, OSError) as exc:
            self.record.escalation_reason = EscalationReason.INFRA
            self._persist()
            self._record_outcome()  # durum ESCALATED kalır, neden değişti
            self._emit(
                "task.progress",
                {
                    "kind": "warning",
                    "summary": f"reopen (ADR-005 D9) failed: {exc}"[:500],
                },
            )
            return self.outcome()
        # Yeni ağaç açıldı: yeniden açılış bir daha gerekmez; eski commit ise taşınana dek
        # `_pending_carry`'de bekler (MINOR-1: baseline/taşıma düşerse sonraki RETRY yeniden dener).
        self._staging_failed = False
        self._work_commit = None
        self._gate_tree = None
        if old_commit is not None:
            self._pending_carry = (old_commit, self._last_failure)
        self._bind(info)
        self._to(
            TaskState.WORKTREE_READY,
            worktree=info.path,
            base_commit=info.base_commit,
            reopened=True,
        )
        self._baseline_ready = False  # yeni ağaçta yeniden (önbellekli) alınır
        if (failure := await self._take_baseline()) is not None:
            self._last_failure = failure
            return self._escalate(failure, EscalationReason.INFRA)
        return None

    async def _carry_pending(self) -> TaskOutcome | None:
        """D9: bekleyen eski commit'i yeniden açılmış ağaca `cherry-pick --no-commit` ile taşır.
        Git hatasında ağaç HEAD'e döner (`carry_over`), görev `ESCALATED(infra)` olur ve taşıma
        bekler (sonraki RETRY yeniden dener). Başarıda (temiz ya da çakışmalı) bekleyen kayıt
        temizlenir ve FixPacket kaynağı hazırlanır."""
        assert self.info is not None and self._pending_carry is not None
        info = self.info
        old_commit, prior = self._pending_carry
        try:
            conflicts = await carry_over(info, old_commit)
        except (GitError, OSError) as exc:
            failure = _infra_failure("could not carry previous commit onto the new base", exc)
            self._last_failure = failure
            return self._escalate(failure, EscalationReason.INFRA)
        self._pending_carry = None
        new_base = info.base_commit[:12]
        head = (
            "The previous attempt could not land on staging; "
            f"work reopened from the current staging HEAD ({new_base})"
        )
        if conflicts:
            shown = ", ".join(conflicts[:10])
            self._last_failure = FailureDigest(
                source="gate",
                fingerprint=fingerprint("gate", ["integration_conflict", *conflicts]),
                summary=(
                    f"{head} and starts EMPTY: the previous commit could not be applied to the "
                    f"new base without conflicts. Conflicting files: {shown}. "
                    "Redo the change on top of the current code."
                )[:1500],
                focus_files=conflicts[:10],
            )
        elif prior is not None:
            self._last_failure = prior.model_copy(
                update={
                    "summary": (
                        f"{head}; the previous change is kept in the working tree. "
                        f"Staging error:\n{prior.summary}"
                    )[:1500]
                }
            )
        return None

    # --- K0–K6 --------------------------------------------------------------------------------

    async def _loop(self, fix: FixPacket | None, max_attempts: int) -> TaskOutcome:
        assert self.info is not None
        info = self.info
        workdir = Path(info.path)
        deps = self.deps
        vpolicy = deps.policy.verification
        while True:
            self.record.attempt += 1
            attempt = self.record.attempt
            ckpt = await deps.wt.checkpoint(info, attempt)  # Invariant 2: her turdan önce
            self._last_ckpt = ckpt
            spec = self._profile_spec or deps.policy.profiles.get(self._profile)
            trace = _AttemptTrace(attempt, spec.chain() if spec is not None else [])
            self._trace = trace
            self._to(
                TaskState.WORKING,
                profile=self._profile,
                fallback=self._profile_spec is not None,
            )

            call = await deps.agents.work(
                self.contract,
                workdir,
                fix,
                profile=self._profile,
                attempt=attempt,
                profile_spec=self._profile_spec,
            )
            tel = call.telemetry
            trace.worker_provider, trace.worker_model = call.result.provider, call.result.model
            trace.tokens_in, trace.tokens_out = tel.tokens_in, tel.tokens_out
            trace.prompt_chars, trace.duration_ms = tel.prompt_chars, tel.duration_ms
            failure: FailureDigest | None = None
            verdict: VerifierVerdict | None = None
            restore = False

            if call.parsed is None:
                # Sürücü düzeyi hata: yarım düzenlemeler geri alınır, sonraki deneme yedeğe.
                failure = worker_invoke_failure(
                    call.result.error_kind, call.result.error_detail[:500]
                )
                restore = True
            else:
                self._to(TaskState.PRECHECK)
                diff = await deps.wt.diff_stats(info)
                violations = find_violations(
                    diff.paths, self.contract.allowed_paths, deps.project.protected_paths
                )
                failure = precheck(call.parsed, diff, violations, self._prev_diff_hash)
                self._prev_diff_hash = diff.diff_hash
                tel = tel.model_copy(
                    update={
                        "lines_added": sum(f.added for f in diff.files),
                        "lines_deleted": sum(f.deleted for f in diff.files),
                    }
                )
                restore = failure is not None and failure.source == "scope"
                trace.lines_changed = tel.lines_added + tel.lines_deleted
                trace.precheck_passed = failure is None
                if failure is None:
                    self._to(TaskState.AUTOFIX)
                    await run_autofix(workdir, deps.project)
                    self._to(TaskState.GATE_CHECKING)
                    try:
                        gate = await self._gate(workdir, attempt)
                    except TreeSnapshotError as exc:
                        # Görüntü olmadan kapı sonucu kullanılamaz (ADR-005 D4/M2): infra.
                        failure = _infra_failure("gate snapshot", exc)
                        self._telemetry(tel.model_copy(update={"failure_tag": "infra_error"}))
                        self._close_trace()
                        self.record.fingerprints.append(failure.fingerprint)
                        self._last_failure = failure
                        return self._escalate(failure, EscalationReason.INFRA)
                    tel = tel.model_copy(update={"gate_passed": gate.passed})
                    trace.gate_passed = gate.passed
                    if not gate.passed:
                        self._to(TaskState.COMPRESSING_ERR)
                        failure = await self._compress(gate, attempt)
                        tel = tel.model_copy(update={"compressor": failure.compressor})
                    else:
                        failure, verdict, approved = await self._verify(
                            call.result.provider, ckpt, attempt
                        )
                        if approved:
                            self._telemetry(tel)
                            self._close_trace()
                            return await self._approve(tel)

            if failure is not None and failure.source in _SOURCE_TAG:
                tel = tel.model_copy(update={"failure_tag": _SOURCE_TAG[failure.source]})
            self._telemetry(tel)
            self._close_trace()
            assert failure is not None

            # K5/K6
            decision = decide_after_failure(failure, attempt, max_attempts, self._prev_failure)
            self.record.fingerprints.append(failure.fingerprint)
            self._last_failure = failure
            self._last_verdict = verdict
            self._to(TaskState.RETRY_CHECK, decision=decision.action, reason=decision.reason)
            if restore:
                # Yarım (sürücü hatası) ya da kapsam dışı düzenlemeler, yeniden denemede de
                # eskalasyonda da checkpoint'e geri alınır: sonraki checkpoint'e sızmazlar.
                await deps.wt.restore(info, ckpt)
            if failure.switch_to_fallback:
                self._switch_to_fallback(call.result.provider, call.result.model)
            if decision.action == "escalate":
                return self._escalate(failure, escalation_reason_for(failure, self._prev_failure))
            fix = build_fix_packet(self.contract, attempt + 1, failure, ckpt, verdict, vpolicy)
            self._prev_failure = failure

    def _switch_to_fallback(self, provider: str, model: str) -> None:
        """K6: şema/zaman aşımı/çökme → sonraki deneme zincirde başarısız adaydan sonrakiyle."""
        current = self._profile_spec or self.deps.policy.profiles.get(self._profile)
        if current is None:
            return
        chain = current.chain()
        same_provider = [i for i, ref in enumerate(chain) if ref.provider == provider]
        exact = [i for i in same_provider if self.deps.pool.model_id(chain[i]) == model]
        hits = exact or same_provider
        if not hits:
            return  # hangi adayın başarısız olduğu bilinmiyor: zincir korunur
        rest = chain[hits[0] + 1 :]
        if not rest:
            return  # yedek kalmadı: aynı zincirle denenir (tavan / parmak izi yine korur)
        self._profile_spec = Profile(candidates=rest)
        self._emit(
            "task.progress",
            {
                "kind": "fallback",
                "summary": f"next attempt uses fallback: {rest[0].provider}/{rest[0].model}",
                "from_provider": provider,
                "chain": [f"{r.provider}/{r.model}" for r in rest],
            },
        )

    async def _gate(self, workdir: Path, attempt: int) -> GateOutcome:
        """K2 kapısı, ADR-005 D4 geri alması ile: kapıdan önce (autofix ve yan ürün silme sonrası)
        anlık görüntü, kapıdan sonra (geçse de kalsa da) görüntüye dönüş + uyarı.
        Görüntü hatası → `TreeSnapshotError` (çağıran `infra`)."""
        tree = await snapshot_tree(workdir)
        gate = await run_gates(workdir, self.deps.project.gates, baseline=self._baseline)
        changed = await restore_tree_if_changed(workdir, tree)
        self._gate_tree = tree
        self._emit_gate(gate, attempt)
        if changed:
            self._warn_gate_modified(changed, "Gate")
        return gate

    def _emit_gate(self, gate: GateOutcome, attempt: int) -> None:
        self._emit(
            "gate.completed",
            {
                "attempt": attempt,
                "passed": gate.passed,
                "failed_gate": gate.failed_gate,
                "infra": gate.infra,
                "checks": [
                    {"name": r.name, "passed": r.passed, "duration_ms": r.duration_ms}
                    for r in gate.results
                ],
            },
        )

    async def _compress(self, gate: GateOutcome, attempt: int) -> FailureDigest:
        resolved = self._compressor_profile()
        if resolved is None:
            return (await compress_failure(gate, pool=None, profile=Profile())).digest
        name, profile = resolved
        agents = self.deps.agents

        def telemetry(
            req: InvokeRequest, res: InvokeResult, started: datetime
        ) -> ExecutionTelemetry:
            return agents.call_telemetry(
                "compressor", self.contract, attempt, req, res, started, profile_name=name
            )

        out = await compress_failure(
            gate, pool=self.deps.pool, profile=profile, telemetry_factory=telemetry
        )
        if out.telemetry is not None:
            self._telemetry(out.telemetry)
        return out.digest

    async def _verify(
        self, worker_provider: str, ckpt: str, attempt: int
    ) -> tuple[FailureDigest | None, VerifierVerdict | None, bool]:
        """K4/K5: (hata, karar, onay). Onayda hata None ve üçüncü değer True."""
        assert self.info is not None
        deps = self.deps
        vpolicy = deps.policy.verification
        diff = await deps.wt.diff_stats(self.info)  # autofix sonrası hâl
        plan = choose_verification(
            self.contract,
            diff,
            vpolicy,
            deps.project.critical_paths,
            prior_plan=self._prior_plan,
            has_prior_findings=self._prior_verdict is not None,
        )
        trace = self._trace
        if trace is not None:
            trace.verify_tier = plan.tier
        if plan.tier == "skip":
            self._emit("verifier.completed", {"attempt": attempt, "tier": "skip", "approved": True})
            return None, None, True

        self._to(TaskState.VERIFYING, tier=plan.tier, delta=plan.delta_mode)
        diff_text = await deps.wt.diff_text(self.info, since=ckpt if plan.delta_mode else None)
        vcall = await deps.agents.verify(
            self.contract,
            Path(self.info.path),
            diff_text,
            "all passed",
            tier=plan.tier,
            worker_family=deps.pool.family_of(worker_provider),
            delta_of=self._prior_verdict if plan.delta_mode else None,
            attempt=attempt,
        )
        verdict = vcall.parsed
        if trace is not None:
            trace.verifier_profile = vcall.telemetry.profile_name
            trace.verifier_provider, trace.verifier_model = (
                vcall.result.provider,
                vcall.result.model,
            )
            trace.blocking_findings = vcall.telemetry.blocking_findings
        if verdict is None:
            self._telemetry(vcall.telemetry)
            self._emit(
                "verifier.completed",
                {"attempt": attempt, "tier": plan.tier, "error": vcall.result.error_kind},
            )
            # Çapraz aile denetleyicisi yok / bozuk çıktı: model hatası değil, insan gerekir.
            return (
                FailureDigest(
                    source="infra",
                    fingerprint=fingerprint("infra", ["verifier", vcall.result.error_kind]),
                    summary=f"Verifier call failed: {vcall.result.error_kind}. "
                    f"{vcall.result.error_detail}"[:1500],
                ),
                None,
                False,
            )
        decision = decide_after_verdict(verdict, deps.policy.verification)
        approved = decision.action == "approve"
        self._telemetry(
            vcall.telemetry.model_copy(
                update={
                    "verifier_approved": approved,
                    "failure_tag": "none" if approved else "verifier_reject",
                }
            )
        )
        blocking = blocking_findings(verdict, vpolicy)
        self._minor = [f for f in verdict.findings if f not in blocking]
        self._emit(
            "verifier.completed",
            {
                "attempt": attempt,
                "tier": plan.tier,
                "delta": plan.delta_mode,
                "approved": approved,
                "blocking": len(blocking),
                "findings": [f.model_dump() for f in verdict.findings],
            },
        )
        if approved:
            return None, verdict, True
        self._prior_plan = plan
        self._prior_verdict = verdict
        return decision.failure, verdict, False

    async def _approve(self, worker_tel: ExecutionTelemetry | None = None) -> TaskOutcome:
        """Onay → tek commit → `STAGING` → `deps.stage` → `APPROVED` ya da `ESCALATED` (ADR-005 D3).

        Yarış koruması: kapı süreç grubunun kapıdan sonra da yazmış olabileceği (arka plana atılmış
        torun süreç) değişiklikler commit'ten hemen önce kapı girdisine bir kez daha döndürülür."""
        assert self.info is not None
        workdir = Path(self.info.path)
        try:
            if self._gate_tree is not None:
                late = await restore_tree_if_changed(workdir, self._gate_tree)
                if late:
                    self._warn_gate_modified(late, "Gate (after the gate finished)")
            commit = await self.deps.wt.commit_work(
                self.info, f"aios: {self.contract.task_id} {self.contract.title}"[:200]
            )
        except (TreeSnapshotError, WorkCommitError, GitError, OSError) as exc:
            # İşçi dalı/tabanı değiştirdi, görüntü doğrulanamadı ya da git/OS commit'i yazamadı
            # (ADR-005 D3): görev STAGING'e girmeden ESCALATED(infra); ağaç olduğu gibi kalır.
            failure = _infra_failure("could not write task commit", exc)
            self._last_failure = failure
            return self._escalate(failure, EscalationReason.INFRA)
        self._work_commit = commit
        self._to(TaskState.STAGING, commit=commit)
        res = await self.deps.stage(self.record, commit)
        if res.approved:
            self.record.staged_commit = res.staged_commit
            self._to(TaskState.APPROVED, commit=commit, staged_commit=res.staged_commit)
            return self.outcome(commit)
        self._staging_failed = True
        reason = res.reason or EscalationReason.INFRA
        if reason is EscalationReason.INTEGRATION_GATE_FAILED:
            # ADR-007 eksik 4: onaylı iş staging KAPISINDA (birleşik hâl) düştü. Görev sonucu
            # `staging_failed` taşır; onaylanan işçi satırı aynı event_id ile `gate_fail` olarak
            # yeniden yazılır (gate_passed görev kapısıdır ve True kalır). Çakışma/altyapı
            # bir "kademe kaçırması" değildir, işaretlenmez.
            self._ever_staging_failed = True
            if worker_tel is not None and self.deps.lab_store is not None:
                try:
                    self.deps.lab_store.record(
                        worker_tel.model_copy(update={"failure_tag": "gate_fail"})
                    )
                except Exception as exc:  # analitik veri görevi düşürmez
                    logger.warning(
                        "task %s: could not update worker row: %s", self.contract.task_id, exc
                    )
        failure = res.failure or FailureDigest(
            source="infra",
            fingerprint=fingerprint("infra", ["staging", reason.value]),
            summary=f"could not apply to staging: {reason.value}",
        )
        self._last_failure = failure
        self._last_verdict = None
        extra: dict[str, Any] = {"conflict_files": res.conflict_files} if res.conflict_files else {}
        return self._escalate(failure, reason, **extra)

    def _escalate(
        self, failure: FailureDigest, reason: EscalationReason, **extra: Any
    ) -> TaskOutcome:
        self.record.escalation_reason = reason
        self._to(
            TaskState.ESCALATED,
            reason=reason.value,
            source=failure.source,
            summary=failure.summary,
            **extra,
        )
        return self.outcome()
