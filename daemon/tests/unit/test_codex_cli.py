import asyncio
import json
import stat
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, cast

from aios_daemon.contracts.blackboard import VerifierVerdict
from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest, InvokeResult, NormalizedEvent
from aios_daemon.drivers.codex_cli import (
    CodexCliAdapter,
    build_command,
    parse_stream,
    strict_schema,
)

FIX = Path(__file__).parent.parent / "fixtures"


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def _req(
    tmp: Path,
    mode: InvokeMode = "read_only",
    schema: dict[str, Any] | None = None,
    timeout: int = 20,
    system: str = "",
) -> InvokeRequest:
    return InvokeRequest(
        prompt="selam",
        system_prompt=system,
        workdir=tmp,
        mode=mode,
        model="fast",
        output_schema=schema,
        timeout_sec=timeout,
    )


def _fake(tmp: Path, body: str) -> str:
    p = tmp / "codex"
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def _adapter(binary: str) -> CodexCliAdapter:
    return CodexCliAdapter("codex", binary=binary, models={"fast": "gpt-x"})


# --- komut ---


def test_build_command_modes(tmp_path: Path) -> None:
    expect = {
        "read_only": "read-only",
        "text_only": "read-only",
        "workspace_write": "workspace-write",
    }
    for mode, sandbox in expect.items():
        cmd = build_command(
            "codex",
            _req(tmp_path, mode=mode),  # type: ignore[arg-type]
            "gpt-x",
            schema_path=None,
            last_message_path=tmp_path / "o.txt",
        )
        assert cmd[:3] == ["codex", "exec", "--json"]
        assert "--ephemeral" in cmd and "--skip-git-repo-check" in cmd
        assert cmd[cmd.index("-s") + 1] == sandbox
        assert cmd[cmd.index("-C") + 1] == str(tmp_path)
        assert cmd[cmd.index("-m") + 1] == "gpt-x"
        assert "--output-schema" not in cmd
        assert cmd[-1] == "-"
        assert "danger-full-access" not in cmd


def test_build_command_schema(tmp_path: Path) -> None:
    cmd = build_command(
        "codex",
        _req(tmp_path),
        "",
        schema_path=tmp_path / "s.json",
        last_message_path=tmp_path / "o",
    )
    assert cmd[cmd.index("--output-schema") + 1] == str(tmp_path / "s.json")
    assert "-m" not in cmd


# --- strict_schema ---


def _walk(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, dict):
        out.append(cast("dict[str, Any]", node))
        for v in cast("dict[str, Any]", node).values():
            out += _walk(v)
    elif isinstance(node, list):
        for v in cast("list[Any]", node):
            out += _walk(v)
    return out


def test_strict_schema_verifier_verdict() -> None:
    raw = VerifierVerdict.model_json_schema()
    before = json.dumps(raw, sort_keys=True)
    strict = strict_schema(raw)
    assert json.dumps(raw, sort_keys=True) == before  # saf
    bad = {"default", "maxLength", "title", "minimum", "maximum", "pattern", "format"}
    for node in _walk(strict):
        assert not (bad & set(node))
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
    assert "$defs" in strict
    assert "findings" in strict["required"]
    assert "maxLength" not in json.dumps(strict["properties"]["summary"])


def test_strict_schema_keeps_property_named_title() -> None:
    s = strict_schema(
        {"type": "object", "properties": {"title": {"type": "string", "default": "x"}}}
    )
    assert s["properties"] == {"title": {"type": "string"}}
    assert s["required"] == ["title"]


def test_strict_schema_recurses_anyof_items() -> None:
    s = strict_schema(
        {
            "type": "object",
            "properties": {
                "a": {
                    "anyOf": [
                        {"type": "object", "properties": {"x": {"type": "integer"}}},
                        {"type": "null"},
                    ]
                },
                "b": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"y": {"type": "string"}}},
                },
            },
        }
    )
    assert s["properties"]["a"]["anyOf"][0]["additionalProperties"] is False
    assert s["properties"]["b"]["items"]["required"] == ["y"]


# --- akış ---


def test_parse_success() -> None:
    st = parse_stream((FIX / "codex_success.jsonl").read_text(encoding="utf-8"))
    assert st.completed and not st.failed
    assert st.last_message == '{"answer": "tamam"}'
    assert (st.tokens_in, st.cached, st.tokens_out) == (1000, 400, 70)
    assert {e.kind for e in st.events} == {"tool_call", "thinking", "file_change", "message"}


