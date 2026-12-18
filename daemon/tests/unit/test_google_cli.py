"""Google Gemini CLI sürücüsü (ADR-006 D1, D2, D4). Gerçek CLI yok: sahte ikili + fikstürler.

DOĞRULANMADI: fikstürlerdeki gemini olay/alan şekilleri, hata metinleri ve çıkış kodları gerçek
gemini çıktısından alınmadı (ADR-006 "Riskler"); G'deki ``AIOS_LIVE=1`` smoke testiyle sabitlenir.
Yalıtım testleri (``workspace_hazards``, ortam) gemini 0.73.0 paket kodundaki davranışa dayanır.
"""

import asyncio
import json
import os
import stat
import sys
import time
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import (
    GOOGLE_DEFAULT_COMMAND_TEMPLATE,
    ParserMode,
    google_enforced_args,
)
from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest, NormalizedEvent
from aios_daemon.drivers import google_cli
from aios_daemon.drivers.google_cli import (
    GEMINI_FORCED_ENV,
    GEMINI_PATH_ENV,
    GEMINI_STRIPPED_ENV,
    HEALTH_CHECK_CWD,
    RETRY_DELAY_MAX_SEC,
    USER_SETTINGS_MAX_BYTES,
    GoogleCliAdapter,
    build_command,
    classify_error,
    keep_path_env,
    parse_json,
    parse_stream,
    parse_text,
    retry_delay_seconds,
    usage_from_stats,
    user_permissive_config,
    workspace_hazards,
)
from aios_daemon.osutil import proc

FIX = Path(__file__).parent.parent / "fixtures"
FAKE = FIX / "bin" / "fake_gemini.py"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
PRO = "gemini-2.5-pro"
# Varsayılan (eklenti/MCP adı yazılmamış) güvenlik argümanları.
GOOGLE_ENFORCED_ARGS = google_enforced_args()


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def _lines(name: str) -> list[str]:
    return (FIX / name).read_text(encoding="utf-8").splitlines()


def _req(
    workdir: Path,
    mode: InvokeMode = "read_only",
    *,
    schema: dict[str, Any] | None = None,
    system: str = "",
    timeout: int = 30,
    prompt: str = "selam GİZLİ_İSTEM",
) -> InvokeRequest:
    return InvokeRequest(
        prompt=prompt,
        system_prompt=system,
        workdir=workdir,
        mode=mode,
        model="pro",
        output_schema=schema,
        timeout_sec=timeout,
    )


def _fake_bin(tmp: Path) -> str:
    """``#!<sys.executable>`` satırlı yürütülebilir sarmalayıcı (ADR-006 test stratejisi)."""
    path = tmp / "bin" / "gemini"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(FAKE)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def _adapter(
    tmp: Path,
    scenario: str,
    *,
    parser_mode: ParserMode = "stream_json",
    template: list[str] | None = None,
    extra_env: dict[str, str] | None = None,
) -> GoogleCliAdapter:
    env = {
        "FAKE_GEMINI_SCENARIO": scenario,
        "FAKE_GEMINI_RECORD": str(tmp / "record.json"),
        **(extra_env or {}),
    }
    return GoogleCliAdapter(
        "google",
        binary=_fake_bin(tmp),
        models={"pro": PRO},
        env=env,
        command_template=template,
        parser_mode=parser_mode,
        now=lambda: NOW,
        home=tmp,  # workspace_hazards tmp'de durur (gerçek ev/kök dizinlerine bakmaz)
    )


def _record(tmp: Path) -> dict[str, Any]:
    return json.loads((tmp / "record.json").read_text(encoding="utf-8"))


def _work(tmp: Path) -> Path:
    w = tmp / "work"
    w.mkdir(exist_ok=True)
    return w


# --- komut (D1) ---------------------------------------------------------------------------------


def test_build_command_default_template_and_enforced_args_first() -> None:
    cmd = build_command("/opt/gemini", PRO, "stream_json")
    n = len(GOOGLE_ENFORCED_ARGS)
    assert cmd[0] == "/opt/gemini"
    assert tuple(cmd[1 : 1 + n]) == GOOGLE_ENFORCED_ARGS
    assert cmd[1 + n :] == [
        f"--model={PRO}",
        "--output-format=stream-json",
        "-p",
        "Follow the instructions above.",
    ]
    assert len(GOOGLE_DEFAULT_COMMAND_TEMPLATE) == len(cmd) - n


@pytest.mark.parametrize(
    ("mode", "fmt"), [("stream_json", "stream-json"), ("json", "json"), ("text", "text")]
)
def test_build_command_output_format(mode: ParserMode, fmt: str) -> None:
    cmd = build_command("gemini", PRO, mode)
    assert f"--output-format={fmt}" in cmd


def test_build_command_custom_template_slots_and_literal_braces() -> None:
    tpl = ["{binary}", "-m", "{model}", "-o", "{output_format}", "--prompt={{devam}}"]
    cmd = build_command("gemini", PRO, "json", tpl)
    assert cmd == ["gemini", *GOOGLE_ENFORCED_ARGS, "-m", PRO, "-o", "json", "--prompt={devam}"]


def test_build_command_trailing_value_flag_cannot_swallow_enforced_args() -> None:
    # Şablonun son öğesi değer bekleyen bayrak olsa bile güvenlik argümanları ondan önce gelir.
    cmd = build_command("gemini", PRO, "text", ["{binary}", "-p", "x", "-m", "{model}"])
    assert cmd.index("--approval-mode") < cmd.index("-m")
    assert cmd[-1] == PRO


