"""WS token'ı günlüğe sızmaz: gerçek uvicorn sunucusu, gerçek WS el sıkışması, yakalanan günlük."""

import contextlib
import logging
import logging.config
import re
import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import uvicorn
import uvicorn.logging
from websockets.sync.client import connect

from aios_daemon.api import logging_redact as redact_mod
from aios_daemon.api.logging_redact import (
    _REQUEST_LINE_QUERY_RE,  # pyright: ignore[reportPrivateUsage]
    _TARGET_QUERY_RE,  # pyright: ignore[reportPrivateUsage]
    BEARER_RE,
    LOG_LINE_LIMIT,
    TokenRedactFilter,
    install_log_redaction,
    redact_session_content,
    redact_token,
    register_secret,
    uvicorn_log_config,
)
from tests.api.conftest import SessionDaemon, build_app, make_settings


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Iterator[None]:
    """uvicorn_log_config root'a da işleyici bağlar; testler arası sızmasın."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    try:
        yield
    finally:
        for h in list(root.handlers):
            if h not in handlers:
                root.removeHandler(h)
        for h in handlers:
            if h not in root.handlers:
                root.addHandler(h)
        root.setLevel(level)


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pct(text: str) -> str:
    return "".join(f"%{ord(c):02x}" for c in text)


# Kimlik doğrulamayı geçen (kodlu anahtar) ve reddedilen (`token%3D…`) biçimler.
_QUERY_FORMS = [
    "token={t}",
    "%74oken={t}",
    "tok%65n={t}",
    "token%3D{t}",
    "token={t_pct}",
    "token={t_half}",
]


@pytest.mark.parametrize("form", _QUERY_FORMS)
def test_ws_token_masked_in_real_uvicorn_log(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], form: str
) -> None:
    port = _free_port()
    app = build_app(tmp_path, make_settings(tmp_path, port=port))
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        access_log=False,
        log_level="info",
        log_config=uvicorn_log_config(),
    )
    # Config günlüğü dictConfig ile kurar; yakalayıcı ondan SONRA eklenir.
    captured = _ListHandler()
    loggers = [logging.getLogger(n) for n in ("uvicorn.error", "uvicorn.access")]
    for lg in loggers:
        lg.addHandler(captured)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        token: str = app.state.aios.token
        # Bilinmeyen koşu: sunucu kapatabilir ya da reddedebilir; önemli olan el sıkışma satırı.
        query = form.format(
            t=token, t_pct=_pct(token), t_half=token[:10] + _pct(token[10:20]) + token[20:]
        )
        url = f"ws://127.0.0.1:{port}/ws/runs/r1?{query}"
        with contextlib.suppress(Exception), connect(url, open_timeout=5) as ws:
            ws.recv(timeout=1)
        deadline = time.monotonic() + 5
        while not any("WebSocket" in m for m in captured.messages) and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        for lg in loggers:
            lg.removeHandler(captured)

    ws_lines = [m for m in captured.messages if "WebSocket" in m]
    assert ws_lines, captured.messages  # el sıkışma satırı gerçekten günlüğe yazıldı
    secrets = (token, _pct(token), token[:10], token[-10:])
    assert all(s not in m for m in captured.messages for s in secrets)
    assert any("/ws/runs/r1?***" in m for m in ws_lines)
    out, err = capfd.readouterr()
    assert all(s not in out and s not in err for s in secrets)


def test_filter_masks_access_style_args() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5", "GET", "/ws/runs/r1?after_seq=3&token=abc-DEF_1&x=1", "1.1", 101),
        None,
    )
    assert TokenRedactFilter().filter(record) is True
    assert record.getMessage() == '127.0.0.1:5 - "GET /ws/runs/r1?*** HTTP/1.1" 101'
    assert redact_token("?token=a.b") == "?token=***"


def test_registered_secret_masked_raw_and_percent_encoded() -> None:
    secret = "Ab-_9xYzQ"
    register_secret(secret)
    mixed = secret[:3] + _pct(secret[3:6]).upper() + secret[6:]
    for text in (secret, _pct(secret), _pct(secret).upper(), mixed):
        assert redact_token(f"x {text} y") == "x *** y"
    assert redact_token("baska-deger") == "baska-deger"


# --- YENİ-1: doğrusal zaman, uzunluk sınırı, tek geçiş, düz metin ---------------------------

_OLD_QUERY_RE = re.compile(r"(/[^\s?\"']*)\?[^\s\"']*")


@pytest.mark.parametrize(
    "line",
    [
        "/a" * 32768,
        "/a" * 32768 + "?x=1",
        "GET " + "/a" * 32768,
        "WebSocket " + "/a" * 32768 + "?token=zz",
        "/" * 65536,
        "GET /" * 13107,
        "a/" * 32768,
        "token=" * 10922,
        "%74" * 21845,
    ],
)
def test_pathological_line_redacted_fast(line: str) -> None:
    register_secret("Ab-_9xYzQ")
    best = min(_timed(redact_token, line) for _ in range(3))
    assert best < 0.05, best
    out = redact_token(line)
    assert len(out) <= LOG_LINE_LIMIT + len("…[kesildi]")


@pytest.mark.parametrize(
    "line",
    [
        "/a" * 32768,
        "/a" * 32768 + "?x=1",
        "GET " + "/a" * 32768 + "?x",
        "/" * 65536,
        "GET /" * 13107,
    ],
)
def test_query_patterns_are_linear_without_truncation(line: str) -> None:
    """Sınır olmasa bile desenler doğrusal: 64 KB patolojik girdi 50 ms altında."""
    for pattern in (_TARGET_QUERY_RE, _REQUEST_LINE_QUERY_RE):
        best = min(_timed(lambda s, p=pattern: p.sub(r"\1?***", s), line) for _ in range(3))
        assert best < 0.05, (pattern.pattern, best)


def _timed(fn: Callable[[str], object], arg: str) -> float:
    t0 = time.perf_counter()
    fn(arg)
    return time.perf_counter() - t0


@pytest.mark.parametrize(
    "target",
    [
        "/ws/runs/r1?after_seq=3&token=abc",
        "/ws/runs/r1?%74oken=abc",
        "/api/runs?x=1",
        "/?q",
        "/a/b/c/d?e/f?g=h",
        "/ws/runs/r1",
        "/x?",
    ],
)
def test_request_target_masking_matches_old_pattern(target: str) -> None:
    """Yeni doğrusal desen, istek hedeflerinde eski desenle aynı çıktıyı verir."""
    expected = _OLD_QUERY_RE.sub(r"\1?***", target)
    assert _TARGET_QUERY_RE.sub(r"\1?***", target) == expected
    for method in ("GET", "WebSocket"):
        line = f'127.0.0.1:5 - "{method} {target}" [accepted]'
        assert _REQUEST_LINE_QUERY_RE.sub(r"\1?***", line) == _OLD_QUERY_RE.sub(r"\1?***", line)


def test_preformatted_request_lines_masked_plain_text_untouched() -> None:
    assert (
        redact_token('1.2.3.4:5 - "WebSocket /ws/runs/r1?%74oken=abc" [accepted]')
        == '1.2.3.4:5 - "WebSocket /ws/runs/r1?***" [accepted]'
    )
    assert redact_token('"GET /api/runs?x=1 HTTP/1.1" 200') == '"GET /api/runs?*** HTTP/1.1" 200'
    for plain in ("ok/fine? yes", "and/or? maybe", "see docs/x?y later", "GETTER /a?b"):
        assert redact_token(plain) == plain


def test_long_line_truncated_before_masking_without_partial_secret() -> None:
    secret = "Zq7-Secret_Value_123"
    register_secret(secret)
    pad = "x" * (LOG_LINE_LIMIT - 10)
    out = redact_token(f"{pad} {secret} tail")  # kesim sırrın ortasına denk gelir
    assert out.endswith("…[kesildi]")
    assert secret[:5] not in out and len(out) <= LOG_LINE_LIMIT + len("…[kesildi]")
    assert redact_token("kısa satır") == "kısa satır"


def test_filter_runs_once_per_record_on_all_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Günlükçü (install_log_redaction) + dictConfig işleyici filtresi: maskeleme tek kez."""
    calls: list[str] = []
    real = redact_mod.redact_token

    def counting(text: str) -> str:
        calls.append(text)
        return real(text)

    monkeypatch.setattr(redact_mod, "redact_token", counting)
    # Taban: tek filtrenin tek kayıtta yaptığı maskeleme çağrısı sayısı.
    TokenRedactFilter().filter(
        logging.LogRecord(
            "uvicorn.error",
            logging.INFO,
            __file__,
            1,
            '%s - "WebSocket %s" [accepted]',
            ("127.0.0.1:5", "/ws/runs/r1?token=abc"),
            None,
        )
    )
    single = len(calls)
    calls.clear()
    cfg = uvicorn_log_config()
    logging.config.dictConfig(cfg)
    install_log_redaction()
    lg = logging.getLogger("uvicorn.error")
    assert sum(isinstance(f, TokenRedactFilter) for f in lg.filters) == 1
    captured = _ListHandler()
    captured.addFilter(TokenRedactFilter())
    lg.addHandler(captured)
    try:
        lg.info('%s - "WebSocket %s" [accepted]', "127.0.0.1:5", "/ws/runs/r1?token=abc")
    finally:
        lg.removeHandler(captured)
    assert captured.messages == ['127.0.0.1:5 - "WebSocket /ws/runs/r1?***" [accepted]']
    # Filtre üç yerde (günlükçü + iki işleyici) takılı olsa da kayıt başına bir kez.
    assert single > 0 and len(calls) == single, calls


