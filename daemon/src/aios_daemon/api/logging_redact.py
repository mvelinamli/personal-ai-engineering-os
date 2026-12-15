"""Günlükte token maskeleme: filtre, kurulum ve uvicorn günlük yapılandırması.

Katman: api/ içi; yalnız stdlib + uvicorn yapılandırma sabiti kullanır.

Oturum içeriği (ADR-008 D11): sohbet/defter/eleştiri metni günlüğe düşmez. Uygulama kodu bunları
zaten loglamaz; filtre, istisna iletilerinde (pydantic `input_value=...`), `"content": "..."`
benzeri anahtar/değer parçalarında ve WS çerçeve hata ayıklama satırlarında (`> TEXT '...'`)
kaçak içeriği `***`'a çevirir (son savunma hattı).

Kapsam (kayıt başına TEK geçiş):
- `msg`/`args` biçimlenmiş hâliyle maskelenir (`"token=%s" % deger` gibi parçalara bölünmüş sırlar
  da yakalanır); parça parça maskeleme biçimlenmiş sonuçla örtüşmezse kayıt düz metne indirilir.
- `exc_info` önceden `exc_text`'e biçimlenip maskelenir; `stack_info` ve `extra=` ile gelen dizge
  alanları (ör. uvicorn `color_message`) da maskelenir.
- Filtre uvicorn günlükçülerine, ayrıca root / `aios_daemon` / uvicorn günlükçülerinin
  işleyicilerine ve `logging.lastResort`'a takılır (günlükçü filtresi alt günlükçülere yayılmaz).
"""

import copy
import logging
import re
from collections.abc import Mapping
from typing import Any, Final

import uvicorn.config

# --- desenler -----------------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"(token=)[^&\s\"']+")
# `Authorization: Bearer <x>` / `Bearer <x>`: doğrusal (başlangıç yalnız "Bearer" sözcüğünde).
BEARER_RE = re.compile(r"(?<![A-Za-z])(Bearer\s+)[^\s\"']+", re.IGNORECASE)
# İstek hedeflerinde (`/ws/runs/r1?...`) sorgu dizgesinin TAMAMI maskelenir: anahtar yüzde kodlu
# yazılsa (`?%74oken=`) ya da reddedilen biçimde gelse (`token%3D...`) de değer sızmaz.
# Doğrusal zaman: yol kısmı `/` içermez (yalnız `?`'den önceki son bölüm yakalanır; önceki
# bölümler değişmeden kalır). Eski `(/[^\s?\"']*)\?` her `/`'dan satır sonuna kadar tarıyordu →
# `/a/a/…` satırında karesel (40 KB ≈ 3 sn, event loop bloke).
# Düz metni bozmamak için yalnızca iki kalıba uygulanır:
#  1) dizgenin tamamı bir istek hedefi (uvicorn `args` içindeki yol: `/ws/runs/r1?...`);
#  2) önceden biçimlenmiş istek satırı: `GET /yol?...`, `WebSocket /yol?...`.
_TARGET_QUERY_RE = re.compile(r"\A(/[^\s?\"']*)\?[^\s\"']*")
_REQUEST_LINE_QUERY_RE = re.compile(
    r"(?<![A-Za-z])((?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS|WebSocket) /[^\s?\"']*)\?[^\s\"']*"
)
# --- oturum içeriği (ADR-008 D11) ---------------------------------------------------------------
# Kullanıcı/model metnini taşıyan anahtarlar (JSON ya da Python repr: "k": "v" / 'k': 'v').
_CONTENT_KEYS = (
    "content|text|text_so_far|partial_text|active_spec_markdown|summary|detail|prompt|"
    "raw_output|decided_items|rejected_ideas|open_questions|revised_decisions|findings"
)
# Başlık: `"k":` / `'k':` (JSON/dict) ya da tırnaksız `k=` (pydantic repr: `ChatTurn(content='x')`).
# Değer (dizge ya da köşeli parantezli liste) `_mask_content_values`'te elle, doğrusal taranır.
# Anahtar eşleşmesi büyük/küçük harf duyarsızdır (`"Content"`, `Content=`).
_CONTENT_HEAD_RE = re.compile(
    r"(?:([\"'])(?:" + _CONTENT_KEYS + r")\1\s*:|(?<![\w])(?:" + _CONTENT_KEYS + r")\s*=)\s*",
    re.IGNORECASE,
)
# Dizge önekleri (`b'..'`, `f'..'`, `rb'..'`): değerin başında en fazla iki harf + tırnak.
_STR_PREFIX_RE = re.compile(r"[bBfFrRuU]{1,2}(?=[\"'])")
# pydantic ValidationError: `input_value='...', input_type=str` → değer maskelenir.
_INPUT_VALUE_RE = re.compile(r"(input_value=).*?(?=, input_type=|\n|\Z)")
# websockets hata ayıklama çerçeve günlüğü: `> TEXT '{"seq":...}' [123 bytes]`.
_WS_FRAME_RE = re.compile(r"(?<![A-Za-z])([<>] (?:TEXT|BINARY|CONT) ).*")
LOG_LINE_LIMIT = 4096
# Traceback/yığın metni için ayrı (daha geniş) sınır; SONU korunur (istisna satırı orada).
TRACE_TEXT_LIMIT = 32768
_TRUNCATED_MARK = "…[kesildi]"
_TRUNCATED_HEAD_MARK = "[kesildi]…"
_REDACTED_LOGGERS = ("uvicorn.error", "uvicorn.access")
# Root ve `aios_daemon` (errors.py `logger.exception` → root'a yayılır) + uvicorn işleyicileri.
_REDACTED_HANDLER_LOGGERS = ("", "aios_daemon", "uvicorn", "uvicorn.error", "uvicorn.access")
_SECRET_RES: dict[str, re.Pattern[str]] = {}

