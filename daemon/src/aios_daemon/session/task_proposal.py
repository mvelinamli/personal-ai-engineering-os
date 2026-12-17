"""Sohbetten görev (ADR-012 D4): ``aios-task`` bloğu ayrıştırma ve elle görev metni; 0 token, saf.

Saf ve deterministik modül: I/O, saat, rastgelelik, asyncio yok. Asistan yanıtındaki SON
``aios-task`` çitli blok okunur: ilk boş olmayan satır başlık, kalan satırlar görev tanımıdır.
Protokol dış çit olarak 4 backtick (``TASK_FENCE`` + ``aios-task``) ister; 3 backtick'li dış çit de
kabul edilir ve içindeki bilgi dizgeli kod blokları derinlikle izlenir. Üst düzeydeki sıradan
(``aios-task`` olmayan) çitli kod bloklarının içi atlanır: örnek olarak gösterilen blok öneri
sayılmaz (UI çizicisi ``ui/src/lib/markdown.ts`` ile aynı kural; parite testleri iki tarafta
aynı girdileri kullanır). Blok yoksa, kapanmamışsa (dengelenemiyorsa), başlık ya da tanım boşsa
veya tanım ``TASK_REQUEST_MAX_CHARS``'ı aşarsa öneri YOKTUR (sessizce; LLM'e yeniden sorulmaz).
"""

import re
from dataclasses import dataclass

from aios_daemon.contracts.session import (
    TASK_REQUEST_MAX_CHARS,
    TASK_TITLE_MAX_CHARS,
    clamp_text,
)

TASK_FENCE_LANG = "aios-task"
TASK_FENCE = "````"  # protokolün istediği dış çit (iç ``` kod bloklarını taşıyabilsin)
MANUAL_TITLE_MAX_CHARS = 120
SPEC_HEADER = "\n\n## Tasarım spec'i (Karar Defteri)\n"

# Açılış: satır başında (en çok 3 boşluk) 3+ backtick + dil etiketi ``aios-task`` (büyük/küçük harf
# duyarsız) ve satır sonu. Kapanış (CommonMark): açılış kadar ya da daha uzun backtick dizisi tek
# başına (bilgi dizgesi yok). İç açılış: bilgi dizgeli çit (ör. ```` ```python ````); bilgi dizgesi
# backtick içermez. Sıradan çit (``_FENCE_RE``): 3+ backtick ya da tilde; backtick çitinin bilgi
# dizgesi backtick içeremez (kodla denetlenir). Tüm desenler doğrusal (iç içe niceleyici yok;
# ReDoS yok).
_OPEN_RE = re.compile(r"^ {0,3}(`{3,})[ \t]*aios-task[ \t]*$", re.IGNORECASE)
_CLOSE_RE = re.compile(r"^ {0,3}(`{3,})[ \t]*$")
_INNER_OPEN_RE = re.compile(r"^ {0,3}(`{3,})[ \t]*[^`\s][^`]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$", re.DOTALL)
_ANY_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_HEADING_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s*|(?:başlık|title)\s*:\s*)", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedTask:
    title: str
    request: str


def _plain_fence(line: str) -> tuple[str, int] | None:
    """Sıradan çit açılışı → (karakter, uzunluk); değilse ``None``."""
    m = _FENCE_RE.match(line)
    if m is None:
        return None
    run = m.group(1)
    if run[0] == "`" and "`" in m.group(2):
        return None
    return run[0], len(run)


