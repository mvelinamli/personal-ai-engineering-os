"""sessions.db deposu (ADR-008 D3): göç, CRUD, defter revizyonları, olay seq'i, kullanım."""

import sqlite3
import stat
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aios_daemon.contracts.session import (
    CallKind,
    ChatTurn,
    CritiqueCard,
    CritiqueFinding,
    DecisionLedger,
    Session,
    SessionCall,
)
from aios_daemon.session.store import SessionStore

T0 = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def _session(sid: str = "aaaaaaaaaaaa", **kw: object) -> Session:
    data: dict[str, object] = {
        "session_id": sid,
        "mode": "design",
        "title": "t",
        "active_provider": "claude_cli",
        "active_model": "sonnet",
        "created_at": T0,
        "updated_at": T0,
    }
    return Session.model_validate({**data, **kw})


def _turn(sid: str, idx: int, role: str = "user", **kw: object) -> ChatTurn:
    data: dict[str, object] = {
        "turn_id": f"{sid}-t{idx}",
        "session_id": sid,
        "idx": idx,
        "role": role,
        "content": f"mesaj {idx}",
        "created_at": T0 + timedelta(seconds=idx),
    }
    return ChatTurn.model_validate({**data, **kw})


def _ledger(rev: int, **kw: object) -> DecisionLedger:
    return DecisionLedger.model_validate(
        {"revision": rev, "updated_at": T0 + timedelta(minutes=rev), **kw}
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SessionStore]:
    s = SessionStore(tmp_path / "sessions.db")
    yield s
    s.close()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_migration_idempotent_wal_and_private_perms(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "sessions.db"
    with SessionStore(path) as s:
        assert s.schema_version == 5
        assert s.journal_mode == "wal"
        assert {
            "sessions",
            "session_turns",
            "ledger_revisions",
            "session_critiques",
            "session_calls",
            "session_events",
        } <= set(s.table_names())
        s.create_session(_session())
    with SessionStore(path) as s2:  # v1 DB yeniden açılır: göç tekrarlanır, veri durur
        assert s2.schema_version == 5
        assert s2.get_session("aaaaaaaaaaaa") is not None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for suffix in ("-wal", "-shm"):  # WAL/shm de 0600 (açıkken)
        with SessionStore(path):
            side = path.with_name(path.name + suffix)
            if side.exists():
                assert stat.S_IMODE(side.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_migration_v1_db_upgrades_to_v2_keeping_rows(tmp_path: Path) -> None:
    import sqlite3

    from aios_daemon.session import store as store_mod

    path = tmp_path / "sessions.db"
    # gerçek v1 DB: yalnız ilk göç uygulanmış
    db = sqlite3.connect(path)
    db.executescript(f"BEGIN;\n{store_mod._MIGRATIONS[0]}\nPRAGMA user_version=1;\nCOMMIT;")  # pyright: ignore
    db.execute(
        "INSERT INTO sessions (session_id, mode, title, project_id, active_provider, "
        "active_model, ask_tools, ledger_rev, promoted_run_id, status, created_at, updated_at) "
        "VALUES ('cccccccccccc','design','eski',NULL,'claude_cli','opus',1,0,'run-1','active',"
        "'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')"
    )
    db.commit()
    db.close()
    with SessionStore(path) as s:
        assert s.schema_version == 5
        got = s.get_session("cccccccccccc")
        assert got is not None
        assert got.title == "eski" and got.promoted_run_id == "run-1"
        assert got.promoted_project_id is None
        assert s.update_session("cccccccccccc", got.updated_at, promoted_project_id="proj-1")
        again = s.get_session("cccccccccccc")
        assert again is not None and again.promoted_project_id == "proj-1"
    with SessionStore(path) as s2:  # yeniden açılış: göç tekrarlanmaz
        assert s2.schema_version == 5
        row = s2.get_session("cccccccccccc")
        assert row is not None and row.promoted_project_id == "proj-1"


def test_does_not_touch_other_databases(tmp_path: Path) -> None:
    with SessionStore(tmp_path / "sessions.db"):
        pass
    assert sorted(p.name for p in tmp_path.iterdir() if p.suffix == ".db") == ["sessions.db"]


def test_session_crud_and_listing(store: SessionStore) -> None:
    store.create_session(_session("aaaaaaaaaaaa"))
    store.create_session(
        _session(
            "bbbbbbbbbbbb",
            mode="ask",
            project_id="p1",
            ask_tools=False,
            updated_at=T0 + timedelta(hours=1),
        )
    )
    got = store.get_session("bbbbbbbbbbbb")
    assert got is not None and got.ask_tools is False and got.project_id == "p1"
    assert [s.session_id for s in store.list_sessions()] == ["bbbbbbbbbbbb", "aaaaaaaaaaaa"]
    assert [s.session_id for s in store.list_sessions(mode="design")] == ["aaaaaaaaaaaa"]
    assert [s.session_id for s in store.list_sessions(drafts_only=True)] == ["aaaaaaaaaaaa"]
    assert [s.session_id for s in store.list_sessions(project_id="p1")] == ["bbbbbbbbbbbb"]

    later = T0 + timedelta(days=1)
    assert store.update_session(
        "aaaaaaaaaaaa", later, title="yeni", status="archived", ask_tools=False
    )
    upd = store.get_session("aaaaaaaaaaaa")
    assert upd is not None
    assert (upd.title, upd.status, upd.ask_tools, upd.updated_at) == (
        "yeni",
        "archived",
        False,
        later,
    )
    assert [s.session_id for s in store.list_sessions(status="archived")] == ["aaaaaaaaaaaa"]
    assert store.update_session("cccccccccccc", later, title="x") is False
    with pytest.raises(ValueError, match="non-updatable"):
        store.update_session("aaaaaaaaaaaa", later, ledger_rev=9)
    assert store.get_session("zzzzzzzzzzzz") is None


def test_turns_order_paging_unique_and_interrupt(store: SessionStore) -> None:
    sid = "aaaaaaaaaaaa"
    store.create_session(_session(sid))
    assert store.next_turn_idx(sid) == 0
    for i in range(5):
        store.add_turn(
            _turn(
                sid,
                i,
                "user" if i % 2 == 0 else "assistant",
                referenced_files=["a.py"] if i == 1 else [],
            )
        )
    assert store.next_turn_idx(sid) == 5
    assert [t.idx for t in store.list_turns(sid, limit=3)] == [2, 3, 4]
    assert [t.idx for t in store.list_turns(sid, before_idx=2, limit=10)] == [0, 1]
    assert store.list_turns(sid)[1].referenced_files == ["a.py"]
    assert store.count_turns(sid) == 5 and store.count_turns(sid, "user") == 3
    with pytest.raises(sqlite3.IntegrityError):
        store.add_turn(_turn(sid, 3).model_copy(update={"turn_id": "dup"}))

    store.add_turn(_turn(sid, 5, "assistant", status="streaming"))
    assert store.update_turn(f"{sid}-t5", content="yarım", tokens_out=7)
    assert store.interrupt_streaming_turns() == 1
    t5 = store.get_turn(f"{sid}-t5")
    assert t5 is not None and (t5.status, t5.content, t5.tokens_out) == ("interrupted", "yarım", 7)
    assert store.interrupt_streaming_turns() == 0
    assert store.update_turn(f"{sid}-t5", referenced_files=["x.py"])
    with pytest.raises(ValueError, match="non-updatable"):
        store.update_turn(f"{sid}-t5", idx=9)


def test_ledger_revisions_roundtrip_and_monotonic(store: SessionStore) -> None:
    sid = "aaaaaaaaaaaa"
    store.create_session(_session(sid))
    assert store.get_ledger(sid) is None
    store.save_ledger(sid, _ledger(0, decided_items=["a"]), "manual")  # ilk defter
    store.save_ledger(sid, _ledger(1, decided_items=["a", "b"], based_on_turn_idx=3), "llm")
    store.save_ledger(sid, _ledger(2, decided_items=["a"], open_questions=["q"]), "finding")
    cur = store.get_ledger(sid)
    assert cur is not None and cur.revision == 2 and cur.open_questions == ["q"]
    sess = store.get_session(sid)
    assert sess is not None and sess.ledger_rev == 2
    revs = store.list_ledger_revisions(sid)
    assert [(r, why) for r, why, _ in revs] == [(2, "finding"), (1, "llm"), (0, "manual")]
    old = store.get_ledger_revision(sid, 1)
    assert old is not None and old.decided_items == ["a", "b"] and old.based_on_turn_idx == 3
    assert store.get_ledger_revision(sid, 9) is None
    with pytest.raises(ValueError, match="must increase"):
        store.save_ledger(sid, _ledger(2), "llm")
    with pytest.raises(KeyError):
        store.save_ledger("cccccccccccc", _ledger(0), "llm")
    assert [r for r, _, _ in store.list_ledger_revisions(sid)] == [2, 1, 0]  # geri alma yok


def test_critiques_roundtrip(store: SessionStore) -> None:
    sid = "aaaaaaaaaaaa"
    store.create_session(_session(sid))
    for i in range(3):
        store.add_critique(
            CritiqueCard(
                critique_id=f"c{i}",
                session_id=sid,
                based_on_ledger_rev=i,
                critic_provider="google_cli",
                critic_model_name="pro",
                critic_model_family="google",
                summary="özet",
                findings=[CritiqueFinding(severity="tradeoff", title="t")],
                created_at=T0 + timedelta(minutes=i),
            )
        )
    assert [c.critique_id for c in store.list_critiques(sid)] == ["c0", "c1", "c2"]
    assert [c.critique_id for c in store.list_critiques(sid, limit=2)] == ["c1", "c2"]
    got = store.get_critique(sid, "c1")
    assert got is not None and got.findings[0].severity == "tradeoff"
    assert store.get_critique(sid, "yok") is None


def test_events_seq_monotonic_per_session_and_replay(store: SessionStore) -> None:
    store.create_session(_session("aaaaaaaaaaaa"))
    store.create_session(_session("bbbbbbbbbbbb"))
    seqs = [
        store.append_event("aaaaaaaaaaaa", "session.turn_started", {"i": i}, T0) for i in range(3)
    ]
    assert seqs == [1, 2, 3]
    assert store.append_event("bbbbbbbbbbbb", "session.turn_started", {}, T0) == 1
    assert store.last_seq("aaaaaaaaaaaa") == 3 and store.last_seq("cccccccccccc") == 0
    after = store.events_after("aaaaaaaaaaaa", after_seq=1)
    assert [(s, p["i"]) for s, _, p, _ in after] == [(2, 1), (3, 2)]
    assert store.events_after("aaaaaaaaaaaa", after_seq=3) == []
    assert len(store.events_after("aaaaaaaaaaaa", after_seq=0, limit=2)) == 2


def test_calls_usage_and_count(store: SessionStore) -> None:
    sid = "aaaaaaaaaaaa"
    store.create_session(_session(sid))
    kinds: list[CallKind] = ["design", "design", "ledger_compress"]
    for i, kind in enumerate(kinds):
        store.record_call(
            SessionCall(
                call_id=f"k{i}",
                session_id=sid,
                kind=kind,
                provider="claude_cli",
                model_name="haiku",
                tokens_in=100,
                tokens_out=10,
                duration_ms=5,
                created_at=T0 + timedelta(days=i),
            )
        )
    store.record_call(
        SessionCall(
            call_id="kx",
            session_id=sid,
            kind="ask",
            provider="p",
            model_name="m",
            created_at=T0 + timedelta(days=5),
        )  # tokens None
    )
    assert store.count_calls_since(T0 + timedelta(days=1)) == 3
    u = store.usage(T0)
    assert (u.calls, u.tokens_in, u.tokens_out) == (4, 300, 30)
    assert u.by_kind == {"design": 2, "ledger_compress": 1, "ask": 1}
    assert store.usage(T0 + timedelta(days=30)).calls == 0


def test_delete_removes_all_related_rows(store: SessionStore) -> None:
    sid, other = "aaaaaaaaaaaa", "bbbbbbbbbbbb"
    for s in (sid, other):
        store.create_session(_session(s))
        store.add_turn(_turn(s, 0))
        store.save_ledger(s, _ledger(0), "manual")
        store.append_event(s, "session.turn_started", {}, T0)
        store.record_call(
            SessionCall(
                call_id=f"c-{s}",
                session_id=s,
                kind="design",
                provider="p",
                model_name="m",
                created_at=T0,
            )
        )
    assert store.delete_session(sid) is True
    assert store.get_session(sid) is None
    assert store.list_turns(sid) == [] and store.events_after(sid) == []
    assert store.list_ledger_revisions(sid) == []
    assert store.get_session(other) is not None and len(store.list_turns(other)) == 1
    assert store.usage(T0).calls == 1
    assert store.delete_session(sid) is False


def _card(sid: str) -> CritiqueCard:
    return CritiqueCard(
        critique_id="c1",
        session_id=sid,
        based_on_ledger_rev=0,
        critic_provider="p",
        critic_model_name="m",
        critic_model_family="openai",
        summary="s",
        created_at=T0,
    )


def test_foreign_keys_on_and_missing_session_raises_keyerror(store: SessionStore) -> None:
    assert store._db.execute("PRAGMA foreign_keys").fetchone()[0] == 1  # pyright: ignore[reportPrivateUsage]
    ghost = "bbbbbbbbbbbb"
    with pytest.raises(KeyError):
        store.add_turn(_turn(ghost, 0))
    with pytest.raises(KeyError):
        store.add_critique(_card(ghost))
    with pytest.raises(KeyError):
        store.record_call(
            SessionCall(
                call_id="k1",
                session_id=ghost,
                kind="ask",
                provider="p",
                model_name="m",
                created_at=T0,
            )
        )
    with pytest.raises(KeyError):
        store.append_event(ghost, "session.turn_started", {}, T0)
    with pytest.raises(KeyError):
        store.save_ledger(ghost, _ledger(1), "llm")
    assert store.update_session(ghost, T0, title="x") is False
    assert store.delete_session(ghost) is False


def test_cascade_delete_via_fk(store: SessionStore) -> None:
    store.create_session(_session())
    store.add_turn(_turn("aaaaaaaaaaaa", 0))
    store.append_event("aaaaaaaaaaaa", "session.turn_started", {}, T0)
    store._db.execute("DELETE FROM sessions")  # pyright: ignore[reportPrivateUsage]
    for table in ("session_turns", "session_events"):
        n = store._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # pyright: ignore[reportPrivateUsage]
        assert n == 0


def test_save_ledger_never_moves_updated_at_back(store: SessionStore) -> None:
    late = T0 + timedelta(days=1)
    store.create_session(_session(updated_at=late))
    store.save_ledger("aaaaaaaaaaaa", _ledger(1), "llm")  # ledger.updated_at < late
    s = store.get_session("aaaaaaaaaaaa")
    assert s is not None and s.updated_at == late and s.ledger_rev == 1


def test_append_event_rejects_non_persistent_type(store: SessionStore) -> None:
    store.create_session(_session())
    with pytest.raises(ValueError):
        store.append_event("aaaaaaaaaaaa", "session.message_delta", {}, T0)
    assert store.last_seq("aaaaaaaaaaaa") == 0


def test_interrupt_sets_daemon_restart_error_kind(store: SessionStore) -> None:
    store.create_session(_session())
    store.add_turn(_turn("aaaaaaaaaaaa", 0, "assistant", status="streaming"))
    assert store.interrupt_streaming_turns() == 1
    t = store.get_turn("aaaaaaaaaaaa-t0")
    assert t is not None and t.status == "interrupted" and t.error_kind == "daemon_restart"


def test_corrupt_json_lists_skip_single_reads_raise(store: SessionStore) -> None:
    store.create_session(_session())
    store.add_turn(_turn("aaaaaaaaaaaa", 0))
    store.add_turn(_turn("aaaaaaaaaaaa", 1))
    store.add_critique(_card("aaaaaaaaaaaa"))
    store.append_event("aaaaaaaaaaaa", "session.turn_started", {}, T0)
    db = store._db  # pyright: ignore[reportPrivateUsage]
    db.execute("UPDATE session_turns SET referenced_files_json='{' WHERE idx=0")
    db.execute("UPDATE session_critiques SET payload_json='{'")
    db.execute("UPDATE session_events SET payload_json='{'")
    assert [t.idx for t in store.list_turns("aaaaaaaaaaaa")] == [1]
    assert store.list_critiques("aaaaaaaaaaaa") == []
    assert store.events_after("aaaaaaaaaaaa") == []
    with pytest.raises(ValueError):
        store.get_turn("aaaaaaaaaaaa-t0")
    with pytest.raises(ValueError):
        store.get_critique("aaaaaaaaaaaa", "c1")


def test_usage_since_must_be_aware() -> None:
    from aios_daemon.contracts.session import SessionUsage

    with pytest.raises(ValueError):
        SessionUsage(since=datetime(2026, 1, 1), calls=0, tokens_in=0, tokens_out=0)


# --- ADR-012: v3 göçü (chat modu, chat çağrı türü, görevler) ---------------------------------


def _v2_db(path: Path) -> None:
    """Gerçek v2 DB: ilk iki göç + oturum, tur, olay, çağrı, defter revizyonu satırları."""
    from aios_daemon.session import store as store_mod

    migrations: list[str] = store_mod._MIGRATIONS  # pyright: ignore[reportPrivateUsage]
    db = sqlite3.connect(path, isolation_level=None)
    for i, sql in enumerate(migrations[:2], start=1):
        db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")
    ts = "2026-01-01T00:00:00+00:00"
    db.execute(
        "INSERT INTO sessions (session_id, mode, title, project_id, active_provider, "
        "active_model, ask_tools, ledger_json, ledger_rev, promoted_run_id, status, created_at, "
        "updated_at, promoted_project_id) VALUES "
        "('dddddddddddd','ask','eski','p1','claude_cli','opus',0,NULL,0,NULL,'archived',?,?,'p9')",
        (ts, ts),
    )
    db.execute(
        "INSERT INTO session_turns (turn_id, session_id, idx, role, content, status, created_at) "
        "VALUES ('t0','dddddddddddd',0,'user','merhaba','complete',?)",
        (ts,),
    )
    db.execute(
        "INSERT INTO session_events VALUES ('dddddddddddd',1,'session.turn_started','{}',?)", (ts,)
    )
    db.execute(
        "INSERT INTO session_calls VALUES "
        "('c1','dddddddddddd','t0','ask','claude_cli','opus',5,6,NULL,10,'none',?)",
        (ts,),
    )
    db.execute(
        "INSERT INTO ledger_revisions VALUES ('dddddddddddd',1,?,'llm',?)",
        (_ledger(1).model_dump_json(), ts),
    )
    db.close()


def test_migration_v2_to_v3_keeps_all_rows_and_cascade(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    _v2_db(path)
    with SessionStore(path) as s:
        assert s.schema_version == 5
        assert "session_tasks" in s.table_names()
        got = s.get_session("dddddddddddd")
        assert got is not None
        assert (got.mode, got.title, got.project_id, got.ask_tools, got.status) == (
            "ask",
            "eski",
            "p1",
            False,
            "archived",
        )
        assert got.promoted_project_id == "p9" and got.task_run_ids == []
        assert [t.content for t in s.list_turns("dddddddddddd")] == ["merhaba"]
        assert s.last_seq("dddddddddddd") == 1
        assert s.usage(T0 - timedelta(days=400)).calls == 1
        assert s.list_ledger_revisions("dddddddddddd")[0][0] == 1
        # foreign_keys yeniden açık: CASCADE hâlâ çalışır, çocuk tablolar yeni sessions'a bağlı
        assert s._db.execute("PRAGMA foreign_keys").fetchone()[0] == 1  # pyright: ignore
        s.create_session(_session("eeeeeeeeeeee", mode="chat"))
        s.record_call(
            SessionCall(
                call_id="c2",
                session_id="eeeeeeeeeeee",
                kind="chat",
                provider="claude_cli",
                model_name="sonnet",
                created_at=T0,
            )
        )
        assert s.delete_session("dddddddddddd")
        assert s.list_turns("dddddddddddd") == [] and s.last_seq("dddddddddddd") == 0
        with pytest.raises(KeyError):
            s.add_turn(_turn("dddddddddddd", 5))
    with SessionStore(path) as s2:  # yeniden açılış: göç tekrarlanmaz
        assert s2.schema_version == 5
        chat = s2.get_session("eeeeeeeeeeee")
        assert chat is not None and chat.mode == "chat"


def test_migration_v3_to_v4_model_source_defaults_config(tmp_path: Path) -> None:
    """P1-F F3: v3 satırları ``model_source="config"`` ile taşınır; alan yazılır/güncellenir."""
    from aios_daemon.session import store as store_mod

    path = tmp_path / "sessions.db"
    migrations: list[str] = store_mod._MIGRATIONS  # pyright: ignore[reportPrivateUsage]
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA foreign_keys=OFF")
    for i, sql in enumerate(migrations[:3], start=1):
        db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")
    ts = "2026-01-01T00:00:00+00:00"
    db.execute(
        "INSERT INTO sessions (session_id, mode, title, project_id, active_provider, "
        "active_model, ask_tools, ledger_rev, status, created_at, updated_at) VALUES "
        "('ffffffffffff','chat','v3',NULL,'ollama','llama3:8b',1,0,'active',?,?)",
        (ts, ts),
    )
    db.close()
    with SessionStore(path) as s:
        assert s.schema_version == 5
        got = s.get_session("ffffffffffff")
        assert got is not None and got.model_source == "config"
        s.create_session(_session("eeeeeeeeeeee", mode="chat", model_source="discovered"))
        new = s.get_session("eeeeeeeeeeee")
        assert new is not None and new.model_source == "discovered"
        assert s.update_session("eeeeeeeeeeee", T0, active_model="m", model_source="config")
        again = s.get_session("eeeeeeeeeeee")
        assert again is not None and again.model_source == "config"
        with pytest.raises(sqlite3.IntegrityError):
            s.update_session("eeeeeeeeeeee", T0, model_source="bogus")


def test_tasks_crud_and_mark_started(store: SessionStore) -> None:
    from aios_daemon.contracts.session import SessionTask

    store.create_session(_session(mode="chat", project_id="p1"))
    task = SessionTask(
        proposal_id="prop1",
        session_id="aaaaaaaaaaaa",
        turn_id="t1",
        source="model",
        title="Başlık",
        request="yap",
        created_at=T0,
    )
    store.add_task(task)
    assert store.get_task("aaaaaaaaaaaa", "prop1") == task
    assert store.task_for_turn("aaaaaaaaaaaa", "t1", "model") == task
    assert store.task_for_turn("aaaaaaaaaaaa", "t1", "manual") is None
    store.mark_task_started("aaaaaaaaaaaa", "prop1", "run-1", T0 + timedelta(minutes=1))
    got = store.get_task("aaaaaaaaaaaa", "prop1")
    assert got is not None and got.run_id == "run-1" and got.started_at is not None
    sess = store.get_session("aaaaaaaaaaaa")
    assert sess is not None and sess.task_run_ids == ["run-1"]
    with pytest.raises(ValueError, match="already started"):
        store.mark_task_started("aaaaaaaaaaaa", "prop1", "run-2", T0)
    with pytest.raises(KeyError):
        store.mark_task_started("aaaaaaaaaaaa", "yok", "run-3", T0)
    with pytest.raises(KeyError):
        store.add_task(task.model_copy(update={"proposal_id": "p2", "session_id": "bbbbbbbbbbbb"}))
    assert [t.proposal_id for t in store.list_tasks("aaaaaaaaaaaa")] == ["prop1"]
    store.delete_session("aaaaaaaaaaaa")
    assert store.list_tasks("aaaaaaaaaaaa") == []


def test_migration_failure_rolls_back_and_restores_fk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.session import store as store_mod

    path = tmp_path / "sessions.db"
    _v2_db(path)
    migrations: list[str] = list(store_mod._MIGRATIONS)  # pyright: ignore[reportPrivateUsage]
    migrations[2] = migrations[2] + "\nSELECT * FROM yok_tablo;"
    monkeypatch.setattr(store_mod, "_MIGRATIONS", migrations)
    with pytest.raises(sqlite3.OperationalError):
        SessionStore(path)
    monkeypatch.undo()
    with SessionStore(path) as s:  # eski sürümden temiz yeniden göç
        assert s.schema_version == 5
        assert s.get_session("dddddddddddd") is not None
