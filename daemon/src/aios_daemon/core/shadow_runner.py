"""Gölge (shadow) A/B deney çalıştırıcısı (ADR-007 D1–D6; K1 b, K2 a, K4 b).

Daemon düzeyinde tek örnek. Birincil görev terminal olunca orkestratör ``offer`` ile örnekleme
kararını ister (saf ``lab/shadow_policy.should_sample``, 0 token); örneklenirse politika anlık
görüntüsü ``ShadowJob``'da **dondurulur**, görevin tabanı ``refs/aios/lab/<deney>`` ile
sabitlenir ve iş bellekteki kuyruğa (≤ ``SHADOW_QUEUE_MAX``) girer.

**Yalnız boşta** (K1 b, D3.2): kayıtlı etkinlik yoklayıcılarının (her orkestratörün
``is_busy``'si) hiçbiri meşgul değilken ve aynı anda en çok **bir** iş. Yeni üretim işi gelince
orkestratör ``preempt()`` çağırır: çalışan iş iptal edilir (sürücü/kapı süreç grupları mevcut
iptal yoluyla ölür), ağaç kaldırılır, deney ``preempted`` kaydedilir ve kuyruğa geri konmaz (D3.3).
Her LLM çağrısından hemen önce boşta koşulu yeniden denetlenir.

Hat (D6): başlangıç denetimi (güncel politikadan açık/kapalı + günlük tavan → ``dropped``; devre
baskısı / son 6 saatte ``quota_limit`` / bugün kota durdurması → ``skipped_quota``, 0 çağrı) →
yer tutucu (``begin_shadow_experiment``) → ``_lab`` ağacı → K2 baseline → aday işçi (``lane=
"shadow"``, yedek zinciri yok) → K0 precheck → K1 autofix → K2 kapı → kademe (``tier_source``) →
aynı denetçiyle salt okur K4 (kademe ``skip`` değilse) → kayıt → ağaç + ref kaldırma. Deney
başına en çok ``SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT`` (2) çağrı; her çağrıdan ÖNCE yer tutucu
``llm_calls`` bir artırılarak yeniden yazılır (D3.1).

Yan etkisizlik (D2): staging/base'e asla inmez — ``workspace.integrator``, ``commit_work`` ve
orkestratörün staging yolu kullanılmaz (import kuralı testi); gölge ağacında commit yapılmaz.
Deney hatası yutulur (``status="error"``); birincil akışa istisna sızmaz. Telemetri satırları
sözleşme kurucusu (``model_validate``) ile üretilir — ``model_copy(update=…)`` kullanılmaz
(``lane ↔ experiment_id`` doğrulayıcısı atlanmasın).

Model adları: deney kaydının ``*_model`` alanları ``ModelRef`` **takma adıdır** (yer tutucuyla
tutarlı; somut kimlik çağrıdan önce bilinmez); somut kimlik telemetri ``model_name``'dedir.
Duvar saati yalnız enjekte edilen ``now``'dan okunur (gün sınırı UTC).
"""

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import (
    SHADOW_QUEUE_MAX,
    ModelRef,
    Profile,
    ProjectConfig,
    RoutingPolicy,
)
from aios_daemon.contracts.control import VerifyTier
from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.lab import (
    SHADOW_REASON_DAILY_CAP,
    SHADOW_REASON_DISABLED,
    SHADOW_REASON_INTERRUPTED,
    PrimaryFirstAttempt,
    SampleDecision,
    ShadowExperimentRecord,
    ShadowJob,
    TierSource,
    shadow_stub_record,
)
from aios_daemon.contracts.run import TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry, FailureTag
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.core.agents import AgentRunner, failure_tag_of
from aios_daemon.core.control_loop import choose_verification, precheck
from aios_daemon.core.gate_runner import (
    BaselineCache,
    BaselineTreeError,
    gates_hash,
    run_autofix,
    run_gates,
)
from aios_daemon.drivers.pool import SHADOW_NO_SLOT, ProviderPool
from aios_daemon.lab import shadow_policy
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.scope_guard import find_violations
from aios_daemon.workspace.worktree import (
    LAB_RUN_ID,
    TreeSnapshotError,
    WorktreeManager,
    restore_tree_if_changed,
    snapshot_tree,
)

logger = logging.getLogger(__name__)