# Tek geçiş işareti: değeri bu modüle özgü, dışarıdan üretilemeyen bir nesnedir. `extra=` ile
# aynı ada herhangi bir değer (True, dizge…) verilse de `is` karşılaştırması tutmaz → maskelenir.
_MARK_ATTR: Final = "_aios_redacted"
_MARK: Final = object()

# LogRecord'un standart öznitelikleri: bunların dışındaki dizge alanları `extra=` kaynaklıdır.
_STD_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys() | {"message", "asctime"}
)
_EXC_FORMATTER = logging.Formatter()


def _secret_pattern(secret: str) -> re.Pattern[str]:
    """Her karakteri ya kendisi ya da `%XX` (büyük/küçük onaltılık) olarak eşleyen desen:
    ham, tamamen ya da kısmen yüzde-kodlu tüm yazımları yakalar."""
    parts: list[str] = []
    for ch in secret:
        alts = [re.escape(ch)]
        for b in ch.encode():
            hi, lo = f"{b:02X}"
            alts.append(f"%[{hi}{hi.lower()}][{lo}{lo.lower()}]")
        parts.append(f"(?:{'|'.join(alts)})")
    return re.compile("".join(parts))


def register_secret(secret: str) -> None:
    """Günlük filtresine uygulamanın bildiği gerçek bir sırrı (token) ekler (idempotent)."""
    if secret and secret not in _SECRET_RES:
        _SECRET_RES[secret] = _secret_pattern(secret)


def _truncate(text: str, limit: int = LOG_LINE_LIMIT) -> str:
    """`limit`'i aşan kısım maskelemeden ÖNCE atılır. Kesim bir sözcüğün ortasına denk gelirse o
    sözcük de atılır: yarım kalan sır (desenle artık eşleşmez) sızmasın."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    if not text[limit].isspace():
        cut = len(head)
        while cut > 0 and not head[cut - 1].isspace():
            cut -= 1
        head = head[:cut]
    return head + _TRUNCATED_MARK


def _truncate_head(text: str, limit: int = TRACE_TEXT_LIMIT) -> str:
    """`_truncate`'in aynası: baştan keser, sonu korur (traceback'in son satırı istisnadır)."""
    if len(text) <= limit:
        return text
    start = len(text) - limit
    tail = text[start:]
    if not text[start - 1].isspace():
        i = 0
        while i < len(tail) and not tail[i].isspace():
            i += 1
        tail = tail[i:]
    return _TRUNCATED_HEAD_MARK + tail


def _mask(text: str) -> str:
    for pattern in _SECRET_RES.values():
        text = pattern.sub("***", text)
    text = _TOKEN_RE.sub(r"\1***", text)
    text = BEARER_RE.sub(r"\1***", text)
    text = _TARGET_QUERY_RE.sub(r"\1?***", text)
    text = _REQUEST_LINE_QUERY_RE.sub(r"\1?***", text)
    return redact_session_content(text)


def _string_end(text: str, start: int) -> int:
    """`text[start]` bir tırnaksa kapanış tırnağından SONRAKİ konum; kapanış yoksa `len(text)`."""
    quote = text[start]
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
        elif ch == quote:
            return i + 1
        else:
            i += 1
    return n


def _list_end(text: str, start: int) -> int:
    """`text[start]` `[` ya da `{` ise dengeli kapanıştan SONRAKİ konum (dizge içindeki
    parantezler sayılmaz); dengelenmezse `len(text)`. Tek geçiş, doğrusal."""
    opener = text[start]
    closer = "]" if opener == "[" else "}"
    depth = 0
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            i = _string_end(text, i)
            continue
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _mask_content_values(text: str) -> str:
    """İçerik anahtarlarının dizge/liste değerlerini `"***"` / `["***"]` yapar (doğrusal: tarama
    her değerin sonundan sürer, hiçbir karakter iki kez taranmaz)."""
    out: list[str] = []
    pos = 0
    n = len(text)
    while True:
        m = _CONTENT_HEAD_RE.search(text, pos)
        if m is None:
            break
        i = m.end()
        pm = _STR_PREFIX_RE.match(text, i)
        vstart = pm.end() if pm is not None else i
        if vstart >= n or text[vstart] not in "\"'[{":
            out.append(text[pos : m.end()])
            pos = m.end()
            continue
        if text[vstart] == "[":
            end = _list_end(text, vstart)
            mask = '["***"]'
        elif text[vstart] == "{":
            end = _list_end(text, vstart)
            mask = '{"***"}'
        else:
            end = _string_end(text, vstart)
            mask = '"***"'
        out.append(text[pos:i])
        out.append(mask)
        pos = end
    out.append(text[pos:])
    return "".join(out)


def redact_session_content(text: str) -> str:
    """Oturum içeriği parçalarını (`"content": "..."`, pydantic `input_value=...`, WS çerçeve
    satırı) `***` yapar. Giriş zaten `LOG_LINE_LIMIT`'e kırpılmış olmalıdır (doğrusal tarama)."""
    text = _mask_content_values(text)
    text = _INPUT_VALUE_RE.sub(r"\1***", text)
    return _WS_FRAME_RE.sub(r"\1***", text)


