"""Hata → HTTP eşlemesi. Tüm hata gövdeleri `ApiError{code, message}`.

| İstisna                                     | HTTP | code               |
|---------------------------------------------|------|--------------------|
| ApiException(status, code, message)         | ...  | (verilen)          |
| RunNotFound/ProjectNotFound/TaskNotFound    | 404  | not_found          |
| PlanError                                   | 422  | plan_invalid       |
| ConfigError                                 | 422  | config_invalid     |
| BaseBranchNotFound                          | 422  | base_branch_not_found |
| RunNotResumable                             | 409  | run_not_resumable  |
| RunWorktreeMissing                          | 409  | worktree_missing   |
| RunProjectUnavailable                       | 409  | project_unavailable|
| DecisionRejected, InvalidTransition         | 409  | conflict           |
| PolicyManagerError (lab politikası)         | 409/422/404 | conflict/config_invalid/not_found |
| SessionError (oturum servisi, ADR-008)      | ...  | (verilen; +error_kind?) |
| RequestValidationError                      | 422  | validation_error   |
| HTTPException (404 yol, 405, 401, 503)      | ...  | _HTTP_CODES        |
| diğer her şey (çıplak KeyError/ValueError…) | 500  | internal_error     |

Yalnız alan istisnaları eşlenir: çıplak `KeyError`/`ValueError` (pydantic ValidationError,
JSONDecodeError dahil) gerçek bir hatadır, 500 döner ve `logger.exception` ile günlüğe yazılır.
"""

import logging
import re
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from aios_daemon.config.loader import ConfigError
from aios_daemon.contracts.api import ApiError
from aios_daemon.contracts.errors import (
    BaseBranchNotFound,
    DecisionRejected,
    NotFoundError,
    RunNotResumable,
    RunProjectUnavailable,
    RunWorktreeMissing,
)
from aios_daemon.core.dag import PlanError
from aios_daemon.core.state_machine import InvalidTransition
from aios_daemon.lab.policy_manager import PolicyManagerError
from aios_daemon.session.service import SessionError

logger = logging.getLogger(__name__)


class ApiException(Exception):
    """Uçların bilinçli olarak fırlattığı, durumu ve kodu belli hata."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


_HTTP_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    503: "unavailable",
}


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status, content=ApiError(code=code, message=message).model_dump()
    )


def _message(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


# En az iki bölümlü mutlak yol (`/a/b`, `/Users/x/.aios/p.yaml`) ya da ev dizini öneki (`~/a`);
# tarih/oran gibi tek "/" değil.
_ABS_PATH = re.compile(
    r"(?<![\w./~-])(?:~(?:/[^\s/:'\"),;]+)+/?|/(?:[^\s/:'\"),;]+/)+[^\s/:'\"),;]*)"
)
# Windows (ADR-014): sürücü (`C:\x`, isteğe bağlı `\\?\`/`\\.\` cihaz öneki), UNC
# (`\\sunucu\paylaşım`) ve `~\x` yolları. Ayırıcı `[\\/]+` (JSON/repr kaçışlı çift ters bölü
# dahil). Her kolda en az bir segment şart (`X:/` düz bölüsünde iki): `~/`, `a:/b`, `\\d+`
# gibi metinler dokunulmaz.
# Segmentler ayırıcı içermez, ayırıcılar `+` ile tüketilir: belirsizlik yok, doğrusal zaman.
_WSEG = r"[^\s\\/:'\"),;]+"
_WSEP = r"[\\/]+"
_WTAIL = rf"{_WSEG}(?:{_WSEP}{_WSEG})*(?:{_WSEP})?"
# Tırnaklı Windows yolu (`'C:\a b\c.txt'`, `"\\?\C:\x y"`, `'\\srv\share\a b'`): boşluklu yolların
# kuyruğu sızmasın diye kapanış tırnağına dek tek yol sayılır; tırnaklar korunur. Çift tırnaklı
# yol `'` içerebilir (`"C:\Users\O'Brien\f.py"`). Tek tırnaklıda `'` yalnız ardından boşluk/
# noktalama/metin sonu gelirse kapanıştır; aksi `'` yolun parçasıdır (`'C:\O'Brien\f.py'`), ama
# ardından yeni bir yol başlangıcı (`'C:\`, `'\\`) geliyorsa tarama orada kesilir: her başlangıç
# bir sonrakine dek tarar, zaman doğrusal kalır. Kapanış yoksa eşleşme yok, metin normal kola düşer.
_WSTART = r"(?:(?:\\\\[?.]\\)?[A-Za-z]:[\\/]|\\\\)"
_SQ_END = r"[\s,.;:)\]}]|\Z"
_QUOTED_WIN = re.compile(
    rf"""(?P<dq>")(?P<dp>{_WSTART}[^"\r\n]*)"|"""
    rf"""(?P<sq>')(?P<sp>{_WSTART}(?:[^'"\r\n]|'(?!{_SQ_END}|{_WSTART}))*)'(?={_SQ_END})"""
)
_WIN_PATH = re.compile(
    r"(?<![\w./~\\-])(?:"
    rf"(?:\\\\[?.]\\)?[A-Za-z]:(?:\\+{_WTAIL}|/+{_WSEG}{_WSEP}{_WTAIL})"  # sürücü
    rf"|\\{{2,}}{_WSEG}{_WSEP}{_WTAIL}"  # UNC: en az sunucu + paylaşım
    rf"|~{_WSEP}{_WTAIL}"  # ~\x
    r")"
)
_FILE_URL = re.compile(r"file://[^\s'\"),;]*")
# Rota yolları (`/api/lab/policy`) dosya yolu değildir: aynen kalır. Sınırlar: yalnız `/api`
# kökü ve ardından `/` ya da metin sonu (`/apix/...`, `/api2/..` rota sayılmaz); yalnız eşleşmenin
# BAŞINDA aranır (`/tmp/api/x` gibi iç segment istisna olmaz); gerçek bir mutlak yolun ilk
# segmenti tam `api` ise (`/api/data/f`) rota sayılır ve maskelenmez — kasıtlı ödünleşim.
_API_ROUTE = re.compile(r"/api(?:/|$)")