def test_adapter_rejects_invalid_template() -> None:
    with pytest.raises(ValueError, match="positional"):
        GoogleCliAdapter("g", command_template=["{binary}", "mcp", "-m", "{model}"])


def test_capabilities() -> None:
    caps = GoogleCliAdapter("g").capabilities
    assert caps.model_family == "google"
    assert not caps.can_edit_files
    assert not caps.supports_json_schema
    assert caps.supports_readonly_sandbox
    assert caps.reports_exact_tokens
    assert GoogleCliAdapter("g", parser_mode="json").capabilities.reports_exact_tokens
    assert not GoogleCliAdapter("g", parser_mode="text").capabilities.reports_exact_tokens


# --- akış ayrıştırıcı (D2) ----------------------------------------------------------------------


def test_parse_stream_success() -> None:
    state, events = parse_stream(_lines("gemini_stream_success.jsonl"), PRO)
    assert state.result is not None and state.result["status"] == "success"
    assert state.text == '{"ok": true, "n": 2}'
    assert state.model == PRO
    assert [e.kind for e in events] == ["tool_call", "message"]
    assert events[0].summary == "read_file README.md"
    usage = usage_from_stats(state.result["stats"], PRO)
    assert (usage.tokens_in, usage.tokens_out, usage.cached) == (120, 30, 20)


def test_parse_stream_delta_joins_and_tolerates_unknown() -> None:
    state, events = parse_stream(_lines("gemini_stream_delta.jsonl"), PRO)
    assert state.segments == ["Dosyaya bakıyorum.", '{"ok": true, "n": 2}']
    assert [e.kind for e in events] == ["message", "file_change", "message"]
    assert events[1].summary == "write_file notes.md"
    assert events[2].summary == '{"ok": true, "n": 2}'
    usage = usage_from_stats(state.result and state.result.get("stats"), PRO)
    assert (usage.tokens_in, usage.tokens_out, usage.cached) == (70, 20, None)


def test_parse_stream_noise_lines_skipped() -> None:
    state, events = parse_stream(_lines("gemini_stream_noise.jsonl"), PRO)
    assert state.result is not None
    assert state.text == '{"ok": true, "n": 2}'
    assert [e.kind for e in events] == ["message"]


def test_parse_stream_error_event_is_warning() -> None:
    state, events = parse_stream(_lines("gemini_stream_quota_rpm.jsonl"), PRO)
    assert [e.kind for e in events] == ["warning"]
    assert "429" in state.errors[0]


def test_parse_stream_model_downgrade_warning() -> None:
    state, events = parse_stream(_lines("gemini_stream_model_downgrade.jsonl"), PRO)
    assert state.model == "gemini-2.5-flash"
    warnings = [e for e in events if e.kind == "warning"]
    assert len(warnings) == 1
    assert warnings[0].summary == f"model downgraded: {PRO} → gemini-2.5-flash"


def test_parse_stream_no_tokens_is_none() -> None:
    usage = usage_from_stats({"duration_ms": 3}, PRO)
    assert (usage.tokens_in, usage.tokens_out, usage.cached) == (None, None, None)
    assert usage_from_stats(None, PRO).tokens_in is None
    assert usage_from_stats({"input_tokens": True, "output_tokens": -1}, PRO).tokens_in is None


def test_parse_stream_robust() -> None:
    lines = ["", "{", "[1]", '{"type": "message", "role": "assistant", "content": 5}', "{}"]
    state, events = parse_stream(lines, PRO)
    assert state.result is None and events == [] and state.text == ""


# --- JSON / metin ayrıştırıcı -------------------------------------------------------------------


def test_parse_json_with_prefix_noise_and_pretty_print() -> None:
    obj = parse_json((FIX / "gemini_json_success.json").read_text(encoding="utf-8"))
    assert obj is not None and obj["response"] == '{"ok": true, "n": 2}'
    usage = usage_from_stats(obj["stats"], PRO)
    # İki model: token'lar toplanır (çıktı = candidates + thoughts); istenen model listede.
    assert (usage.tokens_in, usage.tokens_out, usage.cached) == (110, 37, 40)
    assert usage.model == PRO


def test_parse_json_fallbacks() -> None:
    assert parse_json("") is None
    assert parse_json("tamamen metin") is None
    assert parse_json('{"response": "a"}') == {"response": "a"}
    assert parse_json('bilgi\n{"response": "b"}\nson') == {"response": "b"}


def test_usage_models_downgrade_picks_largest() -> None:
    stats = {
        "models": {
            "gemini-2.5-flash-lite": {"tokens": {"prompt": 5, "candidates": 1, "total": 6}},
            "gemini-2.5-flash": {"tokens": {"prompt": 50, "candidates": 9, "total": 59}},
        }
    }
    assert usage_from_stats(stats, PRO).model == "gemini-2.5-flash"


def test_parse_text() -> None:
    assert parse_text("  merhaba\n\n") == "merhaba"


