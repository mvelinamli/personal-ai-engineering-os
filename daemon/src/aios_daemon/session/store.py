"""Oturum deposu: ``~/.aios/sessions.db`` (SQLite WAL, 0600; ADR-008 D3).

``lab.db``/``runs.db`` ile aynı göç kalıbı (``PRAGMA user_version``; yalnız sona ekleme) ama
onlardan bağımsız: ``lab/`` import edilmez. Yalnız kalıcı olaylar ``session_events``'e
yazılır; delta'lar bellekte yaşar (ADR-008 D10).

Sözleşmeler: (1) ``foreign_keys=ON`` + çocuk tablolarda ``ON DELETE CASCADE``; var olmayan oturuma
yazan her yazıcı ``KeyError(session_id)`` verir (tek istisna türü; ``update_*``/``delete_*`` ise
satır yoksa ``False`` döner). (2) Bozuk JSON/şema: LİSTE okumaları (oturum/tur/eleştiri/olay)
bozuk satırı atlayıp günlüğe yazar; TEKİL okumalar (``get_*``) ``ValueError``
(ValidationError dahil) fırlatır. (3) ``save_ledger`` ``updated_at``'i geri götürmez (MAX).
"""

import json
import logging
import sqlite3
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pydantic import BaseModel, ValidationError

from aios_daemon.contracts.session import (
    PERSISTENT_EVENT_TYPES,
    ChatTurn,
    CritiqueCard,
    DecisionLedger,
    LedgerReason,
    Session,
    SessionCall,
    SessionMode,
    SessionStatus,
    SessionTask,
    SessionUsage,
)
from aios_daemon.osutil.fsperm import prepare_private_db, restrict_sqlite_files

_log = logging.getLogger(__name__)