def _blocks(text: str) -> list[list[str]] | None:
    """Kapanmış ``aios-task`` bloklarının iç satırları (sırayla); dengelenemeyen (kapanmamış) blok
    varsa ``None`` (öneri yok). Tek geçiş, doğrusal.

    Dış çit uzunluğu ``L``: kapanış en az ``L`` backtick'li, bilgi dizgesiz satırdır. ``L == 3``
    iken model iç kod bloğunu da 3 backtick'le yazmış olabilir: bilgi dizgeli iç açılış
    (```` ```python ````) görülünce iç blok izlenir; içteki ilk ``>=`` iç uzunlukta çıplak çit iç
    bloğu kapatır, dış bloğu değil. ``L >= 4`` iken içerideki daha kısa çitler zaten içeriktir
    (CommonMark).

    Üst düzeyde sıradan çit (ör. ```` ```markdown ````) açılırsa içi kapanışına dek atlanır
    (içindeki ``aios-task`` örnektir, öneri değil); kapanmamış sıradan çit metnin geri kalanını kod
    yapar (o ana dek bulunan bloklar geçerli kalır)."""
    out: list[list[str]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _OPEN_RE.match(lines[i])
        if m is None:
            plain = _plain_fence(lines[i])
            if plain is None:
                i += 1
                continue
            ch, size = plain
            j = i + 1
            while j < len(lines):
                c = _ANY_CLOSE_RE.match(lines[j])
                if c is not None and c.group(1)[0] == ch and len(c.group(1)) >= size:
                    break
                j += 1
            if j >= len(lines):
                return out  # kapanmamış sıradan çit: kalan her şey kod
            i = j + 1
            continue
        fence = len(m.group(1))
        body: list[str] = []
        inner = 0  # açık iç bloğun çit uzunluğu (0: iç blok yok; yalnız fence == 3)
        j = i + 1
        closed = False
        while j < len(lines):
            line = lines[j]
            c = _CLOSE_RE.match(line)
            if inner:
                if c is not None and len(c.group(1)) >= inner:
                    inner = 0
            elif c is not None and len(c.group(1)) >= fence:
                closed = True
                break
            elif fence == 3 and (o := _INNER_OPEN_RE.match(line)) is not None:
                inner = len(o.group(1))
            body.append(line)
            j += 1
        if not closed:
            return None  # kapanmamış/dengelenemeyen blok: bozuk, öneri yok
        out.append(body)
        i = j + 1
    return out


def parse_task_block(text: str) -> ParsedTask | None:
    """Yanıttaki son geçerli ``aios-task`` bloğu → ``ParsedTask``; yoksa/bozuksa ``None``."""
    blocks = _blocks(text)
    if not blocks:  # None (dengesiz) ya da boş
        return None
    body = blocks[-1]
    k = 0
    while k < len(body) and not body[k].strip():
        k += 1
    if k >= len(body):
        return None
    title = _HEADING_RE.sub("", body[k]).strip()
    request = "\n".join(body[k + 1 :]).strip()
    if not title or not request or len(request) > TASK_REQUEST_MAX_CHARS:
        return None
    return ParsedTask(title=clamp_text(title, TASK_TITLE_MAX_CHARS), request=request)


def title_from_text(text: str, limit: int = MANUAL_TITLE_MAX_CHARS) -> str:
    """Elle görev başlığı: ilk boş olmayan satır (Markdown başlık işareti atılır), kırpılır."""
    for line in text.splitlines():
        t = _HEADING_RE.sub("", line).strip()
        if t:
            return clamp_text(t, limit)
    return "Task"


def manual_task_request(message: str, spec_markdown: str = "") -> str:
    """Kullanıcı mesajı (+ varsa Karar Defteri spec'i) → BUILD isteği, ``TASK_REQUEST_MAX_CHARS``
    içinde. Mesaj önceliklidir; spec kalan paya kırpılır."""
    msg = clamp_text(message.strip(), TASK_REQUEST_MAX_CHARS)
    spec = spec_markdown.strip()
    room = TASK_REQUEST_MAX_CHARS - len(msg) - len(SPEC_HEADER)
    if not spec or room <= 0:
        return msg
    return msg + SPEC_HEADER + clamp_text(spec, room)


__all__ = [
    "TASK_FENCE",
    "TASK_FENCE_LANG",
    "ParsedTask",
    "manual_task_request",
    "parse_task_block",
    "title_from_text",
]
