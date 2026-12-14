import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.lab.store import _MIGRATIONS, COLUMNS, UNPERSISTED_FIELDS, LabStore  # pyright: ignore[reportPrivateUsage]


def tel(
    eid: str,
    model: str,
    attempt: int = 1,
    gate: bool = True,
    approved: bool | None = True,
    offset: int = 0,
) -> ExecutionTelemetry:
    return ExecutionTelemetry(
        event_id=eid,
        run_id="r1",
        task_id="W1",
        project_name="demo",
        project_lang="python",
        role="worker",
        task_category="feature",
        attempt=attempt,
        provider="claude_cli",
        model_family="anthropic",
        model_name=model,
        started_at=datetime(2026, 12, 13, tzinfo=UTC) + timedelta(seconds=offset),
        duration_ms=1000,
        prompt_chars=4000,
        process_exit_code=0,
        schema_valid=True,
        gate_passed=gate,
        verifier_approved=approved,
        verify_tier="full",
    )


def test_wal_mode_schema_and_no_drift(tmp_path: Path) -> None:
    with LabStore(tmp_path / "lab.db") as store:
        assert store.journal_mode == "wal"
        assert store.schema_version == 2
        # sözleşme ↔ tablo sapması yakalanır (sıra göçlerle değişebilir; INSERT adla yapılır)
        assert sorted(store.table_columns()) == sorted(COLUMNS)
        assert len(store.table_columns()) == len(COLUMNS)


def test_roundtrip_and_reopen(tmp_path: Path) -> None:
    db = tmp_path / "lab.db"
    original = tel("e1", "sonnet")
    with LabStore(db) as store:
        store.record(original)
    with LabStore(db) as store:  # yeniden açılış migrasyonu tekrar koşmaz
        assert store.fetch("r1") == [original]
        assert store.fetch("yok") == []


def test_first_pass_yield(tmp_path: Path) -> None:
    with LabStore(tmp_path / "lab.db") as store:
        store.record_many(
            [
                tel("e1", "sonnet", offset=1),
                tel("e2", "sonnet", gate=False, approved=None, offset=2),
                tel("e3", "sonnet", attempt=2, offset=3),  # ilk deneme değil, sayılmaz
                tel("e4", "opus", approved=None, offset=4),  # SKIP kademesi: onay yok ≠ ret
            ]
        )
        stats = {s.model_name: s for s in store.model_stats()}
        assert stats["sonnet"].runs == 2 and stats["sonnet"].first_pass_yield == 0.5
        assert stats["opus"].first_pass_yield == 1.0


def test_concurrent_write_and_read_is_consistent(tmp_path: Path) -> None:
    import threading

    errors: list[BaseException] = []
    with LabStore(tmp_path / "lab.db") as store:
        stop = threading.Event()

        def reader() -> None:
            try:
                while not stop.is_set():
                    items, total = store.query_executions(limit=1000)
                    assert len(items) == total  # COUNT ve SELECT aynı kilit altında
                    store.aggregate_models()
            except BaseException as e:
                errors.append(e)

        threads = [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        try:
            for i in range(0, 200, 5):
                store.record_many([tel(f"e{j}", "sonnet", offset=j) for j in range(i, i + 5)])
        finally:
            stop.set()
            for t in threads:
                t.join(timeout=10)
        assert not errors, errors
        assert store.query_executions(limit=1000)[1] == 200


def test_profile_name_persisted(tmp_path: Path) -> None:
    t = tel("e-prof", "opus").model_copy(update={"profile_name": "architect_wide_context"})
    db = tmp_path / "lab.db"
    with LabStore(db) as store:
        assert "profile_name" in COLUMNS
        store.record_many([t, tel("e-none", "sonnet", offset=1)])
    with LabStore(db) as store:
        back = {x.event_id: x for x in store.fetch("r1")}
        assert back["e-prof"].profile_name == "architect_wide_context"
        assert back["e-none"].profile_name is None
        rows, total = store.query_executions()
        assert total == 2 and {r.profile_name for r in rows} == {"architect_wide_context", None}


def test_unpersisted_fields_subset_of_contract() -> None:
    assert set(ExecutionTelemetry.model_fields) >= UNPERSISTED_FIELDS
    assert "profile_name" not in UNPERSISTED_FIELDS
    assert set(COLUMNS) == set(ExecutionTelemetry.model_fields) - UNPERSISTED_FIELDS


def test_upgrades_v1_lab_db_keeping_rows(tmp_path: Path) -> None:
    """Eski (göç 1) lab.db yükseltilir: satırlar korunur, profile_name None okunur."""
    db = tmp_path / "lab.db"
    conn = sqlite3.connect(db, isolation_level=None)
    conn.executescript(f"BEGIN;\n{_MIGRATIONS[0]}\nPRAGMA user_version=1;\nCOMMIT;")
    old = tel("e-old", "sonnet")
    v1_cols = [c for c in COLUMNS if c != "profile_name"]
    data = old.model_dump()
    data["started_at"] = old.started_at.isoformat()
    conn.execute(
        f"INSERT INTO telemetry ({', '.join(v1_cols)}) VALUES ({', '.join('?' * len(v1_cols))})",
        [data[c] for c in v1_cols],
    )
    conn.close()
    with LabStore(db) as store:
        assert store.schema_version == 2
        assert store.table_columns()[-1] == "profile_name"
        assert store.fetch("r1") == [old]  # profile_name None
        store.record(tel("e-new", "opus", offset=5).model_copy(update={"profile_name": "p"}))
        assert [x.profile_name for x in store.fetch("r1")] == [None, "p"]
    with LabStore(db) as store:  # yeniden açılış göçü tekrar koşmaz
        assert store.schema_version == 2
