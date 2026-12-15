import asyncio
import stat
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest, NormalizedEvent
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter, build_command, parse_stream

FIX = Path(__file__).parent.parent / "fixtures"


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def _req(
    mode: InvokeMode = "text_only",
    workdir: Path = Path("."),
    schema: dict[str, Any] | None = None,
    system: str = "",
    timeout: int = 30,
) -> InvokeRequest:
    return InvokeRequest(
        prompt="selam",
        system_prompt=system,
        workdir=workdir,
        mode=mode,
        model="fast",
        output_schema=schema,
        timeout_sec=timeout,
    )


def _lines(name: str) -> list[str]:
    return (FIX / name).read_text().splitlines()


def _fake_bin(tmp: Path, body: str) -> str:
    path = tmp / "fakeclaude"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def _adapter(binary: str) -> ClaudeCliAdapter:
    return ClaudeCliAdapter("claude", binary=binary, models={"fast": "claude-haiku-5-5"})


def test_command_common_flags() -> None:
    cmd = build_command("claude", "m1", _req())
    assert cmd[:2] == ["claude", "-p"]
    for flag in ("--verbose", "--no-session-persistence", "--strict-mcp-config", "--restricted"):
        assert flag in cmd
    assert "--bare" not in cmd
    assert cmd[cmd.index("--model") + 1] == "m1"
    assert cmd[cmd.index("--output-format") + 1] == "stream-json"


def test_command_modes() -> None:
    text = build_command("c", "m", _req("text_only"))
    assert text[text.index("--tools") + 1] == ""
    assert "--permission-mode" not in text
    ro = build_command("c", "m", _req("read_only"))
    assert ro[ro.index("--tools") + 1] == "Read,Grep,Glob"
    assert ro[ro.index("--permission-mode") + 1] == "dontAsk"
    ww = build_command("c", "m", _req("workspace_write"))
    assert ww[ww.index("--tools") + 1] == "Read,Grep,Glob,Edit,Write"
    assert ww[ww.index("--permission-mode") + 1] == "acceptEdits"
    assert "Bash" not in ww[ww.index("--tools") + 1]


def test_command_system_and_schema() -> None:
    cmd = build_command("c", "m", _req(system="sys", schema={"type": "object"}))
    assert cmd[cmd.index("--append-system-prompt") + 1] == "sys"
    assert cmd[cmd.index("--json-schema") + 1] == '{"type": "object"}'
    plain = build_command("c", "m", _req())
    assert "--append-system-prompt" not in plain
    assert "--json-schema" not in plain


def test_parse_success_fixture() -> None:
    state, events = parse_stream(_lines("claude_stream_success.jsonl"))
    assert state.result is not None
    assert state.result["structured_output"] == {"ok": True, "n": 2}
    assert state.rate_status == "allowed"
    assert state.resets_at is not None
    assert [e.kind for e in events] == ["tool_call"]
    assert events[0].raw_meta["tool"] == "StructuredOutput"


def test_parse_error_fixture_events_and_garbage() -> None:
    state, events = parse_stream(_lines("claude_stream_error.jsonl"))
    assert [e.kind for e in events] == ["thinking", "message", "file_change", "tool_call"]
    assert state.result is not None
    assert state.result["is_error"] is True


def test_parse_quota_fixture_warning() -> None:
    state, events = parse_stream(_lines("claude_stream_quota.jsonl"))
    assert [e.kind for e in events] == ["warning"]
    assert state.rate_status == "rejected"


def test_parse_robust() -> None:
    state, events = parse_stream(["", "{", "[1]", '{"type": "assistant", "message": 5}'])
    assert state.result is None
    assert events == []


def test_invoke_success(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_success.jsonl"
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\n')
    seen: list[NormalizedEvent] = []
    schema = {"type": "object", "required": ["ok"]}
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path, schema=schema), seen.append))
    assert res.ok, res.error_detail
    assert res.parsed_json == {"ok": True, "n": 2}
    assert res.tokens_in == 2 + 3815
    assert res.cached_tokens == 0
    assert res.tokens_out == 73
    assert res.exit_code == 0
    assert [e.kind for e in seen] == ["tool_call"]


def test_invoke_passes_prompt_and_args(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_success.jsonl"
    binary = _fake_bin(
        tmp_path, f'cat > "{tmp_path}/stdin.txt"\necho "$@" > "{tmp_path}/args.txt"\ncat "{fx}"\n'
    )
    res = run(_adapter(binary).invoke(_req("read_only", tmp_path)))
    assert res.ok
    assert (tmp_path / "stdin.txt").read_text() == "selam"
    args = (tmp_path / "args.txt").read_text()
    assert "claude-haiku-5-5" in args
    assert "dontAsk" in args


def test_invoke_schema_error(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_success.jsonl"
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\n')
    schema = {"type": "object", "required": ["missing"]}
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path, schema=schema)))
    assert res.error_kind == "schema_error"


