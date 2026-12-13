"""Daemon ↔ İnce İstemci olay zarfı (snapshot + monotonik seq_id)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class OSEvent(BaseModel):
    seq_id: int
    timestamp: datetime
    run_id: str
    task_id: str | None = None
    event_type: Literal[
        "run.state_changed",
        "plan.proposed",
        "task.state_changed",
        "task.progress",
        "gate.completed",
        "verifier.completed",
        "quota.circuit_opened",
        "run.ready_to_merge",
        "run.escalation_needed",
        "run.completed",
        "run.interrupted",
        "integration.skipped_empty",
    ]
    payload: dict[str, Any]
