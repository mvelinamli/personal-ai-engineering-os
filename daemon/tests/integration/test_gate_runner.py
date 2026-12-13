import asyncio
import sys
from collections.abc import Awaitable
from pathlib import Path

from aios_daemon.contracts.config import GateSpec, ProjectConfig
from aios_daemon.core.gate_runner import (
    BaselineCache,
    GateBaseline,
    compute_baseline,
    run_autofix,
    run_gates,
)


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


def _cmd(code: str) -> str:
    return f"{sys.executable} -c {_q(code)}"


def _q(s: str) -> str:
    import shlex

    return shlex.quote(s)


def _gate(name: str, code: str, **kw: object) -> GateSpec:
    return GateSpec.model_validate({"name": name, "command": _cmd(code), **kw})


RUFF_ERR = "print('src/a.py:1:1: F401 `os` imported but unused'); raise SystemExit(1)"


def test_fail_fast_order(tmp_path: Path) -> None:
    marker = tmp_path / "test_ran"
    gates = [
        _gate("test", f"open({str(marker)!r}, 'w').write('x')"),
        _gate("lint", RUFF_ERR),
    ]
    out = _run(run_gates(tmp_path, gates))
    assert not out.passed
    assert out.failed_gate == "lint"
    assert [r.name for r in out.results] == ["lint"]
    assert not marker.exists()
    assert out.digest is not None and out.digest.source == "gate"
    assert out.digest.focus_files == ["src/a.py"]
    assert not out.infra


def test_all_pass(tmp_path: Path) -> None:
    out = _run(run_gates(tmp_path, [_gate("lint", "pass"), _gate("test", "pass")]))
    assert out.passed and out.digest is None and len(out.results) == 2


def test_stdout_stderr_separate(tmp_path: Path) -> None:
    g = _gate("lint", "import sys; print('o'); print('e', file=sys.stderr)")
    out = _run(run_gates(tmp_path, [g]))
    assert out.results[0].stdout.strip() == "o"
    assert out.results[0].stderr.strip() == "e"


def test_baseline_subtracts_existing_errors(tmp_path: Path) -> None:
    gates = [_gate("lint", RUFF_ERR)]
    base = _run(compute_baseline(tmp_path, gates))
    assert base.keys_for("lint")
    out = _run(run_gates(tmp_path, gates, baseline=base))
    assert out.passed

    new_err = (
        "print('src/a.py:1:1: F401 `os` imported but unused');"
        "print('src/b.py:2:1: E501 line too long'); raise SystemExit(1)"
    )
    out2 = _run(run_gates(tmp_path, [_gate("lint", new_err)], baseline=base))
    assert not out2.passed
    assert out2.digest is not None
    assert out2.digest.focus_files == ["src/b.py"]


def test_empty_baseline_does_not_hide(tmp_path: Path) -> None:
    out = _run(run_gates(tmp_path, [_gate("lint", RUFF_ERR)], baseline=GateBaseline()))
    assert not out.passed


def test_infra_missing_command(tmp_path: Path) -> None:
    g = GateSpec(name="build", command="definitely-not-a-real-binary-xyz --x")
    out = _run(run_gates(tmp_path, [g]))
    assert not out.passed and out.infra
    assert out.digest is not None and out.digest.source == "infra"


def test_timeout_is_infra(tmp_path: Path) -> None:
    g = _gate("test", "import time; time.sleep(30)", timeout_sec=1)
    out = _run(run_gates(tmp_path, [g]))
    assert not out.passed and out.infra
    assert out.results[0].exit_code is None


def test_timeout_param_caps_spec(tmp_path: Path) -> None:
    g = _gate("test", "import time; time.sleep(30)")
    out = _run(run_gates(tmp_path, [g], timeout=0.5))
    assert out.infra


def test_optional_gate_does_not_stop(tmp_path: Path) -> None:
    gates = [_gate("lint", RUFF_ERR, required=False), _gate("test", "pass")]
    out = _run(run_gates(tmp_path, gates))
    assert out.passed and len(out.results) == 2 and not out.results[0].passed


def test_autofix_detects_change(tmp_path: Path) -> None:
    code = "open('f.txt','w').write('hi')"
    project = ProjectConfig(
        project_name="p", primary_language="python", autofix=[_cmd(code), _cmd("pass")]
    )
    res = _run(run_autofix(tmp_path, project))
    assert res.changed and len(res.commands_run) == 2 and not res.failed_commands
    res2 = _run(run_autofix(tmp_path, project.model_copy(update={"autofix": [_cmd("pass")]})))
    assert not res2.changed


def test_autofix_failure_recorded(tmp_path: Path) -> None:
    project = ProjectConfig(
        project_name="p",
        primary_language="python",
        autofix=["no-such-binary-xyz", _cmd("raise SystemExit(2)")],
    )
    res = _run(run_autofix(tmp_path, project))
    assert len(res.failed_commands) == 2 and not res.changed


def test_baseline_cache(tmp_path: Path) -> None:
    gates = [_gate("lint", RUFF_ERR)]
    cache = BaselineCache()
    assert cache.get("abc", gates) is None
    b1 = _run(cache.get_or_compute("abc", tmp_path, gates))
    assert cache.get("abc", gates) is b1
    assert cache.get("def", gates) is None
    assert cache.get("abc", [_gate("lint", "pass")]) is None