def test_invoke_quota(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_quota.jsonl"
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\nexit 1\n')
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "quota_limit"
    assert res.quota_resets_at is not None
    assert int(res.quota_resets_at.timestamp()) == 1797168000
    assert res.quota_scope == "window"  # ADR-006 D3: sıfırlanma anı bildirildi → pencere


def test_invoke_quota_without_reset_has_no_scope(tmp_path: Path) -> None:
    lines = [ln for ln in _lines("claude_stream_quota.jsonl") if "rate_limit_event" not in ln]
    fx = tmp_path / "quota_no_reset.jsonl"
    fx.write_text("\n".join(lines) + "\n")
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\nexit 1\n')
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "quota_limit"
    assert res.quota_resets_at is None
    assert res.quota_scope is None  # K5: tür belirsiz


def test_invoke_non_quota_error_has_no_scope(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_error.jsonl"
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\nexit 1\n')
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "crash"
    assert res.quota_scope is None and res.quota_resets_at is None


def test_invoke_is_error_crash(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_error.jsonl"
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\nexit 1\n')
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "crash"
    assert "dahili" in res.error_detail


def test_invoke_no_result_nonzero_exit(tmp_path: Path) -> None:
    binary = _fake_bin(tmp_path, "cat > /dev/null\necho boom >&2\nexit 3\n")
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "crash"
    assert res.exit_code == 3
    assert "boom" in res.error_detail


def test_invoke_auth_from_stderr(tmp_path: Path) -> None:
    binary = _fake_bin(tmp_path, "cat > /dev/null\necho 'Not logged in' >&2\nexit 1\n")
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "auth_error"


def test_invoke_timeout(tmp_path: Path) -> None:
    binary = _fake_bin(tmp_path, "sleep 30\n")
    res = run(_adapter(binary).invoke(_req(workdir=tmp_path, timeout=1)))
    assert res.error_kind == "timeout"
    assert res.exit_code is None


def test_invoke_missing_binary(tmp_path: Path) -> None:
    res = run(_adapter(str(tmp_path / "yok")).invoke(_req(workdir=tmp_path)))
    assert res.error_kind == "unavailable"


def test_health_check(tmp_path: Path) -> None:
    assert run(_adapter(_fake_bin(tmp_path, "echo 2.1.346\n")).health_check()) is True
    assert run(_adapter(_fake_bin(tmp_path, "exit 1\n")).health_check()) is False
    assert run(_adapter(str(tmp_path / "yok")).health_check()) is False


def test_capabilities() -> None:
    caps = ClaudeCliAdapter("c").capabilities
    assert caps.model_family == "anthropic"
    assert caps.can_edit_files and caps.supports_json_schema and caps.supports_readonly_sandbox


def test_invoke_bad_workdir_is_crash_not_unavailable(tmp_path: Path) -> None:
    binary = _fake_bin(tmp_path, "echo hi\n")
    not_dir = tmp_path / "dosya"
    not_dir.write_text("x")
    res = run(_adapter(binary).invoke(_req(workdir=not_dir)))
    assert res.error_kind == "crash"


# --- ADR-008 D10: message_delta + deny_read_globs ---


def test_command_stream_text_and_deny_globs() -> None:
    base = build_command("claude", "m", _req())
    assert "--include-partial-messages" not in base
    assert "--disallowedTools" not in base
    req = _req().model_copy(
        update={"stream_text": True, "deny_read_globs": ("Read(**/.env*)", "Read(**/*.pem)")}
    )
    cmd = build_command("claude", "m", req)
    assert "--include-partial-messages" in cmd
    i = cmd.index("--disallowedTools")
    assert cmd[i + 1 :] == ["Read(**/.env*)", "Read(**/*.pem)"]


def test_command_many_deny_globs_stay_separate_args() -> None:
    rules = tuple(f"Read(**/pat{i})" for i in range(50))
    cmd = build_command("claude", "m", _req().model_copy(update={"deny_read_globs": rules}))
    assert cmd[cmd.index("--disallowedTools") + 1 :] == list(rules)


def test_partial_fixture_emits_ordered_deltas() -> None:
    state, events = parse_stream(_lines("claude_stream_partial.jsonl"), stream_text=True)
    deltas = [e for e in events if e.kind == "message_delta"]
    assert [d.summary for d in deltas] == ["Hello there", ", friend!"]
    assert [d.raw_meta["offset"] for d in deltas] == [0, 11]
    assert [e.kind for e in events] == ["message_delta", "message_delta", "message"]
    assert state.result is not None and state.result["result"] == "Hello there, friend!"


def test_partial_fixture_without_stream_text_has_no_delta() -> None:
    state, events = parse_stream(_lines("claude_stream_partial.jsonl"))
    assert [e.kind for e in events] == ["message"]
    assert state.result is not None and state.result["result"] == "Hello there, friend!"


def test_full_message_degrades_to_single_delta() -> None:
    _, events = parse_stream(_lines("claude_stream_success.jsonl"), stream_text=True)
    assert all(e.kind != "message_delta" or e.raw_meta["offset"] == 0 for e in events)
    _, plain = parse_stream(_lines("claude_stream_success.jsonl"))
    assert [e.kind for e in events if e.kind != "message_delta"] == [e.kind for e in plain]


def test_invoke_stream_text_result_unchanged(tmp_path: Path) -> None:
    fx = FIX / "claude_stream_partial.jsonl"
    binary = _fake_bin(tmp_path, f'cat > /dev/null\ncat "{fx}"\n')
    seen: list[NormalizedEvent] = []
    res = run(
        _adapter(binary).invoke(
            _req(workdir=tmp_path).model_copy(update={"stream_text": True}), seen.append
        )
    )
    assert res.ok and res.raw_output == "Hello there, friend!"
    assert [e.kind for e in seen] == ["message_delta", "message_delta", "message"]
    seen2: list[NormalizedEvent] = []
    res2 = run(_adapter(binary).invoke(_req(workdir=tmp_path), seen2.append))
    assert res2.raw_output == res.raw_output
    assert [e.kind for e in seen2] == ["message"]
