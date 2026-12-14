from datetime import UTC, datetime, timedelta
from pathlib import Path

from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.lab.store import COLUMNS, LabStore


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
        assert store.schema_version == 1
        assert store.table_columns() == COLUMNS  # sözleşme ↔ tablo sapması yakalanır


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


def test_unpersisted_profile_name_is_dropped_not_failing(tmp_path: Path) -> None:
    # profile_name sözleşmede var, tabloda (henüz) sütunu yok: yazma düşmez, okumada None.
    t = tel("e-prof", "opus").model_copy(update={"profile_name": "architect_wide_context"})
    with LabStore(tmp_path / "lab.db") as store:
        assert "profile_name" not in COLUMNS
        store.record(t)
        (back,) = store.fetch("r1")
        assert back.event_id == "e-prof" and back.profile_name is None