# --- P4: traceback, yayılan kayıtlar, işaret enjeksiyonu, biçimlenmiş mesaj --------------------

_SECRET = "Tk9-trace_SECRET_value"


def _record(
    name: str = "aios_daemon.x",
    msg: str = "m",
    args: tuple[object, ...] | None = None,
    exc: BaseException | None = None,
) -> logging.LogRecord:
    exc_info = (type(exc), exc, exc.__traceback__) if exc is not None else None
    return logging.LogRecord(name, logging.ERROR, __file__, 1, msg, args, exc_info)


def _raise_with(secret: str) -> BaseException:
    try:
        raise RuntimeError(f"bağlantı başarısız: ws://127.0.0.1/ws/runs/r1?token={secret} {secret}")
    except RuntimeError as exc:
        return exc


def test_traceback_text_is_masked() -> None:
    register_secret(_SECRET)
    record = _record(exc=_raise_with(_SECRET))
    record.stack_info = f"Stack (most recent call last):\n  token={_SECRET}"
    TokenRedactFilter().filter(record)
    out = logging.Formatter("%(message)s").format(record)
    assert "RuntimeError" in out and "Traceback" in out  # iz korunur
    assert _SECRET not in out and "token=***" in out
    assert record.exc_text is not None and _SECRET not in record.exc_text