def _file_name(path: str) -> str:
    name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    return f"…/{name}" if name else "…"


def mask_paths(text: str) -> str:
    """Mutlak dosya yollarını yalnız dosya adına indirger (`/Users/x/.aios/p.yaml` →
    `…/p.yaml`); tam yol istemciye gitmez, ayrıntı günlüktedir. Önce ev dizini `~` olur
    (boşluklu kullanıcı adı yol ayrıştırmasını bölüp sızdırmasın); `file://` URL'leri de
    maskelenir; `/api/...` rota yolları dokunulmaz."""
    try:
        home = str(Path.home())
    except (RuntimeError, KeyError):  # ev dizini belirlenemiyor: ev maskesi atlanır
        home = ""
    if len(home) > 1:
        # Sınır gözetir: home=/home/u iken /home/user2/a bozulmaz (genel yol kuralı maskeler).
        # Ayırıcıdan bağımsız (Windows'ta Path.home() ters bölülü, metin eğik çizgili olabilir);
        # Windows'ta büyük/küçük harf duyarsız.
        parts = [p for p in re.split(r"[\\/]+", home) if p]
        lead = r"[\\/]" if home[0] in "\\/" else ""  # tek ayırıcı: ardışık \\ üzerinde doğrusal
        home_re = lead + r"[\\/]+".join(re.escape(p) for p in parts)
        flags = re.IGNORECASE if sys.platform == "win32" else 0
        text = re.sub(home_re + r"(?=[\\/]|$|\s)", "~", text, flags=flags)

    def repl(m: re.Match[str]) -> str:
        raw = m.group(0)
        if _API_ROUTE.match(raw):
            return raw
        return _file_name(raw)

    text = _QUOTED_WIN.sub(
        lambda m: f'"{_file_name(m["dp"])}"' if m["dp"] else f"'{_file_name(m['sp'])}'", text
    )
    text = _FILE_URL.sub(lambda m: _file_name(m.group(0)), text)
    return _ABS_PATH.sub(repl, _WIN_PATH.sub(lambda m: _file_name(m.group(0)), text))


def _public_message(exc: BaseException, status: int) -> str:
    raw = _message(exc)
    masked = mask_paths(raw)
    if masked != raw:
        logger.warning("error detail (path masked, HTTP %s): %s", status, raw)
    return masked


def install_error_handlers(app: FastAPI) -> None:
    async def api_exc(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiException)
        return error_response(exc.status, exc.code, exc.message)

    def simple(status: int, code: str) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
        async def handler(_: Request, exc: Exception) -> JSONResponse:
            return error_response(status, code, _public_message(exc, status))

        return handler

    async def validation(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        parts = [
            f"{'.'.join(str(x) for x in e.get('loc', ()))}: {e.get('msg', '')}"
            for e in exc.errors()
        ]
        return error_response(422, "validation_error", "; ".join(parts) or "invalid request")

    async def http_exc(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, HTTPException)
        resp = error_response(
            exc.status_code, _HTTP_CODES.get(exc.status_code, "http_error"), str(exc.detail)
        )
        resp.headers.update(exc.headers or {})
        return resp

    async def internal(request: Request, exc: Exception) -> JSONResponse:
        # Ayrıntı istemciye sızmaz; iz günlüğe.
        logger.exception("unexpected error: %s %s", request.method, request.url.path, exc_info=exc)
        return error_response(500, "internal_error", "unexpected server error")

    async def policy_exc(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, PolicyManagerError)
        return error_response(
            exc.status,
            exc.code,
            _public_message(Exception("; ".join(exc.errors) or _message(exc)), exc.status),
        )

    async def session_exc(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, SessionError)
        body: dict[str, str] = ApiError(
            code=exc.code, message=_public_message(exc, exc.status)
        ).model_dump()
        if exc.error_kind:
            body["error_kind"] = exc.error_kind
        return JSONResponse(status_code=exc.status, content=body)

    app.add_exception_handler(ApiException, api_exc)
    app.add_exception_handler(SessionError, session_exc)
    app.add_exception_handler(PolicyManagerError, policy_exc)
    app.add_exception_handler(HTTPException, http_exc)
    app.add_exception_handler(RequestValidationError, validation)
    app.add_exception_handler(NotFoundError, simple(404, "not_found"))
    app.add_exception_handler(PlanError, simple(422, "plan_invalid"))
    app.add_exception_handler(ConfigError, simple(422, "config_invalid"))
    app.add_exception_handler(BaseBranchNotFound, simple(422, "base_branch_not_found"))
    # Starlette MRO ile en özel işleyiciyi seçer: RunNotResumable, DecisionRejected'dan önce.
    app.add_exception_handler(RunNotResumable, simple(409, "run_not_resumable"))
    app.add_exception_handler(RunWorktreeMissing, simple(409, "worktree_missing"))
    app.add_exception_handler(RunProjectUnavailable, simple(409, "project_unavailable"))
    app.add_exception_handler(DecisionRejected, simple(409, "conflict"))
    app.add_exception_handler(InvalidTransition, simple(409, "conflict"))
    app.add_exception_handler(Exception, internal)