NowFn = Callable[[], datetime]
# Meşgul mü? (True → birincil iş var; gölge başlamaz / çalışan iptal edilir.)
ActivityProbe = Callable[[], bool]
# Koşu akışına bilgi amaçlı `task.progress` yükü (D2.6); koşu bitmişse çağıran yutar.
ShadowNotify = Callable[[dict[str, Any]], None]

# Gölge işçi telemetrisinin profil adı (birincil profillerin istatistiğine karışmaz; lane="shadow").
SHADOW_WORKER_PROFILE = "shadow_candidate"
# D3.5: son bu kadar sürede `quota_limit` devre olayı görülen sağlayıcıda gölge başlamaz.
RECENT_QUOTA_WINDOW = timedelta(hours=6)
# Durum nedeni etiketleri (içerik değil).
REASON_PREEMPTED = "primary_work"
REASON_QUEUE_FULL = "queue_full"
REASON_NO_SLOT = "no_shadow_slot"
REASON_PROVIDER_UNKNOWN = "provider_unknown"
REASON_CIRCUIT = "circuit_pressure"
REASON_RECENT_QUOTA = "recent_quota"
REASON_QUOTA_TODAY = "quota_today"
REASON_PIN_FAILED = "pin_failed"
REASON_VERIFIER_CIRCUIT = "verifier_circuit_open"
# Model kalitesini değil altyapıyı gösteren işçi çağrı hataları → deney `error` (istatistiğe
# girmez). `timeout`/`schema_error` birincilde de 1. denemeyi düşürür → aday "geçmedi".
_INFRA_KINDS = frozenset({"quota_limit", "auth_error", "unavailable", "crash"})
# Kontrol döngüsü kaynağı → telemetri etiketi (core/task_runner._SOURCE_TAG ile aynı eşleme).
_SOURCE_TAG: dict[str, FailureTag] = {
    "blocked": "worker_blocked",
    "no_progress": "no_progress",
    "infra": "infra_error",
    "scope": "scope_violation",
    "gate": "gate_fail",
    "verifier": "verifier_reject",
}


def _wall_now() -> datetime:
    return datetime.now(UTC)


