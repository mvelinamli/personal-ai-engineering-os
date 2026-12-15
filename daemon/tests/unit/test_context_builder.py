from aios_daemon.contracts.config import SessionLimits
from aios_daemon.session.context_builder import build_design_prompt

from ._session_helpers import convo, ledger, turn

L = SessionLimits()
SYS = "sistem"


def test_ledger_mode_has_ledger_and_last_3_turns_only() -> None:
    turns = convo(5)  # idx 0..9
    led = ledger(["SQLite kullan"], based_on=9)
    p = build_design_prompt(
        system_prompt=SYS, ledger=led, turns=turns, new_message="yeni soru", limits=L
    )
    assert p.mode == "ledger" and p.turn_idxs == (7, 8, 9)
    assert "SQLite kullan" in p.prompt and "yeni soru" in p.prompt
    assert "soru 0" not in p.prompt and "cevap 1" not in p.prompt  # eski geçmiş yok
    assert p.prompt.index("Karar Defteri") < p.prompt.index("Son turlar")


def test_window_mode_when_no_ledger_or_stale_or_window_setting() -> None:
    turns = convo(6)  # 12 tur
    for kw, ledg in (
        ({}, None),
        ({"ledger_stale": True}, ledger(["x"], based_on=5)),
    ):
        p = build_design_prompt(
            system_prompt=SYS, ledger=ledg, turns=turns, new_message="m", limits=L, **kw
        )
        assert p.mode == "window" and p.turn_idxs == tuple(range(6, 12))
        assert "Karar Defteri" not in p.prompt
    pw = build_design_prompt(
        system_prompt=SYS,
        ledger=ledger(["x"], based_on=11),
        turns=turns,
        new_message="m",
        limits=SessionLimits(ledger_mode="window"),
    )
    assert pw.mode == "window" and len(pw.turn_idxs) == 6


def test_uncovered_turns_extend_tail_capped_by_window() -> None:
    turns = convo(5)  # 0..9; defter yalnız idx<=1'i kapsıyor (sıkıştırma sürüyor)
    p = build_design_prompt(
        system_prompt=SYS, ledger=ledger(["x"], based_on=1), turns=turns, new_message="m", limits=L
    )
    assert p.mode == "ledger" and p.turn_idxs == tuple(range(4, 10))  # 6 ile sınırlı


def test_excludes_critique_failed_and_streaming_turns() -> None:
    turns = [
        turn(0, "user", "a"),
        turn(1, "critique", "ELEŞTİRİ"),
        turn(2, "assistant", "YARIM", "failed"),
        turn(3, "user", "b"),
    ]
    p = build_design_prompt(system_prompt=SYS, ledger=None, turns=turns, new_message="m", limits=L)
    assert p.turn_idxs == (0, 3) and "ELEŞTİRİ" not in p.prompt and "YARIM" not in p.prompt


def test_char_limit_trims_old_turns_never_ledger() -> None:
    limits = SessionLimits(design_prompt_chars=1_000)
    big = [turn(i, "user" if i % 2 == 0 else "assistant", "x" * 300) for i in range(10)]
    led = ledger(["KORUNAN KARAR"], based_on=9)
    p = build_design_prompt(
        system_prompt=SYS, ledger=led, turns=big, new_message="m", limits=limits
    )
    assert p.chars <= 1_000 and p.truncated
    assert "KORUNAN KARAR" in p.prompt
    assert p.turn_idxs == tuple(sorted(p.turn_idxs)) and p.turn_idxs[-1] == 9  # en yeniler kalır
    assert len(p.turn_idxs) < 3


def test_deterministic() -> None:
    kw = dict(
        system_prompt=SYS,
        ledger=ledger(["k"], based_on=9),
        turns=convo(5),
        new_message="m",
        limits=L,
    )
    assert build_design_prompt(**kw) == build_design_prompt(**kw)  # pyright: ignore[reportArgumentType]


def test_zero_tail_turns() -> None:
    limits = SessionLimits(raw_tail_turns=0, fallback_window_turns=1)
    p = build_design_prompt(
        system_prompt=SYS,
        ledger=ledger(["k"], based_on=9),
        turns=convo(5),
        new_message="m",
        limits=limits,
    )
    assert p.turn_idxs == () and "Son turlar" not in p.prompt
