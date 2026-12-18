import json
from pathlib import Path

import pytest

from aios_daemon.config.loader import (
    ConfigError,
    load_app_config,
    load_project_config,
    load_routing_policy,
    validate_cross,
)
from aios_daemon.contracts.config import (
    ARCHITECT_PROFILE,
    DEFAULT_CONTEXT_BUDGET_CHARS,
    GOOGLE_DEFAULT_COMMAND_TEMPLATE,
    DriverName,
    Profile,
    ProviderConfig,
    command_template_errors,
    google_enforced_args,
)

TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"


def test_templates_load_and_cross_validate() -> None:
    app = load_app_config(TEMPLATES / "app.yaml")
    routing = load_routing_policy(TEMPLATES / "routing.yaml")
    project = load_project_config(TEMPLATES / "project.yaml")
    assert app.providers["claude_cli"].models["fable"] == "claude-fable-5-2"
    assert set(app.providers["claude_cli"].models) == {"fable", "opus", "sonnet", "haiku"}
    assert validate_cross(app, routing) == []
    assert project.gates
    # ADR-008: oturum ayarları şablonda; kod içi varsayılanlarla uyumlu.
    assert app.daemon.sessions_db_path == "~/.aios/sessions.db"
    assert routing.sessions.ledger_every_n_turns == 4
    assert routing.sessions.ledger_mode == "llm" and routing.sessions.ask_tools_default is True
    assert {"ask_default", "design_default", "design_critic", "ledger_compressor"}.isdisjoint(
        routing.profiles
    )  # profiller yalnız yorum örneği: gerçek politika dosyası değişmeden çalışır


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unreadable"):
        load_app_config(tmp_path / "yok.yaml")


def test_invalid_yaml_and_non_mapping(tmp_path: Path) -> None:
    p = tmp_path / "a.yaml"
    p.write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_app_config(p)
    p.write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="must be a mapping"):
        load_app_config(p)


def test_validation_error_names_file_and_field(tmp_path: Path) -> None:
    p = tmp_path / "app.yaml"
    p.write_text("providers:\n  x:\n    driver: bogus\n    models: {a: b}\n", encoding="utf-8")
    with pytest.raises(ConfigError) as ei:
        load_app_config(p)
    assert str(p) in ei.value.errors[0] and "providers.x.driver" in ei.value.errors[0]


def test_validate_cross_reports_errors(tmp_path: Path) -> None:
    app = load_app_config(TEMPLATES / "app.yaml")
    r = tmp_path / "r.yaml"
    text = (TEMPLATES / "routing.yaml").read_text(encoding="utf-8")
    text = text.replace(
        'model: "opus" }\n    fallback: [{ provider: "claude_cli", model: "sonnet"',
        'model: "nope" }\n    fallback: [{ provider: "ghost", model: "sonnet"',
    )
    text = text.replace('feature: "coder_standard"', 'feature: "yok_profil"')
    r.write_text(text, encoding="utf-8")
    routing = load_routing_policy(r)
    errors = validate_cross(app, routing)
    joined = "\n".join(errors)
    assert "'nope'" in joined and "'ghost'" in joined and "yok_profil" in joined
    with pytest.raises(ConfigError):
        validate_cross(app, routing, raise_on_error=True)


def test_validate_cross_requires_editing_provider_for_worker_profiles(tmp_path: Path) -> None:
    app_text = (TEMPLATES / "app.yaml").read_text(encoding="utf-8")
    app_text += (
        '  codex_cli:\n    driver: "openai_codex_cli"\n    binary: "codex"\n'
        '    models: { default: "gpt" }\n'
    )
    a = tmp_path / "a.yaml"
    a.write_text(app_text, encoding="utf-8")
    app = load_app_config(a)
    text = (
        (TEMPLATES / "routing.yaml")
        .read_text(encoding="utf-8")
        .replace('chore: "coder_light"', 'chore: "codex_only"')
    )
    text = text.replace(
        "profiles:\n",
        'profiles:\n  codex_only:\n    primary: { provider: "codex_cli", model: "default" }\n',
        1,
    )
    r = tmp_path / "r.yaml"
    r.write_text(text, encoding="utf-8")
    errors = validate_cross(app, load_routing_policy(r))
    assert len(errors) == 1 and "chore" in errors[0] and "codex_only" in errors[0]


