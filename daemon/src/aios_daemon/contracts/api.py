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


class ProjectFileList(BaseModel):
    """`GET /api/projects/{id}/files`: file paths for quick-open (read-only)."""

    paths: list[str] = Field(description="Project-relative POSIX paths, best match first.")
    truncated: bool = Field(description="True if more files matched than were returned.")


class FsEntry(BaseModel):
    """One child directory in a `GET /api/fs/dirs` listing."""

    name: str = Field(description="Directory name.")
    path: str = Field(description="Absolute real path of the directory.")
    is_git_repo: bool = Field(description="True if the directory contains a `.git` entry.")
    is_registered: bool = Field(description="True if the path is already a registered project.")


class FsBreadcrumb(BaseModel):
    name: str = Field(description="Segment label ('~' for the home directory).")
    path: str = Field(description="Absolute path up to and including this segment.")


class FsListing(BaseModel):
    """`GET /api/fs/dirs`: read-only directory listing inside the user's home (folder picker)."""

    path: str = Field(description="Resolved absolute path of the listed directory.")
    parent: str | None = Field(description="Parent directory; null at the top boundary (home).")
    home: str = Field(description="The user's home directory (the browsing boundary).")
    breadcrumbs: list[FsBreadcrumb] = Field(description="Segments from home to `path`.")
    entries: list[FsEntry] = Field(description="Child directories only, sorted by name.")
    truncated: bool = Field(description="True if the entry list was cut at the entry cap.")
    is_git_repo: bool = Field(description="True if `path` itself contains a `.git` entry.")
    is_registered: bool = Field(description="True if `path` is already a registered project.")


class SearchMatch(BaseModel):
    """One matching line of a project search."""

    path: str = Field(description="Project-relative POSIX path of the file.")
    line: int = Field(description="1-based line number.")
    column: int | None = Field(
        default=None, description="1-based character column of the first match, if known."
    )
    text: str = Field(description="The matching line, cut at 400 characters.")


class ProjectSearch(BaseModel):
    """`GET /api/projects/{id}/search`: read-only content search (ADR-010 D7, P6b)."""

    query: str = Field(description="The query as received.")
    path: str = Field(description="Search scope, project-relative directory ('' = whole project).")
    matches: list[SearchMatch] = Field(description="Matches ordered by path, then line.")
    truncated: bool = Field(
        description="True if the result cap, the time limit or the file/size caps cut the search."
    )
    engine: Literal["git", "walk"] = Field(
        description="'git' = git grep (tracked + untracked-not-ignored); 'walk' = non-git fallback."
    )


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
