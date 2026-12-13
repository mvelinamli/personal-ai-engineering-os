"""Koşu durumu deposu (`~/.aios/runs.db`): koşular, görevler, olay günlüğü.

lab.db yalnız analitiktir; yaşam döngüsü durumu burada tutulur (ARCHITECTURE §8b).

Thread-safety: tek bir sqlite bağlantısı `check_same_thread=False` ile açılır ve her işlem
`threading.Lock` altında, kısa ve senkron yürür. Bu yüzden her metot güvenle
`asyncio.to_thread(store.metot, ...)` ile sarmalanabilir.
"""

import json
import sqlite3
import threading
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from aios_daemon.contracts.api import ProjectInfo
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import RunSnapshot, RunState, TaskRecord
from aios_daemon.osutil.fsperm import prepare_private_db, restrict_sqlite_files

# Yalnızca sona ekleme yapılır, mevcut adımlar değiştirilmez.
_MIGRATIONS: list[str] = [
    """
    CREATE TABLE runs (
        run_id        TEXT PRIMARY KEY,
        state         TEXT NOT NULL,
        snapshot_json TEXT NOT NULL,
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );
    CREATE INDEX ix_runs_state ON runs(state);
    CREATE TABLE tasks (
        run_id      TEXT NOT NULL,
        task_id     TEXT NOT NULL,
        state       TEXT NOT NULL,
        record_json TEXT NOT NULL,
        PRIMARY KEY (run_id, task_id)
    );
    CREATE TABLE events (
        seq_id       INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id       TEXT NOT NULL,
        type         TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        ts           TEXT NOT NULL
    );
    CREATE INDEX ix_events_run ON events(run_id, seq_id);
    """,
    # 2: proje kaydı (ajanlar yalnız kullanıcının eklediği klasörlerde çalışır) + koşu → proje.
    """
    CREATE TABLE projects (
        project_id TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        path       TEXT NOT NULL UNIQUE,
        added_at   TEXT NOT NULL
    );
    CREATE TABLE run_projects (
        run_id     TEXT PRIMARY KEY,
        project_id TEXT NOT NULL
    );
    CREATE INDEX ix_run_projects_project ON run_projects(project_id);
    """,
]


def _now() -> str:
    return datetime.now(UTC).isoformat()


