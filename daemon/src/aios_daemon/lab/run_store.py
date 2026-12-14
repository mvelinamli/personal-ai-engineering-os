"""Koşu durumu deposu (`~/.aios/runs.db`): koşular, görevler, olay günlüğü.

lab.db yalnız analitiktir; yaşam döngüsü durumu burada tutulur (ARCHITECTURE §8b).

Thread-safety: tek bir sqlite bağlantısı `check_same_thread=False` ile açılır ve her işlem
`threading.Lock` altında, kısa ve senkron yürür. Bu yüzden her metot güvenle
`asyncio.to_thread(store.metot, ...)` ile sarmalanabilir.
"""

import json
import logging
import re
import sqlite3
import threading
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from aios_daemon.contracts.api import ProjectInfo
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.contracts.lab import PolicyDiffEntry, PolicyRevision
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
    # 3: sağlayıcı devre durumu (ADR-006 D7, K2). Satırlar silinmez; closed satır da tutulur.
    """
    CREATE TABLE provider_health (
        provider             TEXT PRIMARY KEY,
        state                TEXT NOT NULL CHECK (state IN ('closed','open','half_open')),
        reason               TEXT NOT NULL DEFAULT 'none',
        quota_scope          TEXT CHECK (quota_scope IN ('rate','window')),
        cooldown_until       TEXT,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        last_error           TEXT NOT NULL DEFAULT '',
        opened_at            TEXT,
        updated_at           TEXT NOT NULL
    );
    """,
    # 4: politika revizyon geçmişi (ADR-007 D10.6). Operasyoneldir (geri alma yedek yolunu tutar):
    # lab.db silinse de kaybolmasın diye runs.db'de. Satırlar silinmez (geri alma da yeni satır).
    """
    CREATE TABLE policy_revisions (
        revision        TEXT PRIMARY KEY,
        parent_revision TEXT,
        applied_at      TEXT NOT NULL,
        source          TEXT NOT NULL CHECK (source IN ('advisor','rollback','manual_toggle')),
        report_id       TEXT,
        diff_json       TEXT NOT NULL,
        file_sha256     TEXT NOT NULL,
        backup_path     TEXT,
        summary         TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX ix_policy_revisions_applied ON policy_revisions(applied_at);
    """,
]

# `load_provider_health` AÇIK sütun listesi (SELECT * değil): ProviderHealth extra="forbid"'dır;
# tabloya ileride eklenen bir sütun eski kodda yüklemeyi kırmaz, yalnız okunmaz (ADR-006 D5/D7).
_HEALTH_COLUMNS: tuple[str, ...] = (
    "provider",
    "state",
    "reason",
    "quota_scope",
    "cooldown_until",
    "consecutive_failures",
    "last_error",
    "opened_at",
    "updated_at",
)

# `policy_revisions` AÇIK sütun listesi (ADR-007 D10.6); `diff` alanı `diff_json` sütunundadır.
_POLICY_COLUMNS: tuple[str, ...] = (
    "revision",
    "parent_revision",
    "applied_at",
    "source",
    "report_id",
    "diff_json",
    "file_sha256",
    "backup_path",
    "summary",
)
_LAB_REVISION_RE = re.compile(r"lab-v([0-9]+)")


def _revision_number(revision: str) -> tuple[int, int, str]:
    """Sıralama anahtarı: ``lab-v<n>`` → ``(1, n, ad)``; diğerleri ``(0, 0, ad)``."""
    if m := _LAB_REVISION_RE.fullmatch(revision):
        return (1, int(m.group(1)), revision)
    return (0, 0, revision)


