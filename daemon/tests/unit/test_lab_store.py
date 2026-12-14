import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import POLICY_REVISION_UNKNOWN, ModelRef
from aios_daemon.contracts.control import VerificationPolicy, VerifyTier
from aios_daemon.contracts.lab import (
    SHADOW_REASON_DAILY_CAP,
    SHADOW_REASON_DISABLED,
    SHADOW_REASON_INTERRUPTED,
    AdvisorReport,
    BlindWinner,
    CircuitEvent,
    PrimaryFirstAttempt,
    ResolvedVerifier,
    ShadowExperimentRecord,
    ShadowJob,
    ShadowStatus,
    ShadowWinner,
    TaskOutcome,
    TierSource,
    VerifierTier,
    shadow_stub_record,
)
from aios_daemon.contracts.run import EscalationReason, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry, Lane
from aios_daemon.lab.store import (  # pyright: ignore[reportPrivateUsage]
    _MIGRATIONS,  # pyright: ignore[reportPrivateUsage]
    CIRCUIT_COLUMNS,
    COLUMNS,
    OUTCOME_COLUMNS,
    SHADOW_COLUMNS,
    UNPERSISTED_FIELDS,
    LabStore,
)

# Göç 3 ile gelen telemetri sütunları (ADR-007 D7).
V3_TELEMETRY = (
    "policy_revision",
    "lane",
    "experiment_id",
    "blocking_findings",
    "minor_findings",
    "subject_family",
)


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
        assert store.schema_version == len(_MIGRATIONS) == 3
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
    v1_cols = [c for c in COLUMNS if c != "profile_name" and c not in V3_TELEMETRY]
    data = old.model_dump()
    data["started_at"] = old.started_at.isoformat()
    conn.execute(
        f"INSERT INTO telemetry ({', '.join(v1_cols)}) VALUES ({', '.join('?' * len(v1_cols))})",
        [data[c] for c in v1_cols],
    )
    conn.close()
    with LabStore(db) as store:
        assert store.schema_version == 3
        assert "profile_name" in store.table_columns()
        assert store.fetch("r1") == [old]  # profile_name None
        store.record(tel("e-new", "opus", offset=5).model_copy(update={"profile_name": "p"}))
        assert [x.profile_name for x in store.fetch("r1")] == [None, "p"]
    with LabStore(db) as store:  # yeniden açılış göçü tekrar koşmaz
        assert store.schema_version == 3


# --- Faz 7 B0 (ADR-007 D7): göç 3, yeni tablolar, model_stats düzeltmesi -------------------------

T0 = datetime(2026, 12, 14, 9, tzinfo=UTC)


def outcome(task_id: str, **kw: Any) -> TaskOutcome:
    base: dict[str, Any] = {
        "run_id": "r1",
        "task_id": task_id,
        "project_name": "demo",
        "project_lang": "python",
        "task_category": "test",
        "assigned_profile": "coder_standard",
        "policy_revision": "default-v1",
        "final_state": TaskState.APPROVED,
        "attempts": 1,
        "first_verify_tier": "light",
        "first_pass": True,
        "finished_at": T0,
    }
    base.update(kw)
    return TaskOutcome.model_validate(base)


def shadow(eid: str, **kw: Any) -> ShadowExperimentRecord:
    base: dict[str, Any] = {
        "experiment_id": eid,
        "run_id": "r1",
        "task_id": "W1",
        "project_name": "demo",
        "project_lang": "python",
        "task_category": "test",
        "policy_revision": "default-v1",
        "status": "completed",
        "verify_tier": "light",
        "tier_source": "primary",
        "candidate_tier_would_be": "light",
        "verifier_provider": "claude_cli",
        "verifier_model": "haiku",
        "primary_provider": "claude_cli",
        "primary_model": "sonnet",
        "primary_family": "anthropic",
        "primary_first_pass": False,
        "primary_gate_passed": True,
        "primary_blocking_findings": 1,
        "candidate_provider": "claude_cli",
        "candidate_model": "opus",
        "candidate_family": "anthropic",
        "candidate_first_pass": True,
        "candidate_precheck_passed": True,
        "candidate_gate_passed": True,
        "candidate_blocking_findings": 0,
        "candidate_minor_findings": 2,
        "candidate_failure_tag": "none",
        "candidate_tokens_in": 1200,
        "candidate_tokens_out": None,
        "llm_calls": 2,
        "winner": "candidate",
        "created_at": T0,
        "finished_at": T0 + timedelta(minutes=3),
    }
    base.update(kw)
    return ShadowExperimentRecord.model_validate(base)


