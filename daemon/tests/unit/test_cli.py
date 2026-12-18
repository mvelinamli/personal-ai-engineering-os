"""``aios`` CLI (ADR-009 D7): doctor/init/bootstrap/serve. Gerçek ağ/LLM/~/.aios yok."""

import io
import json
import os
import sys
from pathlib import Path

import pytest

from aios_daemon import cli
from aios_daemon.contracts.system import (
    BootstrapResult,
    DoctorCheckItem,
    DoctorReport,
    ProjectInitRequest,
    ProjectInitResult,
)
from aios_daemon.system.initializer import InitError
from tests.e2e.helpers import sh_git


def _report(status: str) -> DoctorReport:
    prov = DoctorCheckItem(
        id="provider.claude", category="provider", name="claude", status="pass", detail="2.0"
    )
    daemon = DoctorCheckItem(
        id="daemon.health",
        category="daemon",
        name="health",
        status="warn",
        detail="daemon çalışmıyor",
        fix_hint="aios serve",
    )
    git_fail = DoctorCheckItem(
        id="core.git", category="core", name="git", status="fail", detail="git yok", fix_hint="brew"
    )
    items = {"ready": [prov], "degraded": [prov, daemon], "blocked": [prov, git_fail]}[status]
    return DoctorReport(overall_status=status, checks=items)  # type: ignore[arg-type]


def _doctor(status: str):  # type: ignore[no-untyped-def]
    async def run() -> DoctorReport:
        return _report(status)

    return run


@pytest.fixture(autouse=True)
def _env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NO_COLOR", raising=False)


@pytest.mark.parametrize(("status", "code"), [("ready", 0), ("degraded", 1), ("blocked", 2)])
def test_doctor_exit_codes(status: str, code: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["doctor"], doctor=_doctor(status)) == code
    out = capsys.readouterr().out
    assert f"Overall status: {status}" in out and f"exit code {code}" in out
    assert "\x1b[" not in out  # pytest stdout tty değil → renksiz


def test_doctor_table_contents(capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["doctor"], doctor=_doctor("degraded"))
    out = capsys.readouterr().out
    assert "[PASS] provider.claude" in out and "[WARN] daemon.health" in out
    assert "fix: aios serve" in out