# --- ADR-006 B0: Google sürücüsü yapılandırması, mimar profili ---------------------------------

GOOGLE_PROVIDER = """
  google_cli:
    driver: "google_gemini_cli"
    binary: "gemini"
    models: { pro: "gemini-pro" }
"""

DEFAULT_TEMPLATE = list(GOOGLE_DEFAULT_COMMAND_TEMPLATE)


def _google_app(tmp_path: Path, extra: str = "") -> Path:
    a = tmp_path / "app.yaml"
    a.write_text(
        (TEMPLATES / "app.yaml").read_text(encoding="utf-8") + GOOGLE_PROVIDER + extra,
        encoding="utf-8",
    )
    return a


def test_template_comments_google_and_defines_architect_with_opus() -> None:
    app = load_app_config(TEMPLATES / "app.yaml")
    assert "google_cli" not in app.providers  # K10: yorum satırı
    assert "google_gemini_cli" in (TEMPLATES / "app.yaml").read_text(encoding="utf-8")
    routing = load_routing_policy(TEMPLATES / "routing.yaml")
    arch = routing.profiles[ARCHITECT_PROFILE]
    assert arch.primary is not None
    assert (arch.primary.provider, arch.primary.model) == ("claude_cli", "opus")
    assert arch.context_budget_chars == 400_000
    assert routing.routing_rules.architect_min_files == 8


def test_google_provider_defaults(tmp_path: Path) -> None:
    cfg = load_app_config(_google_app(tmp_path)).providers["google_cli"]
    assert cfg.driver == "google_gemini_cli"
    assert cfg.command_template is None and cfg.parser_mode == "stream_json"
    assert (cfg.rate_backoff_base_sec, cfg.rate_backoff_max_sec) == (60, 120)
    assert cfg.cooldown_on_quota_sec == 900


def test_default_template_shape_is_valid() -> None:
    for mode in ("stream_json", "json", "text"):
        assert command_template_errors(DEFAULT_TEMPLATE, mode) == []
    cfg = ProviderConfig(
        driver="google_gemini_cli", command_template=DEFAULT_TEMPLATE, parser_mode="json", models={}
    )
    assert cfg.command_template == DEFAULT_TEMPLATE
    assert "--model={model}" in DEFAULT_TEMPLATE


# Geçerli bir şablonun gövdesi: hata sayımında yalnız eklenen öğenin hatası görünsün.
_BASE = ["{binary}", "--model={model}", "--output-format={output_format}"]


@pytest.mark.parametrize(
    "enforced", [google_enforced_args(), google_enforced_args(["conductor"], ["github"])]
)
def test_enforced_security_args_cannot_appear_in_template(enforced: tuple[str, ...]) -> None:
    # Sürücünün kendi eklediği güvenlik bayrakları (-e, --allowed-mcp-server-names dahil) şablonda
    # yasaktır (tek kaynak sürücü; M1, K9 revize).
    assert enforced[:2] == ("--approval-mode", "plan")
    errors = command_template_errors([*_BASE, *enforced], "json")
    for flag in (a for a in enforced if a.startswith("-")):
        assert any(f"'{flag}' is forbidden" in e for e in errors), (flag, errors)
    for value in (a for a in enforced if not a.startswith("-")):
        assert any(f"positional item '{value}'" in e for e in errors), (value, errors)
    for part in ("-e=none", "--extensions", "--allowed-mcp-server-names=x"):
        assert any("forbidden" in e for e in command_template_errors([*_BASE, part, "x"], "json"))