def test_v3_tables_match_contracts(tmp_path: Path) -> None:
    """Açık sütun listeleri = sözleşme alanları = tablo sütunları (sapma yakalanır)."""
    with LabStore(tmp_path / "lab.db") as store:
        assert sorted(store.table_columns("task_outcomes")) == sorted(OUTCOME_COLUMNS)
        assert sorted(store.table_columns("shadow_experiments")) == sorted(SHADOW_COLUMNS)
        assert sorted(store.table_columns("circuit_events")) == sorted(CIRCUIT_COLUMNS)
        assert set(store.table_columns("advisor_reports")) == {
            "report_id",
            "generated_at",
            "based_on_policy_revision",
            "snapshot_hash",
            "report_json",
        }
        assert set(V3_TELEMETRY) <= set(store.table_columns())


def test_upgrades_v2_lab_db_to_v3_keeping_rows(tmp_path: Path) -> None:
    """Göç 2'de kalmış lab.db: satırlar korunur, lane='primary', policy_revision NULL."""
    db = tmp_path / "lab.db"
    conn = sqlite3.connect(db, isolation_level=None)
    for i, sql in enumerate(_MIGRATIONS[:2], start=1):
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")
    old = tel("e-old", "sonnet").model_copy(update={"profile_name": "coder_standard"})
    v2_cols = [c for c in COLUMNS if c not in V3_TELEMETRY]
    data = old.model_dump()
    data["started_at"] = old.started_at.isoformat()
    conn.execute(
        f"INSERT INTO telemetry ({', '.join(v2_cols)}) VALUES ({', '.join('?' * len(v2_cols))})",
        [data[c] for c in v2_cols],
    )
    conn.close()
    with LabStore(db) as store:
        assert store.schema_version == 3
        [back] = store.fetch("r1")
        assert back == old and back.lane == "primary" and back.policy_revision is None
        assert store.query_executions()[1] == 1  # varsayılan lane süzgeci eski satırı görür
        store.record_task_outcome(outcome("W1"))
    with LabStore(db) as store:
        assert store.schema_version == 3
        assert len(store.fetch_task_outcomes()) == 1


def test_new_telemetry_fields_roundtrip_and_lane_filter(tmp_path: Path) -> None:
    primary = tel("e-p", "sonnet").model_copy(update={"policy_revision": "lab-v2"})
    verifier = tel("e-v", "haiku", offset=1).model_copy(
        update={
            "role": "verifier",
            "blocking_findings": 1,
            "minor_findings": 3,
            "subject_family": "anthropic",
        }
    )
    shadow_row = ExecutionTelemetry.model_validate(
        {**tel("e-s", "opus", offset=2).model_dump(), "lane": "shadow", "experiment_id": "x1"}
    )
    with LabStore(tmp_path / "lab.db") as store:
        store.record_many([primary, verifier, shadow_row])
        assert {t.event_id: t for t in store.fetch("r1")} == {
            "e-p": primary,
            "e-v": verifier,
            "e-s": shadow_row,
        }
        rows, total = store.query_executions()
        assert total == 2 and {r.event_id for r in rows} == {"e-p", "e-v"}
        assert store.query_executions(lane="shadow")[1] == 1
        assert store.query_executions(lane=None)[1] == 3
        assert sum(g["calls"] for g in store.aggregate_models()) == 2
        assert sum(g["calls"] for g in store.aggregate_models(lane=None)) == 3
        assert [s.runs for s in store.model_stats()] == [1]  # gölge satırı FPY'ye girmez