def test_doctor_json(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--json"], doctor=_doctor("degraded"))
    assert code == 1
    data = json.loads(capsys.readouterr().out)
    assert data["overall_status"] == "degraded" and len(data["checks"]) == 2
    assert DoctorReport.model_validate(data) == _report("degraded")


def test_render_color_and_plain() -> None:
    rep = _report("blocked")
    colored = cli.render_report(rep, color=True)
    assert "\x1b[31m[FAIL]" in colored and "\x1b[32m[PASS]" in colored and "\x1b[0m" in colored
    assert "\x1b[" not in cli.render_report(rep, color=False)


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_color_enabled_rules() -> None:
    assert cli.color_enabled(_Tty(), {}) is True
    assert cli.color_enabled(io.StringIO(), {}) is False  # tty değil
    assert cli.color_enabled(_Tty(), {"NO_COLOR": "1"}) is False
    assert cli.color_enabled(_Tty(), {"NO_COLOR": ""}) is True  # boş NO_COLOR sayılmaz
    assert cli.color_enabled(_Tty(), {"TERM": "dumb"}) is False


def test_doctor_colors_on_tty_and_respects_no_color(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tty = _Tty()
    monkeypatch.setattr(sys, "stdout", tty)
    cli.main(["doctor"], doctor=_doctor("ready"))
    assert "\x1b[32m" in tty.getvalue()
    tty2 = _Tty()
    monkeypatch.setattr(sys, "stdout", tty2)
    monkeypatch.setenv("NO_COLOR", "1")
    cli.main(["doctor"], doctor=_doctor("ready"))
    assert "\x1b[" not in tty2.getvalue()


# --- init -----------------------------------------------------------------------------------


def _fake_init(result: ProjectInitResult | InitError, seen: list[ProjectInitRequest]):  # type: ignore[no-untyped-def]
    def run(req: ProjectInitRequest) -> ProjectInitResult:
        seen.append(req)
        if isinstance(result, InitError):
            raise result
        return result

    return run


def test_init_passes_flags_and_prints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[ProjectInitRequest] = []
    result = ProjectInitResult(
        project_name="p",
        detected_language="python",
        created_files=[".aios/project.yaml"],
        skipped_files=[".gitignore"],
        detected_gates=["uv run pytest"],
        git_initialized=True,
        hints=["initial commit required"],
    )
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init", "--git", "--overwrite"], init=_fake_init(result, seen)) == 0
    req = seen[0]
    assert req.project_path == str(tmp_path.resolve()) or req.project_path == os.path.abspath(".")
    assert req.init_git_if_missing and req.overwrite
    out = capsys.readouterr().out
    assert "Proje: p (python)" in out and ".aios/project.yaml" in out
    assert "hint: initial commit required" in out and "git repository initialized" in out


def test_init_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = ProjectInitResult(project_name="p", detected_language="rust")
    assert cli.main(["init", "/abs/x", "--json"], init=_fake_init(result, [])) == 0
    assert json.loads(capsys.readouterr().out)["detected_language"] == "rust"


def test_init_error_goes_to_stderr_with_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    err = InitError("not_git_repo", "not a git repository")
    assert cli.main(["init", "/abs/x"], init=_fake_init(err, [])) == 2
    cap = capsys.readouterr()
    assert cap.out == "" and "not_git_repo" in cap.err and "not a git repository" in cap.err


def test_init_real_engine_in_tmp_repo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[project]\nname="r"\n', encoding="utf-8")
    sh_git(repo, "init", "-q", "-b", "main")
    assert cli.main(["init", str(repo)]) == 0
    assert (repo / ".aios" / "project.yaml").is_file()
    plain = tmp_path / "plain"
    plain.mkdir()
    capsys.readouterr()
    assert cli.main(["init", str(plain)]) == 2  # git deposu değil
    assert "not_git_repo" in capsys.readouterr().err
    assert cli.main(["init", str(tmp_path)]) == 2  # HOME (ev dizini) yasak
    assert "forbidden_path" in capsys.readouterr().err


# --- bootstrap / serve ----------------------------------------------------------------------


def test_bootstrap_real_writes_under_home(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["bootstrap"]) == 0
    assert (tmp_path / ".aios" / "config.yaml").is_file()
    assert "config.yaml" in capsys.readouterr().out
    assert cli.main(["bootstrap", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["created_files"] == [] and len(data["skipped_files"]) == 2


def test_bootstrap_blocked_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    blocked = BootstrapResult(blocked=True, hints=["~/.aios sembolik bağ"])
    assert cli.main(["bootstrap"], bootstrap=lambda: blocked) == 2
    assert "sembolik bağ" in capsys.readouterr().out


def test_serve_execs_daemon_module() -> None:
    calls: list[tuple[str, list[str]]] = []
    code = cli.main(
        ["serve", "--config", "/x/c.yaml"], execv=lambda exe, argv: calls.append((exe, argv))
    )
    assert code == 0
    assert calls == [
        (sys.executable, [sys.executable, "-m", "aios_daemon.api", "--config", "/x/c.yaml"])
    ]


def test_serve_without_args_and_exec_failure(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[list[str]] = []
    cli.main(["serve"], execv=lambda exe, argv: calls.append(argv))
    assert calls[0][-2:] == ["-m", "aios_daemon.api"]

    def fail(exe: str, argv: list[str]) -> None:
        raise OSError(2, "No such file")

    assert cli.main(["serve"], execv=fail) == 2
    assert "failed to start" in capsys.readouterr().err


def test_unknown_command_is_usage_error() -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["nope"])
    assert exc.value.code == 2


def test_default_doctor_uses_real_ports_without_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Varsayılan doctor çağrısı run_doctor'a gerçek portları verir (burada run_doctor sahte)."""
    seen: dict[str, object] = {}

    async def fake_run(**kw: object) -> DoctorReport:
        seen.update(kw)
        return _report("ready")

    monkeypatch.setattr(cli, "run_doctor", fake_run)
    assert cli.main(["doctor"]) == 0
    assert set(seen) == {"home", "env", "runner", "http", "which"}
    assert seen["home"] == Path.home()


def test_doctor_total_timeout_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    async def hang() -> DoctorReport:
        await asyncio.sleep(30)
        return _report("ready")

    monkeypatch.setattr(cli, "DOCTOR_TIMEOUT_SEC", 0.05)
    assert cli.main(["doctor"], doctor=hang) == 2
    out = capsys.readouterr()
    assert "timeout" in out.err and out.out == ""
