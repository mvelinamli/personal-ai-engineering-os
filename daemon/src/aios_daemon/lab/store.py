"""AI Lab telemetri deposu: tek dosya SQLite, WAL modu, şema sürümü `PRAGMA user_version`."""

import logging
import sqlite3
import threading
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, NamedTuple, Self

from pydantic import BaseModel

from aios_daemon.contracts.config import POLICY_REVISION_UNKNOWN
from aios_daemon.contracts.lab import (
    SHADOW_COUNTED_STATUSES,
    SHADOW_REASON_INTERRUPTED,
    AdvisorReport,
    CircuitEvent,
    ShadowExperimentRecord,
    StatsInput,
    TaskOutcome,
)
from aios_daemon.contracts.telemetry import ExecutionTelemetry, Lane, ModelStat
from aios_daemon.osutil.fsperm import prepare_private_db, restrict_sqlite_files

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
    # 2 — Faz 6C (ADR-006 D10): çağrının profil adı (mimar ↔ planlayıcı ayrımı). Eski satırlarda
    # NULL → okumada None (sözleşmede geriye uyumlu varsayılan).
    """
    ALTER TABLE telemetry ADD COLUMN profile_name TEXT;
    """,
    # 3 — Faz 7 (ADR-007 D7): telemetri zenginleştirme + görev sonuçları + gölge deneyler + devre
    # olayları + danışman raporları. Eski telemetri satırları: policy_revision NULL ("bilinmiyor"),
    # lane 'primary'. Bool sütunlar INTEGER 0/1; anlar UTC ISO-8601.
    """
    ALTER TABLE telemetry ADD COLUMN policy_revision TEXT;
    ALTER TABLE telemetry ADD COLUMN lane TEXT NOT NULL DEFAULT 'primary'
        CHECK (lane IN ('primary','shadow'));
    ALTER TABLE telemetry ADD COLUMN experiment_id TEXT;
    ALTER TABLE telemetry ADD COLUMN blocking_findings INTEGER;
    ALTER TABLE telemetry ADD COLUMN minor_findings INTEGER;
    ALTER TABLE telemetry ADD COLUMN subject_family TEXT;
    CREATE INDEX ix_telemetry_lane_time ON telemetry(lane, started_at);
    CREATE TABLE task_outcomes (
        run_id            TEXT NOT NULL,
        task_id           TEXT NOT NULL,
        project_name      TEXT NOT NULL,
        project_lang      TEXT NOT NULL,
        task_category     TEXT NOT NULL,
        assigned_profile  TEXT NOT NULL,
        policy_revision   TEXT,
        final_state       TEXT NOT NULL,
        attempts          INTEGER NOT NULL,
        escalation_reason TEXT,
        first_verify_tier TEXT,
        staging_failed    INTEGER NOT NULL DEFAULT 0,
        first_pass        INTEGER,
        finished_at       TEXT NOT NULL,
        PRIMARY KEY (run_id, task_id)
    );
    CREATE INDEX ix_task_outcomes_time ON task_outcomes(finished_at);
    CREATE TABLE shadow_experiments (
        experiment_id               TEXT PRIMARY KEY,
        run_id                      TEXT NOT NULL,
        task_id                     TEXT NOT NULL,
        project_name                TEXT NOT NULL,
        project_lang                TEXT NOT NULL,
        task_category               TEXT NOT NULL,
        policy_revision             TEXT,
        variant                     TEXT NOT NULL DEFAULT 'default',
        status                      TEXT NOT NULL CHECK (status IN
                                        ('completed','preempted','skipped_quota','error','dropped')),
        status_reason               TEXT,
        verify_tier                 TEXT CHECK (verify_tier IN ('skip','light','full')),
        tier_source                 TEXT CHECK (tier_source IN ('primary','candidate')),
        candidate_tier_would_be     TEXT
                                        CHECK (candidate_tier_would_be IN ('skip','light','full')),
        verifier_provider           TEXT,
        verifier_model              TEXT,
        primary_provider            TEXT NOT NULL,
        primary_model               TEXT NOT NULL,
        primary_family              TEXT NOT NULL,
        primary_first_pass          INTEGER NOT NULL,
        primary_gate_passed         INTEGER,
        primary_blocking_findings   INTEGER,
        primary_tokens_in           INTEGER,
        primary_tokens_out          INTEGER,
        primary_prompt_chars        INTEGER NOT NULL,
        primary_duration_ms         INTEGER NOT NULL,
        primary_lines_changed       INTEGER NOT NULL,
        primary_final_state         TEXT,
        primary_attempts            INTEGER,
        candidate_provider          TEXT NOT NULL,
        candidate_model             TEXT NOT NULL,
        candidate_family            TEXT NOT NULL,
        candidate_first_pass        INTEGER,
        candidate_precheck_passed   INTEGER,
        candidate_gate_passed       INTEGER,
        candidate_blocking_findings INTEGER,
        candidate_minor_findings    INTEGER,
        candidate_failure_tag       TEXT,
        candidate_tokens_in         INTEGER,
        candidate_tokens_out        INTEGER,
        candidate_prompt_chars      INTEGER NOT NULL,
        candidate_duration_ms       INTEGER NOT NULL,
        candidate_lines_changed     INTEGER NOT NULL,
        llm_calls                   INTEGER NOT NULL CHECK (llm_calls BETWEEN 0 AND 2),
        winner                      TEXT NOT NULL
                                        CHECK (winner IN ('candidate','primary','tie','none')),
        blind_winner                TEXT NOT NULL DEFAULT 'not_judged'
                                        CHECK (blind_winner = 'not_judged'),
        created_at                  TEXT NOT NULL,
        finished_at                 TEXT
    );
    CREATE INDEX ix_shadow_time ON shadow_experiments(created_at);
    CREATE TABLE circuit_events (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        provider       TEXT NOT NULL,
        from_state     TEXT NOT NULL,
        to_state       TEXT NOT NULL,
        reason         TEXT NOT NULL,
        quota_scope    TEXT,
        cooldown_until TEXT,
        at             TEXT NOT NULL
    );
    CREATE INDEX ix_circuit_events_at ON circuit_events(at);
    CREATE TABLE advisor_reports (
        report_id                TEXT PRIMARY KEY,
        generated_at             TEXT NOT NULL,
        based_on_policy_revision TEXT NOT NULL,
        snapshot_hash            TEXT NOT NULL,
        report_json              TEXT NOT NULL
    );
    """,
]

