"""WS olay zarflarının (contracts/events.py + contracts/session.py) JSON şemasını
OpenAPI 3.1 biçiminde stdout'a basar.

`ui/scripts/gen-types.mjs` bunu openapi-typescript'e verir. I/O yalnız stdout.
"""

import json

from pydantic.json_schema import models_json_schema

from aios_daemon.contracts.events import OSEvent, StreamHello, StreamPing
from aios_daemon.contracts.session import (
    SessionEvent,
    SessionHello,
    SessionPing,
    TaskAutoSkipped,
    TaskProposal,
    TaskStarted,
    TaskStartFailed,
)


def main() -> None:
    _, defs = models_json_schema(
        [
            (OSEvent, "serialization"),
            (StreamHello, "serialization"),
            (StreamPing, "serialization"),
            # Oturum WS zarfları (ADR-008 D10): OSEvent bölümü değişmez.
            (SessionEvent, "serialization"),
            (SessionHello, "serialization"),
            (SessionPing, "serialization"),
            # ADR-012 D4: session.task_proposed / session.task_started olay yükleri
            (TaskProposal, "serialization"),
            (TaskStarted, "serialization"),
            (TaskStartFailed, "serialization"),
            (TaskAutoSkipped, "serialization"),
        ],
        ref_template="#/components/schemas/{model}",
    )
    doc = {
        "openapi": "3.1.0",
        "info": {"title": "aios events", "version": "0"},
        "paths": {},
        "components": {"schemas": defs.get("$defs", {})},
    }
    print(json.dumps(doc, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
