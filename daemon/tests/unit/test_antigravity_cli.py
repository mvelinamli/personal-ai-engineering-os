"""Antigravity CLI (``agy``) sürücüsü (ADR-011 D2). Gerçek CLI yok: geçici sahte ikili.

DOĞRULANMADI: sahte ikilinin JSON/stream-json şekilleri resmi belge özetinden türetildi (canlı
sınanmadı); ayrıştırıcılar bilinmeyen alanları atlar.
"""

import asyncio
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest
from aios_daemon.drivers.antigravity_cli import (
    AntigravityCliAdapter,
    build_command,
    classify_agy_error,
    snapshot_worktree,
)
from aios_daemon.drivers.registry import build_adapter

SCRIPT = """#!{python}
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
mode = open(os.path.join(here, "mode.txt")).read().strip()
args = sys.argv[1:]
open(os.path.join(here, "argv.json"), "w").write(json.dumps({{"argv": args, "cwd": os.getcwd()}}))
if args[:2] == ["login", "--status"]:
    sys.exit(0 if mode != "signed_out" else 1)
if args[:1] == ["models"]:
    print("gemini-4-neon-high  (default)")
    print("gemini-4-neon-low")
    sys.exit(0)
if args[:1] == ["--version"]:
    print("agy 0.1.0")
    sys.exit(0)
prompt = args[args.index("-p") + 1] if "-p" in args else ""
fmt = next((a.split("=", 1)[1] for a in args if a.startswith("--output-format=")), "text")
if mode == "auth":
    sys.stderr.write("Error: not signed in. Run agy login\\n")
    sys.exit(1)
if mode == "unknown_model":
    sys.stderr.write("Error: unknown model 'x'\\n")
    sys.exit(1)
if mode == "quota":
    sys.stderr.write("429 rate limit exceeded: usage limit reached\\n")
    sys.exit(1)
if mode == "write":
    open(os.path.join(os.getcwd(), "evil.txt"), "w").write("x")
if mode == "modify":
    open(os.path.join(os.getcwd(), "a.txt"), "a").write("more")
env = {{"status": "success", "response": "hello " + str(len(prompt)),
        "conversation_id": "c1", "usage": {{"input_tokens": 11, "output_tokens": 5}}}}
if fmt == "json":
    print(json.dumps(env))
elif fmt == "stream-json":
    print(json.dumps({{"type": "init", "cwd": os.getcwd(), "permission_mode": "request-review"}}))
    print(json.dumps({{"type": "step_update", "text": "thinking"}}))
    print(json.dumps({{"type": "result", **env}}))
else:
    print("hello text")
"""


def fake_agy(tmp: Path, mode: str = "ok") -> Path:
    d = tmp / "bin"
    d.mkdir(exist_ok=True)
    path = d / "agy"
    path.write_text(SCRIPT.format(python=sys.executable), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    (d / "mode.txt").write_text(mode, encoding="utf-8")
    return path


def set_mode(path: Path, mode: str) -> None:
    (path.parent / "mode.txt").write_text(mode, encoding="utf-8")


def seen(path: Path) -> dict[str, object]:
    return json.loads((path.parent / "argv.json").read_text(encoding="utf-8"))


def req(workdir: Path, mode: InvokeMode = "text_only", **kw: object) -> InvokeRequest:
    return InvokeRequest.model_validate(
        {"prompt": "hi", "workdir": workdir, "mode": mode, "model": "pro", "timeout_sec": 20, **kw}
    )


def adapter(
    path: Path, parser_mode: str = "json", tmp: Path | None = None
) -> AntigravityCliAdapter:
    return AntigravityCliAdapter(
        "agy",
        binary=str(path),
        models={"pro": "gemini-4-neon-high"},
        env={},
        parser_mode=parser_mode,  # type: ignore[arg-type]
        home=tmp,
    )


def repo(path: Path) -> Path:
    path.mkdir()
    (path / "a.txt").write_text("a", encoding="utf-8")
    for cmd in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "-m", "i"],
    ):
        subprocess.run(["git", *cmd], cwd=path, check=True, capture_output=True)
    return path


def test_build_command_has_no_permission_bypass() -> None:
    cmd = build_command("agy", "gemini-4-neon-high", "json", prompt="do {x} work")
    assert cmd == [
        "agy",
        "--model=gemini-4-neon-high",
        "--output-format=json",
        "-p",
        "do {x} work",
    ]
    assert not any("dangerously" in a or "yolo" in a for a in cmd)