def test_parse_failures() -> None:
    q = parse_stream((FIX / "codex_quota.jsonl").read_text(encoding="utf-8"))
    assert q.failed and "usage limit" in q.error
    t = parse_stream((FIX / "codex_turn_failed.jsonl").read_text(encoding="utf-8"))
    assert t.failed and t.error == "model exploded"


# --- uçtan uca ---


def test_invoke_success(tmp_path: Path) -> None:
    b = _fake(tmp_path, f'cat > "{tmp_path}/stdin.txt"\ncat "{FIX}/codex_success.jsonl"\n')
    events: list[NormalizedEvent] = []
    res = run(
        _adapter(b).invoke(
            _req(tmp_path, schema={"type": "object", "required": ["answer"]}, system="SYS"),
            events.append,
        )
    )
    assert res.ok, res.error_detail
    assert res.parsed_json == {"answer": "tamam"}
    assert (res.tokens_in, res.cached_tokens, res.tokens_out) == (1000, 400, 70)
    assert res.model == "gpt-x"
    assert (tmp_path / "stdin.txt").read_text(encoding="utf-8").startswith("SYS")
    assert len(events) == 4


def test_invoke_uses_output_file(tmp_path: Path) -> None:
    body = (
        'while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done\n'
        'echo "dosyadan" > "$out"\n'
        f'cat "{FIX}/codex_success.jsonl"\n'
    )
    res = run(_adapter(_fake(tmp_path, body)).invoke(_req(tmp_path)))
    assert res.ok and res.raw_output == "dosyadan"


def test_invoke_quota(tmp_path: Path) -> None:
    b = _fake(tmp_path, f'cat "{FIX}/codex_quota.jsonl"\nexit 1\n')
    res: InvokeResult = run(_adapter(b).invoke(_req(tmp_path)))
    assert res.error_kind == "quota_limit"
    assert res.exit_code == 1


def test_invoke_turn_failed_crash(tmp_path: Path) -> None:
    b = _fake(tmp_path, f'cat "{FIX}/codex_turn_failed.jsonl"\nexit 1\n')
    res = run(_adapter(b).invoke(_req(tmp_path)))
    assert res.error_kind == "crash" and "model exploded" in res.error_detail


def test_invoke_no_turn_nonzero_exit(tmp_path: Path) -> None:
    b = _fake(tmp_path, "echo boom >&2\nexit 3\n")
    res = run(_adapter(b).invoke(_req(tmp_path)))
    assert res.error_kind == "crash" and "boom" in res.error_detail


def test_invoke_timeout(tmp_path: Path) -> None:
    b = _fake(tmp_path, "sleep 30\n")
    res = run(_adapter(b).invoke(_req(tmp_path, timeout=1)))
    assert res.error_kind == "timeout" and res.exit_code is None


def test_invoke_missing_binary(tmp_path: Path) -> None:
    res = run(_adapter(str(tmp_path / "yok")).invoke(_req(tmp_path)))
    assert res.error_kind == "unavailable"


def test_schema_file_cleaned_and_strict(tmp_path: Path) -> None:
    body = (
        'while [ $# -gt 0 ]; do [ "$1" = "--output-schema" ] && cp "$2" '
        f'"{tmp_path}/seen.json"; shift; done\ncat "{FIX}/codex_success.jsonl"\n'
    )
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string", "title": "A"}},
    }
    res = run(_adapter(_fake(tmp_path, body)).invoke(_req(tmp_path, schema=schema)))
    assert res.ok
    seen = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert seen["additionalProperties"] is False
    assert "title" not in seen["properties"]["answer"]


def test_health_check(tmp_path: Path) -> None:
    assert run(_adapter(_fake(tmp_path, "echo codex 1.0\n")).health_check()) is True
    assert run(_adapter(str(tmp_path / "yok")).health_check()) is False


def test_workspace_write_rejected_without_process_or_circuit(tmp_path: Path) -> None:
    res = run(_adapter(str(tmp_path / "yok")).invoke(_req(tmp_path, mode="workspace_write")))
    assert res.error_kind == "crash"  # "unavailable" değil: havuz devre açmaz
    assert "workspace_write" in res.error_detail
    assert _adapter("codex").capabilities.can_edit_files is False


def test_message_item_becomes_single_delta_only_with_stream_text() -> None:
    text = (FIX / "codex_success.jsonl").read_text(encoding="utf-8")
    plain = parse_stream(text)
    assert all(e.kind != "message_delta" for e in plain.events)
    st = parse_stream(text, stream_text=True)
    deltas = [e for e in st.events if e.kind == "message_delta"]
    assert len(deltas) == 1
    assert deltas[0].summary == st.last_message and deltas[0].raw_meta["offset"] == 0
    assert st.last_message == plain.last_message
