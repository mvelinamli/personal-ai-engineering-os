"""Repo-göreli yol glob eşleştirme (`**` dizin sınırlarını aşar, `*` aşmaz)."""

import posixpath
import re
from collections.abc import Iterable
from functools import lru_cache


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def normalize_pattern(p: str) -> str:
    """Yol/glob'u kanonik repo-göreli biçime getirir; geçersizse ValueError.

    `./` öneki, `//`, `.` ve `..` segmentleri çözülür; sondaki `/` atılır. Boş, mutlak (`/x`) ve
    repo kökünden kaçan (`..`) girdiler reddedilir.
    `*` ve `?` glob olarak korunur; `[` düz metin işlenir (karakter sınıfı desteklenmez).
    """
    if not p or p.startswith("/") or "\\" in p or "\0" in p:
        raise ValueError(f"invalid path/pattern: {p!r}")
    n = posixpath.normpath(p)
    if n in (".", "..") or n.startswith(("../", "/")):
        raise ValueError(f"invalid path/pattern: {p!r}")
    return n


normalize_path = normalize_pattern


def path_matches(path: str, pattern: str, *, case_insensitive: bool = False) -> bool:
    """Geçersiz yol veya desen asla eşleşmez (güvenli taraf: kapsam dışı sayılır).

    `case_insensitive=True` iki tarafı casefold eder (macOS APFS; korumalı/kritik yollar için).
    """
    try:
        np, npat = normalize_path(path), normalize_pattern(pattern)
    except ValueError:
        return False
    if case_insensitive:
        np, npat = np.casefold(), npat.casefold()
    return _compile(npat).match(np) is not None


def matches_any(path: str, patterns: Iterable[str], *, case_insensitive: bool = False) -> bool:
    return any(path_matches(path, p, case_insensitive=case_insensitive) for p in patterns)
