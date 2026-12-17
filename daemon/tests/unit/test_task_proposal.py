"""ADR-012 D4: ``aios-task`` bloğu ayrıştırma ve elle görev metni (saf, deterministik)."""

from aios_daemon.contracts.session import TASK_REQUEST_MAX_CHARS
from aios_daemon.session.task_proposal import (
    SPEC_HEADER,
    manual_task_request,
    parse_task_block,
    title_from_text,
)


def _block(body: str, fence: str = "```") -> str:
    return f"Önce açıklama.\n\n{fence}aios-task\n{body}\n{fence}\n"


def test_parses_title_and_request() -> None:
    p = parse_task_block(_block("Giriş formuna doğrulama ekle\nsrc/form.py: e-posta kontrolü"))
    assert p is not None
    assert p.title == "Giriş formuna doğrulama ekle"
    assert p.request == "src/form.py: e-posta kontrolü"


def test_heading_markers_stripped_and_blank_lines_skipped() -> None:
    p = parse_task_block(_block("\n\n# Başlık: Önbellek\n\nAyrıntı satırı\n"))
    assert p is not None and p.title == "Başlık: Önbellek" and p.request == "Ayrıntı satırı"
    p2 = parse_task_block(_block("## Önbellek ekle\nayrıntı"))
    assert p2 is not None and p2.title == "Önbellek ekle"
    p3 = parse_task_block(_block("title: X yap\nayrıntı"))
    assert p3 is not None and p3.title == "X yap"


def test_last_block_wins_and_longer_fence_ok() -> None:
    text = _block("Bir\nilk") + _block("İki\nikinci", fence="````")
    p = parse_task_block(text)
    assert p is not None and (p.title, p.request) == ("İki", "ikinci")


def test_inner_shorter_fence_does_not_close_longer_fence() -> None:
    text = "````aios-task\nBaşlık\nkod:\n```py\nx = 1\n```\nbitti\n````\n"
    p = parse_task_block(text)
    assert p is not None
    assert "```py" in p.request and p.request.endswith("bitti")


def test_invalid_blocks_give_no_proposal() -> None:
    cases = [
        "blok yok",
        "```aios-task\nBaşlık\nkapanmadı",  # kapanmamış
        _block(""),  # boş
        _block("Yalnız başlık"),  # tanım yok
        _block("Başlık\n" + "x" * (TASK_REQUEST_MAX_CHARS + 1)),  # sınır aşımı
        "```python\nBaşlık\nkod\n```",  # başka dil
        "``aios-task\nBaşlık\nx\n``",  # 2 backtick çit değil
    ]
    for text in cases:
        assert parse_task_block(text) is None, text[:40]


def test_case_insensitive_lang_and_deterministic() -> None:
    text = _block("A\nB").replace("aios-task", "AIOS-Task")
    assert parse_task_block(text) == parse_task_block(text) is not None


def test_title_clamped() -> None:
    p = parse_task_block(_block("T" * 500 + "\nistek"))
    assert p is not None and len(p.title) == 200


def test_manual_request_appends_spec_within_limit() -> None:
    assert manual_task_request("  yap  ") == "yap"
    out = manual_task_request("yap", "# Spec\nSQLite")
    assert out == "yap" + SPEC_HEADER + "# Spec\nSQLite"
    big = manual_task_request("m" * 19_990, "s" * 5000)
    assert len(big) <= TASK_REQUEST_MAX_CHARS and big.startswith("m" * 19_990)
    huge = manual_task_request("m" * 30_000, "spec")
    assert len(huge) == TASK_REQUEST_MAX_CHARS and SPEC_HEADER not in huge


def test_title_from_text() -> None:
    assert title_from_text("\n\n# Başlık\nikinci") == "Başlık"
    assert title_from_text("   ") == "Task"
    assert len(title_from_text("x" * 500)) == 120