def test_model_stats_counts_verifier_reject_as_failure(tmp_path: Path) -> None:
    """Regresyon (ADR-007 eksik 7): işçi satırında verifier_approved None kalır; denetçinin
    reddettiği 1. deneme eskiden COALESCE(verifier_approved, 1) ile "geçti" sayılıyordu."""
    w_rejected = tel("w1", "sonnet", approved=None).model_copy(
        update={"task_id": "A", "failure_tag": "verifier_reject"}
    )
    v_rejected = tel("v1", "haiku", approved=False, offset=1).model_copy(
        update={"task_id": "A", "role": "verifier", "failure_tag": "verifier_reject"}
    )
    # İşçi satırı 'none' kalsa bile (eski/eksik etiket) aynı görevin 1. deneme reddi düşürür.
    w_untagged = tel("w2", "sonnet", approved=None, offset=2).model_copy(update={"task_id": "B"})
    v_untagged = tel("v2", "haiku", approved=False, offset=3).model_copy(
        update={"task_id": "B", "role": "verifier"}
    )
    w_ok = tel("w3", "sonnet", approved=None, offset=4).model_copy(update={"task_id": "C"})
    v_ok = tel("v3", "haiku", approved=True, offset=5).model_copy(
        update={"task_id": "C", "role": "verifier"}
    )
    w_skip = tel("w4", "sonnet", approved=None, offset=6).model_copy(update={"task_id": "D"})
    # 2. denemenin reddi 1. denemeyi etkilemez.
    v_second = tel("v5", "haiku", attempt=2, approved=False, offset=7).model_copy(
        update={"task_id": "D", "role": "verifier"}
    )
    with LabStore(tmp_path / "lab.db") as store:
        store.record_many(
            [w_rejected, v_rejected, w_untagged, v_untagged, w_ok, v_ok, w_skip, v_second]
        )
        [stat] = store.model_stats()
        assert stat.runs == 4 and stat.first_pass_yield == 0.5  # C ve D geçti


def test_task_outcome_upsert_and_filters(tmp_path: Path) -> None:
    with LabStore(tmp_path / "lab.db") as store:
        store.record_task_outcome(
            outcome(
                "W1",
                final_state=TaskState.ESCALATED,
                first_pass=False,
                escalation_reason=EscalationReason.MAX_ATTEMPTS,
                attempts=2,
            )
        )
        store.record_task_outcome(outcome("W1", staging_failed=True))  # sonraki karar üzerine yazar
        store.record_task_outcome(
            outcome("W2", policy_revision="lab-v1", finished_at=T0 + timedelta(days=2))
        )
        all_ = store.fetch_task_outcomes()
        assert [o.task_id for o in all_] == ["W1", "W2"]
        assert all_[0].staging_failed is True and all_[0].final_state == TaskState.APPROVED
        assert all_[0].finished_at == T0
        assert [o.task_id for o in store.fetch_task_outcomes(policy_revision="lab-v1")] == ["W2"]
        assert [o.task_id for o in store.fetch_task_outcomes(since=T0 + timedelta(days=1))] == [
            "W2"
        ]
        assert [o.task_id for o in store.fetch_task_outcomes(until=T0 + timedelta(days=1))] == [
            "W1"
        ]
        assert store.fetch_task_outcomes(project="baska") == []