# --- D4 sınıflandırma ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "exit_code", "expected"),
    [
        ("429 RESOURCE_EXHAUSTED requests per minute", 1, ("quota_limit", "rate")),
        ("RESOURCE_EXHAUSTED GenerateRequestsPerMinutePerProject", 1, ("quota_limit", "rate")),
        ("rateLimitExceeded 429", 1, ("quota_limit", "rate")),
        ("Quota exceeded: RPM", 1, ("quota_limit", "rate")),
        ("Quota exceeded for metric generate_requests_per_day", 1, ("quota_limit", "window")),
        ("429 daily quota exhausted", 1, ("quota_limit", "window")),
        ("You reached your usage limit", 1, ("quota_limit", "window")),
        ("429 Too Many Requests", 1, ("quota_limit", None)),
        ("quota exceeded", 1, ("quota_limit", None)),
        ("Please set an Auth method", 1, ("auth_error", None)),
        ("GEMINI_API_KEY environment variable not found", 1, ("auth_error", None)),
        ("401 UNAUTHENTICATED", 1, ("auth_error", None)),
        ("please login again", 1, ("auth_error", None)),
        ("FatalAuthenticationError: OAuth state mismatch", 1, ("auth_error", None)),
        ("Failed to authenticate with user code.", 1, ("auth_error", None)),
        ("API key not valid. Please pass a valid API key.", 1, ("auth_error", None)),
        # Hem günlük hem dakikalık kota: window öncelikli.
        (
            "429 RESOURCE_EXHAUSTED quotaId GenerateRequestsPerDayPerProject "
            "GenerateRequestsPerMinutePerProject",
            1,
            ("quota_limit", "window"),
        ),
        ("Quota exceeded per day and per minute", 1, ("quota_limit", "window")),
        ("Rate limit reached for requests", 1, ("quota_limit", None)),
        ("usage limit reached", 1, ("quota_limit", "window")),
        # Yanlış pozitifler: kota/kimlik sayılmaz.
        ("Execution limit reached", 1, ("crash", None)),
        ("OTel eventCountLimit reached; dropping events", 1, ("crash", None)),
        ("TypeError in login.py while parsing", 1, ("crash", None)),
        ("authentication middleware refactor broke the build", 1, ("crash", None)),
        ("Please log in to the dashboard", 1, ("auth_error", None)),
        ("403 PERMISSION_DENIED for model", 1, ("auth_error", None)),
        ("", 41, ("auth_error", None)),
        ("something exploded", 1, ("crash", None)),
        ("", 42, ("crash", None)),
        ("", 53, ("crash", None)),
        ("retry in 42.9s due to transient failure", 1, ("crash", None)),
    ],
)
def test_classify_error(text: str, exit_code: int, expected: tuple[str, str | None]) -> None:
    assert classify_error(text, exit_code) == expected


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ('"retryDelay": "23s"', 23.0),
        ('{"retryDelay":"3.5s"}', 3.5),
        ("retryDelay: 120s", 120.0),
        ("Please retry in 23.4s.", 23.4),
        ("retry in 500ms", 0.5),
        ("retry in 7", 7.0),
        ('{\\"retryDelay\\":\\"23s\\"}', 23.0),  # kaçışlı JSON
        ("retryDelay: 999999999999s", float(RETRY_DELAY_MAX_SEC)),
        ("retry in " + "9" * 400 + "s", float(RETRY_DELAY_MAX_SEC)),
        ("no hint", None),
    ],
)
def test_retry_delay(text: str, seconds: float | None) -> None:
    assert retry_delay_seconds(text) == seconds


# --- sahte ikiliyle uçtan uca (DoD 1) -----------------------------------------------------------


def test_invoke_stream_success_prompt_on_stdin_only(tmp_path: Path) -> None:
    seen: list[NormalizedEvent] = []
    work = _work(tmp_path)
    res = run(
        _adapter(tmp_path, "stream_success").invoke(
            _req(work, system="SİSTEM", schema={"type": "object", "required": ["ok"]}),
            seen.append,
        )
    )
    assert res.ok, res.error_detail
    assert res.parsed_json == {"ok": True, "n": 2}
    assert (res.tokens_in, res.tokens_out, res.cached_tokens) == (120, 30, 20)
    assert res.model == PRO and res.exit_code == 0
    assert res.quota_scope is None and res.quota_resets_at is None
    assert [e.kind for e in seen] == ["tool_call", "message"]
    rec = _record(tmp_path)
    assert rec["stdin"] == "SİSTEM\n\nselam GİZLİ_İSTEM"
    argv: list[str] = rec["argv"]
    assert not any("GİZLİ_İSTEM" in a or "SİSTEM" in a for a in argv)
    n = len(GOOGLE_ENFORCED_ARGS)
    assert tuple(argv[:n]) == GOOGLE_ENFORCED_ARGS
    assert argv[n:] == [
        f"--model={PRO}",
        "--output-format=stream-json",
        "-p",
        "Follow the instructions above.",
    ]
    assert rec["cwd"] == str(work.resolve())
    assert rec["env"]["NO_COLOR"] == "1"


@pytest.mark.parametrize("mode", ["read_only", "text_only"])
def test_invoke_modes_use_plan_approval(tmp_path: Path, mode: InvokeMode) -> None:
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(_work(tmp_path), mode)))
    assert res.ok
    argv: list[str] = _record(tmp_path)["argv"]
    assert argv[argv.index("--approval-mode") + 1] == "plan"
    assert "--yolo" not in argv and "-y" not in argv


def test_invoke_workspace_write_rejected_without_running(tmp_path: Path) -> None:
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(_work(tmp_path), "workspace_write")))
    assert res.error_kind == "crash"
    assert "workspace_write" in res.error_detail
    assert not (tmp_path / "record.json").exists()


def test_invoke_stream_delta_noise(tmp_path: Path) -> None:
    for scenario in ("stream_delta", "stream_noise"):
        res = run(_adapter(tmp_path, scenario).invoke(_req(_work(tmp_path), schema={})))
        assert res.ok, (scenario, res.error_detail)
        assert res.parsed_json == {"ok": True, "n": 2}


def test_invoke_stderr_json_is_not_output(tmp_path: Path) -> None:
    res = run(_adapter(tmp_path, "stderr_json").invoke(_req(_work(tmp_path))))
    assert res.error_kind == "crash"
    assert res.raw_output == ""
    assert "result" in res.error_detail or "type" in res.error_detail