# Sözleşmede olup tabloda (henüz) sütunu olmayan alanlar: yazılmaz, okumada varsayılanına düşer.
# Sütun eklemek yeni bir ``_MIGRATIONS`` adımı ister; şu an boş (``profile_name`` göç 2 ile geldi).
UNPERSISTED_FIELDS: frozenset[str] = frozenset()
assert set(ExecutionTelemetry.model_fields) >= UNPERSISTED_FIELDS, "bilinmeyen alan"
# Sözleşme sırasıyla (tablo sırası göçlerle farklı olabilir; INSERT sütun adlarıyla yapılır).
# Okumalar da bu AÇIK listeyi kullanır (SELECT * değil): ileride eklenen sütun eski kodu kırmaz.
COLUMNS: tuple[str, ...] = tuple(
    f for f in ExecutionTelemetry.model_fields if f not in UNPERSISTED_FIELDS
)
# Yeni tabloların açık sütun listeleri (göç 3) = sözleşme alanları (sapma testte yakalanır).
OUTCOME_COLUMNS: tuple[str, ...] = tuple(TaskOutcome.model_fields)
SHADOW_COLUMNS: tuple[str, ...] = tuple(ShadowExperimentRecord.model_fields)
CIRCUIT_COLUMNS: tuple[str, ...] = tuple(CircuitEvent.model_fields)
_DATETIME_FIELDS: frozenset[str] = frozenset(
    {"started_at", "finished_at", "created_at", "cooldown_until", "at"}
)
_TEL_SELECT = ", ".join(COLUMNS)

log = logging.getLogger(__name__)