def test_shadow_experiments_roundtrip_page_and_daily_usage(tmp_path: Path) -> None:
    done = shadow("x1")
    skipped = shadow(
        "x2",
        status="skipped_quota",
        status_reason="circuit_open",
        winner="none",
        llm_calls=0,
        candidate_first_pass=None,
        created_at=T0 + timedelta(hours=1),
    )
    preempted = shadow(
        "x3",
        status="preempted",
        winner="none",
        llm_calls=1,
        candidate_first_pass=None,
        created_at=T0 + timedelta(hours=2),
    )
    tomorrow = shadow("x4", created_at=T0 + timedelta(days=1))
    with LabStore(tmp_path / "lab.db") as store:
        for r in (done, skipped, preempted, tomorrow):
            store.record_shadow_experiment(r)
        items, total, skipped = store.query_shadow_experiments(limit=2)
        assert total == 4 and skipped == 0 and [i.experiment_id for i in items] == ["x4", "x3"]
        assert store.query_shadow_experiments(limit=None).items[-1] == done
        day = datetime(2026, 12, 14, tzinfo=UTC)
        # skipped_quota tavana sayılmaz; preempted sayılır (token harcamış olabilir).
        usage = store.shadow_usage(day, day + timedelta(days=1))
        assert (usage.experiments, usage.llm_calls) == (2, 3)
        # llm_calls=0 olan preempted (token harcanmadı) tavana sayılmaz (D4).
        store.record_shadow_experiment(
            shadow(
                "x5",
                status="preempted",
                status_reason="primary_work",
                winner="none",
                llm_calls=0,
                candidate_first_pass=None,
                created_at=T0 + timedelta(hours=3),
            )
        )
        again = store.shadow_usage(day, day + timedelta(days=1))
        assert (again.experiments, again.llm_calls) == (2, 3)
        # Bilinen tokenlar toplanır; tokens_out bilinmeyen deneyler ayrıca sayılır.
        assert (usage.tokens_in, usage.tokens_out, usage.tokens_unknown) == (2400, 0, 2)


def test_shadow_bad_row_is_skipped_not_fatal(tmp_path: Path, caplog: Any) -> None:
    """Bozuk satır (ör. elle düzenlenmiş, doğrulayıcıyı geçmeyen) listeyi düşürmez."""
    with LabStore(tmp_path / "lab.db") as store:
        store.record_shadow_experiment(shadow("x1"))
        store.record_shadow_experiment(shadow("x2", created_at=T0 + timedelta(hours=1)))
        # winner first_pass ile tutarsız → doğrulayıcı reddeder (CHECK'i geçer).
        store._db.execute(  # pyright: ignore[reportPrivateUsage]
            "UPDATE shadow_experiments SET winner = 'primary' WHERE experiment_id = 'x2'"
        )
        items, total, skipped = store.query_shadow_experiments()
        assert [i.experiment_id for i in items] == ["x1"] and total == 2 and skipped == 1
        assert len(items) + skipped == total  # limit=None değilken de bu sayfa için
        assert "shadow_experiments satırı yok sayıldı" in caplog.text
        assert store.fetch_stats_input().skipped_rows == 1


