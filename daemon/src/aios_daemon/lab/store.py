"""AI Lab telemetri deposu: tek dosya SQLite, WAL modu, şema sürümü `PRAGMA user_version`."""

import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from aios_daemon.contracts.telemetry import ExecutionTelemetry, ModelStat

# Her eleman bir şema sürümü; yalnızca sona ekleme yapılır, mevcut adımlar değiştirilmez.
_MIGRATIONS: list[str] = [
    """
    CREATE TABLE telemetry (
        event_id          TEXT PRIMARY KEY,
        run_id            TEXT NOT NULL,
        task_id           TEXT,
        project_name      TEXT NOT NULL,
        project_lang      TEXT NOT NULL,
        role              TEXT NOT NULL,
        task_category     TEXT NOT NULL,
        attempt           INTEGER NOT NULL,
        provider          TEXT NOT NULL,
        model_family      TEXT NOT NULL,
        model_name        TEXT NOT NULL,
        started_at        TEXT NOT NULL,
        duration_ms       INTEGER NOT NULL,
        prompt_chars      INTEGER NOT NULL,
        tokens_in         INTEGER,
        tokens_out        INTEGER,
        lines_added       INTEGER NOT NULL,
        lines_deleted     INTEGER NOT NULL,
        process_exit_code INTEGER NOT NULL,
        schema_valid      INTEGER NOT NULL,
        gate_passed       INTEGER,
        verifier_approved INTEGER,
        verify_tier       TEXT,
        compressor        TEXT,
        failure_tag       TEXT NOT NULL
    );
    CREATE INDEX ix_telemetry_run ON telemetry(run_id);
    CREATE INDEX ix_telemetry_model ON telemetry(role, task_category, provider, model_name);
    """,
]

COLUMNS: tuple[str, ...] = tuple(ExecutionTelemetry.model_fields)


class LabStore:
    def __init__(self, path: Path) -> None:
        path = path.expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=5.0)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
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
        return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    @property
    def journal_mode(self) -> str:
        return str(self._db.execute("PRAGMA journal_mode").fetchone()[0])

    def table_columns(self) -> tuple[str, ...]:
        return tuple(r["name"] for r in self._db.execute("PRAGMA table_info(telemetry)"))

    # --- yazma --------------------------------------------------------------------------------

    @staticmethod
    def _row(t: ExecutionTelemetry) -> tuple[Any, ...]:
        data = t.model_dump()
        data["started_at"] = t.started_at.isoformat()
        return tuple(data[c] for c in COLUMNS)

    def record(self, t: ExecutionTelemetry) -> None:
        self.record_many([t])

    def record_many(self, items: Iterable[ExecutionTelemetry]) -> None:
        rows = [self._row(t) for t in items]
        sql = (
            f"INSERT OR REPLACE INTO telemetry ({', '.join(COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(COLUMNS))})"
        )
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.executemany(sql, rows)
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # --- okuma --------------------------------------------------------------------------------

    def fetch(self, run_id: str | None = None) -> list[ExecutionTelemetry]:
        sql = "SELECT * FROM telemetry"
        params: tuple[str, ...] = ()
        if run_id is not None:
            sql, params = sql + " WHERE run_id = ?", (run_id,)
        rows = self._db.execute(sql + " ORDER BY started_at", params).fetchall()
        return [ExecutionTelemetry.model_validate(dict(r)) for r in rows]

    def model_stats(self, role: str = "worker") -> list[ModelStat]:
        sql = """
            SELECT role, task_category, provider, model_name,
                   COUNT(*) AS runs,
                   AVG(CASE WHEN gate_passed = 1 AND COALESCE(verifier_approved, 1) = 1
                            THEN 1.0 ELSE 0.0 END) AS first_pass_yield,
                   AVG(duration_ms) AS avg_duration_ms,
                   AVG(prompt_chars) AS avg_prompt_chars
            FROM telemetry
            WHERE role = ? AND attempt = 1
            GROUP BY role, task_category, provider, model_name
            ORDER BY task_category, first_pass_yield DESC, runs DESC
        """
        return [ModelStat.model_validate(dict(r)) for r in self._db.execute(sql, (role,))]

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