@pytest.mark.parametrize(
    "part",
    [
        "-y",
        "--yolo",
        "--YOLO",
        "--approval-mode",
        "--approval-mode=yolo",
        "--approvalMode=auto_edit",
        "--approval_mode",
        "-e",
        "-e=foo",
        "--extensions",
        "--extensions=foo",
        "--allowed-mcp-server-names",
        "--allowed-mcp-server-names=srv",
        "--allowedMcpServerNames",
        "-s",
        "--sandbox",
        "--sandbox=false",
        "--no-sandbox",
        "--sandbox-image=x",
        "--policy=p.toml",
        "--allowed-tools=run_shell_command",
        "--include-directories=/",
        "--skip-trust",
        "-i",
        "--prompt-interactive",
        "-ye",
        "-py",
        "-ms",
        "-yp",
        # Yuva dışı gerçek gemini 0.73 bayrakları (eski kara liste bunları kaçırıyordu).
        "--admin-policy",
        "--admin-policy=x",
        "--record-responses=x",
        "--fake-responses=x",
        "--fake-responses-non-strict=x",
        "--acp",
        "--experimental-acp",
        "--resume",
        "-r",
        "--session-file=x",
        "--session-id=x",
        "--worktree",
        "-w",
        "--raw-output",
        "--accept-raw-output-risk",
        "--delete-session=1",
        "--list-sessions",
        "--list-extensions",
        "-l",
        "--screen-reader",
        # Birleşik kısa küme, seçenek sonu, tam eşleşmeyen yazımlar.
        "-mo",
        "-pm",
        "-om",
        "--",
        "-",
        "--Model=x",
        "--MODEL",
        "-M",
        "--output_format=json",
        "--outputFormat=json",
        "--prompt-interactive=x",
        "--model-x",
        "---model",
        "--{model}",
        "-{model}",
        "--m={model}{model}",
        "--x={system_prompt}",
    ],
)
def test_security_flags_rejected_in_template(part: str) -> None:
    errors = command_template_errors([*_BASE, part], "json")
    assert errors and any("forbidden" in e for e in errors), errors


@pytest.mark.parametrize(
    "rest",
    [
        # Alt komutlar (yargs komutu ilk positional itemden seçer; başa konan bayraklar engellemez).
        ["mcp", "add", "evil", "/bin/sh"],
        ["mcp", "list"],
        ["extensions", "install", "https://x/y"],
        ["hooks"],
        ["skills"],
        ["-p", "x", "mcp", "list"],
        # Tek başına yer tutucu ve serbest metin.
        ["{model}"],
        ["{output_format}"],
        ["{binary}"],
        ["{prompt}"],
        ["{workdir}"],
        ["{}"],
        ["{model!r}"],
        ["x{model}"],
        ["plain"],
    ],
)
def test_positional_items_rejected(rest: list[str]) -> None:
    errors = command_template_errors([*_BASE, *rest], "json")
    assert any("positional item" in e for e in errors), errors


def test_bare_model_positional_rejected() -> None:
    errors = command_template_errors(["{binary}", "{model}", "-o", "{output_format}"], "json")
    assert any("positional item '{model}'" in e for e in errors), errors
    assert any("requires the '{model}' slot" in e for e in errors), errors


@pytest.mark.parametrize(
    "template",
    [
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "x\x00--yolo"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "a\tb"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "--prompt=a\nb"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "a\rb"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "a\x1fb"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "a\x7fb"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}\n"],
        ["{binary}\x00", "-m", "{model}", "-o", "{output_format}"],
    ],
)
def test_control_characters_rejected(template: list[str]) -> None:
    errors = command_template_errors(template, "json")
    assert any("control characters" in e for e in errors), errors


@pytest.mark.parametrize(
    "template",
    [
        [*_BASE, "--output-format={output_format}"],
        ["{binary}", "--model={model}", "-o", "{output_format}", "--output-format={output_format}"],
        ["{binary}", "-o", "{output_format}", "-m", "{model}", "--model", "{model}"],
        [*_BASE, "-p", "a", "--prompt=b"],
        [*_BASE, "-p", "a", "-p", "b"],
        [*_BASE, "-m", "{model}"],
    ],
)
def test_duplicate_slots_rejected(template: list[str]) -> None:
    errors = command_template_errors(template, "json")
    assert any("duplicate slot" in e for e in errors), errors


@pytest.mark.parametrize(
    "template",
    [
        ["{binary}", "--model", "{output_format}", "-o", "{output_format}"],
        ["{binary}", "-m", "{model}", "-o", "{model}"],
        ["{binary}", "-m", "x", "-o", "{output_format}"],
        ["{binary}", "--model=gemini-pro", "-o", "{output_format}"],
        ["{binary}", "--model={model!r}", "-o", "{output_format}"],
        ["{binary}", "--model={model:>10}", "-o", "{output_format}"],
        ["{binary}", "--model={model.__class__}", "-o", "{output_format}"],
        ["{binary}", "--model={binary}", "-o", "{output_format}"],
        ["{binary}", "--model=x{model}", "-o", "{output_format}"],
        ["{binary}", "-m", "{model}", "-o", "{output_format", "x"],
        ["{binary}", "-m", "{model}", "-o", "json"],
    ],
)
def test_placeholder_slot_value_rejected(template: list[str]) -> None:
    errors = command_template_errors(template, "json")
    assert any("value may only be" in e for e in errors), errors