def redact_token(text: str) -> str:
    return _mask(_truncate(text))


def redact_trace(text: str) -> str:
    """Traceback / yığın metni: daha geniş sınır, sonu korunur."""
    return _mask(_truncate_head(text))


def _redact_obj(value: object) -> object:
    return redact_token(value) if isinstance(value, str) else value


def _redact_extra_obj(value: object) -> object:
    """dict/list/bytes/nesne `extra=` değeri. Karşılaştırma KIRPILMAMIŞ tam metinle yapılır:
    `redact_token` metni kırptıysa (sınırın ötesindeki sır atılmıştır) ya da sır maskelediyse
    sonuç tam metinden farklıdır → değer her zaman maskelenmiş (+kırpılmış) dizgeyle değişir.
    Özgün nesne yalnız `str()` ve `repr()` hâlleri sınır içinde ve sırsızsa korunur (biçim
    dizgesi `%(alan)s` ya da `%(alan)r` kullanabilir). `str()`/`repr()` hata verirse nesne
    yer tutucuyla değişir: biçimleyicinin onu başka yoldan basmasına güvenilmez."""
    try:
        text = str(value)
        rtext = repr(value)
    except Exception:
        return f"<{type(value).__name__}: maskelenemedi>"
    masked = redact_token(text)
    if masked != text or redact_token(rtext) != rtext:
        return masked
    return value


def _format_message(msg: object, args: object) -> str | None:
    """`LogRecord.getMessage` eşdeğeri; biçimleme hatasında `None`."""
    try:
        text = str(msg)
        return text % args if args else text
    except Exception:
        return None