class ShadowUsage(NamedTuple):
    """Bir UTC gününde günlük tavana sayılan gölge kullanımı (ADR-007 D4)."""

    experiments: int
    llm_calls: int
    tokens_in: int  # bilinen aday (işçi + denetçi) token toplamı
    tokens_out: int
    tokens_unknown: int  # çağrı yapmış ama token bildirmemiş deney sayısı


class ShadowPage(NamedTuple):
    """``query_shadow_experiments`` sonucu. ``total`` süzgece uyan satır sayısıdır (bozuklar
    dahil); ``skipped`` bu sayfada doğrulanamayıp atlanan satır sayısı. ``limit=None`` iken
    ``len(items) + skipped == total``."""

    items: list[ShadowExperimentRecord]
    total: int
    skipped: int


def _parse_rows[M: BaseModel](
    model: type[M], rows: Sequence[sqlite3.Row], table: str
) -> tuple[list[M], int]:
    """Satır bazında doğrular; bozuk satır listeyi düşürmez, atlanır ve günlüğe yazılır.
    (geçerli satırlar, atlanan satır sayısı) döner."""
    out: list[M] = []
    skipped = 0
    for r in rows:
        try:
            out.append(model.model_validate(dict(r)))
        except ValueError as exc:
            skipped += 1
            log.warning("%s row ignored: %s", table, exc)
    return out, skipped


def _revision_cond(policy_revision: str | None, conds: list[str], params: list[Any]) -> None:
    """None → süzgeç yok; POLICY_REVISION_UNKNOWN → ``IS NULL`` dilimi; aksi eşitlik."""
    if policy_revision is None:
        return
    if policy_revision == POLICY_REVISION_UNKNOWN:
        conds.append("policy_revision IS NULL")
        return
    conds.append("policy_revision = ?")
    params.append(policy_revision)


