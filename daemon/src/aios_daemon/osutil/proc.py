"""Alt süreç çalıştırıcı.

Kendi süreç grubunda açar, stdout/stderr ayrı tutar, zaman aşımında tüm grubu öldürür.
`on_stdout_line` verilirse stdout satır satır akarken işlenir (JSONL olay akışları için).
"""

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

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


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)  # start_new_session=True → pgid == pid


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
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=dict(env) if env is not None else None,
        start_new_session=True,
        limit=_STREAM_LIMIT,
    )
    assert proc.stdout is not None and proc.stderr is not None
    out_lines: list[str] = []
    err_chunks: list[bytes] = []

    async def pump_out() -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace")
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
        _kill_group(proc.pid)
        await proc.wait()
        return ProcResult(
            tuple(args),
            None,
            "".join(out_lines),
            b"".join(err_chunks).decode(errors="replace") + f"\ntimeout after {timeout}s",
            elapsed(),
        )
    except BaseException:  # iptal, callback istisnası, satır sınırı aşımı → yetim süreç bırakma
        _kill_group(proc.pid)
        await proc.wait()
        raise
    return ProcResult(
        tuple(args),
        proc.returncode,
        "".join(out_lines),
        b"".join(err_chunks).decode(errors="replace"),
        elapsed(),
    )
