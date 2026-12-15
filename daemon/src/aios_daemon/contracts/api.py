"""REST API gövde şemaları (ARCHITECTURE.md §7). Yalnız Pydantic; I/O yok."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.run import EscalationReason, ResolveAction, RunState
from aios_daemon.contracts.system import SystemHealth


class ApiError(BaseModel):
    """Tüm hata yanıtlarının gövdesi."""

    code: str  # makine okunur: unauthorized, not_found, conflict, invalid_project, ...
    message: str


HealthResponse = SystemHealth  # `{status: "ok", mode: "setup"|"normal"}` (ADR-009 D8; tek şema)


# --- projeler -----------------------------------------------------------------------------------


class ProjectCreate(BaseModel):
    path: str = Field(min_length=1)  # mutlak yol (~ açılır); symlink'ler çözülür
    name: str | None = Field(default=None, min_length=1, max_length=100)


class ProjectInfo(BaseModel):
    id: str
    name: str
    path: str  # resolve edilmiş gerçek mutlak yol
    added_at: datetime
    # ADR-010 P6a: GET uçlarında hesaplanır, kayıtta saklanmaz; hesaplanamazsa None.
    branch: str | None = Field(
        default=None, description="Current branch name; null if unknown or not a git repo."
    )
    clean: bool | None = Field(
        default=None,
        description="True if the working tree has no changes (untracked too); null if unknown.",
    )
    gates: list[GateSpec] | None = Field(
        default=None, description="Gate commands detected from project files; null if undetected."
    )


class TreeEntry(BaseModel):
    name: str = Field(description="Entry file or directory name.")
    path: str = Field(description="Project-relative POSIX path.")
    kind: Literal["file", "dir"] = Field(description="Entry kind; symlinks are never listed.")
    size: int | None = Field(default=None, description="Size in bytes (files only).")


class ProjectTree(BaseModel):
    """`GET /api/projects/{id}/tree`: one directory level (read-only, ADR-010 D7)."""

    path: str = Field(description="Listed directory, project-relative POSIX path ('' = root).")
    entries: list[TreeEntry] = Field(description="Directories first, then files; by name.")
    truncated: bool = Field(description="True if the entry list was cut at the entry cap.")


class ProjectFile(BaseModel):
    """`GET /api/projects/{id}/file`: file content (read-only, ADR-010 D7)."""

    path: str = Field(description="Project-relative POSIX path.")
    size: int = Field(description="File size in bytes.")
    binary: bool = Field(description="True if the file looks binary; content is then null.")
    content: str | None = Field(
        default=None, description="UTF-8 text (invalid bytes replaced); null for binary files."
    )
    truncated: bool = Field(description="True if content was cut at the size cap.")


# --- koşular ------------------------------------------------------------------------------------


class StartRunRequest(BaseModel):
    project_id: str  # yalnız kayıtlı proje; serbest repo yolu kabul edilmez
    request: str = Field(min_length=1, max_length=20_000)


class StartRunResponse(BaseModel):
    run_id: str


class PlanApproveBody(BaseModel):
    """`POST /api/runs/{id}/plan/approve` → ResolveAction.APPROVE_PLAN."""

    profile_override: str | None = None


class PlanReviseBody(BaseModel):
    """`POST /api/runs/{id}/plan/revise` → ResolveAction.REVISE_PLAN."""

    feedback: str = Field(min_length=1, max_length=4_000)


class TaskResolveBody(BaseModel):
    """`POST /api/runs/{id}/tasks/{tid}/resolve` → görev düzeyi karar (task_id yoldan gelir)."""

    action: Literal[
        ResolveAction.RETRY_ESCALATED,
        ResolveAction.SWITCH_PROFILE_RETRY,
        ResolveAction.SKIP_TASK,
    ]
    profile_override: str | None = None


# --- koşu uçları: yanıtlar ----------------------------------------------------------------------


class RunSummary(BaseModel):
    """`GET /api/runs` liste öğesi (en yeni önce)."""

    run_id: str
    project_id: str | None = None
    state: RunState
    request: str
    escalation_reason: EscalationReason | None = None
    task_count: int = 0
    created_at: datetime
    updated_at: datetime


class RunActionResponse(BaseModel):
    """Karar uçlarının yanıtı: karar kabul edildi, işlem asenkron."""

    run_id: str
    action: ResolveAction
    accepted: Literal[True] = True


class TaskFileStat(BaseModel):
    path: str
    added: int = Field(ge=0)
    deleted: int = Field(ge=0)


class TaskDiffResponse(BaseModel):
    """`GET /api/runs/{id}/tasks/{tid}/diff`: görev worktree'sinin base_commit'e göre farkı."""

    diff: str  # birleşik diff; `truncated` ise MAX_DIFF_BYTES'ta kırpılmıştır
    files: list[TaskFileStat]
    truncated: bool = False
