"""Mimari import yönü (ARCHITECTURE.md §10).

contracts ◄ config/workspace/drivers/lab/context ◄ core ◄ api
"""

import ast
from pathlib import Path

import pytest

import aios_daemon

PKG = Path(aios_daemon.__file__).parent
LOWER_LAYERS = (
    "core",
    "workspace",
    "drivers",
    "lab",
    "config",
    "context",
    "contracts",
    "osutil",
)
CONCRETE_DRIVERS = (
    "aios_daemon.drivers.claude_cli",
    "aios_daemon.drivers.codex_cli",
    "aios_daemon.drivers.local_http",
    "aios_daemon.drivers.mock",
    "aios_daemon.drivers.registry",
)


def _module_name(path: Path) -> str:
    rel = path.relative_to(PKG.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imports(path: Path) -> set[str]:
    """Dosyanın import ettiği tüm modül adları (göreli importlar mutlaklaştırılır)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _module_name(path)
    if path.name != "__init__.py":
        package = package.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)]
                mod = ".".join([*base, node.module] if node.module else base)
            else:
                mod = node.module or ""
            found.add(mod)
            found.update(f"{mod}.{alias.name}" for alias in node.names)
    return found


def _files(layer: str) -> list[Path]:
    return sorted((PKG / layer).rglob("*.py"))


def _hits(imports: set[str], prefixes: tuple[str, ...]) -> list[str]:
    return sorted(i for i in imports if any(i == p or i.startswith(p + ".") for p in prefixes))


@pytest.mark.parametrize("layer", LOWER_LAYERS)
def test_lower_layers_never_import_api(layer: str) -> None:
    files = _files(layer)
    assert files, layer
    bad = {
        str(f.relative_to(PKG)): h for f in files if (h := _hits(_imports(f), ("aios_daemon.api",)))
    }
    assert bad == {}


def test_contracts_import_only_contracts() -> None:
    bad: dict[str, list[str]] = {}
    for f in _files("contracts"):
        internal = _hits(_imports(f), ("aios_daemon",))
        outside = [i for i in internal if not i.startswith("aios_daemon.contracts")]
        if outside:
            bad[str(f.relative_to(PKG))] = outside
    assert bad == {}


def test_osutil_imports_no_internal_module() -> None:
    """osutil/ en alt katman: hiçbir aios_daemon modülünü (contracts dahil) import etmez."""
    files = _files("osutil")
    assert files
    bad: dict[str, list[str]] = {}
    for f in files:
        internal = _hits(_imports(f), ("aios_daemon",))
        outside = [i for i in internal if not i.startswith("aios_daemon.osutil")]
        if outside:
            bad[str(f.relative_to(PKG))] = outside
    assert bad == {}


def test_context_imports_only_contracts_and_osutil() -> None:
    """context/ (ADR-004) yalnız contracts/, osutil/ ve kendisini import eder; LLM/sürücü yok."""
    files = _files("context")
    assert files
    allowed = ("aios_daemon.contracts", "aios_daemon.osutil", "aios_daemon.context")
    bad: dict[str, list[str]] = {}
    for f in files:
        internal = _hits(_imports(f), ("aios_daemon",))
        outside = [i for i in internal if not _hits({i}, allowed)]
        if outside:
            bad[str(f.relative_to(PKG))] = outside
    assert bad == {}


# 0 token kuralı (ADR-004 §1): context/ ağ/LLM istemcisi import etmez.
NETWORK_OR_LLM = (
    "httpx",
    "requests",
    "urllib.request",
    "http.client",
    "socket",
    "aiohttp",
    "websockets",
    "anthropic",
    "openai",
    "google.generativeai",
    "litellm",
    "ollama",
    "subprocess",
)


def test_context_imports_no_network_or_llm_clients() -> None:
    files = _files("context")
    assert files
    bad = {str(f.relative_to(PKG)): h for f in files if (h := _hits(_imports(f), NETWORK_OR_LLM))}
    assert bad == {}


def test_core_never_imports_concrete_drivers() -> None:
    bad = {
        str(f.relative_to(PKG)): h
        for f in _files("core")
        if (h := _hits(_imports(f), CONCRETE_DRIVERS))
    }
    assert bad == {}


def test_detector_sees_relative_and_absolute_imports(tmp_path: Path) -> None:
    # Kendini denetle: göreli import da yakalanır.
    sample = PKG / "core" / "orchestrator.py"
    assert "aios_daemon.drivers.pool" in _imports(sample)
    assert _hits({"aios_daemon.api.app"}, ("aios_daemon.api",)) == ["aios_daemon.api.app"]
    assert _hits({"aios_daemon.apix"}, ("aios_daemon.api",)) == []


# Saf modüller (CLAUDE.md, ADR-005 D7): I/O, saat, rastgelelik, asyncio, alt süreç yok; somut
# git/worktree, sürücü, lab ve api katmanlarına bağlanmazlar. `core/dag.py`'nin kullandığı saf
# workspace modülleri de aynı kurala tabidir.
PURE_MODULES = (
    "core/dag.py",
    "core/control_loop.py",
    "core/failure_digest.py",
    "core/state_machine.py",
    "core/router.py",
    "workspace/scope_guard.py",
    "workspace/globs.py",
)
IMPURE_IMPORTS = (
    "asyncio",
    "os",
    "subprocess",
    "time",
    "datetime",
    "random",
    "secrets",
    "uuid",
    "pathlib",
    "socket",
    "importlib",
    "shutil",
    "tempfile",
    "io",
    "sys",
    "threading",
    "signal",
    "logging",
    "aios_daemon.workspace.worktree",
    "aios_daemon.workspace.git",
    "aios_daemon.workspace.integrator",
    "aios_daemon.drivers",
    "aios_daemon.lab",
    "aios_daemon.api",
)


@pytest.mark.parametrize("module", PURE_MODULES)
def test_pure_modules_import_nothing_impure(module: str) -> None:
    path = PKG / module
    assert path.is_file(), module
    assert _hits(_imports(path), IMPURE_IMPORTS) == []


def test_dag_imports_only_contracts_and_pure_workspace() -> None:
    allowed = (
        "aios_daemon.contracts",
        "aios_daemon.workspace.scope_guard",
        "aios_daemon.workspace.globs",
    )
    internal = _hits(_imports(PKG / "core" / "dag.py"), ("aios_daemon",))
    assert internal
    assert [i for i in internal if not _hits({i}, allowed)] == []


# `core/dag.py` için standart kitaplık izin listesi (kara listeye ek, dar kapı).
DAG_STDLIB = ("re", "collections.abc", "dataclasses", "types")


def test_dag_stdlib_imports_are_allowlisted() -> None:
    external = [i for i in _imports(PKG / "core" / "dag.py") if not i.startswith("aios_daemon")]
    assert [i for i in external if not _hits({i}, DAG_STDLIB)] == []


def test_purity_detector_catches_forbidden_import() -> None:
    assert _hits({"os.path", "asyncio"}, IMPURE_IMPORTS) == ["asyncio", "os.path"]
    assert _hits({"osutil", "timeit"}, IMPURE_IMPORTS) == []


# `drivers/circuit.py` (ADR-006 D5): saf devre modeli. Kara liste = saf modüllerinki eksi
# `datetime` (tarih aritmetiği serbest, saat okuma ayrıca yasak); iç import yalnız contracts/.
CIRCUIT = PKG / "drivers" / "circuit.py"
CIRCUIT_IMPURE = tuple(i for i in IMPURE_IMPORTS if i != "datetime")
CIRCUIT_STDLIB = ("datetime", "typing", "dataclasses", "math")
CLOCK_CALLS = frozenset({"now", "utcnow", "today", "time", "monotonic", "perf_counter"})


def test_circuit_imports_nothing_impure() -> None:
    assert _hits(_imports(CIRCUIT), CIRCUIT_IMPURE) == []


def test_circuit_imports_only_contracts() -> None:
    internal = _hits(_imports(CIRCUIT), ("aios_daemon",))
    assert internal
    assert [i for i in internal if not i.startswith("aios_daemon.contracts")] == []


def test_circuit_stdlib_imports_are_allowlisted() -> None:
    external = [i for i in _imports(CIRCUIT) if not i.startswith("aios_daemon")]
    assert external
    assert [i for i in external if not _hits({i}, CIRCUIT_STDLIB)] == []


def test_circuit_never_reads_clock() -> None:
    """Saat yalnız `now` parametresiyle gelir: `datetime.now()` vb. çağrı yok."""
    tree = ast.parse(CIRCUIT.read_text(encoding="utf-8"))
    calls = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert calls & CLOCK_CALLS == set()