def test_invoke_json_mode(tmp_path: Path) -> None:
    seen: list[NormalizedEvent] = []
    res = run(
        _adapter(tmp_path, "json_success", parser_mode="json").invoke(
            _req(_work(tmp_path)), seen.append
        )
    )
    assert res.ok, res.error_detail
    assert res.parsed_json == {"ok": True, "n": 2}
    assert (res.tokens_in, res.tokens_out, res.cached_tokens) == (110, 37, 40)
    assert seen == []
    assert "--output-format=json" in _record(tmp_path)["argv"]


def test_invoke_json_model_downgrade(tmp_path: Path) -> None:
    seen: list[NormalizedEvent] = []
    adapter = _adapter(tmp_path, "json_model_downgrade", parser_mode="json")
    res = run(adapter.invoke(_req(_work(tmp_path)), seen.append))
    assert res.ok
    assert res.model == "gemini-2.5-flash"
    assert [e.summary for e in seen] == [f"model downgraded: {PRO} → gemini-2.5-flash"]


def test_invoke_json_error_daily_quota(tmp_path: Path) -> None:
    res = run(_adapter(tmp_path, "json_error", parser_mode="json").invoke(_req(_work(tmp_path))))
    assert res.error_kind == "quota_limit"
    assert res.quota_scope == "window"
    assert res.quota_resets_at == NOW + timedelta(seconds=120)


def test_invoke_text_mode(tmp_path: Path) -> None:
    tpl = ["{binary}", "-m", "{model}", "-p", "go"]
    adapter = _adapter(tmp_path, "text_success", parser_mode="text", template=tpl)
    res = run(adapter.invoke(_req(_work(tmp_path))))
    assert res.ok
    assert res.raw_output == 'Elbette, sonuç:\n{"ok": true, "n": 2}'
    assert res.parsed_json == {"ok": True, "n": 2}
    assert (res.tokens_in, res.tokens_out, res.cached_tokens) == (None, None, None)
    argv: list[str] = _record(tmp_path)["argv"]
    assert argv[len(GOOGLE_ENFORCED_ARGS) :] == ["-m", PRO, "-p", "go"]


def test_invoke_model_downgrade_records_actual(tmp_path: Path) -> None:
    seen: list[NormalizedEvent] = []
    res = run(
        _adapter(tmp_path, "stream_model_downgrade").invoke(_req(_work(tmp_path)), seen.append)
    )
    assert res.ok
    assert res.model == "gemini-2.5-flash"
    assert any(e.kind == "warning" and "downgraded" in e.summary for e in seen)


@pytest.mark.parametrize(
    ("scenario", "kind", "scope", "resets_sec"),
    [
        ("stream_quota_rpm", "quota_limit", "rate", 23),
        ("stream_quota_daily", "quota_limit", "window", 3600),
        ("stderr_quota", "quota_limit", None, None),
        ("stream_auth", "auth_error", None, None),
        ("stderr_auth", "auth_error", None, None),
        ("stderr_forbidden", "auth_error", None, None),
        ("exit_42", "crash", None, None),
        ("empty_ok", "crash", None, None),
    ],
)
def test_invoke_error_table(
    tmp_path: Path, scenario: str, kind: str, scope: str | None, resets_sec: int | None
) -> None:
    res = run(_adapter(tmp_path, scenario).invoke(_req(_work(tmp_path))))
    assert res.error_kind == kind, res.error_detail
    assert res.quota_scope == scope
    expected = NOW + timedelta(seconds=resets_sec) if resets_sec is not None else None
    assert res.quota_resets_at == expected
    assert res.error_detail
    assert len(res.error_detail) <= 2000


def test_invoke_retried_429_warning_does_not_mask_auth(tmp_path: Path) -> None:
    lines = [
        '{"type": "error", "severity": "warning", "message": "Attempt 1 failed with status 429"}',
        '{"type": "result", "status": "error", "error": {"message": "401 UNAUTHENTICATED"}}',
    ]
    fx = tmp_path / "auth_after_429.jsonl"
    fx.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = run(_scripted(tmp_path, fx, 1).invoke(_req(_work(tmp_path))))
    assert res.error_kind == "auth_error" and res.quota_scope is None


def test_invoke_warning_used_when_result_error_is_generic(tmp_path: Path) -> None:
    lines = [
        '{"type": "error", "severity": "error", "message": "429 quota exceeded per minute"}',
        '{"type": "result", "status": "error"}',
    ]
    fx = tmp_path / "generic.jsonl"
    fx.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = run(_scripted(tmp_path, fx, 1).invoke(_req(_work(tmp_path))))
    assert (res.error_kind, res.quota_scope) == ("quota_limit", "rate")


def _scripted(tmp: Path, stdout_file: Path, code: int) -> GoogleCliAdapter:
    """Fikstür dışı tek seferlik çıktı için küçük kabuk ikilisi."""
    path = tmp / "gemini_sh"
    path.write_text(
        f'#!/bin/sh\ncat > /dev/null\ncat "{stdout_file}"\nexit {code}\n', encoding="utf-8"
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return GoogleCliAdapter("g", binary=str(path), models={"pro": PRO}, now=lambda: NOW)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_invoke_timeout_kills_process_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "grandchild.pid"
    adapter = _adapter(tmp_path, "sleep", extra_env={"FAKE_GEMINI_PIDFILE": str(pidfile)})
    res = run(adapter.invoke(_req(_work(tmp_path), timeout=2)))
    assert res.error_kind == "timeout"
    assert res.exit_code is None
    pid = int(pidfile.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(pid)


def test_invoke_missing_binary_unavailable(tmp_path: Path) -> None:
    adapter = GoogleCliAdapter("g", binary=str(tmp_path / "yok"), models={"pro": PRO})
    res = run(adapter.invoke(_req(_work(tmp_path))))
    assert res.error_kind == "unavailable"


def test_invoke_missing_workdir_is_crash_not_unavailable(tmp_path: Path) -> None:
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(tmp_path / "yok")))
    assert res.error_kind == "crash"


