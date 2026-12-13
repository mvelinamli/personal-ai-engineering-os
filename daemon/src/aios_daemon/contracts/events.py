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


class StreamHello(BaseModel):
    """`/ws/events` `after_seq` OLMADAN açılınca ilk mesaj: o anki son küresel `seq_id`.

    İstemci bunu saklar; yeniden bağlanırken `after_seq=last_seq` verir. `event_type` alanı
    olmadığı için olay değildir.
    """

    type: Literal["hello"] = "hello"
    last_seq: int


class StreamPing(BaseModel):
    """Boşta canlılık mesajı (`/ws/runs` ve `/ws/events`): son gönderilen `seq_id`."""

    type: Literal["ping"] = "ping"
    last_seq: int