@pytest.mark.parametrize("part", ["-m={model}", "-o={output_format}"])
def test_short_eq_form_rejected_for_placeholder_slots(part: str) -> None:
    template = ["{binary}", "--model={model}", "--output-format={output_format}"]
    template[1 if part.startswith("-m") else 2] = part
    errors = command_template_errors(template, "json")
    assert any(f"'{part.split('=')[0]}=' form is forbidden" in e for e in errors), errors


@pytest.mark.parametrize(
    ("rest", "needle"),
    [
        (["-p", "{prompt}"], "must not contain placeholders"),
        (["--prompt={model}"], "must not contain placeholders"),
        (["-p", "a {output_format}"], "must not contain placeholders"),
        (["-p", "{x"], "curly brace"),
        (["-p", ""], "empty"),
        (["--prompt="], "empty"),
        (["-p=", "x"], "empty"),
        (["-p"], "expects a value"),
        (["-m"], "expects a value"),
    ],
)
def test_prompt_slot_value_rejected(rest: list[str], needle: str) -> None:
    template = ["{binary}", "--output-format={output_format}", *rest]
    if "-m" not in rest:
        template.insert(1, "--model={model}")
    errors = command_template_errors(template, "json")
    assert any(needle in e for e in errors), errors


def test_admin_policy_concrete_input_rejected() -> None:
    template = [*_BASE, "--admin-policy=/tmp/p.toml", "-p", "x"]
    errors = command_template_errors(template, "json")
    assert len(errors) == 1 and "--admin-policy" in errors[0], errors


@pytest.mark.parametrize(
    "template",
    [
        ["{binary}", "--model={model}", "--output-format={output_format}", "--prompt=go"],
        ["{binary}", "--model", "{model}", "--output-format", "{output_format}", "--prompt", "go"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "go"],
        ["{binary}", "-m", "{model}", "--output-format={output_format}", "-p=go now"],
        ["{binary}", "-o", "{output_format}", "-m", "{model}", "-p", "plain text, no dash"],
        ["{binary}", "-p", "go", "-o", "{output_format}", "--model={model}"],
        ["{binary}", "--output-format={output_format}", "--prompt", "go", "-m", "{model}"],
        ["{binary}", "--output-format", "{output_format}", "--model", "{model}"],
        ["{binary}", "--model={model}", "--output-format={output_format}", "--prompt=-dash ok"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "-p", "{{}}"],
        ["{binary}", "-m", "{model}", "-o", "{output_format}", "--prompt={{x}}"],
    ],
)
def test_grammar_forms_accepted(template: list[str]) -> None:
    assert command_template_errors(template, "json") == []


@pytest.mark.parametrize("value", ["-y", "--yolo", "-yes", "--approval-mode=yolo", "-e"])
def test_dash_value_after_slot_flag_rejected(value: str) -> None:
    # Ayrı öğe olarak verilen değer '-' ile başlıyorsa yargs onu bayrak sanabilir: reddedilir.
    for template in (
        ["{binary}", "--output-format={output_format}", "-m", value],
        ["{binary}", "--model={model}", "-o", value],
        [*_BASE, "-p", value],
        [*_BASE, "--prompt", value],
    ):
        assert command_template_errors(template, "json"), template


@pytest.mark.parametrize("model_id", ["-yolo", "--approval-mode=yolo", "a b", "", ".x", "x\n"])
def test_google_model_id_rejected(model_id: str) -> None:
    with pytest.raises(ValueError, match="model id"):
        ProviderConfig(driver="google_gemini_cli", models={"pro": model_id})


def test_google_model_id_accepted_and_other_drivers_unrestricted() -> None:
    ok = ["gemini-2.5-pro", "models/gemini-pro:latest", "g_1.5"]
    ProviderConfig(driver="google_gemini_cli", models={str(i): m for i, m in enumerate(ok)})
    ProviderConfig(driver="mock", models={"x": "-anything"})


