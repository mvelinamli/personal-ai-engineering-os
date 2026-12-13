"""Alt süreç çalıştırıcı.

Kendi süreç grubunda açar, stdout/stderr ayrı tutar, zaman aşımında tüm grubu öldürür.
"""

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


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


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)  # start_new_session=True → pgid == pid


async def run(
    args: Sequence[str],
    cwd: Path,
    timeout: float = 120.0,
    env: Mapping[str, str] | None = None,
    stdin: bytes | None = None,
) -> ProcResult:
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=dict(env) if env is not None else None,
        start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except TimeoutError:
        _kill_group(proc.pid)
        await proc.wait()
        return ProcResult(
            tuple(args),
            None,
            "",
            f"timeout after {timeout}s",
            int((time.monotonic() - started) * 1000),
        )
    except asyncio.CancelledError:
        _kill_group(proc.pid)
        await proc.wait()
        raise
    return ProcResult(
        tuple(args),
        proc.returncode,
        out.decode(errors="replace"),
        err.decode(errors="replace"),
        int((time.monotonic() - started) * 1000),
    )
