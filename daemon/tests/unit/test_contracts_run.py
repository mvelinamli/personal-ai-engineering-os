from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ValidationError

from aios_daemon.contracts.blackboard import TaskContract, VerifierVerdict, WorkerReport
from aios_daemon.contracts.config import ProjectConfig
from aios_daemon.contracts.run import (
    DependencyEdge,
    EscalationReason,
    PlanProposal,
    ResolveAction,
    ResolveRequest,
    RunSnapshot,
    RunState,
    TaskRecord,
    TaskState,
    TriageResult,
)
from aios_daemon.contracts.workspace import StagingApplyResult
from aios_daemon.drivers.codex_cli import strict_schema

CONTRACT = TaskContract(
    task_id="t1",
    title="T",
    objective="o",
    context_files=["a.py"],
    allowed_paths=["a.py"],
    acceptance_criteria=["c"],
    task_category="feature",
    assigned_profile="coder_standard",
)
NOW = datetime(2026, 1, 1, tzinfo=UTC)

SAMPLES: list[BaseModel] = [
    TriageResult(
        category="docs",
        complexity="trivial",
        fast_path_eligible=True,
        estimated_files=1,
        rationale="r",
    ),
    PlanProposal(summary="s", tasks=[CONTRACT]),
    WorkerReport(
        task_id="t1",
        attempt=1,
        status="completed",
        summary="s",
        modified_files=[],
        decisions_made=[],
    ),
    VerifierVerdict(
        task_id="t1",
        attempt=1,
        verdict="approve",
        confidence=0.9,
        criteria_met=[],
        summary="s",
    ),
]


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda m: type(m).__name__)
def test_strict_schema_and_roundtrip(sample: BaseModel) -> None:
    model = type(sample)
    schema = strict_schema(model.model_json_schema())
    assert schema["additionalProperties"] is False
    assert model.model_validate(sample.model_dump(mode="json")) == sample
    assert model.model_validate_json(sample.model_dump_json()) == sample


def test_snapshot_roundtrip() -> None:
    snap = RunSnapshot(
        run_id="r",
        state=RunState.INTERRUPTED,
        request="x",
        base_commit="abc",
        tasks=[
            TaskRecord(
                task_id="t1",
                state=TaskState.ESCALATED,
                escalation_reason=EscalationReason.BASE_MOVED,
            )
        ],
        created_at=NOW,
        updated_at=NOW,
    )
    assert RunSnapshot.model_validate_json(snap.model_dump_json()) == snap
    assert ResolveRequest(action=ResolveAction.ABORT).task_id is None


def test_enum_members() -> None:
    assert {e.value for e in EscalationReason} == {
        "blocked",
        "no_progress",
        "infra",
        "repeated_fingerprint",
        "max_attempts",
        "base_moved",
        "worktree_dirty",
        "integration_conflict",
        "integration_gate_failed",
        "plan_invalid",
        "no_approved_tasks",
    }
    assert RunState.INTERRUPTED and TaskState.INTERRUPTED


# Faz 6B öncesi (ADR-005'ten önce) yazılmış snapshot: yeni alanlar yok.
LEGACY_SNAPSHOT_JSON = """{
  "run_id": "r-old", "state": "ESCALATED", "request": "x", "base_commit": "abc",
  "tasks": [{"task_id": "t1", "state": "APPROVED", "attempt": 1,
             "worktree_path": "/w/t1", "branch": "aios/r-old/t1",
             "fingerprints": [], "escalation_reason": null, "telemetry_event_ids": []}],
  "plan": null, "escalation_reason": "integration_conflict", "merge_head": null,
  "last_seq_id": 7,
  "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"
}"""
LEGACY_TASK_JSON = '{"task_id": "t2", "state": "PENDING"}'


def test_legacy_snapshot_without_staging_fields_parses() -> None:
    snap = RunSnapshot.model_validate_json(LEGACY_SNAPSHOT_JSON)
    assert snap.staging_branch is None and snap.staging_head is None
    assert snap.auto_edges == []
    t = snap.tasks[0]
    assert t.base_commit is None and t.staged_commit is None and t.blocked_by == []
    rec = TaskRecord.model_validate_json(LEGACY_TASK_JSON)
    assert rec.blocked_by == [] and rec.base_commit is None


def test_staging_fields_roundtrip() -> None:
    snap = RunSnapshot(
        run_id="r",
        state=RunState.EXECUTING_TASKS,
        request="x",
        base_commit="abc",
        tasks=[
            TaskRecord(
                task_id="W2",
                state=TaskState.BLOCKED_UPSTREAM,
                base_commit="s1",
                blocked_by=["W1"],
            ),
            TaskRecord(
                task_id="W1", state=TaskState.STAGING, base_commit="abc", staged_commit="s2"
            ),
        ],
        staging_branch="aios/r/_staging",
        staging_head="s2",
        auto_edges=[DependencyEdge(from_task="W1", to_task="W3", patterns=["src/a.py"])],
        created_at=NOW,
        updated_at=NOW,
    )
    assert RunSnapshot.model_validate_json(snap.model_dump_json()) == snap
    # Kenarın kalıpları varsayılanlı.
    assert DependencyEdge(from_task="a", to_task="b").patterns == []


def test_new_task_states() -> None:
    assert TaskState("STAGING") is TaskState.STAGING
    assert TaskState("BLOCKED_UPSTREAM") is TaskState.BLOCKED_UPSTREAM


def test_project_config_max_parallel_tasks() -> None:
    cfg = ProjectConfig(project_name="p", primary_language="python")
    assert cfg.max_parallel_tasks == 3
    assert (
        ProjectConfig(
            project_name="p", primary_language="python", max_parallel_tasks=1
        ).max_parallel_tasks
        == 1
    )
    with pytest.raises(ValidationError):
        ProjectConfig(project_name="p", primary_language="python", max_parallel_tasks=0)


def test_staging_apply_result() -> None:
    r = StagingApplyResult(status="ff", head="abc")
    assert r.conflict_files == []
    assert StagingApplyResult.model_validate_json(r.model_dump_json()) == r
    with pytest.raises(ValidationError):
        StagingApplyResult.model_validate({"status": "merged", "head": "abc"})
