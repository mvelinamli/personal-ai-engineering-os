from aios_daemon.core.failure_digest import (
    digest_gate_failure,
    needs_llm_compression,
    parse_errors,
)
from aios_daemon.workspace.globs import path_matches

RUFF = """src/a.py:3:8: F401 [*] `os` imported but unused
src/a.py:10:1: E302 expected 2 blank lines, found 1
Found 2 errors."""

PYTEST = """........F.
=========================== short test summary info ============================
FAILED tests/test_auth.py::test_refresh - AssertionError: assert 401 == 200
FAILED tests/test_auth.py::test_expiry - KeyError: 'exp'
2 failed, 8 passed in 0.31s"""

PYRIGHT = (
    '/repo/src/a.py:12:5 - error: Type "int" is not assignable to "str" (reportAssignmentType)\n'
    "1 error, 0 warnings"
)

TSC = "src/app.ts(4,7): error TS2322: Type 'number' is not assignable to type 'string'."


def test_parsers_cover_common_tools() -> None:
    assert len(parse_errors(RUFF)) == 2
    assert len(parse_errors(PYTEST)) == 2
    assert len(parse_errors(PYRIGHT)) == 1
    assert len(parse_errors(TSC)) == 1


def test_deterministic_digest_is_short_and_has_focus_files() -> None:
    d = digest_gate_failure("test", PYTEST, exit_code=1)
    assert d is not None and d.compressor == "deterministic"
    assert d.focus_files == ["tests/test_auth.py"]
    assert len(d.summary.splitlines()) <= 15
    assert not needs_llm_compression(d)


def test_fingerprint_ignores_line_numbers() -> None:
    moved = RUFF.replace(":3:8:", ":5:8:").replace(":10:1:", ":14:1:")
    a = digest_gate_failure("lint", RUFF, exit_code=1)
    b = digest_gate_failure("lint", moved, exit_code=1)
    assert a is not None and b is not None and a.fingerprint == b.fingerprint


def test_baseline_failures_are_subtracted() -> None:
    baseline = {e.key for e in parse_errors(PYTEST)}
    assert digest_gate_failure("test", PYTEST, exit_code=1, baseline_keys=baseline) is None
    only_one = {next(iter(sorted(baseline)))}
    d = digest_gate_failure("test", PYTEST, exit_code=1, baseline_keys=only_one)
    assert d is not None and d.summary.startswith("[test] 1 new error(s)")


def test_infra_failure_detected() -> None:
    d = digest_gate_failure("test", "zsh: command not found: pytest", exit_code=127)
    assert d is not None and d.source == "infra"
    assert digest_gate_failure("test", "", exit_code=None) is not None  # zaman aşımı


def test_unparsed_log_falls_back_to_tail() -> None:
    log = "\n".join(f"satır {i}" for i in range(200)) + "\nSegmentation fault"
    d = digest_gate_failure("build", log, exit_code=139)
    assert d is not None and d.compressor == "tail" and needs_llm_compression(d)
    assert "Segmentation fault" in d.summary and len(d.summary) <= 1500


def test_globs() -> None:
    assert path_matches("src/auth/token.py", "src/**/auth/**")
    assert path_matches("src/api/auth/x.py", "src/**/auth/**")
    assert not path_matches("src/authz.py", "src/**/auth/**")
    assert path_matches(".env.local", ".env*")
    assert not path_matches("a/b.py", "*.py")
