"""ASK ipuçları (ADR-008 D6 madde 3): sorudan ``context_files`` adayları; 0 token, saf.

Saf modül: yalnız ``re``/``typing``/``collections``/``dataclasses``; I/O, saat, rastgelelik,
LLM yok. Dosya listesi ve imza adları çağıran tarafından verilir (``ask_runner``).
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

DEFAULT_MAX_HINT_FILES = 8
DEFAULT_MAX_PRIOR_FILES = 4

ASK_SYSTEM_PROMPT = (
    "Bir yazılım deposu hakkındaki soruyu yanıtlıyorsun. Yalnız sana verilen bağlama ve gerekirse "
    "salt okunur okuma araçlarına dayan. Dosya değişikliği önerme ya da uygulama; "
    "komut çalıştırma. "
    ".env, anahtar, sertifika ve kimlik bilgisi dosyalarına bakma. Yanıtı Markdown olarak yaz."
)

_PATH_TOKEN = re.compile(r"[A-Za-z0-9_.\-/]*[A-Za-z0-9_\-]\.[A-Za-z0-9]{1,8}\b|[\w.\-]+/[\w.\-/]+")
_CAMEL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b")
_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_BACKTICK = re.compile(r"`([^`\n]{1,120})`")


@dataclass(frozen=True)
class QuestionHints:
    paths: tuple[str, ...]  # yol ya da dosya adı adayları
    symbols: tuple[str, ...]  # CamelCase / snake_case / `kod` adayları


def extract_candidates(question: str) -> QuestionHints:
    """Sorudaki yol/dosya adı ve sembol adayları (sıra korunur, tekrarsız)."""
    paths: dict[str, None] = {}
    for m in _PATH_TOKEN.finditer(question):
        tok = m.group(0).removeprefix("./").rstrip(".,;:)")
        if tok:
            paths[tok] = None
    symbols: dict[str, None] = {}
    for rx in (_CAMEL, _SNAKE):
        for m in rx.finditer(question):
            symbols[m.group(0)] = None
    for m in _BACKTICK.finditer(question):
        inner = m.group(1).strip()
        if inner and " " not in inner:
            symbols[inner] = None
    return QuestionHints(paths=tuple(paths), symbols=tuple(symbols))


def _stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0] if "." in base[1:] else base


def select_context_files(
    question: str,
    files: Sequence[str],
    symbols_by_file: Mapping[str, Sequence[str]],
    *,
    prior_referenced: Iterable[str] = (),
    fallback_file: str | None = None,
    max_files: int = DEFAULT_MAX_HINT_FILES,
    max_prior: int = DEFAULT_MAX_PRIOR_FILES,
) -> list[str]:
    """``files`` (zaten süzülmüş) içinden ipucu dosyaları; çıktı ``files`` alt kümesidir.

    Puan: yol/dosya adı eşleşmesi 3, sembol adı ya da dosya gövde adı eşleşmesi 2. Eşleşme yoksa
    ``fallback_file`` (``.aios/context.md``) varsa o. Önceki turlardan en çok ``max_prior`` dosya
    sona eklenir."""
    hints = extract_candidates(question)
    fileset = set(files)
    score: dict[str, int] = {}
    lowered_paths = [p.casefold() for p in hints.paths]
    symset = set(hints.symbols)
    symlow = {s.casefold() for s in hints.symbols}
    for f in files:
        fl = f.casefold()
        s = 0
        for tok in lowered_paths:
            if fl == tok or fl.endswith("/" + tok):
                s = max(s, 3)
        if _stem(f).casefold() in symlow:
            s = max(s, 2)
        if symset.intersection(symbols_by_file.get(f, ())):
            s = max(s, 2)
        if s:
            score[f] = s
    ranked = sorted(score, key=lambda p: (-score[p], p))[: max(max_files, 0)]
    if not ranked and fallback_file is not None and fallback_file in fileset:
        ranked = [fallback_file]
    for p in list(prior_referenced)[: max(max_prior, 0)]:
        if p in fileset and p not in ranked:
            ranked.append(p)
    return ranked


def _glob_regex(pattern: str) -> re.Pattern[str]:
    pat = pattern.replace("\\", "/").strip()
    anchored = "/" in pat.rstrip("/")
    pat = pat.lstrip("/")
    dir_only = pat.endswith("/")
    pat = pat.rstrip("/")
    out: list[str] = []
    i = 0
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    body = "".join(out)
    prefix = "" if anchored else "(?:.*/)?"
    tail = "/.*" if dir_only else "(?:/.*)?"
    return re.compile(prefix + body + tail, re.IGNORECASE)


def matches_protected(path: str, patterns: Iterable[str]) -> bool:
    """Korumalı yol deseni eşleşmesi (büyük/küçük harf duyarsız, gitignore tarzı; saf).
    Sınırsız desen (``/`` içermeyen) her derinlikte ad/dizine uyar; dizin eşleşirse içeriği de."""
    p = path.replace("\\", "/").lstrip("/")
    return any(_glob_regex(g).fullmatch(p) is not None for g in patterns if g.strip())


def filter_protected(files: Iterable[str], patterns: Sequence[str]) -> list[str]:
    return [f for f in files if not matches_protected(f, patterns)]


def compose_prompt(
    question: str,
    rendered_slice: str,
    history: Sequence[tuple[str, str]] = (),
    *,
    history_chars: int = 12_000,
) -> str:
    """Kullanıcı istemi: AST dilimi + (en yeni sona sığan) önceki turlar + soru."""
    kept: list[str] = []
    used = 0
    for role, content in reversed(history):
        chunk = f"[{role}]\n{content}\n"
        if used + len(chunk) > history_chars:
            break
        kept.append(chunk)
        used += len(chunk)
    kept.reverse()
    parts: list[str] = []
    if rendered_slice.strip():
        parts.append("## Depo bağlamı\n" + rendered_slice.rstrip())
    if kept:
        parts.append("## Önceki konuşma\n" + "".join(kept).rstrip())
    parts.append("## Soru\n" + question)
    return "\n\n".join(parts)
