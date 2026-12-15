"""AgentRunner: rol bazlı ajan çağrıları (ProviderPool üzerinden). Asla raise etmez."""

import contextlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from aios_daemon.contracts.blackboard import (
    TaskContract,
    VerifierVerdict,
    WorkerReport,
)
from aios_daemon.contracts.config import Profile, RoutingPolicy
from aios_daemon.contracts.control import FixPacket, VerificationPolicy, VerifyTier
from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest, InvokeResult, ModelFamily
from aios_daemon.contracts.run import PlanProposal, TriageResult
from aios_daemon.contracts.telemetry import ExecutionTelemetry, FailureTag, Lane
from aios_daemon.core.control_loop import clip_diff
from aios_daemon.core.prompts import (
    PLANNER_SYSTEM,
    TRIAGE_SYSTEM,
    VERIFIER_SYSTEM,
    WORKER_SYSTEM,
    planner_prompt,
    triage_prompt,
    verifier_prompt,
    worker_prompt,
)
from aios_daemon.drivers.pool import PoolEventCallback, ProviderPool

Role = Literal["triage", "planner", "worker", "verifier"]
# Telemetri satırının rolü: ajan rolleri + K3 sıkıştırıcı LLM çağrısı (ADR-007 eksik 5).
TelemetryRole = Literal["triage", "planner", "worker", "compressor", "verifier"]
# (event_type, payload) — event_type contracts/events.py OSEvent.event_type değeridir.
AgentEventSink = Callable[[str, dict[str, Any]], None]

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class AgentCall[T: BaseModel](BaseModel):
    result: InvokeResult
    parsed: T | None
    telemetry: ExecutionTelemetry


def failure_tag_of(result: InvokeResult) -> FailureTag:
    """Sürücü düzeyi hata türü → telemetri etiketi (kontrol döngüsü etiketleri TaskRunner'da)."""
    match result.error_kind:
        case "none":
            return "none"
        case "quota_limit":
            return "quota_limit"
        case "timeout":
            return "timeout"
        case "schema_error":
            return "schema_error"
        case _:
            return "infra_error"


