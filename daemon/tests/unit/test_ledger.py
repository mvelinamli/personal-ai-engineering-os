from aios_daemon.contracts.config import SessionLimits
from aios_daemon.session.ledger import (
    check_ledger_update,
    decisions_diff,
    dropped_decisions,
    empty_ledger,
    next_revision,
    render_ledger,
    revert_to,
    should_compress,
    similar,
)

from ._session_helpers import NOW, convo, ledger, turn

L = SessionLimits()


def test_similar_normalizes_case_and_punctuation() -> None:
    assert similar("Veritabanı SQLite olacak.", "veritabanı sqlite olacak")
    assert similar("API REST olsun", "API REST olsun ve JSON dönsün")  # içerme
    assert not similar("Postgres kullan", "Arayüz React olacak")


def test_trigger_every_4_user_turns() -> None:
    assert not should_compress(convo(3), None, L)
    assert should_compress(convo(4), None, L)  # DoD 4: 4. kullanıcı turu
    # defter ilk 8 turu (idx 0..7) kapsıyorsa 8. kullanıcı turunda yeniden tetiklenir
    led = ledger(["x"], based_on=7)
    assert not should_compress(convo(7), led, L)
    assert should_compress(convo(8), led, L)


def test_trigger_ignores_incomplete_and_critique_and_window_mode() -> None:
    turns = [*convo(3), turn(6, "user", "yarım", "streaming"), turn(7, "critique")]
    assert not should_compress(turns, None, L)
    assert not should_compress(convo(10), None, SessionLimits(ledger_mode="window"))


def test_trigger_on_family_change_needs_uncovered_turns() -> None:
    assert should_compress(convo(1), None, L, family_changed=True)
    assert not should_compress([], None, L, family_changed=True)
    assert not should_compress(convo(1), ledger(["x"], based_on=1), L, family_changed=True)


def test_dropped_decisions_detects_silent_removal() -> None:
    prev = ledger(["Veritabanı SQLite", "Arayüz React", "Kimlik doğrulama JWT"])
    new = ledger(["Veritabanı SQLite"], rejected=["Arayüz React olmasın, Vue"])
    # React reddedilenlere taşındı → düşmüş sayılmaz; JWT kayıp
    assert dropped_decisions(prev, new) == ["Kimlik doğrulama JWT"]
    assert dropped_decisions(None, new) == []


def test_delete_guard_threshold_and_justification() -> None:
    prev = ledger(["alfa karar", "beta karar", "gamma karar"])
    one_lost = ledger(["alfa karar", "beta karar"])
    two_lost = ledger(["alfa karar"])
    assert check_ledger_update(prev, one_lost, 1).accepted  # eşik 1: izinli
    rej = check_ledger_update(prev, two_lost, 1)
    assert not rej.accepted and len(rej.dropped) == 2 and "sessizce" in rej.reason
    # gerekçeli düşüş: revised_decisions payı
    justified = ledger(["alfa karar"], revised=["beta ve gamma birleştirildi"])
    assert check_ledger_update(prev, justified, 1).accepted
    assert not check_ledger_update(prev, two_lost, 0).accepted


def test_next_revision_stamps() -> None:
    prev = ledger(["a"], revision=3)
    new = ledger(["a", "b"], revision=99, based_on=99)
    sealed = next_revision(prev, new, based_on_turn_idx=7, now=NOW)
    assert (sealed.revision, sealed.based_on_turn_idx) == (4, 7)
    assert next_revision(None, new, based_on_turn_idx=1, now=NOW).revision == 1
    assert empty_ledger(NOW).revision == 0


def test_revert_creates_new_higher_revision_with_old_content() -> None:
    old = ledger(["eski karar"], revision=2, based_on=3)
    cur = ledger(["bozuk"], revision=5, based_on=11)
    back = revert_to(cur, old, NOW)
    assert back.revision == 6 and back.decided_items == ["eski karar"]
    assert back.based_on_turn_idx == 3  # sonraki turlar yeniden sıkıştırılır
    d = decisions_diff(cur, back)
    assert d.added == ["eski karar"] and d.removed == ["bozuk"]


def test_render_ledger_deterministic() -> None:
    led = ledger(["k1"], rejected=["r1"], spec="# Spec")
    out = render_ledger(led)
    assert out == render_ledger(led)
    assert "- k1" in out and "- r1" in out and "# Spec" in out and "revizyon 1" in out
    assert "Gerekçeli" not in out