# Her eleman bir şema sürümü; yalnızca sona ekleme yapılır, mevcut adımlar değiştirilmez.
_MIGRATIONS: list[str] = [
    """
    CREATE TABLE sessions (
        session_id      TEXT PRIMARY KEY,
        mode            TEXT NOT NULL CHECK (mode IN ('ask','design')),
        title           TEXT NOT NULL,
        project_id      TEXT,
        active_provider TEXT NOT NULL,
        active_model    TEXT NOT NULL,
        ask_tools       INTEGER NOT NULL DEFAULT 1,
        ledger_json     TEXT,
        ledger_rev      INTEGER NOT NULL DEFAULT 0,
        promoted_run_id TEXT,
        status          TEXT NOT NULL CHECK (status IN ('active','archived')),
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    );
    CREATE INDEX ix_sessions_listing ON sessions(mode, project_id, status, updated_at);
    CREATE TABLE session_turns (
        turn_id               TEXT PRIMARY KEY,
        session_id            TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        idx                   INTEGER NOT NULL,
        role                  TEXT NOT NULL CHECK (role IN ('user','assistant','critique')),
        content               TEXT NOT NULL,
        provider              TEXT,
        model_name            TEXT,
        referenced_files_json TEXT NOT NULL DEFAULT '[]',
        tokens_in             INTEGER,
        tokens_out            INTEGER,
        status                TEXT NOT NULL CHECK (status IN
                                  ('streaming','complete','failed','interrupted')),
        error_kind            TEXT,
        created_at            TEXT NOT NULL,
        UNIQUE (session_id, idx)
    );
    CREATE TABLE ledger_revisions (
        session_id  TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        revision    INTEGER NOT NULL,
        ledger_json TEXT NOT NULL,
        reason      TEXT NOT NULL CHECK (reason IN ('llm','window_degrade','finding','manual')),
        created_at  TEXT NOT NULL,
        PRIMARY KEY (session_id, revision)
    );
    CREATE TABLE session_critiques (
        critique_id         TEXT PRIMARY KEY,
        session_id          TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        based_on_ledger_rev INTEGER NOT NULL,
        critic_provider     TEXT NOT NULL,
        critic_model_family TEXT NOT NULL,
        critic_model_name   TEXT NOT NULL,
        payload_json        TEXT NOT NULL,
        created_at          TEXT NOT NULL
    );
    CREATE INDEX ix_session_critiques_session ON session_critiques(session_id, created_at);
    CREATE TABLE session_calls (
        call_id       TEXT PRIMARY KEY,
        session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        turn_id       TEXT,
        kind          TEXT NOT NULL CHECK (kind IN
                          ('ask','design','ledger_compress','design_critique')),
        provider      TEXT NOT NULL,
        model_name    TEXT NOT NULL,
        tokens_in     INTEGER,
        tokens_out    INTEGER,
        cached_tokens INTEGER,
        duration_ms   INTEGER NOT NULL,
        error_kind    TEXT NOT NULL,
        created_at    TEXT NOT NULL
    );
    CREATE INDEX ix_session_calls_time ON session_calls(created_at);
    CREATE TABLE session_events (
        session_id   TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        seq          INTEGER NOT NULL,
        type         TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        ts           TEXT NOT NULL,
        PRIMARY KEY (session_id, seq)
    );
    """,
    # v2 (Faz 7.5 T1): Promote sonrası kullanılan/kaydedilen proje kimliği. Göç 1 DEĞİŞMEZ.
    """
    ALTER TABLE sessions ADD COLUMN promoted_project_id TEXT;
    """,
    # v3 (ADR-012 D3/D4): ``chat`` modu ve ``chat`` çağrı türü (CHECK kısıtları SQLite'ta ALTER ile
    # değişmez → tablo yeniden kurulur; SQLite'ın 12 adımlı prosedürü, foreign_keys KAPALIYKEN:
    # ``_migrate``), ``sessions.task_run_ids_json`` ve ``session_tasks``. Satırlar aynen taşınır.
    """
    CREATE TABLE sessions_v3 (
        session_id          TEXT PRIMARY KEY,
        mode                TEXT NOT NULL CHECK (mode IN ('ask','design','chat')),
        title               TEXT NOT NULL,
        project_id          TEXT,
        active_provider     TEXT NOT NULL,
        active_model        TEXT NOT NULL,
        ask_tools           INTEGER NOT NULL DEFAULT 1,
        ledger_json         TEXT,
        ledger_rev          INTEGER NOT NULL DEFAULT 0,
        promoted_run_id     TEXT,
        status              TEXT NOT NULL CHECK (status IN ('active','archived')),
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        promoted_project_id TEXT,
        task_run_ids_json   TEXT NOT NULL DEFAULT '[]'
    );
    INSERT INTO sessions_v3 (session_id, mode, title, project_id, active_provider, active_model,
        ask_tools, ledger_json, ledger_rev, promoted_run_id, status, created_at, updated_at,
        promoted_project_id)
    SELECT session_id, mode, title, project_id, active_provider, active_model, ask_tools,
        ledger_json, ledger_rev, promoted_run_id, status, created_at, updated_at,
        promoted_project_id
    FROM sessions;
    DROP TABLE sessions;
    ALTER TABLE sessions_v3 RENAME TO sessions;
    CREATE INDEX ix_sessions_listing ON sessions(mode, project_id, status, updated_at);
    CREATE TABLE session_calls_v3 (
        call_id       TEXT PRIMARY KEY,
        session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        turn_id       TEXT,
        kind          TEXT NOT NULL CHECK (kind IN
                          ('ask','design','chat','ledger_compress','design_critique')),
        provider      TEXT NOT NULL,
        model_name    TEXT NOT NULL,
        tokens_in     INTEGER,
        tokens_out    INTEGER,
        cached_tokens INTEGER,
        duration_ms   INTEGER NOT NULL,
        error_kind    TEXT NOT NULL,
        created_at    TEXT NOT NULL
    );
    INSERT INTO session_calls_v3 SELECT call_id, session_id, turn_id, kind, provider, model_name,
        tokens_in, tokens_out, cached_tokens, duration_ms, error_kind, created_at
    FROM session_calls;
    DROP TABLE session_calls;
    ALTER TABLE session_calls_v3 RENAME TO session_calls;
    CREATE INDEX ix_session_calls_time ON session_calls(created_at);
    CREATE TABLE session_tasks (
        proposal_id TEXT PRIMARY KEY,
        session_id  TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        turn_id     TEXT,
        source      TEXT NOT NULL CHECK (source IN ('model','manual')),
        title       TEXT NOT NULL,
        request     TEXT NOT NULL,
        run_id      TEXT,
        created_at  TEXT NOT NULL,
        started_at  TEXT
    );
    CREATE INDEX ix_session_tasks_session ON session_tasks(session_id, created_at);
    """,
    # v4 (ADR-012 P1-F F3): oturum modelinin kaynağı. Eski satırlar "config" (geriye uyumlu).
    """
    ALTER TABLE sessions ADD COLUMN model_source TEXT NOT NULL DEFAULT 'config'
        CHECK (model_source IN ('config','discovered'));
    """,
    # v5 (ADR-013 D6): otomatik başlatma sonucu kalıcı (hata kodu / atlanma nedeni).
    """
    ALTER TABLE session_tasks ADD COLUMN start_error TEXT;
    ALTER TABLE session_tasks ADD COLUMN skip_reason TEXT;
    """,
]
# Tablo yeniden kuran (foreign_keys kapalı çalışması gereken) göç sürümleri.
_REBUILD_VERSIONS = frozenset({3})