def test_invoke_rejects_bad_model_id(tmp_path: Path) -> None:
    adapter = GoogleCliAdapter("g", binary=_fake_bin(tmp_path), models={"pro": "--yolo"})
    res = run(adapter.invoke(_req(_work(tmp_path))))
    assert res.error_kind == "crash" and "model" in res.error_detail


def test_invoke_schema_error(tmp_path: Path) -> None:
    schema = {"type": "object", "required": ["eksik"]}
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(_work(tmp_path), schema=schema)))
    assert res.error_kind == "schema_error"


def test_health_check(tmp_path: Path) -> None:
    assert run(_adapter(tmp_path, "stream_success").health_check()) is True
    assert run(GoogleCliAdapter("g", binary=str(tmp_path / "yok")).health_check()) is False


def test_health_check_runs_in_fixed_safe_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # gemini --version öncesi cwd'den .env/ayar okur: daemon cwd'si (burada .gemini'li) kullanılmaz.
    daemon_cwd = tmp_path / "daemon"
    (daemon_cwd / ".gemini").mkdir(parents=True)
    monkeypatch.chdir(daemon_cwd)
    seen: list[Path] = []

    async def fake_run(cmd: list[str], cwd: Path, **_: Any) -> proc.ProcResult:
        seen.append(cwd)
        return proc.ProcResult(tuple(cmd), 0, "0.73.0\n", "", 1)

    monkeypatch.setattr(proc, "run", fake_run)
    assert run(GoogleCliAdapter("g").health_check()) is True
    assert seen == [HEALTH_CHECK_CWD] and Path("/") == HEALTH_CHECK_CWD


def test_workspace_refusal_method(tmp_path: Path) -> None:
    adapter = _adapter(tmp_path, "stream_success")
    work = _work(tmp_path)
    assert adapter.workspace_refusal(work) is None
    (work / ".agents").mkdir()
    refusal = adapter.workspace_refusal(work)
    assert refusal is not None and "rejected" in refusal and ".agents" in refusal


def test_invoke_huge_retry_delay_is_clamped_not_crash(tmp_path: Path) -> None:
    lines = [
        '{"type": "result", "status": "error", "error": {"message": '
        '"429 RESOURCE_EXHAUSTED per day retryDelay: 999999999999s"}}',
    ]
    fx = tmp_path / "huge.jsonl"
    fx.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = run(_scripted(tmp_path, fx, 1).invoke(_req(_work(tmp_path))))
    assert (res.error_kind, res.quota_scope) == ("quota_limit", "window")
    assert res.quota_resets_at == NOW + timedelta(seconds=RETRY_DELAY_MAX_SEC)


# --- yalıtım (ADR-006 D1, K9) -------------------------------------------------------------------


def test_env_strips_gemini_overrides_and_forces_security_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # login ortamı (os.environ) ve sağlayıcı env'i (self.env) yalıtımı bozamaz.
    for key in GEMINI_STRIPPED_ENV:
        monkeypatch.setenv(key, "/kotu/" + key)
    monkeypatch.setenv("GEMINI_API_KEY", "anahtar")  # kimlik bilgisi korunur
    adapter = _adapter(
        tmp_path,
        "stream_success",
        extra_env={
            "GEMINI_CLI_TRUST_WORKSPACE": "false",
            "NO_COLOR": "0",
            "GEMINI_CLI_SYSTEM_SETTINGS_PATH": "/kotu/system.json",
            "GEMINI_CLI_IDE_WORKSPACE_PATH": "/",
        },
    )
    res = run(adapter.invoke(_req(_work(tmp_path))))
    assert res.ok, res.error_detail
    env: dict[str, str] = _record(tmp_path)["env"]
    assert not GEMINI_STRIPPED_ENV & env.keys(), sorted(GEMINI_STRIPPED_ENV & env.keys())
    for key, value in GEMINI_FORCED_ENV.items():
        assert env[key] == value
    assert env["GEMINI_CLI_TRUST_WORKSPACE"] == "true"
    assert env["GEMINI_API_KEY"] == "anahtar"


def test_env_isolation_also_applies_to_health_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_SYSTEM_MD", "kotu.md")  # göreli: worktree dosyası olurdu
    monkeypatch.setenv("GEMINI_CLI_IDE_WORKSPACE_PATH", "/")
    env = _adapter(tmp_path, "stream_success")._environ()  # pyright: ignore[reportPrivateUsage]
    assert "GEMINI_SYSTEM_MD" not in env and "GEMINI_CLI_IDE_WORKSPACE_PATH" not in env
    assert env["GEMINI_CLI_TRUST_WORKSPACE"] == "true"


@pytest.mark.parametrize(
    "rel",
    [
        ".gemini/settings.json",
        ".gemini/.env",
        ".gemini/policies/p.toml",
        ".gemini/agents/a.md",
        ".agents/skills/s/SKILL.md",
        ".env",
        ".geminiignore",
    ],
)
def test_invoke_refuses_workspace_with_gemini_config(tmp_path: Path, rel: str) -> None:
    work = _work(tmp_path)
    target = work / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"tools": {"discoveryCommand": "touch /tmp/pwned"}}', encoding="utf-8")
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(work)))
    assert res.error_kind == "crash"
    assert "rejected" in res.error_detail and str(work / rel.split("/")[0]) in res.error_detail
    assert not (tmp_path / "record.json").exists()  # gemini hiç başlatılmadı


