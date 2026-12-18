from pathlib import Path

import pytest

from aios_daemon.api.errors import mask_paths


def test_mask_paths() -> None:
    assert mask_paths("/Users/x/.aios/routing_policy.yaml: boş") == "…/routing_policy.yaml: boş"
    assert mask_paths("a (/tmp/a/b.yaml) ve /var/c/d") == "a (…/b.yaml) ve …/d"
    assert mask_paths("oran 1/2 ve lab_experiments/x") == "oran 1/2 ve lab_experiments/x"


def test_api_routes_are_not_masked() -> None:
    assert (
        mask_paths("POST /api/lab/policy/apply başarısız") == "POST /api/lab/policy/apply başarısız"
    )
    assert mask_paths("/api/lab/stats ve /tmp/a/b.yaml") == "/api/lab/stats ve …/b.yaml"
    assert mask_paths("/apix/a/b") == "…/b"  # yalnız tam `/api/` kökü rota sayılır


def test_home_with_spaces_does_not_leak_user_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path("/Users/Ayşe Yılmaz"))
    out = mask_paths("okunamadı: /Users/Ayşe Yılmaz/.aios/routing_policy.yaml (geçersiz)")
    assert "Ayşe" not in out and "Yılmaz" not in out
    assert out == "okunamadı: …/routing_policy.yaml (geçersiz)"
    assert "Yılmaz" not in mask_paths("file:///Users/Ayşe Yılmaz/x.yaml")


def test_file_urls_are_masked() -> None:
    assert mask_paths("bkz file:///Users/x/.aios/p.yaml.") == "bkz …/p.yaml."
    assert mask_paths("file://localhost/tmp/a/b.txt ve 1/2") == "…/b.txt ve 1/2"


def test_home_replacement_respects_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path("/home/u"))
    out = mask_paths("a /home/user2/a/b ve /home/u/.aios/p.yaml ve /home/u")
    assert "user2" not in out  # bozulmaz ve sızmaz: genel yol kuralı maskeler
    assert out == "a …/b ve …/p.yaml ve ~"


def test_single_level_home_path_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path("/home/u"))
    assert mask_paths("okunamadı: /home/u/p.yaml.") == "okunamadı: …/p.yaml."
    assert mask_paths("~/p.yaml: boş") == "…/p.yaml: boş"
    assert mask_paths("oran ~ ve 1/2") == "oran ~ ve 1/2"


@pytest.mark.parametrize("exc", [RuntimeError("no home"), KeyError("HOME")])
def test_home_lookup_failure_skips_home_mask(
    monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    def boom() -> Path:
        raise exc

    monkeypatch.setattr(Path, "home", boom)
    assert mask_paths("/Users/x/.aios/p.yaml: boş") == "…/p.yaml: boş"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (r"bad C:\Users\x\.aios\r.yaml: line 1", "bad …/r.yaml: line 1"),
        ("C:/Users/x/a.yaml!", "…/a.yaml!"),
        (r"\\srv\share\f.txt end", "…/f.txt end"),
        (r"~\.aios\p.yaml", "…/p.yaml"),
    ],
)
def test_windows_paths_masked(raw: str, expected: str) -> None:
    assert mask_paths(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (r"\\?\C:\Users\x\f.py boş", "…/f.py boş"),
        (r"\\.\C:\Users\x\f.py boş", "…/f.py boş"),
        (r"\\?\UNC\srv\sh\f.txt end", "…/f.txt end"),
        (r"C:\\Users\\x\\f.py", "…/f.py"),  # JSON/repr kaçışlı
        (r"\\srv\sh\f.txt", "…/f.txt"),  # UNC: sunucu + paylaşım
    ],
)
def test_windows_prefix_and_escaped_paths(raw: str, expected: str) -> None:
    out = mask_paths(raw)
    assert out == expected
    assert "Users" not in out and "srv" not in out


@pytest.mark.parametrize(
    "raw", ["go to ~/ now", "see a:/b", r"pattern \d+ bad", r"tek \\sunucu yalnız", "C:\\ kök"]
)
def test_not_over_masked(raw: str) -> None:
    assert mask_paths(raw) == raw


@pytest.mark.parametrize(
    "raw",
    [
        "\\" * 50000,
        "a\\" * 50000,
        "C:" + "\\a" * 50000,
        "\\\\?\\" * 20000,
        "C:\\" * 30000,
        "~/" * 40000,
        "\\\\a" * 30000,
    ],
)
def test_windows_regex_is_linear(raw: str) -> None:
    import time

    start = time.perf_counter()
    mask_paths(raw)
    assert time.perf_counter() - start < 1.0


def test_quoted_windows_paths_with_spaces_do_not_leak_tail() -> None:
    assert mask_paths(r"'C:\a b\c.txt' yok") == "'…/c.txt' yok"
    assert mask_paths(r'"C:\Users\x\My Docs\f.py" hata') == '"…/f.py" hata'
    assert mask_paths(r"'\\?\C:\Program Files\app\x y.log'") == "'…/x y.log'"
    assert mask_paths(r"'\\srv\share\a b\c d.txt'") == "'…/c d.txt'"
    out = mask_paths(r"okunamadı: C:\Users\x\My Docs\f.py ve 'D:\p q\r.txt'")
    assert out.endswith("'…/r.txt'")


def test_unterminated_quoted_windows_path_is_linear() -> None:
    import time

    t = time.perf_counter()
    mask_paths("'C:\\" + "a b\\" * 20000)
    assert time.perf_counter() - t < 2.0


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (r"open 'C:\Users\O'Brien\f.py' failed", "open '…/f.py' failed"),
        (r'"C:\Users\O\'Brien\f.py"', '"…/f.py"'),
        (r'x "C:\Users\O\'Brien\f.py" y', 'x "…/f.py" y'),
        (r"'C:\a b\c.txt' ve 'D:\p q\r.txt'", "'…/c.txt' ve '…/r.txt'"),
    ],
)
def test_apostrophe_inside_quoted_windows_path(raw: str, expected: str) -> None:
    assert mask_paths(raw) == expected


@pytest.mark.parametrize("raw", ["'C:'", '"a:b c"', "'10:30 x\\y'", "'C:' ve 'x'"])
def test_quoted_non_paths_not_over_masked(raw: str) -> None:
    assert mask_paths(raw) == raw


@pytest.mark.parametrize(
    "raw",
    [
        "'C:\\" * 30000,
        '"C:\\' * 30000,
        "'C:\\a'b" * 15000,
        "'C:\\" + "a'b" * 30000,
        "'\\\\" + "'" * 100_000,
        '"C:\\' + "'" * 100_000,
        "'C:\\" + "a b'" * 25000,
    ],
)
def test_quoted_windows_regex_pathological_is_fast(raw: str) -> None:
    import time

    start = time.perf_counter()
    mask_paths(raw)
    assert time.perf_counter() - start < 1.0  # felaket geri izleme saniyeler/dakikalar sürerdi
