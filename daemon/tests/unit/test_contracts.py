import json

import pytest
from pydantic import ValidationError

from aios_daemon.contracts.blackboard import (
    GateResult,
    TaskContract,
    VerifierVerdict,
    WorkerReport,
)
from aios_daemon.contracts.control import DiffStats, FileChange, FixPacket, LoopDecision
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.telemetry import ExecutionTelemetry


@pytest.mark.parametrize(
    "model",
    [
        TaskContract,
        WorkerReport,
        GateResult,
        VerifierVerdict,
        FixPacket,
        LoopDecision,
        OSEvent,
        ExecutionTelemetry,
    ],
)
def test_models_emit_json_schema(model: type) -> None:
    schema = model.model_json_schema()  # type: ignore[attr-defined]
    assert schema["type"] == "object"
    json.dumps(schema)  # CLI'lara --json-schema / --output-schema olarak verilebilir


def test_worker_summary_is_capped() -> None:
    with pytest.raises(ValidationError):
        WorkerReport(
            task_id="W1",
            attempt=1,
            status="completed",
            summary="x" * 801,
            modified_files=[],
            decisions_made=[],
        )


def test_verdict_confidence_bounds() -> None:
    with pytest.raises(ValidationError):
        VerifierVerdict(
            task_id="W1", attempt=1, verdict="approve", confidence=1.5, criteria_met={}, summary=""
        )


def test_diffstats_helpers() -> None:
    d = DiffStats(
        files=[
            FileChange(path="a.py", added=3, deleted=2),
            FileChange(path="b.md", added=1, deleted=0),
        ],
        diff_hash="h",
    )
    assert d.changed_lines == 6
    assert d.paths == ["a.py", "b.md"]