class RunStore:
    def __init__(self, db_path: Path) -> None:
        path = db_path.expanduser()
        prepare_private_db(path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=5.0)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        restrict_sqlite_files(path)  # WAL/shm şimdi oluştu
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            version: int = self._db.execute("PRAGMA user_version").fetchone()[0]
            for i, sql in enumerate(_MIGRATIONS[version:], start=version + 1):
                self._db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")

    @property
    def schema_version(self) -> int:
        with self._lock:
            return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    # --- koşular ------------------------------------------------------------------------------

    def _write_run(self, snapshot: RunSnapshot, *, insert: bool) -> None:
        verb = "INSERT" if insert else "INSERT OR REPLACE"
        with self._lock:
            self._db.execute(
                f"{verb} INTO runs (run_id, state, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    snapshot.run_id,
                    snapshot.state.value,
                    snapshot.model_dump_json(),
                    snapshot.created_at.isoformat(),
                    snapshot.updated_at.isoformat(),
                ),
            )

    def create_run(self, snapshot: RunSnapshot) -> None:
        """Aynı `run_id` zaten varsa `sqlite3.IntegrityError`."""
        self._write_run(snapshot, insert=True)

    def save_snapshot(self, snapshot: RunSnapshot) -> None:
        """Koşuyu yazar (yoksa oluşturur); durum sütunu snapshot ile eşzamanlı güncellenir."""
        self._write_run(snapshot, insert=False)

    def load_run(self, run_id: str) -> RunSnapshot | None:
        with self._lock:
            row = self._db.execute(
                "SELECT snapshot_json FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return None if row is None else RunSnapshot.model_validate_json(row["snapshot_json"])

    def list_runs(self, states: set[RunState] | None = None) -> list[RunSnapshot]:
        sql = "SELECT snapshot_json FROM runs"
        params: list[str] = []
        if states is not None:
            if not states:
                return []
            sql += f" WHERE state IN ({', '.join('?' * len(states))})"
            params = sorted(s.value for s in states)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY created_at, run_id", params).fetchall()
        return [RunSnapshot.model_validate_json(r["snapshot_json"]) for r in rows]

    # --- görevler -----------------------------------------------------------------------------

    def upsert_task(self, run_id: str, record: TaskRecord) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO tasks (run_id, task_id, state, record_json) "
                "VALUES (?, ?, ?, ?)",
                (run_id, record.task_id, record.state.value, record.model_dump_json()),
            )

    def load_tasks(self, run_id: str) -> list[TaskRecord]:
        with self._lock:
            rows = self._db.execute(
                "SELECT record_json FROM tasks WHERE run_id = ? ORDER BY task_id", (run_id,)
            ).fetchall()
        return [TaskRecord.model_validate_json(r["record_json"]) for r in rows]

    # --- olaylar ------------------------------------------------------------------------------

    def append_event(self, run_id: str, type: str, payload: dict[str, Any]) -> int:
        """Olayı ekler, atanan monotonik `seq_id`'yi döndürür."""
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO events (run_id, type, payload_json, ts) VALUES (?, ?, ?, ?)",
                (run_id, type, json.dumps(payload), _now()),
            )
            return int(cur.lastrowid or 0)

    def events_since(self, run_id: str, seq_id: int) -> list[OSEvent]:
        """`seq_id`'den KESİN büyük olayları sırayla döndürür. `task_id` payload'dan okunur."""
        with self._lock:
            rows = self._db.execute(
                "SELECT seq_id, run_id, type, payload_json, ts FROM events "
                "WHERE run_id = ? AND seq_id > ? ORDER BY seq_id",
                (run_id, seq_id),
            ).fetchall()
        return [self._event(r) for r in rows]

    def events_since_all(
        self,
        after_seq: int,
        types: Collection[str] | None = None,
        limit: int | None = None,
    ) -> list[OSEvent]:
        """Tüm koşuların `after_seq`'ten KESİN büyük olayları, `seq_id` sırasıyla.

        `types` verilirse yalnız bu olay türleri (boş küme → boş liste); `limit` en çok kaç olay.
        """
        if types is not None and not types:
            return []
        sql = "SELECT seq_id, run_id, type, payload_json, ts FROM events WHERE seq_id > ?"
        params: list[Any] = [after_seq]
        if types is not None:
            ordered = sorted(set(types))
            sql += f" AND type IN ({', '.join('?' * len(ordered))})"
            params.extend(ordered)
        sql += " ORDER BY seq_id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [self._event(r) for r in rows]

    def latest_seq(self) -> int:
        """Şimdiye dek atanmış en büyük küresel `seq_id` (olay yoksa 0)."""
        with self._lock:
            row = self._db.execute("SELECT COALESCE(MAX(seq_id), 0) AS m FROM events").fetchone()
        return int(row["m"])

    @staticmethod
    def _event(r: sqlite3.Row) -> OSEvent:
        payload: dict[str, Any] = json.loads(r["payload_json"])
        task_id = payload.get("task_id")
        return OSEvent.model_validate(
            {
                "seq_id": r["seq_id"],
                "timestamp": r["ts"],
                "run_id": r["run_id"],
                "task_id": task_id if isinstance(task_id, str) else None,
                "event_type": r["type"],
                "payload": payload,
            }
        )

    # --- projeler -----------------------------------------------------------------------------

    def add_project(self, project: ProjectInfo) -> None:
        """Aynı kimlik ya da yol zaten kayıtlıysa `sqlite3.IntegrityError`."""
        with self._lock:
            self._db.execute(
                "INSERT INTO projects (project_id, name, path, added_at) VALUES (?, ?, ?, ?)",
                (project.id, project.name, project.path, project.added_at.isoformat()),
            )

    @staticmethod
    def _project(row: sqlite3.Row) -> ProjectInfo:
        return ProjectInfo(
            id=row["project_id"], name=row["name"], path=row["path"], added_at=row["added_at"]
        )

    def get_project(self, project_id: str) -> ProjectInfo | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        return None if row is None else self._project(row)

    def list_projects(self) -> list[ProjectInfo]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM projects ORDER BY added_at, name").fetchall()
        return [self._project(r) for r in rows]

    def delete_project(self, project_id: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
            return cur.rowcount > 0

    def set_run_project(self, run_id: str, project_id: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO run_projects (run_id, project_id) VALUES (?, ?)",
                (run_id, project_id),
            )

    def project_of_run(self, run_id: str) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT project_id FROM run_projects WHERE run_id = ?", (run_id,)
            ).fetchone()
        return None if row is None else str(row["project_id"])

    def runs_of_project(self, project_id: str) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT run_id FROM run_projects WHERE project_id = ? ORDER BY run_id",
                (project_id,),
            ).fetchall()
        return [str(r["run_id"]) for r in rows]

    # --- yaşam döngüsü ------------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
