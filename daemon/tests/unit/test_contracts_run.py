from datetime import UTC, datetime

import pytest
from pydantic import BaseModel

from aios_daemon.contracts.blackboard import TaskContract, VerifierVerdict, WorkerReport
from aios_daemon.contracts.run import (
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
