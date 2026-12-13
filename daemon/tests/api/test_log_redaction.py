"""WS token'ı günlüğe sızmaz: gerçek uvicorn sunucusu, gerçek WS el sıkışması, yakalanan günlük."""

import contextlib
import logging
import logging.config
import re
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import uvicorn
from websockets.sync.client import connect

from aios_daemon.api import app as app_mod
from aios_daemon.api.app import (
    _REQUEST_LINE_QUERY_RE,  # pyright: ignore[reportPrivateUsage]
    _TARGET_QUERY_RE,  # pyright: ignore[reportPrivateUsage]
    LOG_LINE_LIMIT,
    TokenRedactFilter,
    install_log_redaction,
    redact_token,
    register_secret,
    uvicorn_log_config,
)
from tests.api.conftest import build_app, make_settings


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
    real = app_mod.redact_token

    def counting(text: str) -> str:
        calls.append(text)
        return real(text)

    monkeypatch.setattr(app_mod, "redact_token", counting)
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
    # msg + 2 arg = 3 dizge; filtre üç yerde takılı olsa da kayıt başına bir kez.
    assert len(calls) == 3, calls
