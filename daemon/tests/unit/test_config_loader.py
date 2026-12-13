from pathlib import Path

import pytest

from aios_daemon.config.loader import (
    ConfigError,
    load_app_config,
    load_project_config,
    load_routing_policy,
    validate_cross,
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


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="okunamadı"):
        load_app_config(tmp_path / "yok.yaml")


def test_invalid_yaml_and_non_mapping(tmp_path: Path) -> None:
    p = tmp_path / "a.yaml"
    p.write_text("a: [unclosed")
    with pytest.raises(ConfigError, match="geçersiz YAML"):
        load_app_config(p)
    p.write_text("- 1\n- 2\n")
    with pytest.raises(ConfigError, match="eşleme"):
        load_app_config(p)


def test_validation_error_names_file_and_field(tmp_path: Path) -> None:
    p = tmp_path / "app.yaml"
    p.write_text("providers:\n  x:\n    driver: bogus\n    models: {a: b}\n")
    with pytest.raises(ConfigError) as ei:
        load_app_config(p)
    assert str(p) in ei.value.errors[0] and "providers.x.driver" in ei.value.errors[0]


def test_validate_cross_reports_errors(tmp_path: Path) -> None:
    app = load_app_config(TEMPLATES / "app.yaml")
    r = tmp_path / "r.yaml"
    text = (TEMPLATES / "routing.yaml").read_text()
    text = text.replace(
        'model: "opus" }\n    fallback: [{ provider: "claude_cli", model: "sonnet"',
        'model: "nope" }\n    fallback: [{ provider: "ghost", model: "sonnet"',
    )
    text = text.replace('feature: "coder_standard"', 'feature: "yok_profil"')
    r.write_text(text)
    routing = load_routing_policy(r)
    errors = validate_cross(app, routing)
    joined = "\n".join(errors)
    assert "'nope'" in joined and "'ghost'" in joined and "yok_profil" in joined
    with pytest.raises(ConfigError):
        validate_cross(app, routing, raise_on_error=True)