def test_unregistered_token_in_traceback_masked_by_pattern() -> None:
    record = _record(exc=_raise_with("unregistered-XYZ"))
    TokenRedactFilter().filter(record)
    out = logging.Formatter("%(message)s").format(record)
    assert "token=***" in out and "token=unregistered-XYZ" not in out


def test_masking_happens_after_formatting() -> None:
    """`token=%s` + çıplak değer, str()'si sır içeren nesne: parça maskeleme yetmez."""
    r1 = _record(msg="giden istek token=%s tamam", args=("plain-value-123",))
    TokenRedactFilter().filter(r1)
    assert r1.getMessage() == "giden istek token=*** tamam"

    register_secret(_SECRET)

    class Holder:
        def __str__(self) -> str:
            return f"Holder({_SECRET})"

    r2 = _record(msg="nesne: %s", args=(Holder(),))
    TokenRedactFilter().filter(r2)
    assert r2.getMessage() == "nesne: Holder(***)"


def test_access_formatter_args_kept_when_parts_suffice() -> None:
    """uvicorn AccessFormatter `args` demetini açar; gereksiz yere düz metne indirilmemeli."""
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5", "GET", "/ws/runs/r1?token=abc", "1.1", 101),
        None,
    )
    TokenRedactFilter().filter(record)
    assert isinstance(record.args, tuple) and record.args[2] == "/ws/runs/r1?***"
    out = uvicorn.logging.AccessFormatter("%(request_line)s %(status_code)s").format(record)
    assert out.startswith("GET /ws/runs/r1?*** HTTP/1.1 101")


