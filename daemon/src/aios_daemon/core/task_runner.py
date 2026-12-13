"""Tek görevin token-optimize kontrol döngüsü: K0–K6 (ARCHITECTURE.md §5.B–C, ADR-001).

worktree → checkpoint → taze işçi → K0 precheck (scope dahil) → K1 autofix → K2 kapı (baseline
düşülür) → K3 sıkıştırma | K4 kademeli denetim → K5/K6 yeniden deneme kararı.

Karar mantığı saf `control_loop` / `failure_digest` modüllerindedir; burada yalnızca I/O ve
bağlama yapılır. Her durum değişimi `state_machine.transition_task` ile doğrulanır, `RunStore`'a
yazılır ve olay olarak yayınlanır. Somut sürücü import edilmez; havuz dışarıdan gelir.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from aios_daemon.contracts.blackboard import ReviewFinding, TaskContract, VerifierVerdict
from aios_daemon.contracts.config import Profile, ProjectConfig, RoutingPolicy
from aios_daemon.contracts.control import FailureDigest, FixPacket, VerificationPlan
from aios_daemon.contracts.run import EscalationReason, TaskRecord, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry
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
from aios_daemon.workspace.git import git, git_out
from aios_daemon.workspace.scope_guard import find_violations
from aios_daemon.workspace.worktree import WorktreeManager

# (event_type, payload) — payload `task_id` taşır; orkestratör kalıcılaştırır ve yayınlar.
EventSink = Callable[[str, dict[str, Any]], None]
# Taban commit'in kapı hata kümesi (BaselineCache arkasında, (base_sha, gates_hash) başına bir kez).
BaselineProvider = Callable[[Path], Awaitable[GateBaseline]]

FailureTag = Literal[
    "none",
    "quota_limit",
    "timeout",
    "schema_error",
    "scope_violation",
    "gate_fail",
    "verifier_reject",
    "no_progress",
    "infra_error",
    "worker_blocked",
]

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


@dataclass
class TaskOutcome:
    record: TaskRecord
    info: WorktreeInfo | None
    commit: str | None = None  # onaylanan işin görev dalındaki commit'i
    minor_findings: list[ReviewFinding] = field(default_factory=list[ReviewFinding])
    last_failure: FailureDigest | None = None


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
        self._emit(
            "task.state_changed",
            {"from": source.value, "to": target.value, "attempt": self.record.attempt, **extra},
        )

    def _telemetry(self, tel: ExecutionTelemetry) -> None:
        self.record.telemetry_event_ids.append(tel.event_id)
        if self.deps.lab_store is not None:
            self.deps.lab_store.record(tel)

    def _compressor_profile(self) -> Profile | None:
        try:
            return self.deps.policy.profiles[
                select_profile(self.deps.policy, self.contract.task_category, "err_compressor")
            ]
        except UnknownProfile:
            return None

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
        )

    # --- worktree -----------------------------------------------------------------------------

    async def _prepare(self, base: str, extra_bases: Sequence[str]) -> WorktreeInfo:
        info = await self.deps.wt.create(self.run_id, self.contract.task_id, base)
        if extra_bases:
            # Birden çok bağımlılık: diğer dalların henüz içerilmeyen commit'leri sırayla alınır.
            cwd = Path(info.path)
            for ref in extra_bases:
                commits = (await git_out(cwd, "rev-list", "--reverse", ref, "^HEAD")).split()
                if commits:
                    await git(cwd, "cherry-pick", "--allow-empty", *commits)
            head = await git_out(cwd, "rev-parse", "HEAD")
            info = info.model_copy(update={"base_commit": head})
        return info

    # --- giriş noktaları ----------------------------------------------------------------------

    async def run(self, base: str, extra_bases: Sequence[str] = ()) -> TaskOutcome:
        self._persist()
        self.info = await self._prepare(base, extra_bases)
        self.record.worktree_path = self.info.path
        self.record.branch = self.info.branch
        self._to(TaskState.WORKTREE_READY, worktree=self.info.path)
        # K2 baseline işçi dokunmadan önce alınır; (base_sha, gates_hash) başına önbellekli.
        # Bu ağaç uygun değilse (bağımlı görev: HEAD≠base) geçici temiz ağaçta; kirli ağaçta asla.
        self._baseline = await self.deps.baseline(Path(self.info.path))
        budget = min(self.contract.max_attempts, self.deps.policy.verification.max_attempts)
        return await self._loop(None, budget)

    async def resume(self, *, profile_override: str | None = None) -> TaskOutcome:
        """ESCALATED → taze işçi (Ölü İşçi Kuralı); yeni bir deneme bütçesi açılır."""
        if self.record.state is not TaskState.ESCALATED or self.info is None:
            raise ValueError(f"görev yeniden denenemez: {self.record.state.value}")
        if profile_override is not None:
            if profile_override not in self.deps.policy.profiles:
                raise ValueError(f"profil tanımlı değil: {profile_override}")
            self._profile = profile_override
            self._profile_spec = None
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
                if failure is None:
                    self._to(TaskState.AUTOFIX)
                    await run_autofix(workdir, deps.project)
                    self._to(TaskState.GATE_CHECKING)
                    gate = await run_gates(workdir, deps.project.gates, baseline=self._baseline)
                    self._emit_gate(gate, attempt)
                    tel = tel.model_copy(update={"gate_passed": gate.passed})
                    if not gate.passed:
                        self._to(TaskState.COMPRESSING_ERR)
                        failure = await self._compress(gate)
                        tel = tel.model_copy(update={"compressor": failure.compressor})
                    else:
                        failure, verdict, approved = await self._verify(
                            call.result.provider, ckpt, attempt
                        )
                        if approved:
                            self._telemetry(tel)
                            return await self._approve()

            if failure is not None and failure.source in _SOURCE_TAG:
                tel = tel.model_copy(update={"failure_tag": _SOURCE_TAG[failure.source]})
            self._telemetry(tel)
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
                "summary": f"sonraki deneme yedek adayla: {rest[0].provider}/{rest[0].model}",
                "from_provider": provider,
                "chain": [f"{r.provider}/{r.model}" for r in rest],
            },
        )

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

    async def _compress(self, gate: GateOutcome) -> FailureDigest:
        profile = self._compressor_profile()
        if profile is None:
            return await compress_failure(gate, pool=None, profile=Profile())
        return await compress_failure(gate, pool=self.deps.pool, profile=profile)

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
                    summary=f"Denetleyici çağrısı başarısız: {vcall.result.error_kind}. "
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

    async def _approve(self) -> TaskOutcome:
        assert self.info is not None
        commit = await self.deps.wt.commit_work(
            self.info, f"aios: {self.contract.task_id} {self.contract.title}"[:200]
        )
        self._to(TaskState.STAGING, commit=commit)
        # GEÇİCİ KÖPRÜ (Faz 6B B0): staging uygulaması (ADR-005 D3, TaskDeps.stage) çekirdek
        # bağlamasında (D adımı) gelir; o zamana dek STAGING → APPROVED hemen ardışık geçer.
        self._to(TaskState.APPROVED, commit=commit)
        return self.outcome(commit)

    def _escalate(self, failure: FailureDigest, reason: EscalationReason) -> TaskOutcome:
        self.record.escalation_reason = reason
        self._to(
            TaskState.ESCALATED,
            reason=reason.value,
            source=failure.source,
            summary=failure.summary,
        )
        return self.outcome()
