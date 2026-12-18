"""Run one generated Python solution per disposable container, grade outside it."""

import asyncio
import json
from contextlib import suppress
from typing import TypeGuard
from uuid import uuid4

_IMAGE = "python:3.12-slim"
_LIMIT = 65536
_HARNESS = """
import contextlib, io, json, sys, signal, os
signal.signal(signal.SIGALRM, lambda *_: os._exit(142))
signal.alarm(4)
code, name, inputs = json.load(sys.stdin)
results = []
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        compiled = compile(code, "<solution>", "exec")
    except SyntaxError:
        sys.exit(10)
    for args in inputs:
        scope = {"__name__": "solution"}
        try:
            exec(compiled, scope)
            value = scope[name](*args)
            results.append([json.loads(json.dumps(value, allow_nan=False))])
        except BaseException:
            results.append([])
print(json.dumps(results))
"""


async def _cleanup(proc: asyncio.subprocess.Process, name: str) -> None:
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.kill()
    # The Docker daemon owns the container independently of the local CLI.
    rm = await asyncio.create_subprocess_exec(
        "docker",
        "rm",
        "-f",
        name,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        await asyncio.wait_for(rm.wait(), 5)
    except TimeoutError:
        with suppress(ProcessLookupError):
            rm.kill()
        await rm.wait()
        raise RuntimeError("Docker cleanup timed out") from None
    if proc.stdout:
        while await proc.stdout.read(8192):
            pass
    await proc.wait()


async def _execute(payload: bytes) -> tuple[bytes, str | None]:
    name = "aios-code-" + uuid4().hex
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--name",
            name,
            "-i",
            "--network",
            "none",
            "--read-only",
            "--user",
            "65534:65534",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--memory",
            "64m",
            "--memory-swap",
            "64m",
            "--cpus",
            "1",
            "--pids-limit",
            "8",
            "--log-driver",
            "none",
            "--ulimit",
            "cpu=5:6",
            _IMAGE,
            "python",
            "-ISB",
            "-c",
            _HARNESS,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            limit=_LIMIT,
        )
    except OSError as exc:
        raise RuntimeError("Docker unavailable") from exc
    assert proc.stdin and proc.stdout
    data = bytearray()
    try:
        async with asyncio.timeout(15):
            proc.stdin.write(payload)
            proc.stdin.close()
            while chunk := await proc.stdout.read(8192):
                data.extend(chunk)
                if len(data) > _LIMIT:
                    return b"", "output_limit"
            status = await proc.wait()
    except TimeoutError:
        return b"", "timeout"
    finally:
        if proc.returncode is None:
            await asyncio.shield(_cleanup(proc, name))
    if status in (125, 126, 127):
        raise RuntimeError("Docker failed to start Python")
    if status in (142, 152):
        return b"", "timeout"
    if status == 10:
        return b"", "syntax_error"
    return bytes(data), "runtime_error" if status else None


def _array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


async def verify(
    code: str, function: str, cases: list[tuple[list[object], object]]
) -> tuple[int, str | None]:
    payload = json.dumps([code, function, [args for args, _ in cases]]).encode()
    data, error = await _execute(payload)
    if error:
        return 0, error
    try:
        rows: object = json.loads(data)
        if not _array(rows) or len(rows) != len(cases):
            return 0, "invalid_output"
        passed = 0
        for row, (_, expected) in zip(rows, cases, strict=True):
            if not _array(row) or len(row) > 1:
                return 0, "invalid_output"
            if row and json.dumps(row[0], sort_keys=True, allow_nan=False) == json.dumps(
                expected, sort_keys=True, allow_nan=False
            ):
                passed += 1
        return passed, "runtime_error" if not all(rows) else None
    except (ValueError, RecursionError):
        return 0, "invalid_output"


async def preflight() -> None:
    if await verify("def probe(x): return x", "probe", [([1], 1)]) != (1, None):
        raise RuntimeError("Docker Python probe failed")
