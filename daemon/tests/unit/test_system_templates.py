from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config, load_routing_policy, validate_cross
from aios_daemon.system.bootstrap import TEMPLATE_FILES, read_template

CONFIG_TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"
PAIRS = {"config.yaml": "app.yaml", "routing_policy.yaml": "routing.yaml"}


def test_template_file_names_match_pairs() -> None:
    assert {t for t, _ in TEMPLATE_FILES} == set(PAIRS)


@pytest.mark.parametrize(("packaged", "reference"), PAIRS.items())
def test_packaged_templates_equal_config_templates(packaged: str, reference: str) -> None:
    assert read_template(packaged) == (CONFIG_TEMPLATES / reference).read_bytes()


def test_templates_are_valid_and_cross_consistent(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_bytes(read_template("config.yaml"))
    (tmp_path / "routing_policy.yaml").write_bytes(read_template("routing_policy.yaml"))
    app = load_app_config(tmp_path / "config.yaml")
    routing = load_routing_policy(tmp_path / "routing_policy.yaml")
    assert validate_cross(app, routing) == []


def test_template_host_port_pinned() -> None:
    app = load_app_config(CONFIG_TEMPLATES / "app.yaml")
    assert (app.daemon.host, app.daemon.port) == ("127.0.0.1", 7337)
    packaged = load_app_config(CONFIG_TEMPLATES / "app.yaml").daemon
    assert packaged.host == "127.0.0.1" and packaged.port == 7337


# --- varsayılan doğrulayıcı bölgesi (ADR-011 değişikliği 2026-12-16) ---------------------------

from aios_daemon.system.bootstrap import bootstrap  # noqa: E402
from aios_daemon.system.routing_defaults import render_routing_policy  # noqa: E402


def _chains(text: str) -> dict[str, list[str]]:
    import yaml

    profiles = yaml.safe_load(text)["profiles"]
    return {
        name: [
            f"{r['provider']}/{r['model']}"
            for r in p.get("candidates") or [p["primary"], *p["fallback"]]
        ]
        for name, p in profiles.items()
        if name in ("verifier_light", "verifier_full", "architect_wide_context")
    }


def test_render_without_providers_is_the_template_itself() -> None:
    tpl = read_template("routing_policy.yaml").decode()
    assert render_routing_policy(tpl, []) == tpl
    assert "google_cli" not in "\n".join(
        ln for ln in tpl.splitlines() if not ln.lstrip().startswith("#")
    )


def test_render_claude_only_chains() -> None:
    chains = _chains(render_routing_policy(read_template("routing_policy.yaml").decode(), []))
    assert chains["verifier_full"] == ["claude_cli/opus"]
    assert chains["verifier_light"] == ["claude_cli/haiku"]
    assert chains["architect_wide_context"] == ["claude_cli/opus"]


def test_render_claude_and_agy_chains() -> None:
    tpl = read_template("routing_policy.yaml").decode()
    chains = _chains(render_routing_policy(tpl, ["antigravity_cli"]))
    assert chains["verifier_full"] == ["antigravity_cli/pro", "claude_cli/opus"]
    assert chains["verifier_light"] == ["antigravity_cli/flash", "claude_cli/haiku"]
    assert chains["architect_wide_context"] == ["claude_cli/opus", "antigravity_cli/pro"]


def test_render_all_clis_chains_codex_first() -> None:
    tpl = read_template("routing_policy.yaml").decode()
    chains = _chains(render_routing_policy(tpl, ["antigravity_cli", "codex_cli"]))
    assert chains["verifier_full"] == [
        "codex_cli/default",
        "antigravity_cli/pro",
        "claude_cli/opus",
    ]
    assert chains["verifier_light"] == [
        "codex_cli/default",
        "antigravity_cli/flash",
        "claude_cli/haiku",
    ]


@pytest.mark.parametrize(
    "found",
    [[], ["antigravity_cli"], ["codex_cli"], ["antigravity_cli", "codex_cli"]],
)
def test_bootstrap_with_detected_providers_validates(tmp_path: Path, found: list[str]) -> None:
    root = tmp_path / ".aios"
    result = bootstrap(root, providers=found)
    assert not result.blocked
    app = load_app_config(root / "config.yaml")
    routing = load_routing_policy(root / "routing_policy.yaml")
    assert set(found) <= set(app.providers)
    assert validate_cross(app, routing) == []
    assert (root / "providers.local.yaml").exists() == bool(found)


def test_bootstrap_does_not_connect_when_files_exist(tmp_path: Path) -> None:
    root = tmp_path / ".aios"
    bootstrap(root)
    bootstrap(root, providers=["antigravity_cli"])
    assert not (root / "providers.local.yaml").exists()
    live = [
        ln
        for ln in (root / "routing_policy.yaml").read_text(encoding="utf-8").splitlines()
        if not ln.lstrip().startswith("#")
    ]
    assert not any("antigravity_cli" in ln for ln in live)


def test_unconfigured_candidate_is_rejected_by_validation(tmp_path: Path) -> None:
    root = tmp_path / ".aios"
    bootstrap(root)
    tpl = read_template("routing_policy.yaml").decode()
    (root / "routing_policy.yaml").write_text(
        render_routing_policy(tpl, ["antigravity_cli"]), encoding="utf-8"
    )
    errors = validate_cross(
        load_app_config(root / "config.yaml"), load_routing_policy(root / "routing_policy.yaml")
    )
    assert any("unknown provider 'antigravity_cli'" in e for e in errors)


def test_bootstrap_writes_overlay_only_after_template_files(tmp_path: Path) -> None:
    from unittest.mock import patch

    from aios_daemon.config.overlay import overlay_path_for

    root = tmp_path / ".aios"
    real = bootstrap.__globals__["write_private_new"]

    def failing(path: Path, data: bytes, mode: int = 0o600) -> bool:
        if path.name == "routing_policy.yaml":
            raise OSError(28, "No space left")
        return real(path, data, mode)

    with patch.dict(bootstrap.__globals__, {"write_private_new": failing}):
        result = bootstrap(root, providers=["antigravity_cli"])
    assert any("could not be written" in h for h in result.hints)
    assert not overlay_path_for(root / "config.yaml").exists()
    ok = tmp_path / "ok" / ".aios"
    bootstrap(ok, providers=["antigravity_cli"])
    assert overlay_path_for(ok / "config.yaml").exists()