def test_shadow_table_checks_reject_bad_enums(tmp_path: Path) -> None:
    with LabStore(tmp_path / "lab.db") as store:
        store.record_shadow_experiment(shadow("x1"))
        for col, val in (
            ("winner", "kimse"),
            ("verify_tier", "ultra"),
            ("tier_source", "hakem"),
            ("blind_winner", "candidate"),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                store._db.execute(  # pyright: ignore[reportPrivateUsage]
                    f"UPDATE shadow_experiments SET {col} = ? WHERE experiment_id = 'x1'", (val,)
                )
        store.record(tel("e1", "sonnet"))
        with pytest.raises(sqlite3.IntegrityError):
            store._db.execute(  # pyright: ignore[reportPrivateUsage]
                "UPDATE telemetry SET lane = 'gizli'"
            )


def test_circuit_events_append_fetch_prune(tmp_path: Path) -> None:
    ev = CircuitEvent(
        provider="claude_cli",
        from_state="closed",
        to_state="open",
        reason="quota_limit",
        quota_scope="window",
        cooldown_until=T0 + timedelta(hours=5),
        at=T0,
    )
    with LabStore(tmp_path / "lab.db") as store:
        first = store.record_circuit_event(ev)
        store.record_circuit_event(ev.model_copy(update={"at": T0 + timedelta(days=200)}))
        back = store.fetch_circuit_events()
        assert [e.id for e in back] == [first, first + 1]
        assert back[0] == ev.model_copy(update={"id": first})
        assert store.prune_circuit_events(T0 + timedelta(days=20)) == 1
        assert len(store.fetch_circuit_events()) == 1


def test_advisor_report_idempotent(tmp_path: Path) -> None:
    rep = AdvisorReport(
        report_id="abc123",
        based_on_policy_revision="default-v1",
        snapshot_hash="h",
        executive_summary="Yetersiz veri.",
    )
    with LabStore(tmp_path / "lab.db") as store:
        assert store.save_advisor_report(rep, T0) is True
        assert store.save_advisor_report(rep.model_copy(update={"snapshot_hash": "x"}), T0) is False
        assert store.load_advisor_report("abc123") == rep
        assert store.load_advisor_report("yok") is None


def test_fetch_stats_input_filters_window_project_revision(tmp_path: Path) -> None:
    in_win = tel("e1", "sonnet").model_copy(
        update={"started_at": T0, "policy_revision": "default-v1"}
    )
    old = tel("e2", "sonnet").model_copy(
        update={"started_at": T0 - timedelta(days=40), "policy_revision": "default-v1"}
    )
    other_rev = tel("e3", "sonnet").model_copy(update={"started_at": T0, "policy_revision": "x"})
    shadow_row = ExecutionTelemetry.model_validate(
        {**in_win.model_dump(), "event_id": "e4", "lane": "shadow", "experiment_id": "x1"}
    )
    with LabStore(tmp_path / "lab.db") as store:
        store.record_many([in_win, old, other_rev, shadow_row])
        store.record_task_outcome(outcome("W1"))
        store.record_shadow_experiment(shadow("x1"))
        inp = store.fetch_stats_input(
            since=T0 - timedelta(days=30), policy_revision="default-v1", window_days=30
        )
        assert [t.event_id for t in inp.telemetry] == ["e1"]  # gölge satırı yok
        assert len(inp.outcomes) == 1 and len(inp.experiments) == 1
        assert inp.window_days == 30 and inp.policy_revision == "default-v1"
        assert store.fetch_stats_input(project="baska").telemetry == []
        # Revizyonu bilinmeyen (NULL, göç 3 öncesi) dilim ayrı seçilebilir.
        legacy = tel("e5", "sonnet").model_copy(update={"started_at": T0})
        store.record(legacy)
        unk = store.fetch_stats_input(policy_revision=POLICY_REVISION_UNKNOWN)
        assert [t.event_id for t in unk.telemetry] == ["e5"]
        assert unk.policy_revision == POLICY_REVISION_UNKNOWN


def _placeholder(eid: str, started: datetime, llm_calls: int = 0) -> ShadowExperimentRecord:
    return shadow(
        eid,
        status="error",
        status_reason=SHADOW_REASON_INTERRUPTED,
        verify_tier=None,
        tier_source=None,
        candidate_tier_would_be=None,
        verifier_provider=None,
        verifier_model=None,
        candidate_first_pass=None,
        candidate_precheck_passed=None,
        candidate_gate_passed=None,
        candidate_blocking_findings=None,
        candidate_minor_findings=None,
        candidate_failure_tag=None,
        candidate_tokens_in=None,
        llm_calls=llm_calls,
        winner="none",
        created_at=started,
        finished_at=None,
    )


def test_begin_shadow_experiment_placeholder_counts_and_is_overwritten(tmp_path: Path) -> None:
    """D3.1: başlangıçta yer tutucu → çökmede de tavana sayılır; bitiş kaydı üzerine yazar."""
    day = datetime(2026, 12, 14, tzinfo=UTC)
    start = T0 + timedelta(hours=3)
    with LabStore(tmp_path / "lab.db") as store:
        store.begin_shadow_experiment(_placeholder("x1", start))
        usage = store.shadow_usage(day, day + timedelta(days=1))
        assert (usage.experiments, usage.llm_calls, usage.tokens_unknown) == (1, 0, 0)
        # Her çağrıdan önce llm_calls artırılarak yeniden upsert (çökmede üst sınır).
        store.begin_shadow_experiment(_placeholder("x1", start, llm_calls=1))
        usage = store.shadow_usage(day, day + timedelta(days=1))
        assert (usage.experiments, usage.llm_calls, usage.tokens_unknown) == (1, 1, 1)
        # Çökme: satır yer tutucu olarak kalır ve okunabilir.
        [back] = store.query_shadow_experiments().items
        assert back.status == "error" and back.status_reason == SHADOW_REASON_INTERRUPTED
        assert back.created_at == start
        # Bitiş kaydı aynı satırın üzerine yazar (deney bir kez sayılır).
        store.record_shadow_experiment(shadow("x1", created_at=start))
        usage = store.shadow_usage(day, day + timedelta(days=1))
        assert (usage.experiments, usage.llm_calls) == (1, 2)
        assert store.query_shadow_experiments().total == 1
        # Yer tutucu dışında bir satır begin ile yazılamaz.
        with pytest.raises(ValueError, match="yer tutucu"):
            store.begin_shadow_experiment(shadow("x2"))
        with pytest.raises(ValueError, match="yer tutucu"):
            store.begin_shadow_experiment(
                _placeholder("x3", start).model_copy(update={"finished_at": start})
            )


def test_daily_cap_dropped_is_not_counted(tmp_path: Path) -> None:
    """Başlangıçta tavan doluysa (ya da gölge kapalıysa) iş dropped (llm_calls=0) → sayılmaz."""
    day = datetime(2026, 12, 14, tzinfo=UTC)
    with LabStore(tmp_path / "lab.db") as store:
        for i in range(3):
            store.record_shadow_experiment(shadow(f"x{i}", created_at=T0 + timedelta(hours=i)))
        for eid, reason in (("x8", SHADOW_REASON_DISABLED), ("x9", SHADOW_REASON_DAILY_CAP)):
            store.record_shadow_experiment(
                shadow_stub_record(
                    _job(eid),
                    status="dropped",
                    status_reason=reason,
                    at=T0 + timedelta(hours=5),
                )
            )
        usage = store.shadow_usage(day, day + timedelta(days=1))
        assert (usage.experiments, usage.llm_calls) == (3, 6)
        assert store.query_shadow_experiments().total == 5


SONNET = ModelRef(provider="claude_cli", model="sonnet")
OPUS = ModelRef(provider="claude_cli", model="opus")
HAIKU = ModelRef(provider="claude_cli", model="haiku")
V_LIGHT = ResolvedVerifier(profile="verifier_light", model=HAIKU, model_family="anthropic")
V_FULL = ResolvedVerifier(profile="verifier_full", model=HAIKU, model_family="anthropic")


def _job(eid: str, *, primary_gate: bool = True) -> ShadowJob:
    """Birincil 1. deneme light kademede 1 blocking bulgu aldı (ya da kapıda düştü)."""
    contract = TaskContract(
        task_id="W1",
        title="t",
        objective="o",
        context_files=[],
        allowed_paths=["tests/**"],
        acceptance_criteria=["ok"],
        task_category="test",
        assigned_profile="coder_standard",
    )
    if primary_gate:
        primary = PrimaryFirstAttempt(
            worker=SONNET,
            model_family="anthropic",
            model_name="claude-sonnet",
            precheck_passed=True,
            gate_passed=True,
            verify_tier="light",
            verifier=HAIKU,
            verifier_profile="verifier_light",
            blocking_findings=1,
        )
        verifiers: dict[VerifierTier, ResolvedVerifier] = {"light": V_LIGHT}
    else:
        primary = PrimaryFirstAttempt(
            worker=SONNET,
            model_family="anthropic",
            model_name="claude-sonnet",
            precheck_passed=True,
            gate_passed=False,
        )
        verifiers = {"light": V_LIGHT, "full": V_FULL}
    return ShadowJob(
        experiment_id=eid,
        run_id="r1",
        task_id="W1",
        project_name="demo",
        project_path="/p",
        project_lang="python",
        task_category="test",
        contract=contract,
        base_commit="abc",
        pinned_ref=f"refs/aios/lab/{eid}",
        baseline_key="abc:g",
        policy_revision="default-v1",
        candidate=OPUS,
        candidate_family="anthropic",
        primary=primary,
        verification=VerificationPolicy(require_cross_family=False),
        critical_paths=[],
        tier_verifiers=verifiers,
        enqueued_at=T0,
    )


@pytest.mark.parametrize("source", ["primary", "candidate"])
def test_placeholder_progression_to_completed(tmp_path: Path, source: str) -> None:
    """MINOR 2: yer tutucu → llm_calls=1 (işçi) → llm_calls=2 (kademe alanlarıyla, denetçiden
    önce) → completed; her adımda deney bir kez, çağrılar üst sınır olarak sayılır."""
    day = datetime(2026, 12, 14, tzinfo=UTC)
    start = T0 + timedelta(hours=2)
    job = _job("x1", primary_gate=source == "primary")
    tier: VerifyTier = "light" if source == "primary" else "full"
    stub: dict[str, Any] = {
        "status": "error",
        "status_reason": SHADOW_REASON_INTERRUPTED,
        "at": start,
    }
    with LabStore(tmp_path / "lab.db") as store:
        store.begin_shadow_experiment(shadow_stub_record(job, **stub))
        store.begin_shadow_experiment(shadow_stub_record(job, **stub, llm_calls=1))
        assert store.shadow_usage(day, day + timedelta(days=1))[:2] == (1, 1)
        before_verifier = shadow_stub_record(
            job,
            **stub,
            llm_calls=2,
            verify_tier=tier,
            tier_source="primary" if source == "primary" else "candidate",
            verifier=job.tier_verifiers[tier].model,
            candidate_precheck_passed=True,
            candidate_gate_passed=True,
            candidate_tier_would_be=tier,
        )
        store.begin_shadow_experiment(before_verifier)
        assert store.shadow_usage(day, day + timedelta(days=1))[:2] == (1, 2)
        [back] = store.query_shadow_experiments().items
        assert back == before_verifier and back.verifier_model == "haiku"
        done_kw: dict[str, Any] = {"created_at": start}
        if source == "candidate":
            done_kw |= {
                "primary_gate_passed": False,
                "primary_blocking_findings": None,
                "tier_source": "candidate",
                "verify_tier": "full",
                "candidate_tier_would_be": "full",
            }
        store.record_shadow_experiment(shadow("x1", **done_kw))
        usage = store.shadow_usage(day, day + timedelta(days=1))
        assert (usage.experiments, usage.llm_calls) == (1, 2)
        [final] = store.query_shadow_experiments().items
        assert final.status == "completed" and final.tier_source == source


def test_begin_shadow_experiment_guards(tmp_path: Path) -> None:
    """NIT: llm_calls azalamaz, created_at değişemez, terminal kaydın üzerine yazılamaz."""
    start = T0 + timedelta(hours=1)
    with LabStore(tmp_path / "lab.db") as store:
        store.begin_shadow_experiment(_placeholder("x1", start, llm_calls=1))
        store.begin_shadow_experiment(_placeholder("x1", start, llm_calls=1))  # idempotent
        with pytest.raises(ValueError, match="azalamaz"):
            store.begin_shadow_experiment(_placeholder("x1", start, llm_calls=0))
        with pytest.raises(ValueError, match="created_at"):
            store.begin_shadow_experiment(
                _placeholder("x1", start + timedelta(seconds=1), llm_calls=1)
            )
        [back] = store.query_shadow_experiments().items
        assert (back.llm_calls, back.created_at) == (1, start)
        # Bitiş kaydı (completed) sonrası yer tutucu yazılamaz.
        store.record_shadow_experiment(shadow("x1", created_at=start))
        with pytest.raises(ValueError, match="terminal"):
            store.begin_shadow_experiment(_placeholder("x1", start, llm_calls=1))
        # error ama interrupted değil (bitişte yazılmış hata) → terminal.
        store.record_shadow_experiment(
            _placeholder("x2", start).model_copy(
                update={"status_reason": "worker_failed", "finished_at": start}
            )
        )
        with pytest.raises(ValueError, match="terminal"):
            store.begin_shadow_experiment(_placeholder("x2", start))
        # dropped satırı da terminal.
        store.record_shadow_experiment(
            shadow_stub_record(
                _job("x3"), status="dropped", status_reason=SHADOW_REASON_DAILY_CAP, at=start
            )
        )
        with pytest.raises(ValueError, match="terminal"):
            store.begin_shadow_experiment(_placeholder("x3", start))
        assert {r.status for r in store.query_shadow_experiments().items} == {
            "completed",
            "error",
            "dropped",
        }


def test_bad_telemetry_row_is_skipped_not_fatal(tmp_path: Path, caplog: Any) -> None:
    """Bozuk telemetri satırı fetch/query_executions/fetch_stats_input'u düşürmez (500 yok)."""
    with LabStore(tmp_path / "lab.db") as store:
        store.record_many([tel("e1", "sonnet"), tel("e2", "sonnet", offset=1)])
        store._db.execute(  # pyright: ignore[reportPrivateUsage]
            "UPDATE telemetry SET failure_tag = 'uydurma' WHERE event_id = 'e2'"
        )
        assert [t.event_id for t in store.fetch()] == ["e1"]
        items, total = store.query_executions()
        assert [t.event_id for t in items] == ["e1"] and total == 2
        inp = store.fetch_stats_input()
        assert [t.event_id for t in inp.telemetry] == ["e1"] and inp.skipped_rows == 1
        assert "telemetry satırı yok sayıldı" in caplog.text


def _check_values(ddl: str, column: str) -> set[str]:
    """Göç DDL'indeki ``column ... CHECK (column IN (...))`` ya da ``= '...'`` değer kümesi."""
    m = re.search(
        rf"\b{column}\b[^,]*?CHECK\s*\(\s*{column}\s*(?:IN\s*\(([^)]*)\)|=\s*('[^']*'))",
        ddl,
        flags=re.S,
    )
    assert m is not None, column
    return set(re.findall(r"'([^']*)'", m.group(1) or m.group(2)))


@pytest.mark.parametrize(
    ("column", "literal"),
    [
        ("status", ShadowStatus),
        ("verify_tier", VerifyTier),
        ("tier_source", TierSource),
        ("candidate_tier_would_be", VerifyTier),
        ("winner", ShadowWinner),
        ("lane", Lane),
    ],
)
def test_check_constraints_match_literals(column: str, literal: Any) -> None:
    """CHECK ↔ sözleşme Literal eşliği: Literal'e değer eklenirse göç gerekir (sapma yakalanır)."""
    assert _check_values(_MIGRATIONS[2], column) == set(get_args(literal))


def test_blind_winner_check_is_not_judged_only() -> None:
    assert _check_values(_MIGRATIONS[2], "blind_winner") == {"not_judged"}
    assert "not_judged" in get_args(BlindWinner)
