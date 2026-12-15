"""Faz 7.5 B0 sözleşmeleri (ADR-008): oturum, defter, eleştiri, olay zarfı, Promote, limitler."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from aios_daemon.contracts.config import AppConfig, DaemonSettings, RoutingPolicy, SessionLimits
from aios_daemon.contracts.session import (
    LEDGER_ITEM_MAX_CHARS,
    LEDGER_LIST_MAX,
    LEDGER_SPEC_MAX_CHARS,
    PERSISTENT_EVENT_TYPES,
    PROMOTE_REQUEST_MAX_CHARS,
    SECRET_FILE_GLOBS,
    SUMMARY_MAX_CHARS,
    CritiqueCard,
    DecisionLedger,
    PromotePlan,
    PromotePrepareRequest,
    Session,
    SessionEvent,
    clamp_text,
    secret_read_deny_rules,
)

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def _session(**kw: Any) -> Session:
    base: dict[str, Any] = {
        "session_id": "0123456789ab",
        "mode": "design",
        "active_provider": "claude_cli",
        "active_model": "sonnet",
        "created_at": NOW,
        "updated_at": NOW,
    }
    return Session.model_validate({**base, **kw})


def test_session_defaults_and_id_shape() -> None:
    s = _session()
    assert s.status == "active" and s.ask_tools is True and s.project_id is None
    for bad in ("short", "0123456789AB", "../../etc/pa", "0123456789abc"):
        with pytest.raises(ValidationError):
            _session(session_id=bad)


def test_ask_requires_registered_project_design_does_not() -> None:
    with pytest.raises(ValidationError, match="project_id"):
        _session(mode="ask")
    assert _session(mode="ask", project_id="p1").project_id == "p1"
    assert _session(mode="design", project_id=None).mode == "design"


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError):
        _session(created_at=datetime(2026, 1, 1))


def test_ledger_bounds_reject_but_clamped_truncates() -> None:
    too_long = "x" * (LEDGER_ITEM_MAX_CHARS + 50)
    with pytest.raises(ValidationError):
        DecisionLedger(updated_at=NOW, decided_items=[too_long])
    with pytest.raises(ValidationError):
        DecisionLedger(updated_at=NOW, open_questions=["a"] * (LEDGER_LIST_MAX + 1))
    ledger = DecisionLedger.clamped(
        {
            "updated_at": NOW,
            "decided_items": [too_long, 7, "ok"],
            "open_questions": ["q"] * (LEDGER_LIST_MAX + 5),
            "active_spec_markdown": "s" * (LEDGER_SPEC_MAX_CHARS + 10),
        }
    )
    assert [len(x) for x in ledger.decided_items] == [LEDGER_ITEM_MAX_CHARS, 2]
    assert len(ledger.open_questions) == LEDGER_LIST_MAX
    assert len(ledger.active_spec_markdown) == LEDGER_SPEC_MAX_CHARS


def test_ledger_spec_limit_below_request_limit() -> None:
    assert LEDGER_SPEC_MAX_CHARS < PROMOTE_REQUEST_MAX_CHARS


def test_critique_card_clamps_summary_and_findings() -> None:
    card = CritiqueCard.clamped(
        {
            "critique_id": "c1",
            "session_id": "0123456789ab",
            "based_on_ledger_rev": 2,
            "critic_provider": "google_cli",
            "critic_model_name": "pro",
            "critic_model_family": "google",
            "summary": "s" * 5000,
            "findings": [{"severity": "critical", "title": "t" * 900, "detail": "d" * 9000}],
            "created_at": NOW,
        }
    )
    assert len(card.summary) == SUMMARY_MAX_CHARS
    assert len(card.findings[0].title) == 200 and len(card.findings[0].detail) == 2000
    with pytest.raises(ValidationError):  # aile literal'i serbest metin değil
        CritiqueCard.clamped(
            {
                "critique_id": "c1",
                "session_id": "0123456789ab",
                "based_on_ledger_rev": 0,
                "critic_provider": "x",
                "critic_model_name": "y",
                "critic_model_family": "martian",
                "summary": "",
                "created_at": NOW,
            }
        )


def test_clamp_text() -> None:
    assert clamp_text("abc", 3) == "abc"
    assert clamp_text("abcd", 3) == "ab…"


def test_event_seq_must_match_persistence() -> None:
    SessionEvent(session_id="s", seq=None, type="session.message_delta", ts=NOW)
    SessionEvent(session_id="s", seq=1, type="session.turn_completed", ts=NOW)
    with pytest.raises(ValidationError):
        SessionEvent(session_id="s", seq=3, type="session.message_delta", ts=NOW)
    with pytest.raises(ValidationError):
        SessionEvent(session_id="s", seq=None, type="session.turn_started", ts=NOW)
    assert "session.message_delta" not in PERSISTENT_EVENT_TYPES


@pytest.mark.parametrize("name", ["spec.md", "tasarim-v1.md", "A_b.c.md"])
def test_spec_filename_accepts(name: str) -> None:
    assert PromotePrepareRequest(target_project_path="/x", spec_filename=name)


@pytest.mark.parametrize(
    "name", ["spec.txt", "a/b.md", "../x.md", ".hidden.md", "a..b.md", "boşluk var.md", "spec.md\n"]
)
def test_spec_filename_rejects(name: str) -> None:
    with pytest.raises(ValidationError):
        PromotePrepareRequest(target_project_path="/x", spec_filename=name)


def test_promote_plan_request_chars_capped() -> None:
    base: dict[str, Any] = {
        "plan_id": "p",
        "target_path": "/t",
        "spec_path": ".aios/specs/a.md",
        "will_init_git": False,
        "will_register_project": False,
        "will_write_project_yaml": False,
        "spec_chars": 10,
        "spec_truncated": False,
    }
    PromotePlan(**base, request_chars=PROMOTE_REQUEST_MAX_CHARS)
    with pytest.raises(ValidationError):
        PromotePlan(**base, request_chars=PROMOTE_REQUEST_MAX_CHARS + 1)


def test_secret_deny_rules_cover_listed_patterns() -> None:
    rules = secret_read_deny_rules()
    assert len(rules) == len(SECRET_FILE_GLOBS)
    assert "Read(**/.env*)" in rules and "Read(**/*.pem)" in rules
    assert "Read(**/id_rsa*)" in rules and "Read(**/credentials*)" in rules
    assert all(r.startswith("Read(**/") and r.endswith(")") for r in rules)


def test_session_limits_defaults_match_adr() -> None:
    lim = SessionLimits()
    assert lim.ledger_every_n_turns == 4 and lim.raw_tail_turns == 3
    assert lim.fallback_window_turns == 6 and lim.ledger_mode == "llm"
    assert lim.ask_tools_default is True and lim.max_concurrent_turns == 2


def test_session_limits_window_must_cover_tail() -> None:
    with pytest.raises(ValidationError, match="fallback_window_turns"):
        SessionLimits(raw_tail_turns=5, fallback_window_turns=4)


def test_old_policy_without_sessions_section_stays_valid() -> None:
    policy = RoutingPolicy.model_validate(
        {
            "policy_revision": "r1",
            "profiles": {},
            "routing_rules": {"by_category": {}},
        }
    )
    assert policy.sessions == SessionLimits()


def test_daemon_settings_paths() -> None:
    d = DaemonSettings()
    assert d.sessions_db_path == "~/.aios/sessions.db"
    assert d.drafts_dir == "~/.aios/drafts"
    assert AppConfig(providers={}).daemon.sessions_db_path == d.sessions_db_path
