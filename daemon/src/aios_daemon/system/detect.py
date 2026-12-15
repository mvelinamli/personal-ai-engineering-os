"""Proje dili ve kapı komutu tespiti (ADR-009 D4). Saf: dosya adları ve içerik parçaları girer,
``GateSpec`` listesi çıkar; I/O, saat, rastgelelik, asyncio yok."""

import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import cast

from aios_daemon.contracts.config import GateSpec

# Öncelik sırası: ilk eşleşen birincil dildir; diğer işaretler `markers`'ta kalır.
MARKER_FILES: tuple[str, ...] = (
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "requirements.txt",
    "setup.py",
)
UNKNOWN_LANGUAGE = "unknown"
# Node tür denetimi betik adları; sırayla denenir, ilk bulunan kullanılır.
TYPECHECK_SCRIPTS: tuple[str, ...] = ("typecheck", "type-check", "tsc", "types")


@dataclass(frozen=True)
class Detection:
    language: str
    gates: tuple[GateSpec, ...] = ()
    autofix: tuple[str, ...] = ()
    markers: tuple[str, ...] = ()


def _gate(name: str, command: str) -> GateSpec:
    return GateSpec.model_validate({"name": name, "command": command})


def _uses_tool(pyproject: str, tool: str) -> bool:
    """Yorum satırları atlanır; ``tool`` sözcük olarak aranır (TOML ayrıştırılmaz).
    ``-`` ve ``_`` sözcük parçası sayılır: ``basedpyright``/``pyright-extras`` ≠ ``pyright``."""
    code = "\n".join(ln for ln in pyproject.splitlines() if not ln.lstrip().startswith("#"))
    return re.search(rf"(?<![\w-]){re.escape(tool)}(?![\w-])", code) is not None


def _python(names: Collection[str], pyproject: str) -> Detection:
    uses_uv = "uv.lock" in names or "[tool.uv]" in pyproject or "[dependency-groups]" in pyproject
    if uses_uv:
        gates = (
            _gate("lint", "uv run ruff check ."),
            _gate("typecheck", "uv run pyright"),
            _gate("test", "uv run pytest -q"),
        )
        return Detection("python", gates, ("uv run ruff check --fix .", "uv run ruff format ."))
    gates: tuple[GateSpec, ...] = ()
    if _uses_tool(pyproject, "ruff"):
        gates += (_gate("lint", "ruff check ."),)
    if _uses_tool(pyproject, "pyright"):
        gates += (_gate("typecheck", "pyright"),)
    if _uses_tool(pyproject, "pytest"):
        gates += (_gate("test", "python -m pytest -q"),)
    return Detection("python", gates)


def _node_runner(names: Collection[str]) -> str:
    if "pnpm-lock.yaml" in names:
        return "pnpm run"
    if "yarn.lock" in names:
        return "yarn run"
    return "npm run"


def _as_dict(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return {str(k): v for k, v in cast("dict[object, object]", value).items()}
    return {}


def _load_object(text: str) -> dict[str, object]:
    try:
        return _as_dict(json.loads(text)) if text.strip() else {}
    except ValueError:
        return {}


def _node(names: Collection[str], package_json: str) -> Detection:
    typescript = "tsconfig.json" in names
    data = _load_object(package_json)
    scripts = {str(k) for k in _as_dict(data.get("scripts"))}
    for section in ("dependencies", "devDependencies"):
        if "typescript" in _as_dict(data.get(section)):
            typescript = True
    run = _node_runner(names)
    gates: list[GateSpec] = []
    if "lint" in scripts:
        gates.append(_gate("lint", f"{run} lint"))
    typecheck = next((n for n in TYPECHECK_SCRIPTS if n in scripts), None)
    if typecheck is not None:
        gates.append(_gate("typecheck", f"{run} {typecheck}"))
    if "test" in scripts:
        gates.append(_gate("test", run.removesuffix(" run") + " test"))
    return Detection("typescript" if typescript else "javascript", tuple(gates))


def detect_project(
    file_names: Collection[str], *, pyproject: str = "", package_json: str = ""
) -> Detection:
    """Kök dizin dosya adlarından dil + kapı komutları. İşaret yoksa ``unknown`` ve boş kapı."""
    names = set(file_names)
    markers = tuple(m for m in MARKER_FILES if m in names)
    if not markers:
        return Detection(UNKNOWN_LANGUAGE)
    first = markers[0]
    if first in ("pyproject.toml", "requirements.txt", "setup.py"):
        det = _python(names, pyproject)
    elif first == "package.json":
        det = _node(names, package_json)
    elif first == "Cargo.toml":
        det = Detection(
            "rust",
            (
                _gate("lint", "cargo fmt --check"),
                _gate("typecheck", "cargo clippy --all-targets -- -D warnings"),
                _gate("test", "cargo test"),
            ),
            ("cargo fmt",),
        )
    else:
        det = Detection(
            "go",
            (_gate("lint", "go vet ./..."), _gate("test", "go test ./...")),
            ("gofmt -w .",),
        )
    return Detection(det.language, det.gates, det.autofix, markers)