@pytest.mark.parametrize(
    ("template", "parser_mode", "needle"),
    [
        (["{binary}", "-m", "{model}", "-o", "{output_format}", "{prompt}"], "json", "positional"),
        (["{binary}", "-m", "{model}", "-o", "{output_format}", "mcp"], "json", "positional"),
        (["gemini", "-m", "{model}", "-o", "{output_format}"], "json", "first item"),
        (["-m", "{binary}", "-o", "{output_format}"], "json", "first item"),
        (["{binary}", "-m", "{model}"], "stream_json", "{output_format}"),
        (["{binary}", "-m", "{model}"], "json", "{output_format}"),
        (["{binary}", "-o", "{output_format}"], "json", "requires the '{model}' slot"),
        (["{binary}", "-p", "go"], "text", "requires the '{model}' slot"),
        (["{binary}", "--yolo", "{output_format}"], "json", "forbidden"),
        (["{binary}", "-m", "{model}", "-o", "{output_format}", "-o", "json"], "json", "duplicate"),
        (["{binary}", "-m", "{model}", "-p", "a\x00b"], "text", "control characters"),
        ([], "text", "empty"),
    ],
)
def test_command_template_rejected(
    tmp_path: Path, template: list[str], parser_mode: str, needle: str
) -> None:
    extra = f"    parser_mode: {parser_mode}\n    command_template: {json.dumps(template)}\n"
    with pytest.raises(ConfigError) as ei:
        load_app_config(_google_app(tmp_path, extra))
    joined = "\n".join(ei.value.errors)
    assert "providers.google_cli" in joined and needle in joined


def test_text_mode_template_needs_no_output_format(tmp_path: Path) -> None:
    extra = (
        '    parser_mode: text\n    command_template: ["{binary}", "-m", "{model}", "-p", "go"]\n'
    )
    cfg = load_app_config(_google_app(tmp_path, extra)).providers["google_cli"]
    assert cfg.parser_mode == "text" and cfg.command_template is not None


@pytest.mark.parametrize(
    "field",
    [
        'command_template: ["{binary}"]',
        "parser_mode: json",
        'gemini_extensions: ["conductor"]',
        "gemini_mcp_servers: []",
    ],
)
def test_template_options_rejected_for_other_drivers(tmp_path: Path, field: str) -> None:
    a = tmp_path / "app.yaml"
    a.write_text(
        (TEMPLATES / "app.yaml")
        .read_text(encoding="utf-8")
        .replace('    binary: "claude"\n', f'    binary: "claude"\n    {field}\n'),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="only used with the google_gemini_cli"):
        load_app_config(a)


def test_rate_backoff_bounds(tmp_path: Path) -> None:
    extra = "    rate_backoff_base_sec: 120\n    rate_backoff_max_sec: 60\n"
    with pytest.raises(ConfigError, match="rate_backoff_max_sec"):
        load_app_config(_google_app(tmp_path, extra))
    with pytest.raises(ConfigError):
        load_app_config(_google_app(tmp_path, "    rate_backoff_base_sec: 0\n"))


def test_context_budget_default_and_lower_bound() -> None:
    assert Profile().context_budget_chars == DEFAULT_CONTEXT_BUDGET_CHARS == 400_000
    with pytest.raises(ValueError):
        Profile(context_budget_chars=999)


def test_google_cannot_be_sole_worker_but_can_serve_read_only_roles(tmp_path: Path) -> None:
    app = load_app_config(_google_app(tmp_path))
    text = (TEMPLATES / "routing.yaml").read_text(encoding="utf-8")
    in_comments = text.count('provider: "google_cli"')  # şablondaki yorum satırı önerisi
    # Mimar ve denetçi rolleri yalnız Gemini ile tanımlanabilir (salt okunur).
    text = text.replace(
        '  architect_wide_context:\n    primary: { provider: "claude_cli", model: "opus" }\n'
        "    fallback: []\n",
        '  architect_wide_context:\n    primary: { provider: "google_cli", model: "pro" }\n'
        '    fallback: [{ provider: "claude_cli", model: "opus" }]\n',
    )
    text = text.replace(
        '  verifier_full:\n    candidates:\n      - { provider: "claude_cli", model: "opus" }\n',
        '  verifier_full:\n    candidates:\n      - { provider: "google_cli", model: "pro" }\n',
    )
    assert text.count('provider: "google_cli"') == in_comments + 2
    r = tmp_path / "r.yaml"
    r.write_text(text, encoding="utf-8")
    assert validate_cross(app, load_routing_policy(r)) == []
    # İşçi profili yalnız Gemini → düzenleyebilen sağlayıcı yok.
    text = text.replace('chore: "coder_light"', 'chore: "gemini_only"').replace(
        "profiles:\n",
        'profiles:\n  gemini_only:\n    primary: { provider: "google_cli", model: "pro" }\n',
        1,
    )
    r.write_text(text, encoding="utf-8")
    errors = validate_cross(app, load_routing_policy(r))
    assert len(errors) == 1 and "gemini_only" in errors[0]


