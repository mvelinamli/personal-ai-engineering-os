import json

from aios_daemon.contracts.config import ProjectConfig
from aios_daemon.system.detect import detect_project


def cmds(names: set[str], **kw: str) -> dict[str, str]:
    return {g.name: g.command for g in detect_project(names, **kw).gates}


def test_unknown_is_empty() -> None:
    d = detect_project({"README.md"})
    assert d.language == "unknown" and d.gates == () and d.markers == ()


def test_python_uv() -> None:
    d = detect_project({"pyproject.toml", "uv.lock"})
    assert d.language == "python"
    assert [g.command for g in d.gates] == [
        "uv run ruff check .",
        "uv run pyright",
        "uv run pytest -q",
    ]
    assert "uv run ruff format ." in d.autofix


def test_python_uv_via_pyproject_text() -> None:
    assert cmds({"pyproject.toml"}, pyproject="[dependency-groups]\ndev=[]")["test"].startswith(
        "uv run"
    )


def test_python_without_uv_uses_only_declared_tools() -> None:
    got = cmds({"pyproject.toml"}, pyproject="[tool.ruff]\n[tool.pytest.ini_options]")
    assert got == {"lint": "ruff check .", "test": "python -m pytest -q"}
    assert detect_project({"requirements.txt"}).gates == ()


def test_node_scripts_only_present_ones() -> None:
    pkg = json.dumps({"scripts": {"lint": "x", "test": "y", "build": "z"}})
    d = detect_project({"package.json"}, package_json=pkg)
    assert d.language == "javascript"
    assert {g.name: g.command for g in d.gates} == {"lint": "npm run lint", "test": "npm test"}


def test_node_typescript_and_pnpm() -> None:
    pkg = json.dumps({"scripts": {"typecheck": "tsc", "test": "vitest"}})
    d = detect_project({"package.json", "tsconfig.json", "pnpm-lock.yaml"}, package_json=pkg)
    assert d.language == "typescript"
    assert {g.name: g.command for g in d.gates} == {
        "typecheck": "pnpm run typecheck",
        "test": "pnpm test",
    }
    dev = json.dumps({"devDependencies": {"typescript": "5"}})
    assert detect_project({"package.json"}, package_json=dev).language == "typescript"


def test_node_bad_json_is_safe() -> None:
    assert detect_project({"package.json"}, package_json="{nope").gates == ()
    assert detect_project({"package.json"}, package_json="[1]").gates == ()


def test_rust_and_go() -> None:
    assert cmds({"Cargo.toml"}) == {
        "lint": "cargo fmt --check",
        "typecheck": "cargo clippy --all-targets -- -D warnings",
        "test": "cargo test",
    }
    assert cmds({"go.mod"}) == {"lint": "go vet ./...", "test": "go test ./..."}
    assert detect_project({"go.mod"}).language == "go"


def test_priority_and_markers() -> None:
    d = detect_project({"package.json", "Cargo.toml", "pyproject.toml"})
    assert d.language == "python"
    assert d.markers == ("pyproject.toml", "package.json", "Cargo.toml")


def test_output_fits_project_config() -> None:
    d = detect_project({"pyproject.toml", "uv.lock"})
    cfg = ProjectConfig(
        project_name="p",
        primary_language=d.language,
        gates=list(d.gates),
        autofix=list(d.autofix),
    )
    assert [g.name for g in cfg.gates] == ["lint", "typecheck", "test"]


def test_python_tool_word_boundary_and_comments() -> None:
    pp = "# ruff burada yorum\n[tool.basedpyright]\n[tool.pytest-extra]\n"
    assert cmds({"pyproject.toml"}, pyproject=pp) == {}
    pp = "[tool.pyright]\nx = 1\n[tool.pytest.ini_options]\n  # ruff\n"
    assert cmds({"pyproject.toml"}, pyproject=pp) == {
        "typecheck": "pyright",
        "test": "python -m pytest -q",
    }
    assert cmds({"pyproject.toml"}, pyproject='dev = ["ruff>=0.5"]') == {"lint": "ruff check ."}


def test_node_typecheck_script_aliases_in_order() -> None:
    def tc(scripts: dict[str, str]) -> str | None:
        d = detect_project({"package.json"}, package_json=json.dumps({"scripts": scripts}))
        return next((g.command for g in d.gates if g.name == "typecheck"), None)

    assert tc({"type-check": "x"}) == "npm run type-check"
    assert tc({"tsc": "x", "types": "y"}) == "npm run tsc"
    assert tc({"types": "y"}) == "npm run types"
    assert tc({"type-check": "x", "typecheck": "y"}) == "npm run typecheck"
    assert tc({"build": "x"}) is None