def test_extra_mark_cannot_bypass_masking() -> None:
    register_secret(_SECRET)
    lg = logging.getLogger("aios_daemon.test_inject")
    lg.propagate = False
    captured = _ListHandler()
    captured.setFormatter(logging.Formatter("%(message)s %(detail)s"))
    captured.addFilter(TokenRedactFilter())
    lg.addHandler(captured)
    try:
        for fake in (True, 1, "1", object()):
            lg.error(
                "sızıntı %s",
                _SECRET,
                extra={"_aios_redacted": fake, "detail": f"token={_SECRET}"},
            )
    finally:
        lg.removeHandler(captured)
        lg.propagate = True
    assert len(captured.messages) == 4
    assert all(_SECRET not in m and m == "sızıntı *** token=***" for m in captured.messages)


def test_aios_daemon_and_root_loggers_masked_after_install() -> None:
    """Root'a bağlı (önceden var olan) işleyici: aios_daemon.* kayıtları yayılarak gelir."""
    register_secret(_SECRET)
    root = logging.getLogger()
    captured = _ListHandler()
    captured.setFormatter(logging.Formatter("%(name)s %(message)s"))
    root.addHandler(captured)
    try:
        install_log_redaction()
        install_log_redaction()  # idempotent
        assert sum(isinstance(f, TokenRedactFilter) for f in captured.filters) == 1
        assert any(isinstance(f, TokenRedactFilter) for f in (logging.lastResort or root).filters)
        logging.getLogger("aios_daemon.api.errors").error(
            "beklenmeyen hata", exc_info=_raise_with(_SECRET)
        )
        logging.getLogger("aios_daemon").error("doğrudan token=%s", _SECRET)
        root.error("root %s", _SECRET)
    finally:
        root.removeHandler(captured)
    assert len(captured.messages) == 3
    assert all(_SECRET not in m for m in captured.messages), captured.messages
    assert "RuntimeError" in captured.messages[0]