class TokenRedactFilter(logging.Filter):
    """Bilinen token (ham/yüzde-kodlu) → `***`, `token=<değer>` → `token=***`, istek
    hedeflerindeki sorgu → `?***`. uvicorn WS el sıkışmasını (`"WebSocket /ws/...?token=..."
    [accepted]`) `uvicorn.error`'a INFO olarak yazar; `access_log=False` bunu kapatmaz.

    Önce `msg % args` biçimlenip maskelenir. Biçimleyiciler (ör. uvicorn AccessFormatter) `args`
    demetini okuduğu için parça parça maskeleme de yapılır; parçalardan elde edilen metin
    biçimlenmiş-maskelenmiş metne eşitse `args` korunur, değilse (sır parçalara bölünmüş ya da
    `str()`'si sır içeren bir nesne) kayıt düz metne indirilir (`args=None`). `exc_info` →
    maskelenmiş `exc_text` (Formatter hazır `exc_text`'i kullanır, yeniden biçimlemez).

    Kayıt yerinde değiştirilir, hiçbir zaman düşürülmez. Filtre hem günlükçüye hem işleyicilere
    takılı olabilir; modüle özgü işaret sayesinde maskeleme kayıt başına TEK kez çalışır.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, _MARK_ATTR, None) is _MARK:
            return True
        _redact_record(record)
        setattr(record, _MARK_ATTR, _MARK)
        return True


def _redact_record(record: logging.LogRecord) -> None:
    full = _format_message(record.msg, record.args)
    msg = redact_token(record.msg) if isinstance(record.msg, str) else record.msg
    args = record.args
    if isinstance(args, tuple):
        items: tuple[object, ...] = args
        args = tuple(_redact_obj(a) for a in items)
    elif isinstance(args, Mapping):
        mapping: Mapping[str, object] = args
        args = {k: _redact_obj(v) for k, v in mapping.items()}
    if full is None:
        # Biçimlenemeyen kayıt: logging `handleError` ile msg/args'ı ham basar; elimizdeki en iyi
        # şey parça maskeleme. Dizge olmayan parçalar da (sır içeriyor ya da kırpılıyorsa)
        # maskelenmiş dizgeye çevrilir: biçimleme zaten başarısız, tür korunmasına gerek yok.
        if isinstance(args, tuple):
            args = tuple(_redact_extra_obj(a) for a in args)
        elif isinstance(args, Mapping):
            args = {k: _redact_extra_obj(v) for k, v in args.items()}
        if not isinstance(msg, str):
            msg = _redact_extra_obj(msg)
        record.msg, record.args = msg, args
    else:
        masked = redact_token(full)
        if _format_message(msg, args) == masked:
            record.msg, record.args = msg, args
        else:
            record.msg, record.args = masked, None
            record.__dict__.pop("color_message", None)  # eski biçim dizgesi + args=None çakışır
    # `extra=` ile gelen dizge alanları (biçim dizgesinde `%(alan)s` olarak kullanılabilir).
    for key, value in list(record.__dict__.items()):
        if key in _STD_ATTRS or key == _MARK_ATTR:
            continue
        if isinstance(value, str):
            record.__dict__[key] = redact_token(value)
        elif value is not None and not isinstance(value, bool | int | float):
            record.__dict__[key] = _redact_extra_obj(value)
    if record.exc_info and not record.exc_text:
        record.exc_text = _EXC_FORMATTER.formatException(record.exc_info)
    if record.exc_text:
        record.exc_text = redact_trace(record.exc_text)
    if record.stack_info:
        record.stack_info = redact_trace(record.stack_info)
    # Önceki bir biçimleyicinin bıraktığı (maskelenmemiş) önbellek alanı.
    if isinstance(record.__dict__.get("message"), str):
        record.__dict__["message"] = record.getMessage()


def _ensure_filter(target: logging.Filterer) -> None:
    if not any(isinstance(f, TokenRedactFilter) for f in target.filters):
        target.addFilter(TokenRedactFilter())


def install_log_redaction() -> None:
    """Maskeleme filtresini kurar (idempotent). `create_app` çağırır; böylece uygulama `uvicorn`
    CLI ile başlatılsa da token günlüğe düşmez.

    - uvicorn günlükçülerine günlükçü filtresi (o günlükçüye doğrudan yazılan kayıtlar);
    - root, `aios_daemon` ve uvicorn günlükçülerinin O ANKİ işleyicilerine ve `lastResort`'a
      işleyici filtresi (alt günlükçülerden yayılan kayıtlar). Sonradan eklenen işleyiciler için
      `uvicorn_log_config` filtreyi yapılandırmanın kendisine koyar.
    """
    for name in _REDACTED_LOGGERS:
        _ensure_filter(logging.getLogger(name))
    for name in _REDACTED_HANDLER_LOGGERS:
        for handler in logging.getLogger(name).handlers:
            _ensure_filter(handler)
    if logging.lastResort is not None:
        _ensure_filter(logging.lastResort)


def uvicorn_log_config() -> dict[str, Any]:
    """uvicorn varsayılan günlük yapılandırması + işleyici düzeyinde maskeleme.

    Root'a da filtreli `default` işleyicisi (stderr, WARNING) bağlanır: `aios_daemon.*`
    kayıtları (ör. `logger.exception`) filtresiz `lastResort` yerine buradan geçer.
    Günlükçü düzeyindeki filtreyi `install_log_redaction` takar (dictConfig mevcut günlükçü
    filtrelerini silmez); burada ikinci kez eklenmez. Kayıt zaten maskelenmişse işaret sayesinde
    işleyici filtresi iş yapmaz.
    """
    cfg: dict[str, Any] = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    cfg["filters"] = {"redact_token": {"()": TokenRedactFilter}}
    for handler in cfg["handlers"].values():
        handler["filters"] = ["redact_token"]
    cfg["root"] = {"handlers": ["default"], "level": "WARNING"}
    return cfg