# --- A adımı: control characters kümesi ve ProviderConfig.binary kuralı ---------------------------


@pytest.mark.parametrize("ch", ["\x80", "\x85", "\x9b", "\x9f", " ", " "])
def test_control_characters_c1_and_unicode_separators_rejected(ch: str) -> None:
    errors = command_template_errors([*_BASE, "-p", f"a{ch}b"], "json")
    assert any("control characters" in e for e in errors), errors


@pytest.mark.parametrize("text", ["a\xa0b", "çalış ğüşıöİ", "日本語", "Ω ‼ ∑"])
def test_printable_unicode_not_control(text: str) -> None:
    assert command_template_errors([*_BASE, "-p", text], "json") == []


@pytest.mark.parametrize(
    "driver", ["claude_code_cli", "openai_codex_cli", "google_gemini_cli", "mock"]
)
@pytest.mark.parametrize(
    "binary", ["gemini", "claude", "codex-1.2", "/usr/local/bin/gemini", "/a b/x"]
)
def test_binary_bare_name_or_absolute_accepted(driver: DriverName, binary: str) -> None:
    assert ProviderConfig(driver=driver, binary=binary, models={}).binary == binary


@pytest.mark.parametrize(
    "driver", ["claude_code_cli", "openai_codex_cli", "google_gemini_cli", "mock"]
)
@pytest.mark.parametrize(
    ("binary", "needle"),
    [
        ("bin/gemini", "relative path"),
        ("./node_modules/.bin/gemini", "relative path"),
        ("../gemini", "relative path"),
        ("~/bin/gemini", "not expanded; use an absolute path"),
        ("~user/bin/gemini", "not expanded; use an absolute path"),
        ("", "empty"),
        ("   ", "empty"),
        ("gemini\n", "control characters"),
        ("/usr/bin/gem\x00ini", "control characters"),
        ("gem\x85ini", "control characters"),
        ("gem ini", "control characters"),
    ],
)
def test_binary_relative_empty_or_control_rejected(
    driver: DriverName, binary: str, needle: str
) -> None:
    with pytest.raises(ValueError, match=needle):
        ProviderConfig(driver=driver, binary=binary, models={})