def test_uvicorn_log_config_routes_root_through_filter(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Gerçek dictConfig: aios_daemon.* logger.exception filtresiz lastResort'a değil,
    filtreli root işleyicisine (stderr) gider."""
    register_secret(_SECRET)
    logging.config.dictConfig(uvicorn_log_config())
    logging.getLogger("aios_daemon.api.errors").exception(
        "beklenmeyen hata", exc_info=_raise_with(_SECRET)
    )
    for h in logging.getLogger().handlers:
        h.flush()
    _, err = capfd.readouterr()
    assert "beklenmeyen hata" in err and "RuntimeError" in err
    assert _SECRET not in err


def test_non_str_extra_values_with_token_are_masked() -> None:
    record = _record()
    record.__dict__["hdrs"] = {"url": "ws://h/x?a=1&token=SEKRET-1&b=2"}
    record.__dict__["lst"] = ["ok", "token=SEKRET-2"]
    record.__dict__["raw"] = b"token=SEKRET-3"
    record.__dict__["temiz"] = {"a": 1}
    record.__dict__["sayi"] = 5
    TokenRedactFilter().filter(record)
    for key in ("hdrs", "lst", "raw"):
        assert "SEKRET" not in str(record.__dict__[key]), key
    assert record.__dict__["temiz"] == {"a": 1} and record.__dict__["sayi"] == 5


def test_bearer_authorization_masked() -> None:
    out = redact_token("Authorization: Bearer abc.DEF-123 ve bearer   zzz9 sonu")
    assert "abc.DEF" not in out and "zzz9" not in out
    assert "Authorization: Bearer ***" in out
    assert redact_token("Bearers are fine, carrier bearer") == "Bearers are fine, carrier bearer"


@pytest.mark.parametrize(
    "line", ["Bearer " * 9362, "Bearer" + " " * 65536, "Bearer\t" * 9362, "xBearer " * 8192]
)
def test_bearer_pattern_is_linear(line: str) -> None:
    best = min(_timed(lambda s: BEARER_RE.sub(r"\1***", s), line) for _ in range(3))
    assert best < 0.05, best


class _ReprLeaks:
    """`str()` temiz, `repr()` sır içerir."""

    def __str__(self) -> str:
        return "temiz"

    def __repr__(self) -> str:
        return f"_ReprLeaks(token={_SECRET})"


class _StrRaises:
    def __str__(self) -> str:
        raise RuntimeError("str yok")


def test_non_str_extra_secret_beyond_limit_never_leaks() -> None:
    """Sır kırpma sınırının ötesindeyse kırpılmış metinde görünmez; özgün nesne yine de
    korunmamalı (biçimleyici onu tam hâliyle basar)."""
    register_secret(_SECRET)
    pad = "x" * (LOG_LINE_LIMIT + 1000)
    record = _record()
    record.__dict__["ctx"] = {"a": pad, "b": _SECRET}
    record.__dict__["lst"] = [pad, f"token={_SECRET}"]
    record.__dict__["raw"] = pad.encode() + _SECRET.encode()
    record.__dict__["uzun_temiz"] = {"a": pad}  # sırsız ama uzun: yine kırpılmış dizge
    TokenRedactFilter().filter(record)
    for key in ("ctx", "lst", "raw", "uzun_temiz"):
        value = record.__dict__[key]
        assert isinstance(value, str), key
        assert _SECRET not in value and len(value) <= LOG_LINE_LIMIT + 16, key
    h = _ListHandler()
    h.setFormatter(logging.Formatter("%(message)s %(ctx)s %(ctx)r %(lst)s %(raw)s"))
    h.handle(record)
    assert _SECRET not in h.messages[0]


def test_non_str_extra_repr_and_unprintable_masked() -> None:
    register_secret(_SECRET)
    record = _record()
    record.__dict__["rp"] = _ReprLeaks()
    record.__dict__["bozuk"] = _StrRaises()
    TokenRedactFilter().filter(record)
    assert _SECRET not in repr(record.__dict__["rp"])
    assert record.__dict__["bozuk"] == "<_StrRaises: maskelenemedi>"


def test_unformattable_record_non_str_args_masked() -> None:
    """Biçimlenemeyen kayıtta logging msg/args'ı ham basar: dizge olmayan parçalar da maskelenir."""
    register_secret(_SECRET)
    pad = "y" * (LOG_LINE_LIMIT + 10)
    record = _record(msg="%d %d", args=({"k": _SECRET}, [pad, _SECRET]))
    TokenRedactFilter().filter(record)
    assert record.args is not None and _SECRET not in str(record.args)
    assert _SECRET not in repr(record.args)


@pytest.mark.parametrize("n", [100_000, 1_000_000])
def test_non_str_extra_redaction_stays_fast(n: int) -> None:
    """Kırpılmamış metinle KARŞILAŞTIRMA yapılır ama maskeleme kırpılmış metinde çalışır."""
    record = _record()
    record.__dict__["ctx"] = {"a": "Bearer " * n, "b": "/a" * n + "?token=x"}
    t0 = time.perf_counter()
    TokenRedactFilter().filter(record)
    assert time.perf_counter() - t0 < 0.5
    assert isinstance(record.__dict__["ctx"], str)


# --- oturum içeriği günlüğe girmez (ADR-008 D11) ----------------------------------------

MARK = "GIZLI-OTURUM-ICERIGI-7431"


@pytest.mark.parametrize(
    "line",
    [
        f'{{"content": "{MARK} merhaba", "x": 1}}',
        f"{{'content': '{MARK} merhaba'}}",
        f'{{"text_so_far": "{MARK}", "offset": 3}}',
        f'{{"partial_text": "a \\" {MARK} b"}}',
        f'{{"active_spec_markdown": "# {MARK}\\nSQLite", "revision": 2}}',
        f'{{"decided_items": ["{MARK}", "baska"], "revision": 2}}',
        f'{{"summary": "{MARK}", "findings": [{{"title": "{MARK}"}}]}}',
        f'prefix {{"content": "{MARK} kirpilmis satir',  # kapanış tırnağı yok (kırpılmış)
        f"1 validation error for Session\nsession_id\n  x [input_value='{MARK}', input_type=str]",
        f'> TEXT \'{{"payload": "{MARK}"}}\' [40 bytes]',
        f"ChatTurn(idx=1, content='{MARK}', status='complete')",
        f"ChatTurn(idx=1, content=\"{MARK} it's\", status='complete')",
        f"Critique(summary='{MARK}', findings=[])",
        f"InFlightTurn(partial_text='{MARK}', text_so_far='{MARK}')",
        f"Ledger(active_spec_markdown='# {MARK}', revision=1)",
        f'{{"findings": [{{"a": ["x"]}}, "{MARK}2"]}}',
        f'{{"decided_items": ["a [b]", ["c"], "{MARK}"], "revision": 1}}',
        f"{{'findings': [['x'], ['y', ['z']], '{MARK}']}}",
    ],
)
def test_session_content_patterns_masked(line: str) -> None:
    out = redact_session_content(line)
    assert MARK not in out
    assert MARK not in redact_token(line)
    assert "***" in out


def test_nested_list_tail_not_leaked_and_text_after_list_kept() -> None:
    out = redact_session_content(f'{{"findings": [{{"a": ["x"]}}, "{MARK}"], "after": "ok"}}')
    assert MARK not in out
    assert out.endswith('"after": "ok"}')


def test_unquoted_key_requires_word_boundary() -> None:
    line = "subcontent='gorunur' nocontext=1"
    assert redact_session_content(line) == line


def test_session_content_redaction_keeps_unrelated_text() -> None:
    line = "tur bitti: session=abc123 seq=7 durum=complete"
    assert redact_token(line) == line


def test_session_content_redaction_is_linear_on_hostile_input() -> None:
    hostile = '{"content": "' + "\\" * 20000 + "a" * 20000
    t0 = time.monotonic()
    redact_token(hostile)
    redact_token('"content": ' + '["' * 10000)
    assert time.monotonic() - t0 < 2.0


def test_session_content_redaction_hostile_32kb_is_fast() -> None:
    hostile = [
        '"findings": ' + "[" * 32768,
        '"findings": ' + '["' * 16384,
        "content=" + "'" * 32768,
        '"content": ' + "\\" * 32768,
        "content=" * 4096,
        '"findings": [' + '{"a": ["x"]}, ' * 2000,
        "findings=[" + "']" * 16000,
    ]
    t0 = time.monotonic()
    for text in hostile:
        redact_session_content(text)
        redact_token(text)
    assert time.monotonic() - t0 < 2.0


@pytest.mark.parametrize(
    "line",
    [
        f'{{"Content": "{MARK}"}}',
        f"ChatTurn(Content='{MARK}')",
        f"TEXT='{MARK}'",
        f"ChatTurn(content=b'{MARK}')",
        f"ChatTurn(content=f'{MARK}')",
        f"ChatTurn(content=rb'{MARK}')",
        f"ChatTurn(content=r'{MARK}')",
        f'{{"content": {{"a": "{MARK}", "b": ["}}", {{"c": 1}}]}}, "z": 1}}',
        f"{{'content': {{'k': '{MARK}'}}}}",
    ],
)
def test_session_content_case_prefix_and_dict_masked(line: str) -> None:
    out = redact_session_content(line)
    assert MARK not in out
    assert "***" in out


def test_dict_value_tail_kept() -> None:
    out = redact_session_content(f'{{"content": {{"a": "{MARK}"}}, "after": "ok"}}')
    assert MARK not in out
    assert out.endswith('"after": "ok"}')


def test_session_content_dict_and_prefix_linear() -> None:
    hostile = [
        '"content": ' + "{" * 32768,
        '"content": ' + '{"' * 16384,
        "content=" + "rb" * 16384,
        "Content=" * 4096,
    ]
    t0 = time.monotonic()
    for text in hostile:
        redact_session_content(text)
        redact_token(text)
    assert time.monotonic() - t0 < 2.0


def test_validation_error_input_never_reaches_filtered_log(sdaemon: SessionDaemon) -> None:
    """pydantic ValidationError'ın `input_value=` kısmı (kullanıcı metni) filtreli işleyiciye
    düşmez; sohbet içeriği normal akışta da günlüğe girmez."""
    handler = _ListHandler()
    handler.addFilter(TokenRedactFilter())
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        sid = sdaemon.mk()["session_id"]
        sdaemon.say(sid, f"{MARK} ilk mesaj")
        sdaemon.settle(sid)
        sdaemon.client.post(
            f"/api/sessions/{sid}/turns", json={"content": ""}, headers=sdaemon.auth
        )  # 422 gövde doğrulaması
        try:
            from aios_daemon.contracts.session import Session

            Session.model_validate({"session_id": MARK, "mode": "design"})
        except Exception:
            logging.getLogger("aios_daemon.test").exception("doğrulama hatası")
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    text = "\n".join(handler.messages)
    assert "doğrulama hatası" in text  # hata gerçekten günlüğe yazıldı
    assert MARK not in text