def _extract_json(text: str) -> dict[str, Any] | None:
    candidates = [text.strip()]
    candidates += [m.strip() for m in _FENCE.findall(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            data = json.loads(c)
        except ValueError:
            continue
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return None


class AgentRunner:
    def __init__(
        self,
        pool: ProviderPool,
        policy: RoutingPolicy,
        *,
        on_event: AgentEventSink | None = None,
        run_id: str = "",
        project_name: str = "",
        project_lang: str = "",
    ) -> None:
        self._pool = pool
        self._policy = policy
        self._on_event = on_event
        self._run_id = run_id
        self._project_name = project_name
        self._project_lang = project_lang

    # --- yardımcılar --------------------------------------------------------------------------

    @property
    def policy(self) -> RoutingPolicy:
        """Bu koşunun politika anlık görüntüsü (ADR-007 D10.7; telemetri revizyonu buradan)."""
        return self._policy

    def _profile(self, name: str) -> Profile | None:
        return self._policy.profiles.get(name)

    def _bridge(self, role: Role, task_id: str | None) -> Callable[[Any], None] | None:
        sink = self._on_event
        if sink is None:
            return None

        def cb(ev: Any) -> None:
            if getattr(ev, "kind", "") == "message_delta":
                return  # ADR-008 D10: delta runs.db/WS'ye sızmaz (savunma)
            with contextlib.suppress(Exception):
                sink(
                    "task.progress",
                    {
                        "role": role,
                        "task_id": task_id,
                        "kind": getattr(ev, "kind", "message"),
                        "summary": getattr(ev, "summary", ""),
                    },
                )

        return cb

    def _pool_bridge(self) -> PoolEventCallback | None:
        sink = self._on_event
        if sink is None:
            return None

        def cb(ev: dict[str, Any]) -> None:
            with contextlib.suppress(Exception):
                kind = str(ev.get("type", ""))
                etype = (
                    "quota.circuit_opened" if kind == "quota.circuit_opened" else "task.progress"
                )
                sink(etype, dict(ev))

        return cb

    async def _call[T: BaseModel](
        self,
        *,
        role: Role,
        model: type[T],
        profile_name: str,
        prompt: str,
        system: str,
        workdir: Path,
        mode: InvokeMode,
        task: TaskContract | None = None,
        attempt: int = 1,
        require_edit: bool = False,
        exclude: frozenset[ModelFamily] = frozenset(),
        timeout_sec: int = 300,
        verify_tier: VerifyTier | None = None,
        profile_spec: Profile | None = None,
        lane: Lane = "primary",
        experiment_id: str | None = None,
        subject_family: str | None = None,
        verification: VerificationPolicy | None = None,
    ) -> AgentCall[T]:
        """`verification` yalnız denetçi çağrısında: bulgu sayıları (blocker/major ↔ geri kalan)
        bu politikanın `block_on_severities` kümesiyle ayrılır (ADR-007 D7)."""
        started = datetime.now(UTC)
        profile = profile_spec if profile_spec is not None else self._profile(profile_name)
        req = InvokeRequest(
            prompt=prompt,
            system_prompt=system,
            workdir=workdir,
            mode=mode,
            output_schema=model.model_json_schema(),
            timeout_sec=timeout_sec,
        )
        if profile is None:
            result = InvokeResult(
                provider="",
                model="",
                raw_output="",
                exit_code=None,
                duration_ms=0,
                error_kind="unavailable",
                error_detail=f"profile not found: {profile_name}",
            )
        else:
            try:
                result = await self._pool.invoke(
                    profile,
                    req,
                    require_edit=require_edit,
                    exclude_families=exclude,
                    on_event=self._pool_bridge(),
                    on_adapter_event=self._bridge(role, task.task_id if task else None),
                    lane=lane,
                )
            except Exception as exc:
                result = InvokeResult(
                    provider="",
                    model="",
                    raw_output="",
                    exit_code=None,
                    duration_ms=0,
                    error_kind="crash",
                    error_detail=f"pool exception: {exc!r}",
                )

        parsed: T | None = None
        if result.ok:
            data = result.parsed_json or _extract_json(result.raw_output)
            if data is not None:
                try:
                    parsed = model.model_validate(data)
                except ValidationError as exc:
                    result = result.model_copy(
                        update={"error_kind": "schema_error", "error_detail": str(exc)[:500]}
                    )
            if parsed is None and result.ok:
                result = result.model_copy(
                    update={
                        "error_kind": "schema_error",
                        "error_detail": "could not parse valid JSON from the output",
                    }
                )
        blocking: int | None = None
        minor: int | None = None
        if verification is not None and isinstance(parsed, VerifierVerdict):
            # Tam sayım (blocking_findings max_findings ile kırpar; istatistik kırpılmamış ister).
            severities = verification.block_on_severities
            blocking = sum(1 for f in parsed.findings if f.severity in severities)
            minor = len(parsed.findings) - blocking
        return AgentCall[T](
            result=result,
            parsed=parsed,
            telemetry=self._telemetry(
                role,
                task,
                attempt,
                req,
                result,
                parsed is not None,
                started,
                verify_tier,
                profile_name=profile_name,
                lane=lane,
                experiment_id=experiment_id,
                subject_family=subject_family,
                blocking_findings=blocking,
                minor_findings=minor,
            ),
        )

    def call_telemetry(
        self,
        role: TelemetryRole,
        task: TaskContract | None,
        attempt: int,
        req: InvokeRequest,
        result: InvokeResult,
        started: datetime,
        *,
        profile_name: str | None = None,
        schema_valid: bool | None = None,
        lane: Lane = "primary",
        experiment_id: str | None = None,
    ) -> ExecutionTelemetry:
        """AgentRunner dışından yapılan LLM çağrısının (ör. K3 sıkıştırıcı) telemetri satırı —
        koşu/proje/politika revizyonu bu ajan koşturucusundan. `schema_valid` verilmezse
        `result.ok`. Satır kurucu ile üretilir (gölgede `lane`/`experiment_id` doğrulanır)."""
        return self._telemetry(
            role,
            task,
            attempt,
            req,
            result,
            result.ok if schema_valid is None else schema_valid,
            started,
            None,
            profile_name=profile_name,
            lane=lane,
            experiment_id=experiment_id,
        )

    def _telemetry(
        self,
        role: TelemetryRole,
        task: TaskContract | None,
        attempt: int,
        req: InvokeRequest,
        result: InvokeResult,
        schema_valid: bool,
        started: datetime,
        verify_tier: VerifyTier | None,
        *,
        profile_name: str | None = None,
        lane: Lane = "primary",
        experiment_id: str | None = None,
        subject_family: str | None = None,
        blocking_findings: int | None = None,
        minor_findings: int | None = None,
    ) -> ExecutionTelemetry:
        # Kurucu ile (model_copy değil): lane ↔ experiment_id doğrulayıcısı çalışır (ADR-007 C).
        return ExecutionTelemetry(
            event_id=uuid4().hex,
            run_id=self._run_id,
            task_id=task.task_id if task else None,
            project_name=self._project_name,
            project_lang=self._project_lang,
            role=role,
            profile_name=profile_name,
            task_category=task.task_category if task else "",
            attempt=attempt,
            provider=result.provider,
            model_family=self._family(result.provider),
            model_name=result.model,
            started_at=started,
            duration_ms=result.duration_ms,
            prompt_chars=len(req.prompt) + len(req.system_prompt),
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            process_exit_code=result.exit_code if result.exit_code is not None else -1,
            schema_valid=schema_valid,
            verify_tier=verify_tier,
            failure_tag=failure_tag_of(result),
            policy_revision=self._policy.policy_revision,
            lane=lane,
            experiment_id=experiment_id,
            blocking_findings=blocking_findings,
            minor_findings=minor_findings,
            subject_family=subject_family,
        )

    def _family(self, provider: str) -> str:
        return self._pool.family_of(provider) or ""

    # --- roller -------------------------------------------------------------------------------

    async def triage(
        self, request: str, *, profile: str = "triage", workdir: Path = Path(".")
    ) -> AgentCall[TriageResult]:
        return await self._call(
            role="triage",
            model=TriageResult,
            profile_name=profile,
            prompt=triage_prompt(request),
            system=TRIAGE_SYSTEM,
            workdir=workdir,
            mode="text_only",
            timeout_sec=120,
        )

    async def plan(
        self,
        request: str,
        triage: TriageResult,
        repo_summary: str,
        *,
        profile: str = "planner",
        workdir: Path = Path("."),
        repo_map: str | None = None,
    ) -> AgentCall[PlanProposal]:
        """`repo_map`: mimar çağrısının dilimlenmiş repo haritası (ADR-006 D10); verilirse
        `repo_summary` yerine istemde yer alır. Telemetri rolü yine `planner`'dır."""
        return await self._call(
            role="planner",
            model=PlanProposal,
            profile_name=profile,
            prompt=planner_prompt(request, triage, repo_summary, repo_map=repo_map),
            system=PLANNER_SYSTEM,
            workdir=workdir,
            mode="read_only",
            timeout_sec=300,
        )

    async def work(
        self,
        task: TaskContract,
        workdir: Path,
        fix: FixPacket | None = None,
        *,
        profile: str | None = None,
        attempt: int | None = None,
        profile_spec: Profile | None = None,
        lane: Lane = "primary",
        experiment_id: str | None = None,
    ) -> AgentCall[WorkerReport]:
        """`profile_spec` verilirse adlandırılmış profil yerine bu zincir kullanılır (yedek ya da
        gölge adayı). `lane="shadow"` + `experiment_id`: gölge deney çağrısı (ADR-007 D2.5)."""
        return await self._call(
            role="worker",
            model=WorkerReport,
            profile_name=profile or task.assigned_profile,
            profile_spec=profile_spec,
            prompt=worker_prompt(task, fix),
            system=WORKER_SYSTEM,
            workdir=workdir,
            mode="workspace_write",
            task=task,
            attempt=attempt if attempt is not None else (fix.attempt if fix else 1),
            require_edit=True,
            timeout_sec=task.timeout_sec,
            lane=lane,
            experiment_id=experiment_id,
        )

    async def verify(
        self,
        task: TaskContract,
        workdir: Path,
        diff_text: str,
        gate_summary: str,
        *,
        tier: VerifyTier,
        worker_family: ModelFamily | None = None,
        delta_of: VerifierVerdict | None = None,
        profile: str | None = None,
        attempt: int = 1,
        profile_spec: Profile | None = None,
        verification: VerificationPolicy | None = None,
        lane: Lane = "primary",
        experiment_id: str | None = None,
    ) -> AgentCall[VerifierVerdict]:
        """Telemetri satırı `subject_family` (= `worker_family`) ve bulgu sayılarını taşır.

        Gölge için (ADR-007 D6): `profile_spec` dondurulmuş denetçi modelini, `verification`
        dondurulmuş politika görüntüsünü (diff bütçesi, çapraz aile, `block_on_severities`)
        verir; verilmezse bu koşunun politikası kullanılır."""
        vp = verification if verification is not None else self._policy.verification
        clipped = clip_diff(diff_text, vp.diff_char_budget)
        name = profile or ("verifier_light" if tier == "light" else "verifier_full")
        exclude: frozenset[ModelFamily] = (
            frozenset({worker_family})
            if vp.require_cross_family and worker_family is not None
            else frozenset()
        )
        return await self._call(
            role="verifier",
            model=VerifierVerdict,
            profile_name=name,
            prompt=verifier_prompt(task, clipped, gate_summary, tier=tier, delta_of=delta_of),
            system=VERIFIER_SYSTEM,
            workdir=workdir,
            mode="read_only",
            task=task,
            attempt=attempt,
            exclude=exclude,
            timeout_sec=task.timeout_sec,
            verify_tier=tier,
            profile_spec=profile_spec,
            lane=lane,
            experiment_id=experiment_id,
            subject_family=worker_family,
            verification=vp,
        )