_SESSION_COLUMNS = (
    "session_id",
    "mode",
    "title",
    "project_id",
    "active_provider",
    "active_model",
    "ask_tools",
    "ledger_rev",
    "promoted_run_id",
    "promoted_project_id",
    "status",
    "created_at",
    "updated_at",
    "task_run_ids_json",
    "model_source",
)
_TURN_COLUMNS = (
    "turn_id",
    "session_id",
    "idx",
    "role",
    "content",
    "provider",
    "model_name",
    "referenced_files_json",
    "tokens_in",
    "tokens_out",
    "status",
    "error_kind",
    "created_at",
)
_UPDATABLE_SESSION = frozenset(
    {
        "title",
        "status",
        "active_provider",
        "active_model",
        "model_source",
        "ask_tools",
        "promoted_run_id",
        "promoted_project_id",
    }
)
_UPDATABLE_TURN = frozenset(
    {
        "content",
        "status",
        "error_kind",
        "tokens_in",
        "tokens_out",
        "referenced_files",
        "provider",
        "model_name",
    }
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def _json(model: BaseModel) -> str:
    return model.model_dump_json()


def _is_fk_error(exc: sqlite3.IntegrityError) -> bool:
    return "FOREIGN KEY" in str(exc).upper()


class SessionStore:
    def __init__(self, path: Path) -> None:
        path = path.expanduser()
        prepare_private_db(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=5.0)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        restrict_sqlite_files(path)  # WAL/shm şimdi oluştu
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def _migrate(self) -> None:
        """Eksik göçleri sırayla uygular. Tablo yeniden kuran adımlar (``_REBUILD_VERSIONS``)
        ``foreign_keys=OFF`` iken çalışır (aksi halde ``DROP TABLE sessions`` çocuk satırları
        CASCADE ile silerdi); işlem sonunda ``foreign_key_check`` boş olmalıdır, değilse geri
        alınır. Hata olursa açık işlem geri alınır ve veritabanı eski sürümde kalır."""
        with self._lock:
            version: int = self._db.execute("PRAGMA user_version").fetchone()[0]
            for i, sql in enumerate(_MIGRATIONS[version:], start=version + 1):
                rebuild = i in _REBUILD_VERSIONS
                if rebuild:
                    self._db.execute("PRAGMA foreign_keys=OFF")  # işlem DIŞINDA etkilidir
                try:
                    if rebuild:
                        self._db.executescript(f"BEGIN;\n{sql}")
                        bad = self._db.execute("PRAGMA foreign_key_check").fetchall()
                        if bad:
                            raise sqlite3.IntegrityError(
                                f"session store migration {i}: foreign key check failed"
                            )
                        # execute (executescript değil): bekleyen işlemi örtük COMMIT etmez
                        self._db.execute(f"PRAGMA user_version={i}")
                        self._db.execute("COMMIT")
                    else:
                        self._db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")
                except BaseException:
                    if self._db.in_transaction:
                        self._db.execute("ROLLBACK")
                    raise
                finally:
                    if rebuild:
                        self._db.execute("PRAGMA foreign_keys=ON")

    @property
    def schema_version(self) -> int:
        return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    @property
    def journal_mode(self) -> str:
        return str(self._db.execute("PRAGMA journal_mode").fetchone()[0])

    # --- oturumlar ----------------------------------------------------------------------------

    @staticmethod
    def _session_from(row: sqlite3.Row) -> Session:
        data: dict[str, Any] = {k: row[k] for k in _SESSION_COLUMNS}
        data["ask_tools"] = bool(data["ask_tools"])
        data["task_run_ids"] = json.loads(data.pop("task_run_ids_json") or "[]")
        return Session.model_validate(data)

    def create_session(self, s: Session) -> None:
        values = (
            s.session_id,
            s.mode,
            s.title,
            s.project_id,
            s.active_provider,
            s.active_model,
            int(s.ask_tools),
            s.ledger_rev,
            s.promoted_run_id,
            s.promoted_project_id,
            s.status,
            _iso(s.created_at),
            _iso(s.updated_at),
            json.dumps(s.task_run_ids),
            s.model_source,
        )
        marks = ",".join("?" * len(_SESSION_COLUMNS))
        with self._lock:
            self._db.execute(
                f"INSERT INTO sessions ({','.join(_SESSION_COLUMNS)}) VALUES ({marks})", values
            )

    def get_session(self, session_id: str) -> Session | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM sessions WHERE session_id=?", (session_id,)
            ).fetchone()
        return self._session_from(row) if row else None

    def list_sessions(
        self,
        *,
        mode: SessionMode | None = None,
        project_id: str | None = None,
        status: SessionStatus | None = None,
        drafts_only: bool = False,
        limit: int = 200,
    ) -> list[Session]:
        """En son güncellenen önce. ``drafts_only``: ``project_id IS NULL`` (taslaklar)."""
        conds: list[str] = []
        params: list[Any] = []
        for col, val in (("mode", mode), ("project_id", project_id), ("status", status)):
            if val is not None:
                conds.append(f"{col}=?")
                params.append(val)
        if drafts_only:
            conds.append("project_id IS NULL")
        where = f"WHERE {' AND '.join(conds)}" if conds else ""
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM sessions {where} ORDER BY updated_at DESC, session_id LIMIT ?",
                (*params, limit),
            ).fetchall()
        out: list[Session] = []
        for row in rows:
            try:
                out.append(self._session_from(row))
            except ValidationError:
                _log.warning("sessions: corrupt session row skipped: %s", row["session_id"])
        return out

    def update_session(self, session_id: str, updated_at: datetime, **fields: Any) -> bool:
        """İzinli alanları günceller (``ledger_rev`` yalnız ``save_ledger``). Satır yoksa False."""
        unknown = set(fields) - _UPDATABLE_SESSION
        if unknown:
            raise ValueError(f"non-updatable session field: {sorted(unknown)}")
        sets = [f"{k}=?" for k in fields] + ["updated_at=?"]
        params = [int(v) if isinstance(v, bool) else v for v in fields.values()]
        with self._lock:
            cur = self._db.execute(
                f"UPDATE sessions SET {','.join(sets)} WHERE session_id=?",
                (*params, _iso(updated_at), session_id),
            )
        return cur.rowcount > 0

    def delete_session(self, session_id: str) -> bool:
        """Oturumu siler; çocuk satırlar ``ON DELETE CASCADE`` ile gider."""
        with self._lock:
            cur = self._db.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))
        return cur.rowcount > 0

    def _insert(self, sql: str, params: Sequence[Any], session_id: str) -> None:
        """Çocuk satırı ekler; oturum yoksa ``KeyError`` (diğer bütünlük hataları aynen)."""
        with self._lock:
            try:
                self._db.execute(sql, params)
            except sqlite3.IntegrityError as exc:
                if _is_fk_error(exc):
                    raise KeyError(session_id) from exc
                raise

    # --- turlar -------------------------------------------------------------------------------

    @staticmethod
    def _turn_from(row: sqlite3.Row) -> ChatTurn:
        data: dict[str, Any] = {k: row[k] for k in _TURN_COLUMNS}
        data["referenced_files"] = json.loads(data.pop("referenced_files_json"))
        return ChatTurn.model_validate(data)

    def next_turn_idx(self, session_id: str) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(MAX(idx), -1) + 1 FROM session_turns WHERE session_id=?",
                (session_id,),
            ).fetchone()
        return int(row[0])

    def add_turn(self, t: ChatTurn) -> None:
        """``(session_id, idx)`` çakışırsa ``sqlite3.IntegrityError`` (tur sırası bozulmaz);
        oturum yoksa ``KeyError``."""
        values = (
            t.turn_id,
            t.session_id,
            t.idx,
            t.role,
            t.content,
            t.provider,
            t.model_name,
            json.dumps(t.referenced_files),
            t.tokens_in,
            t.tokens_out,
            t.status,
            t.error_kind,
            _iso(t.created_at),
        )
        marks = ",".join("?" * len(_TURN_COLUMNS))
        self._insert(
            f"INSERT INTO session_turns ({','.join(_TURN_COLUMNS)}) VALUES ({marks})",
            values,
            t.session_id,
        )

    def update_turn(self, turn_id: str, **fields: Any) -> bool:
        unknown = set(fields) - _UPDATABLE_TURN
        if unknown:
            raise ValueError(f"non-updatable turn field: {sorted(unknown)}")
        cols: list[str] = []
        params: list[Any] = []
        for k, v in fields.items():
            if k == "referenced_files":
                cols.append("referenced_files_json=?")
                params.append(json.dumps(v))
            else:
                cols.append(f"{k}=?")
                params.append(v)
        if not cols:
            return False
        with self._lock:
            cur = self._db.execute(
                f"UPDATE session_turns SET {','.join(cols)} WHERE turn_id=?", (*params, turn_id)
            )
        return cur.rowcount > 0

    def get_turn(self, turn_id: str) -> ChatTurn | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM session_turns WHERE turn_id=?", (turn_id,)
            ).fetchone()
        return self._turn_from(row) if row else None

    def list_turns(
        self, session_id: str, *, before_idx: int | None = None, limit: int = 50
    ) -> list[ChatTurn]:
        """``idx`` artan sırada, en son ``limit`` tur (``before_idx`` verilirse ondan öncekiler)."""
        cond = "session_id=?"
        params: list[Any] = [session_id]
        if before_idx is not None:
            cond += " AND idx<?"
            params.append(before_idx)
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM session_turns WHERE {cond} ORDER BY idx DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        out: list[ChatTurn] = []
        for row in reversed(rows):
            try:
                out.append(self._turn_from(row))
            except (ValidationError, ValueError):
                _log.warning("sessions: corrupt turn row skipped: %s", row["turn_id"])
        return out

    def count_turns(self, session_id: str, role: str | None = None) -> int:
        sql = "SELECT COUNT(*) FROM session_turns WHERE session_id=?"
        params: list[Any] = [session_id]
        if role is not None:
            sql += " AND role=?"
            params.append(role)
        with self._lock:
            return int(self._db.execute(sql, params).fetchone()[0])

    def interrupt_streaming_turns(self) -> int:
        """Açılış temizliği (ADR-008 D15): ``streaming`` kalmış turlar ``interrupted`` olur."""
        with self._lock:
            cur = self._db.execute(
                "UPDATE session_turns SET status='interrupted', error_kind='daemon_restart' "
                "WHERE status='streaming'"
            )
        return cur.rowcount

    # --- Karar Defteri ------------------------------------------------------------------------

    def get_ledger(self, session_id: str) -> DecisionLedger | None:
        with self._lock:
            row = self._db.execute(
                "SELECT ledger_json FROM sessions WHERE session_id=?", (session_id,)
            ).fetchone()
        if row is None or row["ledger_json"] is None:
            return None
        return DecisionLedger.model_validate_json(row["ledger_json"])

    def save_ledger(self, session_id: str, ledger: DecisionLedger, reason: LedgerReason) -> None:
        """Oturum yoksa ``KeyError``. Defteri oturuma yazar ve ``ledger_revisions``'a ekler
        (tek işlem). ``ledger.revision`` mevcut ``ledger_rev``'den büyük olmalıdır; aksi
        ``ValueError`` (geri gidiş yok)."""
        payload = _json(ledger)
        with self._lock:
            self._db.execute("BEGIN")
            try:
                row = self._db.execute(
                    "SELECT ledger_rev, ledger_json FROM sessions WHERE session_id=?",
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise KeyError(session_id)
                if row["ledger_json"] is not None and ledger.revision <= row["ledger_rev"]:
                    raise ValueError(
                        f"ledger revision must increase (current {row['ledger_rev']}, incoming "
                        f"{ledger.revision})"
                    )
                self._db.execute(
                    "INSERT INTO ledger_revisions (session_id, revision, ledger_json, reason, "
                    "created_at) VALUES (?,?,?,?,?)",
                    (session_id, ledger.revision, payload, reason, _iso(ledger.updated_at)),
                )
                self._db.execute(
                    "UPDATE sessions SET ledger_json=?, ledger_rev=?, "
                    "updated_at=MAX(updated_at, ?) WHERE session_id=?",
                    (payload, ledger.revision, _iso(ledger.updated_at), session_id),
                )
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def list_ledger_revisions(self, session_id: str) -> list[tuple[int, LedgerReason, datetime]]:
        """(revizyon, neden, an) — en yeni önce."""
        with self._lock:
            rows = self._db.execute(
                "SELECT revision, reason, created_at FROM ledger_revisions WHERE session_id=? "
                "ORDER BY revision DESC",
                (session_id,),
            ).fetchall()
        return [(r["revision"], r["reason"], datetime.fromisoformat(r["created_at"])) for r in rows]

    def get_ledger_revision(self, session_id: str, revision: int) -> DecisionLedger | None:
        with self._lock:
            row = self._db.execute(
                "SELECT ledger_json FROM ledger_revisions WHERE session_id=? AND revision=?",
                (session_id, revision),
            ).fetchone()
        return DecisionLedger.model_validate_json(row["ledger_json"]) if row else None

    # --- eleştiriler --------------------------------------------------------------------------

    def add_critique(self, card: CritiqueCard) -> None:
        self._insert(
            "INSERT INTO session_critiques (critique_id, session_id, based_on_ledger_rev, "
            "critic_provider, critic_model_family, critic_model_name, payload_json, "
            "created_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                card.critique_id,
                card.session_id,
                card.based_on_ledger_rev,
                card.critic_provider,
                card.critic_model_family,
                card.critic_model_name,
                _json(card),
                _iso(card.created_at),
            ),
            card.session_id,
        )

    def get_critique(self, session_id: str, critique_id: str) -> CritiqueCard | None:
        with self._lock:
            row = self._db.execute(
                "SELECT payload_json FROM session_critiques WHERE session_id=? AND critique_id=?",
                (session_id, critique_id),
            ).fetchone()
        return CritiqueCard.model_validate_json(row["payload_json"]) if row else None

    def list_critiques(self, session_id: str, limit: int = 20) -> list[CritiqueCard]:
        """Eskiden yeniye, en son ``limit`` kart."""
        with self._lock:
            rows = self._db.execute(
                "SELECT payload_json FROM session_critiques WHERE session_id=? "
                "ORDER BY created_at DESC, critique_id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        out: list[CritiqueCard] = []
        for r in reversed(rows):
            try:
                out.append(CritiqueCard.model_validate_json(r["payload_json"]))
            except ValueError:  # ValidationError dahil
                _log.warning("sessions: corrupt critique row skipped (%s)", session_id)
        return out

    # --- sohbetten görev (ADR-012 D4) -----------------------------------------------------------

    @staticmethod
    def _task_from(row: sqlite3.Row) -> SessionTask:
        return SessionTask.model_validate(
            {
                "proposal_id": row["proposal_id"],
                "session_id": row["session_id"],
                "turn_id": row["turn_id"],
                "source": row["source"],
                "title": row["title"],
                "request": row["request"],
                "run_id": row["run_id"],
                "created_at": row["created_at"],
                "started_at": row["started_at"],
                "start_error": row["start_error"],
                "skip_reason": row["skip_reason"],
            }
        )

    def add_task(self, t: SessionTask) -> None:
        """Öneri/görev satırı; oturum yoksa ``KeyError``."""
        self._insert(
            "INSERT INTO session_tasks (proposal_id, session_id, turn_id, source, title, request, "
            "run_id, created_at, started_at, start_error, skip_reason) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                t.proposal_id,
                t.session_id,
                t.turn_id,
                t.source,
                t.title,
                t.request,
                t.run_id,
                _iso(t.created_at),
                _iso(t.started_at) if t.started_at is not None else None,
                t.start_error,
                t.skip_reason,
            ),
            t.session_id,
        )

    def get_task(self, session_id: str, proposal_id: str) -> SessionTask | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM session_tasks WHERE session_id=? AND proposal_id=?",
                (session_id, proposal_id),
            ).fetchone()
        return self._task_from(row) if row else None

    def task_for_turn(self, session_id: str, turn_id: str, source: str) -> SessionTask | None:
        """Tura bağlı (verilen kaynaklı) en son görev satırı."""
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM session_tasks WHERE session_id=? AND turn_id=? AND source=? "
                "ORDER BY created_at DESC LIMIT 1",
                (session_id, turn_id, source),
            ).fetchone()
        return self._task_from(row) if row else None

    def list_tasks(self, session_id: str, limit: int = 200) -> list[SessionTask]:
        """Eskiden yeniye, en son ``limit`` görev."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM session_tasks WHERE session_id=? "
                "ORDER BY created_at DESC, proposal_id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        out: list[SessionTask] = []
        for row in reversed(rows):
            try:
                out.append(self._task_from(row))
            except ValidationError:
                _log.warning("sessions: corrupt task row skipped (%s)", session_id)
        return out

    def set_task_note(
        self,
        session_id: str,
        proposal_id: str,
        *,
        start_error: str | None = None,
        skip_reason: str | None = None,
    ) -> None:
        """Otomatik başlatma sonucunu (hata kodu / atlanma nedeni) kalıcı yazar; satır yoksa
        sessizce geçer."""
        with self._lock:
            self._db.execute(
                "UPDATE session_tasks SET start_error=?, skip_reason=? "
                "WHERE session_id=? AND proposal_id=?",
                (start_error, skip_reason, session_id, proposal_id),
            )

    def mark_task_started(
        self, session_id: str, proposal_id: str, run_id: str, started_at: datetime
    ) -> None:
        """Görevi başlatılmış işaretler ve ``sessions.task_run_ids_json``'a ekler (tek işlem).
        Görev yoksa ``KeyError``; zaten başlatılmışsa ``ValueError``."""
        with self._lock:
            self._db.execute("BEGIN")
            try:
                cur = self._db.execute(
                    "UPDATE session_tasks SET run_id=?, started_at=?, start_error=NULL, "
                    "skip_reason=NULL "
                    "WHERE session_id=? AND proposal_id=? AND run_id IS NULL",
                    (run_id, _iso(started_at), session_id, proposal_id),
                )
                if cur.rowcount == 0:
                    exists = self._db.execute(
                        "SELECT 1 FROM session_tasks WHERE session_id=? AND proposal_id=?",
                        (session_id, proposal_id),
                    ).fetchone()
                    if exists is None:
                        raise KeyError(proposal_id)
                    raise ValueError(f"task already started: {proposal_id}")
                row = self._db.execute(
                    "SELECT task_run_ids_json FROM sessions WHERE session_id=?", (session_id,)
                ).fetchone()
                if row is None:
                    raise KeyError(session_id)
                ids: list[str] = json.loads(row["task_run_ids_json"] or "[]")
                if run_id not in ids:
                    ids.append(run_id)
                self._db.execute(
                    "UPDATE sessions SET task_run_ids_json=?, updated_at=MAX(updated_at, ?) "
                    "WHERE session_id=?",
                    (json.dumps(ids), _iso(started_at), session_id),
                )
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # --- kullanım (K5) ------------------------------------------------------------------------

    def record_call(self, c: SessionCall) -> None:
        self._insert(
            "INSERT INTO session_calls (call_id, session_id, turn_id, kind, provider, "
            "model_name, tokens_in, tokens_out, cached_tokens, duration_ms, error_kind, "
            "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                c.call_id,
                c.session_id,
                c.turn_id,
                c.kind,
                c.provider,
                c.model_name,
                c.tokens_in,
                c.tokens_out,
                c.cached_tokens,
                c.duration_ms,
                c.error_kind,
                _iso(c.created_at),
            ),
            c.session_id,
        )

    def count_calls_since(self, since: datetime) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) FROM session_calls WHERE created_at>=?", (_iso(since),)
            ).fetchone()
        return int(row[0])

    def usage(self, since: datetime) -> SessionUsage:
        with self._lock:
            tot = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0) "
                "FROM session_calls WHERE created_at>=?",
                (_iso(since),),
            ).fetchone()
            kinds = self._db.execute(
                "SELECT kind, COUNT(*) FROM session_calls WHERE created_at>=? GROUP BY kind",
                (_iso(since),),
            ).fetchall()
        return SessionUsage(
            since=since,
            calls=tot[0],
            tokens_in=tot[1],
            tokens_out=tot[2],
            by_kind={k: n for k, n in kinds},
        )

    # --- kalıcı olaylar -----------------------------------------------------------------------

    def append_event(
        self, session_id: str, type_: str, payload: dict[str, Any], ts: datetime
    ) -> int:
        """Oturum başına monotonik ``seq`` (1'den) atayıp yazar; ``seq`` döner. Kalıcı olmayan tür
        (``session.message_delta``) ``ValueError``; oturum yoksa ``KeyError``."""
        if type_ not in PERSISTENT_EVENT_TYPES:
            raise ValueError(f"non-persistent event type cannot be written: {type_}")
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                seq = int(
                    self._db.execute(
                        "SELECT COALESCE(MAX(seq), 0) + 1 FROM session_events WHERE session_id=?",
                        (session_id,),
                    ).fetchone()[0]
                )
                self._db.execute(
                    "INSERT INTO session_events (session_id, seq, type, payload_json, ts) "
                    "VALUES (?,?,?,?,?)",
                    (session_id, seq, type_, json.dumps(payload, ensure_ascii=False), _iso(ts)),
                )
            except BaseException as exc:
                self._db.execute("ROLLBACK")
                if isinstance(exc, sqlite3.IntegrityError) and _is_fk_error(exc):
                    raise KeyError(session_id) from exc
                raise
            self._db.execute("COMMIT")
        return seq

    def events_after(
        self, session_id: str, after_seq: int = 0, limit: int = 1000
    ) -> list[tuple[int, str, dict[str, Any], datetime]]:
        """``seq > after_seq`` olaylar, artan sırada: (seq, type, payload, ts)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT seq, type, payload_json, ts FROM session_events "
                "WHERE session_id=? AND seq>? ORDER BY seq LIMIT ?",
                (session_id, after_seq, limit),
            ).fetchall()
        out: list[tuple[int, str, dict[str, Any], datetime]] = []
        for r in rows:
            try:
                out.append(
                    (
                        r["seq"],
                        r["type"],
                        json.loads(r["payload_json"]),
                        datetime.fromisoformat(r["ts"]),
                    )
                )
            except ValueError:
                _log.warning("sessions: corrupt event row skipped (%s #%s)", session_id, r["seq"])
        return out

    def last_seq(self, session_id: str) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM session_events WHERE session_id=?",
                (session_id,),
            ).fetchone()
        return int(row[0])

    # --- yaşam döngüsü ------------------------------------------------------------------------

    def table_names(self) -> Sequence[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        return sorted(r["name"] for r in rows)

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
