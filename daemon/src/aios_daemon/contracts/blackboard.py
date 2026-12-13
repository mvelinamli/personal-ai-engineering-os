"""Ajanlar arası veri sözleşmeleri (Ana Ajan ↔ İşçi ↔ Çekirdek ↔ Denetleyici)."""

from typing import Literal

from pydantic import BaseModel, Field

TaskCategory = Literal["feature", "bugfix", "refactor", "test", "docs", "chore"]
Severity = Literal["blocker", "major", "minor", "nit"]


class TaskContract(BaseModel):
    task_id: str
    title: str
    objective: str
    depends_on: list[str] = Field(default_factory=list)
    context_files: list[str]
    allowed_paths: list[str]
    acceptance_criteria: list[str]
    task_category: TaskCategory
    assigned_profile: str
    max_attempts: int = Field(default=2, ge=1)  # toplam deneme tavanı (ilk deneme dahil)
    timeout_sec: int = 300


class WorkerReport(BaseModel):
    task_id: str
    attempt: int
    status: Literal["completed", "blocked", "needs_clarification"]
    summary: str = Field(max_length=800)
    modified_files: list[str]
    decisions_made: list[str]
    known_risks: list[str] = Field(default_factory=list)
    block_reason: str | None = None


class GateCheckItem(BaseModel):
    name: Literal["build", "lint", "typecheck", "test"]
    command: str
    passed: bool
    duration_ms: int
    raw_log_path: str


class GateResult(BaseModel):
    task_id: str
    attempt: int
    all_passed: bool
    checks: list[GateCheckItem]
    compressed_failure_summary: str | None = None


class ReviewFinding(BaseModel):
    severity: Severity
    file_path: str
    line_hint: int | None = None
    issue: str
    suggested_fix: str


class CriterionCheck(BaseModel):
    criterion: str
    met: bool


class VerifierVerdict(BaseModel):
    task_id: str
    attempt: int
    verdict: Literal["approve", "request_changes"]
    confidence: float = Field(ge=0.0, le=1.0)
    # dict yerine liste: strict JSON Schema (Codex) serbest anahtarlı nesneye izin vermez.
    criteria_met: list[CriterionCheck]
    findings: list[ReviewFinding] = Field(default_factory=list[ReviewFinding])
    summary: str = Field(max_length=600)
