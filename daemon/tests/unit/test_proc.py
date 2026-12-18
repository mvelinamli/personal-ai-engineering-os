import asyncio
import os
from pathlib import Path

import pytest

from aios_daemon.osutil import proc


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_callback_exception_kills_process_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    script = f"echo $$ > {pidfile}; echo hello; sleep 30"

    def boom(_: str) -> None:
        raise RuntimeError("callback patladı")

    async def go() -> None:
        await proc.run(["sh", "-c", script], tmp_path, timeout=20.0, on_stdout_line=boom)

    with pytest.raises(RuntimeError, match="callback patladı"):
        asyncio.run(go())
    pid = int(pidfile.read_text(encoding="utf-8").strip())
    assert not _alive(pid)
