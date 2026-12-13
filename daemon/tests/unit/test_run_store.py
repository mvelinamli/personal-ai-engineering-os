from datetime import UTC, datetime
from pathlib import Path

import pytest

from aios_daemon.contracts.run import RunSnapshot, RunState, TaskRecord, TaskState
from aios_daemon.lab.run_store import RunStore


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
    assert s.schema_version == 2
    s.create_run(snap())
    seq = s.append_event("r1", "run.completed", {})
    s.close()
    s2 = RunStore(p)
    assert s2.schema_version == 2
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
