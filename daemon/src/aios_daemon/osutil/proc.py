"""Alt süreç çalıştırıcı.

Kendi süreç grubunda açar, stdout/stderr ayrı tutar, zaman aşımında tüm ağacı öldürür.
Platform farkı (ADR-014) burada soyutlanır: Unix'te `start_new_session=True` + `killpg`; Windows'ta
`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW` + `taskkill /T /F`. Çağıranlar yalnız
`group_popen_kwargs()`, `kill_tree()` ve `resolve_executable()` kullanır.
`on_stdout_line` verilirse stdout satır satır akarken işlenir (JSONL olay akışları için).
"""

import asyncio
import contextlib
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_STREAM_LIMIT = 32 * 1024 * 1024  # stream-json satırları büyük olabilir


@dataclass(frozen=True)
class ProcResult:
    args: tuple[str, ...]
    exit_code: int | None  # None → zaman aşımı
    stdout: str
    stderr: str
    duration_ms: int

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def timed_out(self) -> bool:
        return self.exit_code is None


# Win32 süreç oluşturma bayrakları (`subprocess` modülü yalnız Windows'ta dışa açar; sabitler
# burada tutulur ki Unix'te de testlenebilsin).
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
_TASKKILL_TIMEOUT = 10.0


def is_windows() -> bool:
    """Testlerde `sys.platform` yamalanarak Windows dalları Unix'te de sınanır."""
    return sys.platform == "win32"


def group_popen_kwargs() -> dict[str, Any]:
    """`Popen`/`create_subprocess_exec` için "kendi süreç grubunda aç" argümanları.

    Unix: `start_new_session=True` (pgid == pid). Windows: yeni süreç grubu (Ctrl+Break
    hedeflenebilir) ve konsol penceresi açılmaz.
    """
    if is_windows():
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def kill_tree(pid: int) -> None:
    """`pid` ile başlayan süreç ağacını/grubunu zorla sonlandırır (en iyi çaba, hata yutulur).

    Unix: `killpg(SIGKILL)` (`group_popen_kwargs` → pgid == pid). Windows: `taskkill /T /F`.
    """
    if is_windows():
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=_TASKKILL_TIMEOUT,
                check=False,
            )
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)  # Windows'ta TerminateProcess; taskkill yoksa yedek
        return
    if sys.platform != "win32":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)


def resolve_executable(name: str, env: Mapping[str, str] | None = None) -> str:
    """Windows'ta `claude` → `...\\claude.cmd`/`.exe` (PATHEXT çözümü; CreateProcess bunu
    yapmaz). Unix'te ad aynen döner. Bulunamazsa ad aynen döner (çağıran `FileNotFoundError` alır).
    """
    if not is_windows():
        return name
    path: str | None = None
    if env is not None:
        path = next((v for k, v in env.items() if k.upper() == "PATH"), None)
    return shutil.which(name, path=path) or name


async def run(
    args: Sequence[str],
    cwd: Path,
    timeout: float = 120.0,
    env: Mapping[str, str] | None = None,
    stdin: bytes | None = None,
    on_stdout_line: Callable[[str], None] | None = None,
    line_strip: str = "\r\n",
) -> ProcResult:
    """Komutu çalıştırır. İkili bulunamazsa FileNotFoundError yükselir."""
    started = time.monotonic()
    argv = [resolve_executable(args[0], env), *args[1:]] if args else list(args)
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=dict(env) if env is not None else None,
        limit=_STREAM_LIMIT,
        **group_popen_kwargs(),
    )
    assert proc.stdout is not None and proc.stderr is not None
    out_lines: list[str] = []
    err_chunks: list[bytes] = []

    async def pump_out() -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace")
            out_lines.append(line)
            if on_stdout_line is not None:
                on_stdout_line(line.rstrip(line_strip))

    async def pump_err() -> None:
        assert proc.stderr is not None
        err_chunks.append(await proc.stderr.read())

    async def feed() -> None:
        if stdin is not None and proc.stdin is not None:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                proc.stdin.write(stdin)
                await proc.stdin.drain()
            proc.stdin.close()

    def elapsed() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        async with asyncio.timeout(timeout):
            await asyncio.gather(pump_out(), pump_err(), feed())
            await proc.wait()
    except TimeoutError:
        kill_tree(proc.pid)
        await proc.wait()
        return ProcResult(
            tuple(args),
            None,
            "".join(out_lines),
            b"".join(err_chunks).decode("utf-8", errors="replace") + f"\ntimeout after {timeout}s",
            elapsed(),
        )
    except BaseException:  # iptal, callback istisnası, satır sınırı aşımı → yetim süreç bırakma
        kill_tree(proc.pid)
        await proc.wait()
        raise
    return ProcResult(
        tuple(args),
        proc.returncode,
        "".join(out_lines),
        b"".join(err_chunks).decode("utf-8", errors="replace"),
        elapsed(),
    )
