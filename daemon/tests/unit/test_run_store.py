import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.contracts.lab import PolicyDiffEntry, PolicyRevision
from aios_daemon.contracts.run import RunSnapshot, RunState, TaskRecord, TaskState
from aios_daemon.drivers.circuit import HealthPersistence
from aios_daemon.lab import run_store as run_store_mod
from aios_daemon.lab.run_store import RunStore

LATEST = len(run_store_mod._MIGRATIONS)  # pyright: ignore[reportPrivateUsage]


def snap(run_id: str = "r1", state: RunState = RunState.INTAKE) -> RunSnapshot:
    now = datetime.now(UTC)
    return RunSnapshot(
        run_id=run_id,
        state=state,
        request="do it",
        base_commit="abc",
        created_at=now,
        updated_at=now,
    )


def test_run_crud(tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as s:
        assert s.load_run("r1") is None
        s.create_run(snap("r1"))
        s.create_run(snap("r2", RunState.COMPLETED))
        first = s.load_run("r1")
        assert first is not None and first.request == "do it"
        loaded = s.load_run("r1")
        assert loaded is not None
        loaded.state = RunState.EXECUTING_TASKS
        s.save_snapshot(loaded)
        reloaded = s.load_run("r1")
        assert reloaded is not None and reloaded.state is RunState.EXECUTING_TASKS
        assert {r.run_id for r in s.list_runs()} == {"r1", "r2"}
        assert [r.run_id for r in s.list_runs({RunState.COMPLETED})] == ["r2"]
        assert s.list_runs(set()) == []


def test_tasks_upsert(tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as s:
        s.upsert_task("r1", TaskRecord(task_id="t1", state=TaskState.PENDING))
        s.upsert_task("r1", TaskRecord(task_id="t1", state=TaskState.WORKING, attempt=1))
        tasks = s.load_tasks("r1")
        assert len(tasks) == 1 and tasks[0].state is TaskState.WORKING


def test_event_seq_and_events_since(tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as s:
        a = s.append_event("r1", "run.state_changed", {"to": "TRIAGING"})
        b = s.append_event("r2", "run.state_changed", {})
        c = s.append_event("r1", "task.state_changed", {"task_id": "t1"})
        assert a < b < c
        evs = s.events_since("r1", 0)
        assert [e.seq_id for e in evs] == [a, c]
        assert evs[1].task_id == "t1" and evs[0].task_id is None
        assert [e.seq_id for e in s.events_since("r1", a)] == [c]
        assert s.events_since("r1", c) == []


def test_migration_idempotent_and_persistent(tmp_path: Path) -> None:
    p = tmp_path / "sub" / "runs.db"
    s = RunStore(p)
    assert s.schema_version == LATEST
    s.create_run(snap())
    seq = s.append_event("r1", "run.completed", {})
    s.close()
    s2 = RunStore(p)
    assert s2.schema_version == LATEST
    assert s2.load_run("r1") is not None
    assert s2.append_event("r1", "run.completed", {}) == seq + 1
    s2.close()


def test_duplicate_create_raises(tmp_path: Path) -> None:
    import sqlite3

    with RunStore(tmp_path / "runs.db") as s:
        s.create_run(snap())
        with pytest.raises(sqlite3.IntegrityError):
            s.create_run(snap())


def test_legacy_rows_without_staging_fields_load(tmp_path: Path) -> None:
    """ADR-005 öncesi runs.db satırları (yeni alanlar yok) okunabilir kalır."""
    legacy_snap = (
        '{"run_id": "old", "state": "INTERRUPTED", "request": "x", "base_commit": "abc",'
        ' "tasks": [], "plan": null, "escalation_reason": null, "merge_head": null,'
        ' "last_seq_id": 0, "created_at": "2026-01-01T00:00:00+00:00",'
        ' "updated_at": "2026-01-01T00:00:00+00:00"}'
    )
    legacy_task = '{"task_id": "t1", "state": "ESCALATED", "attempt": 2}'
    with RunStore(tmp_path / "runs.db") as s:
        with s._lock:  # pyright: ignore[reportPrivateUsage]
            s._db.execute(  # pyright: ignore[reportPrivateUsage]
                "INSERT INTO runs (run_id, state, snapshot_json, created_at, updated_at) "
                "VALUES ('old', 'INTERRUPTED', ?, '2026-01-01', '2026-01-01')",
                (legacy_snap,),
            )
            s._db.execute(  # pyright: ignore[reportPrivateUsage]
                "INSERT INTO tasks (run_id, task_id, state, record_json) "
                "VALUES ('old', 't1', 'ESCALATED', ?)",
                (legacy_task,),
            )
        run = s.load_run("old")
        assert run is not None and run.auto_edges == [] and run.staging_head is None
        (task,) = s.load_tasks("old")
        assert task.blocked_by == [] and task.base_commit is None


# --- Faz 6C D: provider_health (ADR-006 D7) --------------------------------------------------

T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def _health_tables(p: Path) -> list[str]:
    db = sqlite3.connect(p)
    try:
        rows = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    finally:
        db.close()
    return sorted(r[0] for r in rows)


def test_provider_health_migration_on_empty_db(tmp_path: Path) -> None:
    p = tmp_path / "runs.db"
    with RunStore(p) as s:
        assert s.schema_version == LATEST
        assert s.load_provider_health() == []
    assert "provider_health" in _health_tables(p)


def test_provider_health_migration_upgrades_v2_db(tmp_path: Path) -> None:
    """Eski (2. adımda kalmış) runs.db yükseltilir; mevcut veriler korunur."""
    p = tmp_path / "runs.db"
    db = sqlite3.connect(p, isolation_level=None)
    for i, sql in enumerate(run_store_mod._MIGRATIONS[:2], start=1):  # pyright: ignore[reportPrivateUsage]
        db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")
    s0 = snap("eski")
    db.execute(
        "INSERT INTO runs (run_id, state, snapshot_json, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("eski", s0.state.value, s0.model_dump_json(), "x", "x"),
    )
    db.close()
    assert "provider_health" not in _health_tables(p)
    with RunStore(p) as s:
        assert s.schema_version == LATEST
        assert s.load_run("eski") is not None
        assert s.load_provider_health() == []
        s.save_provider_health(ProviderHealth(provider="gemini", updated_at=T0))
    with RunStore(p) as s2:  # idempotent: yeniden açmak göçü tekrarlamaz, satır kalır
        assert s2.schema_version == LATEST
        assert [h.provider for h in s2.load_provider_health()] == ["gemini"]


def test_provider_health_roundtrip_keeps_tz_and_upserts(tmp_path: Path) -> None:
    p = tmp_path / "runs.db"
    plus3 = timezone(timedelta(hours=3))
    opened = ProviderHealth(
        provider="gemini",
        state="open",
        reason="quota_limit",
        quota_scope="rate",
        cooldown_until=datetime(2026, 12, 14, 12, 5, tzinfo=plus3),  # 09:05 UTC
        consecutive_failures=2,
        last_error="429",
        opened_at=T0,
        updated_at=T0,
    )
    with RunStore(p) as s:
        s.save_provider_health(opened)
        assert s.load_provider_health() == [opened]
        loaded = s.load_provider_health()[0]
        assert loaded.cooldown_until == datetime(2026, 12, 14, 9, 5, tzinfo=UTC)
        assert loaded.cooldown_until is not None
        assert loaded.cooldown_until.utcoffset() == timedelta(0)
        # son yazan kazanır (upsert), satır sayısı 1 kalır
        closed = opened.evolve(
            state="closed",
            cooldown_until=None,
            quota_scope=None,
            consecutive_failures=0,
            opened_at=None,
            updated_at=T0 + timedelta(minutes=10),
        )
        s.save_provider_health(closed)
        s.save_provider_health(ProviderHealth(provider="claude", updated_at=T0))
        assert s.load_provider_health() == [
            ProviderHealth(provider="claude", updated_at=T0),
            closed,
        ]
    db = sqlite3.connect(p)
    raw = db.execute(
        "SELECT updated_at, cooldown_until FROM provider_health WHERE provider = 'gemini'"
    ).fetchone()
    db.close()
    assert raw == ("2026-12-14T09:10:00+00:00", None)  # tz bilgili ISO


def test_provider_health_load_uses_explicit_columns(tmp_path: Path) -> None:
    """İleride eklenen sütun (ProviderHealth'te alanı yok) yüklemeyi kırmaz (extra="forbid")."""
    p = tmp_path / "runs.db"
    with RunStore(p) as s:
        s.save_provider_health(ProviderHealth(provider="gemini", updated_at=T0))
    db = sqlite3.connect(p, isolation_level=None)
    db.execute("ALTER TABLE provider_health ADD COLUMN gelecek TEXT DEFAULT 'x'")
    db.close()
    with RunStore(p) as s:
        assert s.load_provider_health() == [ProviderHealth(provider="gemini", updated_at=T0)]
        s.save_provider_health(ProviderHealth(provider="gemini", updated_at=T0, last_error="e"))
        assert s.load_provider_health()[0].last_error == "e"


def test_provider_health_invalid_row_is_skipped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    p = tmp_path / "runs.db"
    with RunStore(p) as s:
        s.save_provider_health(ProviderHealth(provider="ok", updated_at=T0))
    db = sqlite3.connect(p, isolation_level=None)
    # tz'siz updated_at → ProviderHealth reddeder (AwareDatetime)
    db.execute(
        "INSERT INTO provider_health (provider, state, updated_at) "
        "VALUES ('bozuk', 'closed', '2026-12-14T09:00:00')"
    )
    db.close()
    with RunStore(p) as s, caplog.at_level("WARNING"):
        assert [h.provider for h in s.load_provider_health()] == ["ok"]
    assert "bozuk" in caplog.text


def test_run_store_satisfies_health_persistence(tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as s:
        persistence: HealthPersistence = s  # yapısal uyum (pyright denetler)
        persistence.save_provider_health(ProviderHealth(provider="p", updated_at=T0))
        assert len(persistence.load_provider_health()) == 1


# --- göç 4: policy_revisions (ADR-007 D10.6) ---------------------------------------------------

SHA = "a" * 64


def _rev(revision: str, minutes: int = 0, **kw: object) -> PolicyRevision:
    base: dict[str, object] = {
        "revision": revision,
        "parent_revision": "default-v1",
        "applied_at": T0 + timedelta(minutes=minutes),
        "source": "advisor",
        "report_id": "rep1",
        "diff": [
            PolicyDiffEntry(
                yaml_path="routing_rules.by_category.test",
                old_value='"coder_standard"',
                new_value='"lab_test_opus"',
            )
        ],
        "file_sha256": SHA,
        "backup_path": "/x/routing_policy.default-v1.aaaaaaaa.yaml",
        "summary": "R1",
    }
    base.update(kw)
    return PolicyRevision.model_validate(base)


def test_latest_schema_is_4() -> None:
    assert LATEST == 4


def test_policy_revisions_roundtrip_order_and_numbering(tmp_path: Path) -> None:
    with RunStore(tmp_path / "runs.db") as s:
        assert s.list_policy_revisions() == [] and s.max_lab_revision_number() == 0
        r1 = _rev("lab-v1")
        r2 = _rev("lab-v2", 5, parent_revision="lab-v1")
        r10 = _rev(
            "lab-v10",
            10,
            parent_revision="lab-v2",
            source="rollback",
            report_id=None,
            diff=[],
            backup_path=None,
        )
        manual = _rev("lab-vx", 11, source="manual_toggle", report_id=None)
        for r in (r1, r2, r10, manual):
            s.add_policy_revision(r)
        assert [r.revision for r in s.list_policy_revisions()] == [
            "lab-vx",
            "lab-v10",
            "lab-v2",
            "lab-v1",
        ]
        assert s.get_policy_revision("lab-v1") == r1
        assert s.get_policy_revision("yok") is None
        assert s.max_lab_revision_number() == 10  # 'lab-vx' sayılmaz
        with pytest.raises(sqlite3.IntegrityError):
            s.add_policy_revision(r1)  # geçmiş değiştirilmez


def test_policy_revisions_same_timestamp_sorted_numerically(tmp_path: Path) -> None:
    """Aynı ``applied_at``'te eşitlik bozma sayısaldır: lab-v10 > lab-v9 > lab-v2 > adsızlar."""
    with RunStore(tmp_path / "runs.db") as s:
        for name in ("lab-v9", "lab-v10", "manual", "lab-v2"):
            s.add_policy_revision(_rev(name))
        assert [r.revision for r in s.list_policy_revisions()] == [
            "lab-v10",
            "lab-v9",
            "lab-v2",
            "manual",
        ]


def test_policy_revisions_migration_upgrades_v3_db(tmp_path: Path) -> None:
    p = tmp_path / "runs.db"
    db = sqlite3.connect(p, isolation_level=None)
    for i, sql in enumerate(run_store_mod._MIGRATIONS[:3], start=1):  # pyright: ignore[reportPrivateUsage]
        db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")
    db.close()
    with RunStore(p) as s:
        s.save_provider_health(ProviderHealth(provider="claude_cli", updated_at=T0))
        assert s.schema_version == 4
        s.add_policy_revision(_rev("lab-v1"))
    with RunStore(p) as s2:
        assert s2.schema_version == 4
        assert [r.revision for r in s2.list_policy_revisions()] == ["lab-v1"]
        assert [h.provider for h in s2.load_provider_health()] == ["claude_cli"]
