"""Koşu yaşam döngüsü sözleşmeleri (Faz 3). Yalnız durumlar ve veri.

Ajana JSON çıktı olarak verilen modeller (TriageResult, PlanProposal) strict JSON Schema'ya
uygundur: serbest anahtarlı dict yok.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from aios_daemon.contracts.blackboard import TaskCategory, TaskContract


class RunState(StrEnum):
    INTAKE = "INTAKE"
    TRIAGING = "TRIAGING"
    FAST_PATH = "FAST_PATH"
    PLANNING = "PLANNING"
    AWAITING_PLAN_APPROVAL = "AWAITING_PLAN_APPROVAL"
    EXECUTING_TASKS = "EXECUTING_TASKS"
    INTEGRATING = "INTEGRATING"
    AWAITING_MERGE_APPROVAL = "AWAITING_MERGE_APPROVAL"
    COMPLETED = "COMPLETED"
    ESCALATED = "ESCALATED"  # koşu düzeyinde insan kararı bekliyor (ör. base_moved)
    ABORTED = "ABORTED"
    INTERRUPTED = "INTERRUPTED"  # daemon yeniden açıldığında yarım bulunan koşu


class TaskState(StrEnum):
    PENDING = "PENDING"
    WORKTREE_READY = "WORKTREE_READY"
    WORKING = "WORKING"
    PRECHECK = "PRECHECK"
    AUTOFIX = "AUTOFIX"
    GATE_CHECKING = "GATE_CHECKING"
    COMPRESSING_ERR = "COMPRESSING_ERR"
    VERIFYING = "VERIFYING"
    RETRY_CHECK = "RETRY_CHECK"
    # Onaylanan commit koşunun staging dalına uygulanıyor (ADR-005 D3); APPROVED = "staging'e indi".
    STAGING = "STAGING"
    APPROVED = "APPROVED"
    ESCALATED = "ESCALATED"
    SKIPPED = "SKIPPED"  # kullanıcı resolve ile atladı
    INTERRUPTED = "INTERRUPTED"
    # Bir atası ESCALATED; ata yeniden APPROVED olunca PENDING'e döner (ADR-005 D8).
    BLOCKED_UPSTREAM = "BLOCKED_UPSTREAM"


class EscalationReason(StrEnum):
    BLOCKED = "blocked"
    NO_PROGRESS = "no_progress"
    INFRA = "infra"
    REPEATED_FINGERPRINT = "repeated_fingerprint"
    MAX_ATTEMPTS = "max_attempts"
    BASE_MOVED = "base_moved"
    WORKTREE_DIRTY = "worktree_dirty"
    INTEGRATION_CONFLICT = "integration_conflict"  # sıralı cherry-pick gerçek çakışma verdi
    INTEGRATION_GATE_FAILED = "integration_gate_failed"  # birleşik hâlde tam kapı kırmızı
    PLAN_INVALID = "plan_invalid"  # planlayıcı çıktısı yürütülemez (döngü, bilinmeyen bağımlılık)
    NO_APPROVED_TASKS = "no_approved_tasks"  # tüm görevler atlandı; entegre edilecek iş yok


class ResolveAction(StrEnum):
    """Kullanıcı kararları (REST: plan/approve, plan/revise, resolve, merge, abort)."""

    APPROVE_PLAN = "approve_plan"
    REVISE_PLAN = "revise_plan"  # Ana ajandan revizyon iste (feedback ile)
    REJECT_PLAN = "reject_plan"  # planı reddet; koşu ABORTED
    APPROVE_MERGE = "approve_merge"
    ABORT = "abort"
    RETRY_ESCALATED = "retry_escalated"  # ESCALATED görevi taze işçiyle yeniden dene
    SWITCH_PROFILE_RETRY = "switch_profile_retry"  # profile_override ile yeniden dene
    SKIP_TASK = "skip_task"


class ResolveRequest(BaseModel):
    action: ResolveAction
    task_id: str | None = None  # görev düzeyindeki eylemlerde zorunlu
    profile_override: str | None = None  # SWITCH_PROFILE_RETRY / APPROVE_PLAN
    feedback: str | None = None  # REVISE_PLAN gerekçesi


class TriageResult(BaseModel):
    """Triage ajanının JSON çıktısı."""

    category: TaskCategory
    complexity: Literal["trivial", "simple", "moderate", "complex"]
    fast_path_eligible: bool
    estimated_files: int = Field(ge=0)
    rationale: str = Field(max_length=400)


class PlanProposal(BaseModel):
    """Planlayıcı ajanın JSON çıktısı; görevler mevcut blackboard TaskContract'ıdır."""

    summary: str = Field(max_length=600)
    tasks: list[TaskContract]


class DependencyEdge(BaseModel):
    """Çekirdeğin eklediği otomatik sıralama kenarı (ADR-005 D7): `allowed_paths` kesişen iki
    paralel görev `from_task → to_task` sırasına bağlanır; `patterns` kesişen kalıplardır."""

    from_task: str
    to_task: str
    patterns: list[str] = Field(default_factory=list[str])


class TaskRecord(BaseModel):
    task_id: str
    state: TaskState
    attempt: int = 0
    worktree_path: str | None = None
    branch: str | None = None
    # Görevin açıldığı staging HEAD SHA'sı (ADR-005 D2); eski kayıtlarda yok.
    base_commit: str | None = None
    # Görev commit'inin staging'e indiği hâli (ff'de görev commit'i, pick'te yeni SHA).
    staged_commit: str | None = None
    # BLOCKED_UPSTREAM nedeni: ESCALATED atalarının task_id'leri (ADR-005 D8).
    blocked_by: list[str] = Field(default_factory=list[str])
    fingerprints: list[str] = Field(default_factory=list[str])  # sıralı, tekrar tespiti için
    escalation_reason: EscalationReason | None = None
    telemetry_event_ids: list[str] = Field(default_factory=list[str])  # lab.db event_id referansı


class RunSnapshot(BaseModel):
    """runs.db'de saklanan ve GET /snapshot ile dönen koşu görüntüsü."""

    run_id: str
    state: RunState
    request: str
    base_commit: str
    tasks: list[TaskRecord] = Field(default_factory=list[TaskRecord])
    plan: PlanProposal | None = None
    escalation_reason: EscalationReason | None = None
    # Onaya sunulan entegrasyon commit'i; birleştirmeden önce kaydedilir (açılışta uzlaştırma).
    merge_head: str | None = None
    # Koşunun kalıcı staging dalı ve güncel HEAD'i (ADR-005 D1); eski kayıtlarda yok.
    staging_branch: str | None = None
    staging_head: str | None = None
    # Planda görünür kılınan otomatik sıralama kenarları (ADR-005 D7).
    auto_edges: list[DependencyEdge] = Field(default_factory=list[DependencyEdge])
    last_seq_id: int = 0
    created_at: datetime
    updated_at: datetime