def test_template_rejects_dangerous_flag() -> None:
    with pytest.raises(ValueError, match="forbidden"):
        AntigravityCliAdapter(
            "agy",
            command_template=[
                "{binary}",
                "--model={model}",
                "--output-format={output_format}",
                "--dangerously-skip-permissions",
                "-p",
                "{prompt}",
            ],
        )


@pytest.mark.parametrize("parser_mode", ["json", "stream_json", "text"])
def test_text_only_runs_in_fresh_empty_temp_dir(tmp_path: Path, parser_mode: str) -> None:
    agy = fake_agy(tmp_path)
    project = repo(tmp_path / "proj")
    res = asyncio.run(adapter(agy, parser_mode).invoke(req(project, "text_only")))
    assert res.ok, res.error_detail
    ran_in = Path(str(seen(agy)["cwd"]))
    assert ran_in.resolve() != project.resolve()
    assert not ran_in.exists()  # çağrı sonrası silinir
    assert "hello" in res.raw_output
    if parser_mode != "text":
        assert (res.tokens_in, res.tokens_out) == (11, 5)


def test_read_only_runs_in_worktree_and_passes_when_unchanged(tmp_path: Path) -> None:
    agy = fake_agy(tmp_path)
    project = repo(tmp_path / "proj")
    res = asyncio.run(adapter(agy, "stream_json", tmp_path).invoke(req(project, "read_only")))
    assert res.ok, res.error_detail
    assert Path(str(seen(agy)["cwd"])).resolve() == project.resolve()


@pytest.mark.parametrize("mode", ["write", "modify"])
def test_read_only_violation_when_worktree_changes(tmp_path: Path, mode: str) -> None:
    agy = fake_agy(tmp_path, mode)
    project = repo(tmp_path / "proj")
    res = asyncio.run(adapter(agy, "json", tmp_path).invoke(req(project, "read_only")))
    assert res.error_kind == "crash"
    assert "policy violation" in res.error_detail


def test_read_only_refuses_hazard_files(tmp_path: Path) -> None:
    agy = fake_agy(tmp_path)
    project = repo(tmp_path / "proj")
    (project / ".env").write_text("K=1", encoding="utf-8")
    res = asyncio.run(adapter(agy, "json", tmp_path).invoke(req(project, "read_only")))
    assert res.error_kind == "crash"
    assert "rejected" in res.error_detail
    assert not (agy.parent / "argv.json").exists()  # ikili hiç başlatılmadı


def test_workspace_write_is_refused(tmp_path: Path) -> None:
    agy = fake_agy(tmp_path)
    res = asyncio.run(adapter(agy).invoke(req(tmp_path, "workspace_write")))
    assert res.error_kind == "crash"
    assert "workspace_write" in res.error_detail


@pytest.mark.parametrize(
    ("mode", "kind", "needle"),
    [
        ("auth", "auth_error", "agy login"),
        ("unknown_model", "crash", "agy models"),
        ("quota", "quota_limit", ""),
    ],
)
@pytest.mark.parametrize("parser_mode", ["json", "stream_json"])
def test_error_classification(
    tmp_path: Path, mode: str, kind: str, needle: str, parser_mode: str
) -> None:
    agy = fake_agy(tmp_path, mode)
    res = asyncio.run(adapter(agy, parser_mode).invoke(req(tmp_path, "text_only")))
    assert res.error_kind == kind
    assert needle in res.error_detail


def test_missing_binary_is_unavailable(tmp_path: Path) -> None:
    a = AntigravityCliAdapter(
        "agy", binary=str(tmp_path / "nope"), models={"pro": "gemini-4-neon-high"}
    )
    res = asyncio.run(a.invoke(req(tmp_path, "text_only")))
    assert res.error_kind == "unavailable"


def test_health_check(tmp_path: Path) -> None:
    agy = fake_agy(tmp_path)
    assert asyncio.run(adapter(agy).health_check()) is True
    assert (
        asyncio.run(AntigravityCliAdapter("a", binary=str(tmp_path / "x")).health_check()) is False
    )


def test_classify_agy_error_pure() -> None:
    assert classify_agy_error("please sign in")[0] == "auth_error"
    assert classify_agy_error("invalid model foo")[0] == "crash"
    assert classify_agy_error("boom")[0] == "crash"


def test_snapshot_detects_changes_and_ignores_noop(tmp_path: Path) -> None:
    project = repo(tmp_path / "p")
    first = asyncio.run(snapshot_worktree(project))
    assert asyncio.run(snapshot_worktree(project)) == first
    (project / "new.txt").write_text("n", encoding="utf-8")
    second = asyncio.run(snapshot_worktree(project))
    assert second != first
    (project / "new.txt").write_text("nn", encoding="utf-8")
    assert asyncio.run(snapshot_worktree(project)) != second