def utc_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """``now``'ın UTC günü ``[başlangıç, bitiş)`` (ADR-007 D4: gün sınırı UTC)."""
    t = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    start = datetime(t.year, t.month, t.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


@dataclass(frozen=True)
class ShadowOffer:
    """Orkestratörün terminal görev için verdiği girdi (kuyruğa girişte dondurulur)."""

    run_id: str
    run_base: str  # koşunun base_commit'i: K2 baseline kaynağı (birincil ile aynı)
    task_base: str  # görevin açıldığı commit (TaskRecord.base_commit) → gölge tabanı
    contract: TaskContract
    primary: PrimaryFirstAttempt
    final_state: TaskState
    attempts: int
    policy: RoutingPolicy  # koşunun politika anlık görüntüsü
    project: ProjectConfig
    wt: WorktreeManager
    baselines: BaselineCache
    notify: ShadowNotify | None = None


@dataclass
class _Entry:
    job: ShadowJob
    offer: ShadowOffer


class _Preempted(Exception):
    """Boşta koşulu LLM çağrısından önce bozuldu (birincil iş geldi)."""


@dataclass
class _Progress:
    """Yer tutucunun güncel hâli (D3.1): her çağrıdan önce bir artırılarak yeniden yazılır."""

    started: datetime
    llm_calls: int = 0
    verify_tier: VerifyTier | None = None
    tier_source: TierSource | None = None
    verifier: ModelRef | None = None
    candidate_precheck_passed: bool | None = None
    candidate_gate_passed: bool | None = None
    candidate_tier_would_be: VerifyTier | None = None

    def stub_kwargs(self) -> dict[str, Any]:
        return {
            "llm_calls": self.llm_calls,
            "verify_tier": self.verify_tier,
            "tier_source": self.tier_source,
            "verifier": self.verifier,
            "candidate_precheck_passed": self.candidate_precheck_passed,
            "candidate_gate_passed": self.candidate_gate_passed,
            "candidate_tier_would_be": self.candidate_tier_would_be,
        }


@dataclass
class _Candidate:
    """Adayın ölçümleri (işçi + denetçi)."""

    tels: list[ExecutionTelemetry] = field(default_factory=list[ExecutionTelemetry])
    precheck_passed: bool | None = None
    gate_passed: bool | None = None
    blocking: int | None = None
    minor: int | None = None
    failure_tag: FailureTag | None = None
    lines_changed: int = 0

    def fields(self) -> dict[str, Any]:
        tin = [t.tokens_in for t in self.tels]
        tout = [t.tokens_out for t in self.tels]
        return {
            "candidate_blocking_findings": self.blocking,
            "candidate_minor_findings": self.minor,
            "candidate_failure_tag": self.failure_tag,
            # İşçi + denetçi toplamı; biri bilinmiyorsa None (uydurulmaz).
            "candidate_tokens_in": (
                sum(t for t in tin if t is not None) if tin and None not in tin else None
            ),
            "candidate_tokens_out": (
                sum(t for t in tout if t is not None) if tout and None not in tout else None
            ),
            "candidate_prompt_chars": sum(t.prompt_chars for t in self.tels),
            "candidate_duration_ms": sum(t.duration_ms for t in self.tels),
            "candidate_lines_changed": self.lines_changed,
        }


def _rebuild(tel: ExecutionTelemetry, **updates: Any) -> ExecutionTelemetry:
    """Telemetri satırını KURUCU ile yeniden üretir (doğrulayıcılar çalışır; model_copy yok)."""
    return ExecutionTelemetry.model_validate({**tel.model_dump(), **updates})


class ShadowRunner:
    """Daemon düzeyi gölge kuyruğu ve çalıştırıcısı (modül belgesi)."""

    def __init__(
        self,
        pool: ProviderPool,
        lab_store: LabStore,
        *,
        policy: Callable[[], RoutingPolicy],
        salt: str,
        now: NowFn | None = None,
    ) -> None:
        """``policy``: GÜNCEL politika (yalnız bütçe denetimi: ``shadow_enabled``,
        ``shadow_max_per_day``; değerlendirme kuyruğa girişte dondurulan görüntüden).
        ``salt``: kurulum tuzu (deterministik örnekleme; D5)."""
        self._pool = pool
        self._lab = lab_store
        self._policy = policy
        self._salt = salt
        self._now_fn = now or _wall_now
        self._queue: deque[_Entry] = deque()
        self._probes: list[ActivityProbe] = []
        self._current: asyncio.Task[ShadowExperimentRecord] | None = None
        self._current_id: str | None = None
        self._preempt_requested = False
        self._wake = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._quota_stop_day: str | None = None
        self.last_skip_reason: str | None = None

    # --- durum / boşta ------------------------------------------------------------------------

    def _now(self) -> datetime:
        t = self._now_fn()
        return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)

    @property
    def queue_len(self) -> int:
        return len(self._queue)

    @property
    def running(self) -> str | None:
        """Çalışan deneyin kimliği (yoksa None)."""
        return self._current_id

    def queued_ids(self) -> list[str]:
        return [e.job.experiment_id for e in self._queue]

    def register_activity(self, probe: ActivityProbe) -> Callable[[], None]:
        """Meşguliyet yoklayıcısı ekler (her orkestratör kendi ``is_busy``'sini); dönen
        çağrılabilir kaldırır."""
        self._probes.append(probe)

        def unregister() -> None:
            with contextlib.suppress(ValueError):
                self._probes.remove(probe)

        return unregister

    def is_idle(self) -> bool:
        """Hiçbir yoklayıcı meşgul değil (D3.2). Yoklayıcı hatası meşgul sayılır (temkinli)."""
        for probe in tuple(self._probes):
            try:
                if probe():
                    return False
            except Exception:
                logger.exception("shadow activity poller failed")
                return False
        return True

    def preempt(self) -> None:
        """Yeni üretim işi: çalışan gölge iş iptal edilir (D3.3). Kuyruk korunur."""
        task = self._current
        # Tek kez: iptal sonrası temizlik/kayıt sürerken gelen yeni önalım onu kesmesin.
        if task is not None and not task.done() and not self._preempt_requested:
            self._preempt_requested = True
            task.cancel()

    def poke(self) -> None:
        """Boşta olunmuş olabilir: arka plan döngüsü kuyruğa yeniden baksın."""
        self._wake.set()

    def _usage_today(self, now: datetime) -> int:
        start, end = utc_day_bounds(now)
        return self._lab.shadow_usage(start, end).experiments

    @staticmethod
    def _day_key(now: datetime) -> str:
        return utc_day_bounds(now)[0].date().isoformat()

    def _stop_today(self, now: datetime) -> None:
        """Gölge çağrısı kota hatası aldı: o (UTC) gün başka gölge iş başlamaz (D3.5, K2)."""
        self._quota_stop_day = self._day_key(now)

    # --- kuyruğa alma -------------------------------------------------------------------------

    def _families(
        self, policy: RoutingPolicy, primary: PrimaryFirstAttempt
    ) -> dict[str, ModelFamily]:
        providers = {c.provider for c in policy.lab_experiments.candidates}
        providers |= {r.provider for p in policy.profiles.values() for r in p.chain()}
        providers.add(primary.worker.provider)
        if primary.verifier is not None:
            providers.add(primary.verifier.provider)
        return {p: f for p in sorted(providers) if (f := self._pool.family_of(p)) is not None}

    async def offer(self, o: ShadowOffer) -> SampleDecision | None:
        """Örnekleme kararı (0 token) + örneklenirse kuyruğa alma. Karar döner; iş kurulamadıysa
        (sözleşme reddi, ref sabitlenemedi) None. Asla raise etmez (çağıran birincil akış)."""
        try:
            return await self._offer(o)
        except Exception:
            logger.exception(
                "could not process shadow proposal (run %s, task %s)", o.run_id, o.contract.task_id
            )
            return None

    async def _offer(self, o: ShadowOffer) -> SampleDecision | None:
        now = self._now()
        families = self._families(o.policy, o.primary)
        today = self._usage_today(now) + len(self._queue)
        decision = shadow_policy.should_sample(
            o.policy, o.contract, o.primary, today, self._salt, families, run_id=o.run_id
        )
        if not decision.sample:
            self.last_skip_reason = decision.reason
            return decision
        assert decision.candidate is not None
        verifiers = shadow_policy.resolve_tier_verifiers(o.policy, o.primary, families)
        assert verifiers is not None  # should_sample çözülemeyeni "no_candidate" ile eler
        experiment_id = uuid4().hex[:16]
        try:
            job = ShadowJob(
                experiment_id=experiment_id,
                run_id=o.run_id,
                task_id=o.contract.task_id,
                project_name=o.project.project_name,
                project_path=str(o.wt.repo),
                project_lang=o.project.primary_language,
                task_category=o.contract.task_category,
                contract=o.contract.model_copy(deep=True),
                base_commit=o.task_base,
                pinned_ref=o.wt.lab_ref(experiment_id),
                baseline_key=f"{o.run_base}:{gates_hash(o.project.gates)}",
                policy_revision=o.policy.policy_revision,
                candidate=decision.candidate,
                candidate_family=families[decision.candidate.provider],
                primary=o.primary,
                primary_final_state=o.final_state,
                primary_attempts=o.attempts if o.attempts >= 1 else None,
                verification=o.policy.verification.model_copy(deep=True),
                critical_paths=list(o.project.critical_paths),
                tier_verifiers=verifiers,
                enqueued_at=now,
            )
        except ValidationError as exc:
            logger.warning("could not set up shadow job (task %s): %s", o.contract.task_id, exc)
            self.last_skip_reason = "invalid_job"
            return None
        try:
            await o.wt.pin_lab_ref(experiment_id, o.task_base)
        except (GitError, OSError, ValueError) as exc:
            logger.warning("could not pin shadow base (%s): %s", experiment_id, exc)
            self._record_final(
                shadow_stub_record(job, status="dropped", status_reason=REASON_PIN_FAILED, at=now)
            )
            return None
        while len(self._queue) >= SHADOW_QUEUE_MAX:
            old = self._queue.popleft()
            self._record_final(
                shadow_stub_record(
                    old.job, status="dropped", status_reason=REASON_QUEUE_FULL, at=now
                )
            )
            await self._unpin(old)
        self._queue.append(_Entry(job, o))
        self.last_skip_reason = None
        self.poke()
        return decision

    # --- arka plan döngüsü --------------------------------------------------------------------

    def start(self) -> None:
        """Arka plan döngüsünü başlatır (olay döngüsü içinde çağrılır)."""
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._serve(), name="aios-shadow")
            self.poke()

    async def _serve(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            try:
                while await self.run_next() is not None:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:  # savunma: arka plan döngüsü ölmez
                logger.exception("shadow loop error")

    async def aclose(self) -> None:
        """Kapanış: döngü ve çalışan iş iptal edilir (yer tutucu ``error``/``interrupted`` kalır,
        tavana sayılır — D3.1), kuyruktaki işlerin ref'leri en iyi çabayla silinir."""
        task, self._loop_task = self._loop_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        current = self._current
        if current is not None and not current.done():
            current.cancel()
            await asyncio.wait({current})
        while self._queue:
            await self._unpin(self._queue.popleft())

    async def run_next(self) -> ShadowExperimentRecord | None:
        """Boştaysa kuyruktaki ilk işi çalıştırır ve kaydını döner; iş yoksa, meşgulse ya da bir
        iş zaten çalışıyorsa None. ``preempt()`` çalışan işi iptal eder (``preempted``)."""
        if self._current is not None or not self._queue or not self.is_idle():
            return None
        entry = self._queue.popleft()
        self._preempt_requested = False
        task = asyncio.create_task(
            self._run_entry(entry), name=f"aios-shadow-{entry.job.experiment_id}"
        )
        self._current, self._current_id = task, entry.job.experiment_id
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.wait({task})
            raise
        finally:
            self._current, self._current_id = None, None
        if task.cancelled():
            await self._unpin(entry)  # görev hiç çalışmadan iptal: ref sızmasın
            return None
        if (exc := task.exception()) is not None:  # savunma: döngü ölmesin, birincil etkilenmez
            logger.error("shadow experiment ended unexpectedly", exc_info=exc)
            return None
        return task.result()

    # --- tek deney ----------------------------------------------------------------------------

    def _record_final(self, rec: ShadowExperimentRecord) -> None:
        try:
            self._lab.record_shadow_experiment(rec)
        except Exception:
            logger.exception("could not write shadow experiment record (%s)", rec.experiment_id)

    async def _unpin(self, entry: _Entry) -> None:
        try:
            await entry.offer.wt.unpin_lab_ref(entry.job.experiment_id)
        except (GitError, OSError, ValueError) as exc:
            logger.warning("could not delete shadow ref (%s): %s", entry.job.experiment_id, exc)

    def _notify(self, entry: _Entry, kind: str, **extra: Any) -> None:
        notify = entry.offer.notify
        if notify is None:
            return
        job = entry.job
        payload: dict[str, Any] = {
            "task_id": job.task_id,
            "kind": kind,
            "experiment_id": job.experiment_id,
            "candidate": f"{job.candidate.provider}/{job.candidate.model}",
            **extra,
        }
        with contextlib.suppress(Exception):
            notify(payload)

    def _start_check(self, job: ShadowJob, now: datetime) -> ShadowExperimentRecord | None:
        """Başlatılmayacaksa kaydı (``dropped``/``skipped_quota``, 0 çağrı, tavana sayılmaz)."""

        def stub(status: Any, reason: str) -> ShadowExperimentRecord:
            self.last_skip_reason = reason
            return shadow_stub_record(job, status=status, status_reason=reason, at=now)

        lab = self._policy().lab_experiments
        if not lab.shadow_enabled:
            return stub("dropped", SHADOW_REASON_DISABLED)
        if self._usage_today(now) >= lab.shadow_max_per_day:
            return stub("dropped", SHADOW_REASON_DAILY_CAP)
        if self._quota_stop_day == self._day_key(now):
            return stub("skipped_quota", REASON_QUOTA_TODAY)
        shadow_providers = [job.candidate.provider]
        tier = job.primary.verify_tier
        if tier in ("light", "full"):
            shadow_providers.append(job.tier_verifiers[tier].model.provider)
        for provider in shadow_providers:
            why = self._pool.shadow_block_reason(provider)
            if why is None:
                continue
            if why == SHADOW_NO_SLOT:
                return stub("dropped", REASON_NO_SLOT)
            if self._pool.family_of(provider) is None:
                return stub("dropped", REASON_PROVIDER_UNKNOWN)
            return stub("skipped_quota", REASON_CIRCUIT)
        primary_health = self._pool.health(job.primary.worker.provider)
        if primary_health is not None and primary_health.state != "closed":
            return stub("skipped_quota", REASON_CIRCUIT)
        watched = {*shadow_providers, job.primary.worker.provider}
        recent = self._lab.fetch_circuit_events(since=now - RECENT_QUOTA_WINDOW)
        if any(e.reason == "quota_limit" and e.provider in watched for e in recent):
            return stub("skipped_quota", REASON_RECENT_QUOTA)
        return None

    def _placeholder(self, job: ShadowJob, prog: _Progress) -> None:
        self._lab.begin_shadow_experiment(
            shadow_stub_record(
                job,
                status="error",
                status_reason=SHADOW_REASON_INTERRUPTED,
                at=prog.started,
                **prog.stub_kwargs(),
            )
        )

    def _final(
        self,
        job: ShadowJob,
        prog: _Progress,
        status: str,
        reason: str | None,
        **updates: Any,
    ) -> ShadowExperimentRecord:
        """Yer tutucunun hâlinden bitiş kaydı (sözleşme doğrulayıcısından geçer)."""
        base = shadow_stub_record(
            job,
            status="error",
            status_reason=SHADOW_REASON_INTERRUPTED,
            at=prog.started,
            **prog.stub_kwargs(),
        ).model_dump()
        base.update(status=status, status_reason=reason, finished_at=self._now(), **updates)
        return ShadowExperimentRecord.model_validate(base)

    def _guard(self) -> None:
        """LLM çağrısından hemen önce: birincil iş geldiyse çağrı yapılmaz."""
        if self._preempt_requested or not self.is_idle():
            raise _Preempted

    async def _run_entry(self, entry: _Entry) -> ShadowExperimentRecord:
        job = entry.job
        now = self._now()
        try:
            early = self._start_check(job, now)
        except Exception as exc:
            logger.exception("shadow start check failed (%s)", job.experiment_id)
            early = shadow_stub_record(
                job, status="dropped", status_reason=f"exception:{type(exc).__name__}", at=now
            )
        if early is not None:
            self._record_final(early)
            await self._unpin(entry)
            return early
        prog = _Progress(started=now)
        info = entry.offer.wt.lab_info(job.experiment_id)
        rec: ShadowExperimentRecord | None = None
        try:
            self._placeholder(job, prog)
            self._notify(entry, "shadow_started", summary="shadow experiment started")
            rec = await self._evaluate(entry, info, prog)
        except (_Preempted, asyncio.CancelledError) as exc:
            if isinstance(exc, asyncio.CancelledError) and not self._preempt_requested:
                # Daemon kapanışı: yer tutucu error/interrupted kalır (tavana sayılır, D3.1).
                await asyncio.shield(self._cleanup(entry, info))
                raise
            if isinstance(exc, asyncio.CancelledError) and (cur := asyncio.current_task()):
                cur.uncancel()
            rec = self._final(job, prog, "preempted", REASON_PREEMPTED)
        except Exception as exc:
            logger.exception("shadow experiment error (%s)", job.experiment_id)
            rec = self._safe_error(job, prog, f"exception:{type(exc).__name__}")
        # Sonuç temizlikten ÖNCE yazılır: temizlik sırasında önalım gelse de kayıt kaybolmaz.
        self._record_final(rec)
        await self._cleanup_finish(entry, info)
        self._notify(
            entry,
            "shadow_finished",
            summary=f"shadow experiment finished: {rec.status}",
            status=rec.status,
            winner=rec.winner,
        )
        return rec

    def _safe_error(self, job: ShadowJob, prog: _Progress, reason: str) -> ShadowExperimentRecord:
        try:
            return self._final(job, prog, "error", reason)
        except ValidationError:  # savunma: ilerleme hâli tutarsızsa kademe alanları atılır
            return self._final(
                job,
                _Progress(started=prog.started, llm_calls=min(prog.llm_calls, 1)),
                "error",
                reason,
            )

    async def _cleanup_finish(self, entry: _Entry, info: WorktreeInfo) -> None:
        """Temizlik iptal gelse de sonuna kadar çalışır; önalım iptali yutulur (sonuç kayıtlı)."""
        job = asyncio.ensure_future(self._cleanup(entry, info))
        cancelled = False
        while not job.done():
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                cancelled = True
                if (cur := asyncio.current_task()) is not None:
                    cur.uncancel()
                if job.done() and not job.cancelled():
                    break
        if cancelled and not self._preempt_requested:
            raise asyncio.CancelledError  # daemon kapanışı: temizlik bitti, iptal sürer

    async def _cleanup(self, entry: _Entry, info: WorktreeInfo) -> None:
        """Ağaç + dal (hata/iptal dahil, D2.1) ve sabitleme ref'i (D2.2) kaldırılır."""
        try:
            await entry.offer.wt.remove_lab(info)
        except (GitError, OSError, ValueError) as exc:
            # Kalan ağacı açılış GC'si (reconciler) alır.
            logger.warning("could not remove shadow tree (%s): %s", info.path, exc)
        except Exception:
            # Kayıt zaten yazılı; olay yine yayınlanır (çağıran), kalanı GC alır.
            logger.exception("shadow cleanup raised an unexpected error (%s)", info.path)
        await self._unpin(entry)

    async def _evaluate(
        self, entry: _Entry, info: WorktreeInfo, prog: _Progress
    ) -> ShadowExperimentRecord:
        job, o = entry.job, entry.offer
        exp = job.experiment_id
        # Beklenen yol/dal `info` ile aynıdır; açılmış hâl taban commit'i de taşır.
        info = await o.wt.create_lab(exp)
        workdir = Path(info.path)
        # K2 baseline: birincil ile aynı (koşunun base_commit'i, (base_sha, gates_hash) önbelleği).
        try:
            tree = await snapshot_tree(workdir)
            baseline = await o.baselines.get_or_compute(
                o.run_base,
                workdir,
                o.project.gates,
                isolated=lambda: o.wt.temporary(LAB_RUN_ID, f"{exp}-bl", o.run_base),
            )
            await restore_tree_if_changed(workdir, tree)
        except (BaselineTreeError, TreeSnapshotError, GitError, OSError) as exc:
            logger.warning("could not obtain shadow baseline (%s): %s", exp, exc)
            return self._final(job, prog, "error", "baseline")

        agents = AgentRunner(
            self._pool,
            o.policy,
            run_id=job.run_id,
            project_name=job.project_name,
            project_lang=job.project_lang,
        )
        cand = _Candidate()

        # --- aday işçi (1. LLM çağrısı) -------------------------------------------------------
        self._guard()
        prog.llm_calls = 1
        self._placeholder(job, prog)
        call = await agents.work(
            job.contract,
            workdir,
            None,
            profile=SHADOW_WORKER_PROFILE,
            attempt=1,
            profile_spec=Profile(primary=job.candidate),
            lane="shadow",
            experiment_id=exp,
        )
        worker_tel = call.telemetry
        if call.parsed is None:
            kind = call.result.error_kind
            if kind == "quota_limit":
                self._stop_today(self._now())
            cand.tels.append(worker_tel)
            self._lab.record(worker_tel)
            if kind in _INFRA_KINDS:
                return self._final(job, prog, "error", f"worker_{kind}", **cand.fields())
            cand.precheck_passed = False
            cand.failure_tag = failure_tag_of(call.result)
            self._set_tier(job, prog, cand, None)
            return self._completed(job, prog, cand, None)

        # --- K0 precheck → K1 autofix → K2 kapı (0 token) -------------------------------------
        diff = await o.wt.diff_stats(info)
        violations = find_violations(
            diff.paths, job.contract.allowed_paths, o.project.protected_paths
        )
        failure = precheck(call.parsed, diff, violations, None)
        cand.lines_changed = diff.changed_lines
        cand.precheck_passed = failure is None
        tel_updates: dict[str, Any] = {
            "lines_added": sum(f.added for f in diff.files),
            "lines_deleted": sum(f.deleted for f in diff.files),
        }
        gate_infra = False
        tag: FailureTag
        if failure is not None:
            tag = _SOURCE_TAG.get(failure.source, worker_tel.failure_tag)
        else:
            await run_autofix(workdir, o.project)
            tree = await snapshot_tree(workdir)
            gate = await run_gates(workdir, o.project.gates, baseline=baseline)
            await restore_tree_if_changed(workdir, tree)
            cand.gate_passed = gate.passed
            gate_infra = not gate.passed and gate.infra
            tel_updates["gate_passed"] = gate.passed
            tag = "none" if gate.passed else "gate_fail"
        cand.failure_tag = tag
        tel_updates["failure_tag"] = tag
        worker_tel = _rebuild(worker_tel, **tel_updates)
        cand.tels.append(worker_tel)
        self._lab.record(worker_tel)
        if gate_infra:
            return self._final(job, prog, "error", "gate_infra", **cand.fields())

        # --- kademe (D6 tier_source) ----------------------------------------------------------
        candidate_tier: VerifyTier | None = None
        if cand.gate_passed is True:
            diff_after = await o.wt.diff_stats(info)  # autofix sonrası hâl (birincil ile aynı)
            candidate_tier = choose_verification(
                job.contract, diff_after, job.verification, job.critical_paths
            ).tier
        ev = self._set_tier(job, prog, cand, candidate_tier)
        if cand.gate_passed is not True or ev.verifier is None:
            return self._completed(job, prog, cand, None)

        # --- K4 gölge denetimi (2. LLM çağrısı; aynı denetçi, salt okur) ----------------------
        verifier = ev.verifier
        if self._pool.shadow_block_reason(verifier.model.provider) is not None:
            # İşçi çağrısı yapıldı → deney tavana sayılır; yedek zinciri yok (D3.5, D6).
            return self._final(job, prog, "error", REASON_VERIFIER_CIRCUIT, **cand.fields())
        self._guard()
        prog.llm_calls = 2
        prog.verifier = verifier.model
        self._placeholder(job, prog)
        diff_text = await o.wt.diff_text(info)
        assert ev.verify_tier is not None
        vcall = await agents.verify(
            job.contract,
            workdir,
            diff_text,
            "all passed",
            tier=ev.verify_tier,
            worker_family=job.candidate_family,
            profile=verifier.profile,
            profile_spec=Profile(primary=verifier.model),
            verification=job.verification,
            lane="shadow",
            experiment_id=exp,
        )
        vtel = vcall.telemetry
        if vcall.parsed is None:
            if vcall.result.error_kind == "quota_limit":
                self._stop_today(self._now())
            cand.tels.append(vtel)
            self._lab.record(vtel)
            # Kademe skip değilken denetçi sonucu yok → deney error, istatistiğe girmez (D6).
            reason = f"verifier_{vcall.result.error_kind}"
            return self._final(job, prog, "error", reason, **cand.fields())
        cand.blocking = vtel.blocking_findings
        cand.minor = vtel.minor_findings
        approved = cand.blocking == 0
        vtel = _rebuild(
            vtel,
            verifier_approved=approved,
            failure_tag="none" if approved else "verifier_reject",
        )
        cand.tels.append(vtel)
        self._lab.record(vtel)
        if not approved:
            cand.failure_tag = "verifier_reject"
        return self._completed(job, prog, cand, verifier.model)

    @staticmethod
    def _set_tier(
        job: ShadowJob, prog: _Progress, cand: _Candidate, candidate_tier: VerifyTier | None
    ) -> shadow_policy.EvalTier:
        """Değerlendirme kademesi (D6): birincil kapıyı geçtiyse HER ZAMAN onun kademesi (aday
        kapıda düşse/ulaşmasa da); birincil kapıda düştüyse ve aday geçtiyse adayın kademesi."""
        ev = shadow_policy.evaluation_tier(
            job, candidate_gate_passed=cand.gate_passed, candidate_tier=candidate_tier
        )
        prog.verify_tier, prog.tier_source = ev.verify_tier, ev.tier_source
        prog.candidate_tier_would_be = ev.candidate_tier_would_be
        if cand.gate_passed is True:
            prog.candidate_precheck_passed = True
            prog.candidate_gate_passed = True
        return ev

    def _completed(
        self,
        job: ShadowJob,
        prog: _Progress,
        cand: _Candidate,
        verifier: ModelRef | None,
    ) -> ShadowExperimentRecord:
        precheck_passed = cand.precheck_passed is True
        first = shadow_policy.candidate_first_pass(
            precheck_passed=precheck_passed,
            gate_passed=cand.gate_passed,
            verify_tier=prog.verify_tier,
            blocking_findings=cand.blocking,
        )
        return self._final(
            job,
            prog,
            "completed",
            None,
            candidate_precheck_passed=precheck_passed,
            candidate_gate_passed=cand.gate_passed if precheck_passed else None,
            candidate_first_pass=first,
            verifier_provider=verifier.provider if verifier is not None else None,
            verifier_model=verifier.model if verifier is not None else None,
            winner=shadow_policy.compare(job.primary.first_pass, first),
            **cand.fields(),
        )
