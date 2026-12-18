"""Doctor/init dış dünya portları (ADR-009 D1/D5): alt süreç, HTTP, ikili çözümü.

Ağ ve alt süreç erişimi yalnız burada yapılır; ``doctor`` bu Protocol'lere enjekte edilir, testler
sahtesini verir. LLM çağrısı yok. ``stdout``/``stderr`` birleştirilmez; her alt süreç kendi süreç
grubunda açılır ve zaman aşımında grup öldürülür (``osutil/proc.py``).
"""

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from aios_daemon.osutil import proc

HTTP_BODY_MAX_BYTES = 64 * 1024  # gövde bu kadar baytta kırpılır
NOT_FOUND_EXIT = 127  # ikili bulunamadı / çalıştırılamadı (kabuk geleneği)


@dataclass(frozen=True)
class CommandResult:
    returncode: int | None  # None → zaman aşımı; 127 → ikili bulunamadı/çalıştırılamadı
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def timed_out(self) -> bool:
        return self.returncode is None


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: str  # HTTP_BODY_MAX_BYTES ile kırpılmış


class ProbeError(Exception):
    """Bağlantı/zaman aşımı/geçersiz URL. Mesaj sır içermez (yalnız hata türü)."""


class CommandRunner(Protocol):
    async def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult: ...


class HttpProbe(Protocol):
    async def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        """GET; bağlantı hatasında ``ProbeError`` fırlatır. Yönlendirme izlenmez."""
        ...


class Which(Protocol):
    def __call__(self, name: str, path: str | None = None) -> str | None: ...


class SubprocessRunner:
    """``osutil.proc.run`` üstünde gerçek çalıştırıcı (ayrı akışlar, ``start_new_session=True``)."""

    async def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        try:
            res = await proc.run(argv, cwd or Path.cwd(), timeout=timeout, env=env)
        except OSError as exc:  # FileNotFoundError, PermissionError, geçersiz cwd
            return CommandResult(NOT_FOUND_EXIT, "", type(exc).__name__)
        return CommandResult(res.exit_code, res.stdout, res.stderr)


class HttpxProbe:
    """``httpx.AsyncClient`` ile GET; ``transport`` yalnız testler için."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        try:
            async with (
                httpx.AsyncClient(
                    timeout=timeout,
                    follow_redirects=False,
                    transport=self._transport,
                    trust_env=False,  # HTTP_PROXY vb. yerel yoklamaları etkilemesin
                ) as client,
                client.stream("GET", url, headers=dict(headers or {})) as resp,
            ):
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size >= HTTP_BODY_MAX_BYTES:
                        break
                body = b"".join(chunks)[:HTTP_BODY_MAX_BYTES].decode("utf-8", errors="replace")
                return HttpResponse(resp.status_code, body)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            raise ProbeError(type(exc).__name__) from exc


class ShutilWhich:
    """``shutil.which``; ``path`` verilirse yalnız o PATH'te arar."""

    def __call__(self, name: str, path: str | None = None) -> str | None:
        return shutil.which(name, path=path)