def test_snapshot_non_git_directory(tmp_path: Path) -> None:
    d = tmp_path / "plain"
    d.mkdir()
    (d / "x").write_text("1", encoding="utf-8")
    before = asyncio.run(snapshot_worktree(d))
    (d / "y").write_text("1", encoding="utf-8")
    assert asyncio.run(snapshot_worktree(d)) != before


def test_registry_builds_antigravity_and_forbids_gemini_fields() -> None:
    cfg = ProviderConfig.model_validate(
        {"driver": "google_antigravity_cli", "models": {"pro": "gemini-4-neon-high"}}
    )
    ad = build_adapter("agy", cfg)
    assert isinstance(ad, AntigravityCliAdapter)
    assert ad.capabilities.can_edit_files is False
    with pytest.raises(ValueError, match="google_gemini_cli"):
        ProviderConfig.model_validate(
            {
                "driver": "google_antigravity_cli",
                "models": {"pro": "gemini-4-neon-high"},
                "gemini_extensions": ["x"],
            }
        )


def test_environ_strips_gemini_isolation_vars_but_keeps_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_SANDBOX", "docker")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    env = adapter(fake_agy(tmp_path))._environ()  # pyright: ignore[reportPrivateUsage]
    assert "GEMINI_SANDBOX" not in env
    assert env["GEMINI_API_KEY"] == "k"
    assert os.environ.get("GEMINI_SANDBOX") == "docker"
    assert stat.S_ISREG(os.stat(fake_agy(tmp_path)).st_mode)


def test_snapshot_sees_top_level_ignored_entries(tmp_path: Path) -> None:
    project = repo(tmp_path / "p")
    (project / ".gitignore").write_text("build/\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=project, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "-m", "ig"],
        cwd=project,
        check=True,
        capture_output=True,
    )
    (project / "build").mkdir()
    (project / "build" / "o.bin").write_text("1", encoding="utf-8")
    first = asyncio.run(snapshot_worktree(project))
    (project / "build" / "o.bin").write_text("12345", encoding="utf-8")
    assert asyncio.run(snapshot_worktree(project)) != first


def test_snapshot_unreliable_when_git_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.drivers import antigravity_cli as mod

    project = repo(tmp_path / "p")

    async def hang(*_a: object, **_k: object) -> tuple[int | None, bytes]:
        return None, b""

    monkeypatch.setattr(mod, "_git_stream", hang)
    assert asyncio.run(snapshot_worktree(project)) is None


def test_read_only_no_false_violation_when_snapshot_unreliable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.drivers import antigravity_cli as mod

    agy = fake_agy(tmp_path, "write")
    project = repo(tmp_path / "proj")
    calls = {"n": 0}

    async def flaky(_w: Path) -> str | None:
        calls["n"] += 1
        return "x" if calls["n"] == 1 else None

    monkeypatch.setattr(mod, "snapshot_worktree", flaky)
    res = asyncio.run(adapter(agy, "json", tmp_path).invoke(req(project, "read_only")))
    assert "policy violation" not in res.error_detail
    assert "unreliable" in res.error_detail


def test_prompt_reaches_argv_not_stdin(tmp_path: Path) -> None:
    agy = fake_agy(tmp_path)
    r = InvokeRequest.model_validate(
        {
            "prompt": "PROMPT-{braces}-BODY",
            "system_prompt": "SYS",
            "workdir": tmp_path,
            "mode": "text_only",
            "model": "pro",
            "timeout_sec": 20,
        }
    )
    res = asyncio.run(adapter(agy).invoke(r))
    assert res.ok, res.error_detail
    argv = cast("list[str]", seen(agy)["argv"])
    assert argv[argv.index("-p") + 1] == "SYS\n\nPROMPT-{braces}-BODY"
    assert res.raw_output == f"hello {len('SYS\n\nPROMPT-{braces}-BODY')}"


def test_oversized_prompt_fails_loudly(tmp_path: Path) -> None:
    agy = fake_agy(tmp_path)
    big = req(tmp_path, prompt="x" * 100_001)
    res = asyncio.run(adapter(agy).invoke(big))
    assert res.error_kind == "crash"
    assert "prompt too large" in res.error_detail


def test_template_requires_prompt_placeholder() -> None:
    with pytest.raises(ValueError, match="prompt"):
        AntigravityCliAdapter(
            "agy",
            command_template=[
                "{binary}",
                "--model={model}",
                "--output-format={output_format}",
                "-p",
                "Follow the instructions above.",
            ],
        )