log = logging.getLogger(__name__)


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

    # --- sağlayıcı sağlığı (ADR-006 D7; drivers.circuit.HealthPersistence) --------------------

    def save_provider_health(self, h: ProviderHealth) -> None:
        """Upsert (``ON CONFLICT(provider) DO UPDATE``): son yazan kazanır. Anlar tz bilgisiyle
        ISO-8601 saklanır (``ProviderHealth`` zaten UTC'ye çevirir → ``+00:00``)."""
        values = (
            h.provider,
            h.state,
            h.reason,
            h.quota_scope,
            h.cooldown_until.isoformat() if h.cooldown_until is not None else None,
            h.consecutive_failures,
            h.last_error,
            h.opened_at.isoformat() if h.opened_at is not None else None,
            h.updated_at.isoformat(),
        )
        cols = ", ".join(_HEALTH_COLUMNS)
        updates = ", ".join(f"{c} = excluded.{c}" for c in _HEALTH_COLUMNS[1:])
        with self._lock:
            self._db.execute(
                f"INSERT INTO provider_health ({cols}) VALUES ({', '.join('?' * len(values))}) "
                f"ON CONFLICT(provider) DO UPDATE SET {updates}",
                values,
            )

    def load_provider_health(self) -> list[ProviderHealth]:
        """Tüm satırlar (sağlayıcı adına göre sıralı).

        Doğrulanamayan (bozuk / elle düzenlenmiş) satır açılışı engellemez: günlüğe uyarı yazılır
        ve atlanır; o sağlayıcı temiz ``closed`` başlar, ilk geçişte satırın üzerine yazılır.
        """
        with self._lock:
            rows = self._db.execute(
                f"SELECT {', '.join(_HEALTH_COLUMNS)} FROM provider_health ORDER BY provider"
            ).fetchall()
        out: list[ProviderHealth] = []
        for r in rows:
            try:
                out.append(ProviderHealth.model_validate({c: r[c] for c in _HEALTH_COLUMNS}))
            except ValueError as exc:  # pydantic ValidationError ValueError'dır
                log.warning("provider_health satırı yok sayıldı (%s): %s", r["provider"], exc)
        return out

    # --- politika revizyonları (ADR-007 D10.6) ------------------------------------------------

    def add_policy_revision(self, rev: PolicyRevision) -> None:
        """Yeni revizyon; aynı ``revision`` zaten varsa ``sqlite3.IntegrityError`` (geçmiş
        değiştirilmez)."""
        values = (
            rev.revision,
            rev.parent_revision,
            rev.applied_at.astimezone(UTC).isoformat(),
            rev.source,
            rev.report_id,
            json.dumps([d.model_dump() for d in rev.diff], ensure_ascii=False),
            rev.file_sha256,
            rev.backup_path,
            rev.summary,
        )
        with self._lock:
            self._db.execute(
                f"INSERT INTO policy_revisions ({', '.join(_POLICY_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(values))})",
                values,
            )

    @staticmethod
    def _policy_revision(r: sqlite3.Row) -> PolicyRevision:
        data = {c: r[c] for c in _POLICY_COLUMNS if c != "diff_json"}
        diff: list[Any] = json.loads(r["diff_json"])
        data["diff"] = [PolicyDiffEntry.model_validate(d) for d in diff]
        return PolicyRevision.model_validate(data)

    def list_policy_revisions(self) -> list[PolicyRevision]:
        """En yeni önce: ``applied_at`` azalan; eşitlikte ``lab-v<n>`` revizyon numarasına göre
        sayısal azalan (``lab-v10`` > ``lab-v9``), numarasızlar en sonda ada göre azalan."""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {', '.join(_POLICY_COLUMNS)} FROM policy_revisions "
                "ORDER BY applied_at DESC, revision DESC"
            ).fetchall()
        revs = [self._policy_revision(r) for r in rows]
        # SQL metin sıralaması "lab-v9" > "lab-v10" der; eşitlik bozma sayısal (kararlı sıralama).
        revs.sort(key=lambda r: _revision_number(r.revision), reverse=True)
        revs.sort(key=lambda r: r.applied_at, reverse=True)
        return revs

    def get_policy_revision(self, revision: str) -> PolicyRevision | None:
        with self._lock:
            row = self._db.execute(
                f"SELECT {', '.join(_POLICY_COLUMNS)} FROM policy_revisions WHERE revision = ?",
                (revision,),
            ).fetchone()
        return None if row is None else self._policy_revision(row)

    def max_lab_revision_number(self) -> int:
        """``lab-v<n>`` biçimindeki revizyonların en büyük ``n``'i (yoksa 0); yeni = n + 1."""
        with self._lock:
            rows = self._db.execute(
                "SELECT revision FROM policy_revisions WHERE revision LIKE 'lab-v%'"
            ).fetchall()
        nums = [int(m.group(1)) for r in rows if (m := _LAB_REVISION_RE.fullmatch(r["revision"]))]
        return max(nums, default=0)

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