def _iso(dt: datetime) -> str:
    """UTC ISO-8601 (tz'siz değer UTC kabul edilir); sözlükbilimsel sıralama = zaman sırası."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _values(model: BaseModel, columns: tuple[str, ...]) -> list[Any]:
    data = model.model_dump(mode="python")
    out: list[Any] = []
    for c in columns:
        v = data[c]
        if isinstance(v, datetime) and c in _DATETIME_FIELDS:
            v = _iso(v)
        elif isinstance(v, StrEnum):
            v = v.value
        out.append(v)
    return out


def _range(
    column: str, since: datetime | None, until: datetime | None
) -> tuple[list[str], list[Any]]:
    conds: list[str] = []
    params: list[Any] = []
    if since is not None:
        conds.append(f"{column} >= ?")
        params.append(_iso(since))
    if until is not None:
        conds.append(f"{column} < ?")
        params.append(_iso(until))
    return conds, params


class LabStore:
    def __init__(self, path: Path) -> None:
        path = path.expanduser()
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
        return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    @property
    def journal_mode(self) -> str:
        return str(self._db.execute("PRAGMA journal_mode").fetchone()[0])

    def table_columns(self, table: str = "telemetry") -> tuple[str, ...]:
        if not table.isidentifier():
            raise ValueError(table)
        return tuple(r["name"] for r in self._db.execute(f"PRAGMA table_info({table})"))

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
        """Tüm kanallar (primary + shadow), başlangıç sırasıyla."""
        sql = f"SELECT {_TEL_SELECT} FROM telemetry"
        params: tuple[str, ...] = ()
        if run_id is not None:
            sql, params = sql + " WHERE run_id = ?", (run_id,)
        rows = self._db.execute(sql + " ORDER BY started_at", params).fetchall()
        return _parse_rows(ExecutionTelemetry, rows, "telemetry")[0]

    def model_stats(self, role: str = "worker") -> list[ModelStat]:
        """İlk deneme (``attempt = 1``) satırlarından FPY; yalnız ``lane='primary'``.

        "Geçti" = kapı geçti ∧ işçi satırı ``failure_tag='none'`` ∧ aynı görevin 1. deneme
        denetçi satırı reddetmedi. İşçi satırında ``verifier_approved`` doldurulmaz; eski sorgu
        ``COALESCE(verifier_approved, 1)`` ile denetçinin reddettiği denemeleri "geçti" sayıyordu
        (ADR-007 eksik 7). SKIP kademesinde denetçi satırı yoktur → onay yok ≠ ret.
        """
        sql = """
            SELECT w.role, w.task_category, w.provider, w.model_name,
                   COUNT(*) AS runs,
                   AVG(CASE WHEN w.gate_passed = 1
                             AND w.failure_tag = 'none'
                             AND COALESCE(w.verifier_approved, 1) = 1
                             AND NOT EXISTS (
                                 SELECT 1 FROM telemetry v
                                 WHERE v.role = 'verifier' AND v.lane = 'primary'
                                   AND v.run_id = w.run_id AND v.task_id IS w.task_id
                                   AND v.attempt = 1
                                   AND (v.verifier_approved = 0 OR v.failure_tag != 'none'))
                            THEN 1.0 ELSE 0.0 END) AS first_pass_yield,
                   AVG(w.duration_ms) AS avg_duration_ms,
                   AVG(w.prompt_chars) AS avg_prompt_chars
            FROM telemetry w
            WHERE w.role = ? AND w.attempt = 1 AND w.lane = 'primary'
            GROUP BY w.role, w.task_category, w.provider, w.model_name
            ORDER BY w.task_category, first_pass_yield DESC, runs DESC
        """
        with self._lock:
            rows = self._db.execute(sql, (role,)).fetchall()
        return [ModelStat.model_validate(dict(r)) for r in rows]

    @staticmethod
    def _where(
        project: str | None,
        since: datetime | None,
        role: str | None,
        lane: Lane | None = "primary",
    ) -> tuple[str, list[Any]]:
        """``lane`` varsayılan ``primary`` (ADR-007 D2.5: gölge satırları mevcut toplamları
        kirletmez); ``None`` → tüm kanallar."""
        conds: list[str] = []
        params: list[Any] = []
        if lane is not None:
            conds.append("lane = ?")
            params.append(lane)
        if project is not None:
            conds.append("project_name = ?")
            params.append(project)
        if since is not None:
            if since.tzinfo is None:
                since = since.replace(tzinfo=UTC)
            conds.append("started_at >= ?")
            params.append(since.astimezone(UTC).isoformat())
        if role is not None:
            conds.append("role = ?")
            params.append(role)
        return (" WHERE " + " AND ".join(conds)) if conds else "", params

    def query_executions(
        self,
        *,
        project: str | None = None,
        since: datetime | None = None,
        role: str | None = None,
        lane: Lane | None = "primary",
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ExecutionTelemetry], int]:
        """Filtreli, sayfalı ham kayıtlar (en yeni önce) ve filtreye uyan toplam sayı."""
        where, params = self._where(project, since, role, lane)
        with self._lock:
            total = int(
                self._db.execute(f"SELECT COUNT(*) FROM telemetry{where}", params).fetchone()[0]
            )
            rows = self._db.execute(
                f"SELECT {_TEL_SELECT} FROM telemetry"
                f"{where} ORDER BY started_at DESC, event_id LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        # total: süzgece uyan satır (bozuklar dahil); bozuk satır sayfadan atlanır + günlük.
        return _parse_rows(ExecutionTelemetry, rows, "telemetry")[0], total

    def aggregate_models(
        self,
        *,
        project: str | None = None,
        since: datetime | None = None,
        role: str | None = None,
        lane: Lane | None = "primary",
    ) -> list[dict[str, Any]]:
        """Sağlayıcı/model/rol başına toplamlar; `durations` sıralı süre listesi (medyan için)."""
        where, params = self._where(project, since, role, lane)
        sql = f"""
            SELECT provider, model_name, role,
                   COUNT(*) AS calls,
                   SUM(CASE WHEN failure_tag = 'none' THEN 1 ELSE 0 END) AS successes,
                   AVG(duration_ms) AS avg_duration_ms,
                   COALESCE(SUM(tokens_in), 0) AS tokens_in,
                   COALESCE(SUM(tokens_out), 0) AS tokens_out,
                   SUM(CASE WHEN verify_tier = 'skip' THEN 1 ELSE 0 END) AS tier_skip,
                   SUM(CASE WHEN verify_tier = 'light' THEN 1 ELSE 0 END) AS tier_light,
                   SUM(CASE WHEN verify_tier = 'full' THEN 1 ELSE 0 END) AS tier_full
            FROM telemetry{where}
            GROUP BY provider, model_name, role
            ORDER BY provider, model_name, role
        """
        with self._lock:
            out = [dict(r) for r in self._db.execute(sql, params)]
            for g in out:
                ds = self._db.execute(
                    f"SELECT duration_ms FROM telemetry{where}"
                    f"{' AND' if where else ' WHERE'} provider = ? AND model_name = ? AND role = ? "
                    "ORDER BY duration_ms",
                    [*params, g["provider"], g["model_name"], g["role"]],
                ).fetchall()
                g["durations"] = [int(d[0]) for d in ds]
        return out

    # --- Faz 7 tabloları (ADR-007 D7) ---------------------------------------------------------

    def _insert(self, table: str, columns: tuple[str, ...], values: list[Any], verb: str) -> int:
        sql = f"{verb} INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})"
        with self._lock:
            return int(self._db.execute(sql, values).rowcount)

    def record_task_outcome(self, outcome: TaskOutcome) -> None:
        """Görev terminal olunca (upsert: aynı görevin sonraki kararı üzerine yazar)."""
        self._insert(
            "task_outcomes", OUTCOME_COLUMNS, _values(outcome, OUTCOME_COLUMNS), "INSERT OR REPLACE"
        )

    def fetch_task_outcomes(
        self,
        *,
        project: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        policy_revision: str | None = None,
    ) -> list[TaskOutcome]:
        return self._task_outcomes(project, since, until, policy_revision)[0]

    def _task_outcomes(
        self,
        project: str | None,
        since: datetime | None,
        until: datetime | None,
        policy_revision: str | None,
    ) -> tuple[list[TaskOutcome], int]:
        conds, params = _range("finished_at", since, until)
        if project is not None:
            conds.append("project_name = ?")
            params.append(project)
        _revision_cond(policy_revision, conds, params)
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {', '.join(OUTCOME_COLUMNS)} FROM task_outcomes{where} "
                "ORDER BY finished_at, run_id, task_id",
                params,
            ).fetchall()
        return _parse_rows(TaskOutcome, rows, "task_outcomes")

    def record_shadow_experiment(self, rec: ShadowExperimentRecord) -> None:
        """Deney sonucu (upsert: experiment_id başına tek satır; yer tutucunun üzerine yazar).

        ``created_at`` deneyin BAŞLAMA anıdır (ShadowRunner işi kuyruktan aldığı an; kuyruğa
        girme anı değil — ADR-007 D7); hiç başlamayan ``dropped`` deneyde düşürülme anı.
        """
        self._insert(
            "shadow_experiments", SHADOW_COLUMNS, _values(rec, SHADOW_COLUMNS), "INSERT OR REPLACE"
        )

    def begin_shadow_experiment(self, placeholder: ShadowExperimentRecord) -> None:
        """Çökme dayanıklı yer tutucu (ADR-007 D3.1): iş BAŞLARKEN ve her gölge LLM çağrısından
        ÖNCE (``llm_calls`` bir artırılmış olarak) upsert edilir; bitişte
        ``record_shadow_experiment`` üzerine yazar. Daemon çökerse satır ``error``/``interrupted``
        olarak kalır ve deney günlük tavana sayılır (``llm_calls`` gerçek çağrı sayısının üst
        sınırıdır: çağrı başlamadan artırılır).

        Korumalar (ValueError): mevcut satır terminal ise (``finished_at`` dolu ya da
        ``error``/``interrupted`` değil) üzerine yazılmaz; ``llm_calls`` azalamaz; ``created_at``
        (başlama anı) değişemez.
        """
        if (
            placeholder.status != "error"
            or placeholder.status_reason != SHADOW_REASON_INTERRUPTED
            or placeholder.finished_at is not None
        ):
            raise ValueError(
                "placeholder must have status='error', status_reason='interrupted', "
                "finished_at=None"
            )
        values = _values(placeholder, SHADOW_COLUMNS)
        sql = (
            f"INSERT OR REPLACE INTO shadow_experiments ({', '.join(SHADOW_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(SHADOW_COLUMNS))})"
        )
        with self._lock:  # oku-denetle-yaz tek kilit altında (eşzamanlı bitiş kaydıyla yarış yok)
            prev = self._db.execute(
                "SELECT status, status_reason, finished_at, llm_calls, created_at "
                "FROM shadow_experiments WHERE experiment_id = ?",
                (placeholder.experiment_id,),
            ).fetchone()
            if prev is not None:
                if (
                    prev["finished_at"] is not None
                    or prev["status"] != "error"
                    or prev["status_reason"] != SHADOW_REASON_INTERRUPTED
                ):
                    raise ValueError("cannot write a placeholder over a terminal experiment record")
                if placeholder.llm_calls < int(prev["llm_calls"]):
                    raise ValueError("placeholder llm_calls cannot decrease")
                if _iso(placeholder.created_at) != prev["created_at"]:
                    raise ValueError("placeholder created_at (start time) cannot change")
            self._db.execute(sql, values)

    @staticmethod
    def _shadow_where(
        project: str | None,
        since: datetime | None,
        until: datetime | None,
        policy_revision: str | None,
    ) -> tuple[str, list[Any]]:
        conds, params = _range("created_at", since, until)
        if project is not None:
            conds.append("project_name = ?")
            params.append(project)
        _revision_cond(policy_revision, conds, params)
        return (" WHERE " + " AND ".join(conds)) if conds else "", params

    def query_shadow_experiments(
        self,
        *,
        project: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        policy_revision: str | None = None,
        limit: int | None = 100,
        offset: int = 0,
    ) -> ShadowPage:
        """Deneyler (en yeni önce), süzgece uyan toplam ve atlanan bozuk satır sayısı;
        ``limit=None`` → hepsi."""
        where, params = self._shadow_where(project, since, until, policy_revision)
        page = "" if limit is None else " LIMIT ? OFFSET ?"
        page_params: list[Any] = [] if limit is None else [limit, offset]
        with self._lock:
            total = int(
                self._db.execute(
                    f"SELECT COUNT(*) FROM shadow_experiments{where}", params
                ).fetchone()[0]
            )
            rows = self._db.execute(
                f"SELECT {', '.join(SHADOW_COLUMNS)} FROM shadow_experiments{where} "
                f"ORDER BY created_at DESC, experiment_id{page}",
                [*params, *page_params],
            ).fetchall()
        items, skipped = _parse_rows(ShadowExperimentRecord, rows, "shadow_experiments")
        return ShadowPage(items, total, skipped)

    def shadow_usage(self, day_start: datetime, day_end: datetime) -> ShadowUsage:
        """[day_start, day_end) aralığında günlük tavana sayılan deney, gölge LLM çağrısı ve token
        (UTC günü sınırlarını çağıran verir; ADR-007 D4). ``created_at`` deneyin BAŞLAMA anıdır
        (kuyruğa girme değil; ADR-007 D7), bu yüzden gün, deneyin başladığı gündür. Çalışan ya da
        çökmüş deneyin yer tutucusu (``error``/``interrupted``, D3.1) sayılan durumdadır; bitiş
        kaydı aynı satırın üzerine yazdığından deney bir kez sayılır. ``llm_calls=0`` olan
        ``preempted`` deney (token harcanmadı) sayılmaz (ADR-007 D4)."""
        statuses = sorted(SHADOW_COUNTED_STATUSES)
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(llm_calls), 0), "
                "COALESCE(SUM(candidate_tokens_in), 0), COALESCE(SUM(candidate_tokens_out), 0), "
                "COALESCE(SUM(CASE WHEN llm_calls > 0 AND (candidate_tokens_in IS NULL "
                "OR candidate_tokens_out IS NULL) THEN 1 ELSE 0 END), 0) "
                "FROM shadow_experiments "
                f"WHERE created_at >= ? AND created_at < ? "
                f"AND status IN ({', '.join('?' * len(statuses))}) "
                "AND NOT (status = 'preempted' AND llm_calls = 0)",
                [_iso(day_start), _iso(day_end), *statuses],
            ).fetchone()
        return ShadowUsage(*(int(v) for v in row))

    def record_circuit_event(self, event: CircuitEvent) -> int:
        """Salt ekleme; atanan ``id``'yi döndürür (``event.id`` yok sayılır)."""
        cols = tuple(c for c in CIRCUIT_COLUMNS if c != "id")
        values = _values(event, cols)
        with self._lock:
            cur = self._db.execute(
                f"INSERT INTO circuit_events ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' * len(cols))})",
                values,
            )
            return int(cur.lastrowid or 0)

    def fetch_circuit_events(
        self, *, since: datetime | None = None, until: datetime | None = None
    ) -> list[CircuitEvent]:
        return self._circuit_events(since, until)[0]

    def _circuit_events(
        self, since: datetime | None, until: datetime | None
    ) -> tuple[list[CircuitEvent], int]:
        conds, params = _range("at", since, until)
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {', '.join(CIRCUIT_COLUMNS)} FROM circuit_events{where} ORDER BY at, id",
                params,
            ).fetchall()
        return _parse_rows(CircuitEvent, rows, "circuit_events")

    def prune_circuit_events(self, before: datetime) -> int:
        """``at < before`` olay satırlarını siler (180 gün saklama; açılışta). Silinen sayı."""
        with self._lock:
            cur = self._db.execute("DELETE FROM circuit_events WHERE at < ?", (_iso(before),))
            return int(cur.rowcount)

    def save_advisor_report(self, report: AdvisorReport, generated_at: datetime) -> bool:
        """İdempotent: aynı ``report_id`` zaten varsa dokunulmaz (False)."""
        values = [
            report.report_id,
            _iso(generated_at),
            report.based_on_policy_revision,
            report.snapshot_hash,
            report.model_dump_json(),
        ]
        cols = (
            "report_id",
            "generated_at",
            "based_on_policy_revision",
            "snapshot_hash",
            "report_json",
        )
        return self._insert("advisor_reports", cols, values, "INSERT OR IGNORE") > 0

    def load_advisor_report(self, report_id: str) -> AdvisorReport | None:
        with self._lock:
            row = self._db.execute(
                "SELECT report_json FROM advisor_reports WHERE report_id = ?", (report_id,)
            ).fetchone()
        return None if row is None else AdvisorReport.model_validate_json(row["report_json"])

    def fetch_stats_input(
        self,
        *,
        project: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        policy_revision: str | None = None,
        window_days: int | None = None,
    ) -> StatsInput:
        """Saf ``lab/stats.compute`` girdisi (ADR-007 D8): SQL yalnız süzer, hesap yapmaz.

        Telemetri yalnız ``lane='primary'``; gölge verisi ``experiments``'tadır. Devre olayları
        proje/revizyona bağlı değildir, yalnız zaman penceresiyle süzülür.
        ``policy_revision=POLICY_REVISION_UNKNOWN`` → yalnız revizyonu bilinmeyen (NULL) satırlar.
        """
        conds, params = _range("started_at", since, until)
        conds.append("lane = 'primary'")
        if project is not None:
            conds.append("project_name = ?")
            params.append(project)
        _revision_cond(policy_revision, conds, params)
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_TEL_SELECT} FROM telemetry WHERE {' AND '.join(conds)} "
                "ORDER BY started_at, event_id",
                params,
            ).fetchall()
        telemetry, tel_skipped = _parse_rows(ExecutionTelemetry, rows, "telemetry")
        page = self.query_shadow_experiments(
            project=project, since=since, until=until, policy_revision=policy_revision, limit=None
        )
        experiments = sorted(page.items, key=lambda e: (e.created_at, e.experiment_id))
        outcomes, out_skipped = self._task_outcomes(project, since, until, policy_revision)
        events, ev_skipped = self._circuit_events(since, until)
        return StatsInput(
            project=project,
            window_days=window_days,
            policy_revision=policy_revision,
            telemetry=telemetry,
            outcomes=outcomes,
            experiments=experiments,
            circuit_events=events,
            skipped_rows=tel_skipped + page.skipped + out_skipped + ev_skipped,
        )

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
