"""İzolasyon katmanı sözleşmeleri (worktree, entegrasyon, birleştirme)."""

from typing import Literal

from pydantic import BaseModel, Field


class WorktreeInfo(BaseModel):
    run_id: str
    task_id: str
    path: str
    branch: str
    base_commit: str


class IntegrationResult(BaseModel):
    status: Literal["ok", "conflict"]
    branch: str
    worktree_path: str
    head_commit: str | None = None
    applied_tasks: list[str] = Field(default_factory=list[str])
    conflict_task: str | None = None
    conflict_files: list[str] = Field(default_factory=list[str])


class StagingApplyResult(BaseModel):
    """Onaylı görev commit'inin staging dalına uygulanma sonucu (ADR-005 D3).

    `ff`: staging HEAD görev tabanıydı, ileri sarıldı; `picked`: tek commit cherry-pick edildi;
    `empty`: uygulanacak değişiklik yok (boş pick / commit yok); `conflict`: pick geri alındı,
    staging değişmedi. `head`: uygulamadan sonraki staging HEAD'i."""

    status: Literal["ff", "picked", "empty", "conflict"]
    head: str
    conflict_files: list[str] = Field(default_factory=list[str])


class MergeResult(BaseModel):
    status: Literal["merged", "base_moved", "worktree_dirty"]
    base_branch: str
    new_head: str | None = None
    detail: str = ""
