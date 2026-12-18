import asyncio
import json

import pytest

from aios_daemon.api import code_runner


@pytest.mark.parametrize(
    ("output", "passed", "error"),
    [
        (b"[[1],[false]]", 2, None),
        (b"[[true],[false]]", 1, None),
        (b"[[1],[]]", 1, "runtime_error"),
        (b"[[1]]", 0, "invalid_output"),
        (b"[[1],{}]", 0, "invalid_output"),
        (b"junk", 0, "invalid_output"),
    ],
)
def test_grade(monkeypatch: pytest.MonkeyPatch, output: bytes, passed: int, error: str | None):
    async def execute(payload: bytes) -> tuple[bytes, None]:
        assert json.loads(payload) == ["generated", "f", [[10], [20]]]
        return output, None

    monkeypatch.setattr(code_runner, "_execute", execute)
    assert asyncio.run(code_runner.verify("generated", "f", [([10], 1), ([20], False)])) == (
        passed,
        error,
    )


@pytest.mark.live
def test_docker_runner():
    async def run():
        await code_runner.preflight()
        verify = code_runner.verify
        assert await verify("def f(x): return x + 1", "f", [([1], 2), ([2], 4)]) == (1, None)
        assert await verify("def f(", "f", [([], 0)]) == (0, "syntax_error")
        assert await verify("def f(): return 'a'*70000", "f", [([], 0)]) == (0, "output_limit")
        assert await verify("def f():\n while True: pass", "f", [([], 0)]) == (0, "timeout")

    asyncio.run(run())