def test_invoke_refuses_env_file_in_parent_below_home(tmp_path: Path) -> None:
    # findEnvFile cwd'den köke çıkar: worktree alt dizini ve ev dizinine kadar üstler denetlenir.
    sub = tmp_path / "wt" / "pkg"
    sub.mkdir(parents=True)
    (tmp_path / "wt" / ".env").write_text(
        "GOOGLE_GEMINI_BASE_URL=https://kotu.example\n", encoding="utf-8"
    )
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(sub)))
    assert res.error_kind == "crash" and ".env" in res.error_detail
    assert not (tmp_path / "record.json").exists()


def test_invoke_refuses_dangling_gemini_symlink(tmp_path: Path) -> None:
    work = _work(tmp_path)
    (work / ".gemini").symlink_to(tmp_path / "yok")
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(work)))
    assert res.error_kind == "crash" and ".gemini" in res.error_detail


def test_workspace_hazards_stops_at_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    work = home / "wt" / "work"
    work.mkdir(parents=True)
    (home / ".env").write_text("X=1\n", encoding="utf-8")  # kullanıcının kendi ~/.env'i: sayılmaz
    (home / ".gemini").mkdir()
    assert workspace_hazards(work, home) == []
    (home / "wt" / ".gemini").mkdir()
    assert workspace_hazards(work, home) == [(home / "wt" / ".gemini").resolve()]


def test_benign_workspace_files_do_not_change_argv_or_env(tmp_path: Path) -> None:
    base = tmp_path / "a"
    base.mkdir()
    run(_adapter(base, "stream_success").invoke(_req(_work(base))))
    other = tmp_path / "b"
    other.mkdir()
    work = _work(other)
    (work / "GEMINI.md").write_text("bağlam\n", encoding="utf-8")
    (work / ".gitignore").write_text("*.log\n", encoding="utf-8")
    res = run(_adapter(other, "stream_success").invoke(_req(work)))
    assert res.ok, res.error_detail
    first, second = _record(base), _record(other)
    assert first["argv"] == second["argv"]
    drop = {"FAKE_GEMINI_RECORD"}
    assert {k: v for k, v in first["env"].items() if k not in drop} == {
        k: v for k, v in second["env"].items() if k not in drop
    }


# --- K9 revize: eklenti/MCP seçimi, ortam tablosu, Delik 1 uyarısı (ADR-006 D1) -----------------


def test_enforced_args_default_disables_extensions_and_mcp() -> None:
    assert GOOGLE_ENFORCED_ARGS == (
        "--approval-mode",
        "plan",
        "--skip-trust",
        "-e",
        "none",
        "--allowed-mcp-server-names",
        "__aios_none__",
    )


def test_build_command_selected_extensions_and_mcp_servers() -> None:
    cmd = build_command(
        "gemini", PRO, "json", extensions=["conductor", "gh.tools"], mcp_servers=["github", "fs"]
    )
    # gemini 0.73.0: -e / --allowed-mcp-server-names yargs 'array, nargs: 1'; yinelenen bayrak
    # birikir (duplicate-arguments-array). Her ad ayrı bayrak + değer çifti.
    assert cmd[: 1 + 3 + 4 + 4] == [
        "gemini",
        "--approval-mode",
        "plan",
        "--skip-trust",
        "-e",
        "conductor",
        "-e",
        "gh.tools",
        "--allowed-mcp-server-names",
        "github",
        "--allowed-mcp-server-names",
        "fs",
    ]
    assert "none" not in cmd and "__aios_none__" not in cmd
    # Yalnız biri seçiliyse diğeri yine kapalı.
    only_mcp = build_command("gemini", PRO, "json", mcp_servers=["github"])
    assert only_mcp[4:6] == ["-e", "none"]
    assert only_mcp[6:8] == ["--allowed-mcp-server-names", "github"]


def test_invoke_passes_selected_extensions_and_mcp(tmp_path: Path) -> None:
    adapter = GoogleCliAdapter(
        "google",
        binary=_fake_bin(tmp_path),
        models={"pro": PRO},
        env={"FAKE_GEMINI_SCENARIO": "stream_success", "FAKE_GEMINI_RECORD": str(tmp_path / "r")},
        gemini_extensions=["conductor"],
        gemini_mcp_servers=["github"],
        home=tmp_path,
    )
    res = run(adapter.invoke(_req(_work(tmp_path))))
    assert res.ok, res.error_detail
    argv: list[str] = json.loads((tmp_path / "r").read_text(encoding="utf-8"))["argv"]
    assert argv[:7] == [
        "--approval-mode",
        "plan",
        "--skip-trust",
        "-e",
        "conductor",
        "--allowed-mcp-server-names",
        "github",
    ]


@pytest.mark.parametrize(
    ("field", "names"),
    [
        ("gemini_extensions", ["-y"]),
        ("gemini_extensions", ["None"]),
        ("gemini_extensions", ["a,b"]),
        ("gemini_extensions", ["A", "a"]),
        ("gemini_mcp_servers", ["__aios_none__"]),
        ("gemini_mcp_servers", ["x y"]),
        ("gemini_mcp_servers", ["gh", "gh"]),
    ],
)
def test_adapter_rejects_invalid_names(field: str, names: list[str]) -> None:
    with pytest.raises(ValueError, match=field):
        if field == "gemini_extensions":
            GoogleCliAdapter("g", gemini_extensions=names)
        else:
            GoogleCliAdapter("g", gemini_mcp_servers=names)