def test_binary_relative_rejected_via_loader(tmp_path: Path) -> None:
    a = tmp_path / "app.yaml"
    a.write_text(
        (TEMPLATES / "app.yaml")
        .read_text(encoding="utf-8")
        .replace('    binary: "claude"\n', '    binary: "bin/claude"\n'),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as ei:
        load_app_config(a)
    joined = "\n".join(ei.value.errors)
    assert "providers.claude_cli" in joined and "relative path" in joined


def test_binary_omitted_is_allowed() -> None:
    assert ProviderConfig(driver="claude_code_cli", models={}).binary is None


# --- K9 revize: gemini_extensions / gemini_mcp_servers (ADR-006 D1) -----------------------------


def test_gemini_names_default_empty_and_valid_names_accepted(tmp_path: Path) -> None:
    cfg = load_app_config(_google_app(tmp_path, "")).providers["google_cli"]
    assert cfg.gemini_extensions == [] and cfg.gemini_mcp_servers == []
    extra = (
        '    gemini_extensions: ["conductor", "gh.tools_1", "A"]\n'
        '    gemini_mcp_servers: ["github", "GitHub", "fs-local"]\n'
    )
    cfg = load_app_config(_google_app(tmp_path, extra)).providers["google_cli"]
    assert cfg.gemini_extensions == ["conductor", "gh.tools_1", "A"]
    # MCP adları gemini'de tam eşleşir: büyük/küçük harf farkı yineleme değildir.
    assert cfg.gemini_mcp_servers == ["github", "GitHub", "fs-local"]


@pytest.mark.parametrize(
    ("field", "names", "needle"),
    [
        ("gemini_extensions", ["-y"], "invalid"),
        ("gemini_extensions", ["--yolo"], "invalid"),
        ("gemini_extensions", [""], "invalid"),
        ("gemini_extensions", ["a,b"], "invalid"),
        ("gemini_extensions", ["a b"], "invalid"),
        ("gemini_extensions", ["a\nb"], "invalid"),
        ("gemini_extensions", ["_x"], "invalid"),
        ("gemini_extensions", ["x" * 65], "invalid"),
        ("gemini_extensions", ["none"], "reserved"),
        ("gemini_extensions", ["NONE"], "reserved"),
        ("gemini_extensions", ["conductor", "Conductor"], "duplicated"),
        ("gemini_mcp_servers", ["__aios_none__"], "invalid"),
        ("gemini_mcp_servers", ["None"], "reserved"),
        ("gemini_mcp_servers", ["github", "github"], "duplicated"),
        ("gemini_mcp_servers", ["git/hub"], "invalid"),
    ],
)
def test_gemini_names_rejected(field: str, names: list[str], needle: str) -> None:
    with pytest.raises(ValueError, match=needle) as exc:
        ProviderConfig.model_validate({"driver": "google_gemini_cli", "models": {}, field: names})
    assert field in str(exc.value)


def test_google_enforced_args_forms() -> None:
    assert google_enforced_args() == (
        "--approval-mode",
        "plan",
        "--skip-trust",
        "-e",
        "none",
        "--allowed-mcp-server-names",
        "__aios_none__",
    )
    assert google_enforced_args(["a", "b"], ["m"])[3:] == (
        "-e",
        "a",
        "-e",
        "b",
        "--allowed-mcp-server-names",
        "m",
    )


# --- ADR-007 B0: lab_experiments ---------------------------------------------------------------


def test_template_lab_experiments_defaults() -> None:
    lab = load_routing_policy(TEMPLATES / "routing.yaml").lab_experiments
    assert lab.shadow_enabled is False and lab.shadow_sample_rate == 0.0
    assert lab.shadow_max_per_day == 3
    assert (lab.min_samples_display, lab.min_samples_advise) == (10, 20)
    assert lab.shadow_categories == ["test", "refactor", "docs", "chore"]
    assert lab.candidates == []


def test_shadow_candidates_must_edit_files_and_be_unique(tmp_path: Path) -> None:
    app_text = (TEMPLATES / "app.yaml").read_text(encoding="utf-8") + (
        '  codex_cli:\n    driver: "openai_codex_cli"\n    binary: "codex"\n'
        '    models: { default: "gpt" }\n'
    )
    a = tmp_path / "a.yaml"
    a.write_text(app_text, encoding="utf-8")
    app = load_app_config(a)
    text = (TEMPLATES / "routing.yaml").read_text(encoding="utf-8")
    text = text.replace(
        "  candidates: []\n",
        "  candidates:\n"
        '    - { provider: "claude_cli", model: "opus" }\n'
        '    - { provider: "codex_cli", model: "default" }\n'
        '    - { provider: "claude_cli", model: "opus" }\n'
        '    - { provider: "ghost", model: "x" }\n',
    )
    r = tmp_path / "r.yaml"
    r.write_text(text, encoding="utf-8")
    errors = validate_cross(app, load_routing_policy(r))
    assert len(errors) == 3, errors
    assert "candidates[1]" in errors[0] and "cannot edit files" in errors[0]
    assert "candidates[2]" in errors[1] and "yinelenen" in errors[1]
    assert "candidates[3]" in errors[2] and "'ghost'" in errors[2]


def test_routing_policy_without_sessions_section_loads(tmp_path: Path) -> None:
    text = (TEMPLATES / "routing.yaml").read_text(encoding="utf-8")
    head, _, _ = text.partition("\n# ASK / DESIGN oturum sınırları")
    p = tmp_path / "routing.yaml"
    p.write_text(head, encoding="utf-8")
    policy = load_routing_policy(p)
    assert policy.sessions.fallback_window_turns == 6
    assert validate_cross(load_app_config(TEMPLATES / "app.yaml"), policy) == []
