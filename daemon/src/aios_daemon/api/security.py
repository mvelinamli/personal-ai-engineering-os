"""Yerel güvenlik: loopback zorunluluğu, oturum token'ı, Host/Origin/token denetimi (ASGI).

Model (ARCHITECTURE.md §7):
* Daemon yalnız loopback'e bağlanır; başka bir host ayarı açılışı reddeder.
* Her açılışta yeni token üretilir ve `token_path`'e 0600 ile atomik yazılır.
* REST: `Authorization: Bearer <token>`; WS: `?token=<token>` sorgu parametresi.
* Host başlığı beyaz listesi (DNS rebinding), Origin beyaz listesi (yabancı sayfa).
  Origin başlığı olmayan istekler (CLI/curl) yalnız token ile kabul edilir.
"""

import contextlib
import ipaddress
import json
import os
import secrets
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import parse_qs

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from aios_daemon.contracts.api import ApiError

TOKEN_QUERY_PARAM = "token"
PUBLIC_PATHS = frozenset({"/api/health"})


class InsecureBindError(ValueError):
    """Host ayarı loopback değil: daemon açılmaz."""


def ensure_loopback(host: str) -> str:
    """Loopback ise bağlanılacak IP'yi döndürür (`localhost` → 127.0.0.1); değilse hata."""
    if host == "localhost":
        return "127.0.0.1"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as exc:
        raise InsecureBindError(f"daemon yalnız loopback'e bağlanabilir, host={host!r}") from exc
    if not ip.is_loopback:
        raise InsecureBindError(f"daemon yalnız loopback'e bağlanabilir, host={host!r}")
    return str(ip)


def allowed_hosts(host: str, port: int) -> frozenset[str]:
    """Kabul edilen `Host` başlıkları (küçük harf, port dahil)."""
    bind = ensure_loopback(host)
    shown = f"[{bind}]" if ":" in bind else bind
    return frozenset({f"127.0.0.1:{port}", f"localhost:{port}", f"{shown}:{port}"})


# --- token ----------------------------------------------------------------------------------


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def write_token(path: Path, token: str) -> None:
    """Token'ı 0600 izinle atomik yazar (geçici dosya + os.replace); dizin 0700 açılır."""
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)  # umask'tan bağımsız
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def remove_token(path: Path, token: str) -> None:
    """Kapanışta: dosya hâlâ bu oturumun token'ını taşıyorsa siler."""
    path = path.expanduser()
    with contextlib.suppress(OSError):
        if secrets.compare_digest(path.read_text(encoding="utf-8"), token):
            path.unlink()


def token_matches(expected: str, given: str | None) -> bool:
    """Sabit zamanlı karşılaştırma."""
    if not given:
        return False
    return secrets.compare_digest(expected.encode(), given.encode())


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


def ws_query_token(query_string: bytes) -> str | None:
    """WS el sıkışmasındaki `?token=` değeri."""
    values = parse_qs(query_string.decode("latin-1")).get(TOKEN_QUERY_PARAM)
    return values[0] if values else None


# --- ASGI middleware ------------------------------------------------------------------------


class LocalGuardMiddleware:
    """HTTP ve WebSocket için Host → Origin → token denetimi.

    Yalnız `PUBLIC_PATHS` token'sız geçer (Host/Origin yine denetlenir). CORS ön uçuşu
    (preflight) dıştaki CORSMiddleware tarafından cevaplanır ve buraya ulaşmaz.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        hosts: Iterable[str],
        origins: Iterable[str],
    ) -> None:
        self.app = app
        self.token = token
        self.hosts = frozenset(h.lower() for h in hosts)
        self.origins = frozenset(origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        host = (headers.get("host") or "").lower()
        origin = headers.get("origin")
        if host not in self.hosts:
            await _deny(scope, send, 400, "bad_host", "Host başlığı izinli değil")
            return
        if origin is not None and origin not in self.origins:
            await _deny(scope, send, 403, "forbidden_origin", "Origin izinli değil")
            return
        if scope["path"] not in PUBLIC_PATHS:
            given = (
                bearer_token(headers.get("authorization"))
                if kind == "http"
                else ws_query_token(scope.get("query_string", b""))
            )
            if not token_matches(self.token, given):
                await _deny(scope, send, 401, "unauthorized", "geçerli token gerekli")
                return
        await self.app(scope, receive, send)


async def _deny(scope: Scope, send: Send, status: int, code: str, message: str) -> None:
    if scope["type"] == "websocket":
        # accept'ten önce kapatma: sunucu el sıkışmayı HTTP 403 ile reddeder.
        await send({"type": "websocket.close", "code": 1008, "reason": code})
        return
    body = json.dumps(ApiError(code=code, message=message).model_dump()).encode()
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
    ]
    if status == 401:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