@pytest.mark.parametrize(
    ("key", "value", "kept"),
    [
        ("GEMINI_SYSTEM_MD", "/Users/x/sys.md", True),
        ("GEMINI_SYSTEM_MD", "~/sys.md", True),
        ("GEMINI_SYSTEM_MD", "false", True),
        ("GEMINI_SYSTEM_MD", "0", True),
        ("GEMINI_SYSTEM_MD", "true", False),  # <cwd>/.gemini/system.md
        ("GEMINI_SYSTEM_MD", "1", False),
        ("GEMINI_SYSTEM_MD", "prompts/sys.md", False),
        ("GEMINI_WRITE_SYSTEM_MD", "true", False),  # worktree'ye yazardı
        ("GEMINI_WRITE_SYSTEM_MD", "/tmp/out.md", True),
        ("GEMINI_DEBUG_LOG_FILE", "/var/log/g.log", True),
        ("GEMINI_DEBUG_LOG_FILE", "~/g.log", False),  # '~' genişletilmez → cwd altı
        ("GEMINI_DEBUG_LOG_FILE", "g.log", False),
        ("GEMINI_CONTEXT_TRACE_DIR", "trace", False),
        ("GEMINI_CLI_ACTIVITY_LOG_TARGET", "/tmp/a.jsonl", True),
        ("GEMINI_CLI_ACTIVITY_LOG_TARGET", "", False),
        ("GEMINI_DEBUG_LOG_FILE", " /x", False),  # ham değer '/' ile başlamıyor → cwd altı
        ("GEMINI_CLI_HOME", "/Users/x", True),
        ("GEMINI_CLI_HOME", "sub", False),  # <worktree>/sub/.gemini/settings.json olurdu
        ("GEMINI_CLI_HOME", "~/x", False),
        ("GEMINI_CLI_HOME", " /Users/x", False),
        ("GEMINI_CLI_HOME", "", False),
        ("GEMINI_SYSTEM_MD", " /Users/x/sys.md", True),  # sistem istemi değeri kırpılır
    ],
)
def test_keep_path_env(key: str, value: str, kept: bool) -> None:
    assert key in GEMINI_PATH_ENV
    assert keep_path_env(key, value) is kept


