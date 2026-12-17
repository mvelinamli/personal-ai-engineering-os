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


# --- P1-F F1: iç içe kod çitleri ---------------------------------------------------------


def test_three_backtick_outer_tracks_inner_info_fence() -> None:
    text = (
        "Açıklama.\n\n```aios-task\nBaşlık\nAmaç: f ekle\n```python\ndef f(): pass\n```\n"
        "Kabul ölçütleri: test geçer\n```\n"
    )
    p = parse_task_block(text)
    assert p is not None and p.title == "Başlık"
    assert p.request == "Amaç: f ekle\n```python\ndef f(): pass\n```\nKabul ölçütleri: test geçer"


def test_four_backtick_outer_with_inner_plain_and_info_blocks() -> None:
    text = (
        "````aios-task\nBaşlık\nAmaç\n```\nçıplak kod\n```\n```ts\nconst x = 1\n```\n"
        "Kabul: bitti\n````\nsonrası\n"
    )
    p = parse_task_block(text)
    assert p is not None
    assert p.request.startswith("Amaç\n```\nçıplak kod\n```") and p.request.endswith("Kabul: bitti")


def test_unbalanced_inner_fence_gives_no_proposal() -> None:
    cases = [
        # iç blok kapanır ama dış blok kapanmaz
        "```aios-task\nBaşlık\nAmaç\n```python\ndef f(): pass\n```\nKabul\n",
        # iç blok hiç kapanmaz (son çit iç bloğu kapatır, dış açık kalır)
        "```aios-task\nBaşlık\nAmaç\n```python\ndef f(): pass\n```\n",
        # 4'lü dış çit 3'lü çitle kapanmaz
        "````aios-task\nBaşlık\nAmaç\n```\n",
        # önceki geçerli blok olsa da sonraki bozuk blok → öneri yok
        "```aios-task\nA\nB\n```\n```aios-task\nC\n```py\nx\n```\n",
    ]
    for text in cases:
        assert parse_task_block(text) is None, text[:50]


def test_parser_is_linear_on_pathological_input() -> None:
    text = "```aios-task\nBaşlık\n" + ("`" * 5000 + " a\n") * 200 + "x" * 1000
    assert parse_task_block(text) is None