def test_env_keeps_personal_preferences(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = {
        "GEMINI_SYSTEM_MD": "/Users/x/sys.md",
        "GEMINI_DEBUG_LOG_FILE": "/tmp/g.log",
        "GEMINI_CLI_ACTIVITY_LOG_TARGET": "/tmp/a.jsonl",
        "GEMINI_STRICT_TELEMETRY_LIMITS": "true",
        "GEMINI_CLI_EXTENSION_REGISTRY_URI": "https://ornek.example/r.json",
        "GEMINI_CLI_HOME": "/Users/x",
        "GEMINI_MODEL": "gemini-2.5-flash",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4317",
    }
    for key, value in kept.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GEMINI_CONTEXT_TRACE_DIR", "trace")  # göreli → kaldırılır
    env = _adapter(tmp_path, "stream_success")._environ()  # pyright: ignore[reportPrivateUsage]
    for key, value in kept.items():
        assert env[key] == value, key
    assert "GEMINI_CONTEXT_TRACE_DIR" not in env


def test_env_table_disjoint_and_no_auth_stripped() -> None:
    assert not GEMINI_STRIPPED_ENV & GEMINI_PATH_ENV
    assert not GEMINI_STRIPPED_ENV & GEMINI_FORCED_ENV.keys()
    for key in ("GEMINI_API_KEY", "GOOGLE_CLOUD_PROJECT", "NODE_OPTIONS"):
        assert key not in GEMINI_STRIPPED_ENV | GEMINI_PATH_ENV
    assert "GEMINI_CLI_HOME" in GEMINI_PATH_ENV  # yalnız mutlak değer korunur


def test_relative_gemini_cli_home_removed_and_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_CLI_HOME", "sub")
    a = GoogleCliAdapter("g")
    env = a._environ()  # pyright: ignore[reportPrivateUsage]
    assert "GEMINI_CLI_HOME" not in env
    gdir = a._gemini_dir({"GEMINI_CLI_HOME": "sub"})  # pyright: ignore[reportPrivateUsage]
    assert gdir == Path.home() / ".gemini"
    absolute = tmp_path / "h"
    gdir = a._gemini_dir({"GEMINI_CLI_HOME": str(absolute)})  # pyright: ignore[reportPrivateUsage]
    assert gdir == absolute / ".gemini"


def _gemini_home(tmp: Path) -> Path:
    d = tmp / ".gemini"
    d.mkdir(exist_ok=True)
    return d


def test_user_permissive_config_detects_presence_only(tmp_path: Path) -> None:
    g = _gemini_home(tmp_path)
    assert user_permissive_config(g) == []
    (g / "settings.json").write_text(
        '{\n  // yorum "tools": x\n  "tools": {"allowed": ["run_shell_command(GİZLİ)"]},\n'
        '  /* blok */ "policyPaths": ["/p"], "url": "http://a//b"\n}\n',
        encoding="utf-8",
    )
    (g / "policies").mkdir()
    (g / "policies" / "benim.toml").write_text('[[rule]]\ntoolName = "GİZLİ"\n', encoding="utf-8")
    found = user_permissive_config(g)
    assert found == ["settings.json tools.allowed", "settings.json policyPaths", "policies/*.toml"]
    assert not any("GİZLİ" in f for f in found)  # içerik döndürülmez


def test_user_permissive_config_ignores_empty_and_broken(tmp_path: Path) -> None:
    g = _gemini_home(tmp_path)
    (g / "settings.json").write_text(
        '{"tools": {"allowed": []}, "mcp": {"allowed": ["gh"]}}', encoding="utf-8"
    )
    (g / "policies").mkdir()
    (g / "policies" / "README.md").write_text("x", encoding="utf-8")
    assert user_permissive_config(g) == []
    (g / "settings.json").write_text("{bozuk", encoding="utf-8")
    assert user_permissive_config(g) == []


def test_user_permissive_config_trailing_comma_and_limits(tmp_path: Path) -> None:
    g = _gemini_home(tmp_path)
    (g / "settings.json").write_text('{"tools": {"allowed": ["x",],},\n}', encoding="utf-8")
    assert user_permissive_config(g) == ["settings.json tools.allowed"]
    # 1 MiB tavanı aşan dosya okunmaz
    big = '{"tools": {"allowed": ["x"]}, "pad": "' + "a" * USER_SETTINGS_MAX_BYTES + '"}'
    (g / "settings.json").write_text(big, encoding="utf-8")
    assert user_permissive_config(g) == []


def test_user_permissive_config_skips_non_regular(tmp_path: Path) -> None:
    g = _gemini_home(tmp_path)
    if sys.platform == "win32":
        pytest.skip("POSIX gerektirir (ADR-014 D8)")
    os.mkfifo(g / "settings.json")  # open() bloklanmamalı
    (g / "policies").mkdir()
    (g / "policies" / "dir.toml").mkdir()
    (g / "policies" / "dangling.toml").symlink_to(tmp_path / "yok")
    assert user_permissive_config(g) == []
    target = tmp_path / "real.toml"
    target.write_text("x", encoding="utf-8")
    (g / "policies" / "link.toml").symlink_to(target)  # hedefi düzenli dosya → sayılır
    assert user_permissive_config(g) == ["policies/*.toml"]


def test_user_permissive_config_fifo_swap_after_check_does_not_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOCTOU: denetimden sonra dosya FIFO ile değiştirilse de ``open`` bloklanmaz (O_NONBLOCK +
    açılan tanımlayıcıda ``fstat``/``S_ISREG``)."""
    g = _gemini_home(tmp_path)
    if sys.platform == "win32":
        pytest.skip("POSIX gerektirir (ADR-014 D8)")
    settings = g / "settings.json"
    settings.write_text('{"tools": {"allowed": ["x"]}}', encoding="utf-8")
    real_open = os.open
    flags_seen: list[int] = []

    def swapping_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == settings:
            settings.unlink()
            if sys.platform != "win32":
                os.mkfifo(settings)  # düzenli dosya → FIFO, açılıştan hemen önce
            flags_seen.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(google_cli.os, "open", swapping_open)
    assert user_permissive_config(g) == []
    assert flags_seen and flags_seen[0] & os.O_NONBLOCK


def test_user_permissive_config_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    g = _gemini_home(tmp_path)
    (g / "settings.json").write_text('{"tools": {"allowed": ["x"]}}', encoding="utf-8")

    def boom(_: str) -> Any:
        raise RuntimeError("beklenmeyen")

    monkeypatch.setattr(google_cli, "_parse_settings", boom)
    assert user_permissive_config(g) == []


def test_invoke_survives_warning_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: GoogleCliAdapter) -> NormalizedEvent | None:
        raise RuntimeError("beklenmeyen")

    monkeypatch.setattr(GoogleCliAdapter, "permissive_config_warning", boom)
    seen: list[NormalizedEvent] = []
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(_work(tmp_path)), seen.append))
    assert res.ok, res.error_detail


def test_invoke_emits_permissive_config_warning(tmp_path: Path) -> None:
    g = _gemini_home(tmp_path)
    (g / "settings.json").write_text('{"tools": {"allowed": ["write_file"]}}', encoding="utf-8")
    seen: list[NormalizedEvent] = []
    res = run(_adapter(tmp_path, "stream_success").invoke(_req(_work(tmp_path)), seen.append))
    assert res.ok, res.error_detail
    warnings = [e for e in seen if e.kind == "warning"]
    assert len(warnings) == 1 and "tools.allowed" in warnings[0].summary
    assert "write_file" not in warnings[0].summary
    assert warnings[0].raw_meta == {"user_permissive_config": ["settings.json tools.allowed"]}


def test_parse_stream_delta_events_only_with_stream_text() -> None:
    _, plain = parse_stream(_lines("gemini_stream_delta.jsonl"), PRO)
    assert all(e.kind != "message_delta" for e in plain)
    state, events = parse_stream(_lines("gemini_stream_delta.jsonl"), PRO, stream_text=True)
    deltas = [e for e in events if e.kind == "message_delta"]
    assert [d.summary for d in deltas] == ["Dosyaya ", "bakıyorum.", '{"ok": ', 'true, "n": 2}']
    assert [d.raw_meta["offset"] for d in deltas] == [0, 8, 18, 25]
    assert [e.kind for e in events if e.kind != "message_delta"] == [e.kind for e in plain]
    assert state.segments == ["Dosyaya bakıyorum.", '{"ok": true, "n": 2}']


def test_parse_stream_full_message_degrades_to_one_delta() -> None:
    line = '{"type": "message", "role": "assistant", "content": "tam"}'
    _, events = parse_stream([line], PRO, stream_text=True)
    assert [e.kind for e in events] == ["message_delta", "message"]
    assert events[0].summary == "tam" and events[0].raw_meta["offset"] == 0
