"""Mimari import yönü (ARCHITECTURE.md §10).

contracts ◄ config/workspace/drivers/lab/context ◄ core ◄ api
                                                 ◄ session ◄ api   (ADR-008: core ile kardeş)
                                                 ◄ system  ◄ api   (ADR-009: core ile kardeş)
aios_daemon/cli.py: en üst giriş katmanı (ADR-009 D2); kimse import etmez.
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
    "session",
    "system",
    "contracts",
    "osutil",
)
CONCRETE_DRIVERS = (
    "aios_daemon.drivers.claude_cli",
    "aios_daemon.drivers.codex_cli",
    "aios_daemon.drivers.google_cli",
    "aios_daemon.drivers.antigravity_cli",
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


def _package(path: Path) -> str:
    package = _module_name(path)
    if path.name != "__init__.py":
        package = package.rpartition(".")[0]
    return package


def _imports(path: Path) -> set[str]:
    """Dosyanın import ettiği tüm modül adları (göreli importlar mutlaklaştırılır)."""
    return _imports_src(path.read_text(encoding="utf-8"), _package(path))


def _resolve_from(node: ast.ImportFrom, package: str) -> str:
    if node.level:
        base = package.split(".")
        base = base[: len(base) - (node.level - 1)]
        return ".".join([*base, node.module] if node.module else base)
    return node.module or ""


def _imports_src(source: str, package: str) -> set[str]:
    tree = ast.parse(source)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            mod = _resolve_from(node, package)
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
        f.relative_to(PKG).as_posix(): h
        for f in files
        if (h := _hits(_imports(f), ("aios_daemon.api",)))
    }
    assert bad == {}


def test_contracts_import_only_contracts() -> None:
    bad: dict[str, list[str]] = {}
    for f in _files("contracts"):
        internal = _hits(_imports(f), ("aios_daemon",))
        outside = [i for i in internal if not i.startswith("aios_daemon.contracts")]
        if outside:
            bad[f.relative_to(PKG).as_posix()] = outside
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
            bad[f.relative_to(PKG).as_posix()] = outside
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
            bad[f.relative_to(PKG).as_posix()] = outside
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
    bad = {
        f.relative_to(PKG).as_posix(): h for f in files if (h := _hits(_imports(f), NETWORK_OR_LLM))
    }
    assert bad == {}


def test_core_never_imports_concrete_drivers() -> None:
    bad = {
        f.relative_to(PKG).as_posix(): h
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


# --- ADR-007 D12: saf lab modülleri, lab ◄ core yönü, gölge çalıştırıcı yalıtımı ----------------
# Saf lab modülleri (A/V/S adımları) — hepsi mevcut; dosya yoksa test KIRILIR (ADR-007 DoD 5).
LAB_PURE_MODULES = (
    "lab/stats.py",
    "lab/advisor.py",
    "lab/policy_patch.py",
    "lab/shadow_policy.py",
)
LAB_PURE_SIBLINGS = tuple(
    "aios_daemon." + m.removesuffix(".py").replace("/", ".") for m in LAB_PURE_MODULES
)
# Saf modül kara listesi; `aios_daemon.lab` yasağı "yalnız saf lab kardeşleri" istisnasıyla
# daraltılır (depolar ve politika yöneticisi I/O yapar).
LAB_PURE_IMPURE = (
    *(i for i in IMPURE_IMPORTS if i != "aios_daemon.lab"),
    "aios_daemon.lab.store",
    "aios_daemon.lab.run_store",
    "aios_daemon.lab.policy_manager",
    "aios_daemon.core",
    "aios_daemon.config",
    "aios_daemon.context",
    "aios_daemon.osutil",
)
LAB_PURE_STDLIB = (
    "__future__",
    "math",
    "statistics",
    "hashlib",
    "json",
    "typing",
    "collections",
    "dataclasses",
    "itertools",
    "functools",
    "re",
    "enum",
    "bisect",
    "fractions",
)


def _lab_pure_imports(source: str, package: str = "aios_daemon.lab") -> set[str]:
    """Saf lab modülünün importları; ``from aios_daemon.lab import stats`` / ``from . import
    stats`` biçimindeki **yalnız saf kardeş** importlarında çıplak paket adı (``aios_daemon.lab``,
    ``__init__`` yürütülür ama I/O yapmaz) düşülür. Çıplak ``import aios_daemon.lab`` ya da I/O
    kardeşi (``from . import store``) içeren biçim çıplak adı korur → kural yakalar."""
    imports = _imports_src(source, package)
    bare = "aios_daemon.lab"
    if bare not in imports:
        return imports
    ok = True
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import) and any(a.name == bare for a in node.names):
            ok = False
        elif isinstance(node, ast.ImportFrom) and _resolve_from(node, package) == bare:
            ok = ok and all(f"{bare}.{a.name}" in LAB_PURE_SIBLINGS for a in node.names)
    return imports - {bare} if ok else imports


@pytest.mark.parametrize(
    ("source", "allowed"),
    [
        ("from aios_daemon.lab import stats", True),
        ("from . import stats, advisor", True),
        ("from .stats import compute", True),
        ("from aios_daemon.lab.shadow_policy import should_sample", True),
        ("from aios_daemon.lab import store", False),
        ("from . import stats, run_store", False),
        ("import aios_daemon.lab", False),
        ("from aios_daemon import lab", False),
    ],
)
def test_lab_pure_sibling_import_forms(source: str, allowed: bool) -> None:
    """NIT 6: saf kardeşler her import biçimiyle kabul, I/O kardeşleri/çıplak paket reddedilir."""
    imports = _lab_pure_imports(source)
    internal = _hits(imports, ("aios_daemon",))
    bad = [i for i in internal if not _hits({i}, ("aios_daemon.contracts", *LAB_PURE_SIBLINGS))]
    assert (bad == [] and _hits(imports, LAB_PURE_IMPURE) == []) is allowed


@pytest.mark.parametrize("module", LAB_PURE_MODULES)
def test_lab_pure_modules_import_nothing_impure(module: str) -> None:
    path = PKG / module
    assert path.is_file(), module
    imports = _lab_pure_imports(path.read_text(encoding="utf-8"), _package(path))
    assert _hits(imports, LAB_PURE_IMPURE) == []
    internal = _hits(imports, ("aios_daemon",))
    allowed = ("aios_daemon.contracts", *LAB_PURE_SIBLINGS)
    assert [i for i in internal if not _hits({i}, allowed)] == []
    external = [i for i in imports if not i.startswith("aios_daemon")]
    assert [i for i in external if not _hits({i}, LAB_PURE_STDLIB)] == []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert calls & CLOCK_CALLS == set()


# Kapalı dünya: lab/ altındaki her modül (alt paketler dahil) ya saftır ya da bu açık I/O
# listesindedir; bilinmeyen dosya testi kırar (yeni modül bilinçli olarak sınıflandırılmalı).
LAB_IO_MODULES = (
    "lab/__init__.py",
    "lab/store.py",
    "lab/run_store.py",
    "lab/policy_manager.py",
)


def test_lab_modules_closed_world() -> None:
    known = set(LAB_PURE_MODULES) | set(LAB_IO_MODULES)
    unknown = sorted(
        f.relative_to(PKG).as_posix()
        for f in _files("lab")
        if f.relative_to(PKG).as_posix() not in known
    )
    assert unknown == [], f"lab/ altında sınıflandırılmamış modül: {unknown}"
    assert set(LAB_PURE_MODULES).isdisjoint(LAB_IO_MODULES)


def test_lab_pure_rules_catch_store_import() -> None:
    assert _hits({"aios_daemon.lab.store"}, LAB_PURE_IMPURE) == ["aios_daemon.lab.store"]
    assert _hits({"aios_daemon.lab.stats"}, LAB_PURE_IMPURE) == []
    assert _hits({"aios_daemon.lab.stats.compute"}, LAB_PURE_SIBLINGS) != []


def test_lab_never_imports_core() -> None:
    """lab/ core/'un altındadır (ARCHITECTURE §10); gölge çalıştırıcı core/'dadır."""
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in _files("lab")
        if (h := _hits(_imports(f), ("aios_daemon.core",)))
    }
    assert bad == {}


def test_core_never_imports_policy_manager() -> None:
    """Politika yazımı yalnız REST'ten (ADR-007 D12): core/ lab.policy_manager'ı import etmez."""
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in _files("core")
        if (h := _hits(_imports(f), ("aios_daemon.lab.policy_manager",)))
    }
    assert bad == {}


def test_shadow_runner_never_touches_integration() -> None:
    """Gölge deney staging/base'e inemez (ADR-007 D2.3): entegratör import edilmez."""
    path = PKG / "core" / "shadow_runner.py"
    assert path.is_file()
    forbidden = (
        "aios_daemon.workspace.integrator",
        "aios_daemon.lab.policy_manager",
        "aios_daemon.core.orchestrator",
        "aios_daemon.api",
    )
    assert _hits(_imports(path), forbidden) == []
    # Görev commit'i / staging yolu da çağrılmaz (D2.3).
    tree = ast.parse(path.read_text(encoding="utf-8"))
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    banned = {"commit_work", "apply_to_staging", "merge_into_base", "_stage", "open_staging"}
    assert called & banned == set()


def test_shadow_policy_is_listed_pure() -> None:
    """ADR-007 D12: gölge örnekleme politikası saf modül listesindedir (I/O kardeşi değil)."""
    assert "lab/shadow_policy.py" in LAB_PURE_MODULES
    assert "lab/shadow_policy.py" not in LAB_IO_MODULES


# --- ADR-008 D2: session/ katmanı (core/ ile kardeş), saf modüller, kapalı dünya ----------------
# Tüm modül adları baştan listelenir (A1/S1–S5 adımları dosyaları ekledikçe otomatik denetlenir).
SESSION_PURE_MODULES = (
    "session/ports.py",
    "session/ledger.py",
    "session/context_builder.py",
    "session/ask_hints.py",
    "session/families.py",
    "session/chat_prompt.py",  # ADR-012 D3
    "session/task_proposal.py",  # ADR-012 D4
)
SESSION_IO_MODULES = (
    "session/__init__.py",
    "session/store.py",
    "session/service.py",
    "session/ask_runner.py",
    "session/ledger_compressor.py",
    "session/critique.py",
    "session/promoter.py",
    "session/drafts.py",
)
# session/ yalnız bunları import eder; core/lab/config/api/somut sürücü/worktree yasak.
SESSION_ALLOWED_INTERNAL = (
    "aios_daemon.contracts",
    "aios_daemon.osutil",
    "aios_daemon.context",
    "aios_daemon.drivers.base",
    "aios_daemon.drivers.pool",
    "aios_daemon.workspace.git",
    "aios_daemon.workspace.globs",
    "aios_daemon.session",
)
SESSION_PURE_IMPURE = (
    *(i for i in IMPURE_IMPORTS if i not in ("aios_daemon.lab", "aios_daemon.drivers")),
    "aios_daemon.lab",
    "aios_daemon.core",
    "aios_daemon.config",
    "aios_daemon.context",
    "aios_daemon.drivers",
    "aios_daemon.osutil",
    "aios_daemon.session.store",
    "aios_daemon.session.service",
    "aios_daemon.session.ask_runner",
    "aios_daemon.session.ledger_compressor",
    "aios_daemon.session.critique",
    "aios_daemon.session.promoter",
    "aios_daemon.session.drafts",
)
SESSION_PURE_STDLIB = (
    "__future__",
    "typing",
    "collections",
    "dataclasses",
    "itertools",
    "functools",
    "re",
    "enum",
    "json",
    "hashlib",
    "math",
)
SESSION_PURE_PRESENT = [m for m in SESSION_PURE_MODULES if (PKG / m).is_file()]
# Saf modül dosyaları olmasa bile bu çekirdek B0'da bulunmalıdır.
SESSION_B0_FILES = ("session/__init__.py", "session/ports.py", "session/store.py")


def test_session_layer_exists_with_b0_files() -> None:
    for rel in SESSION_B0_FILES:
        assert (PKG / rel).is_file(), rel
    assert "session/ports.py" in SESSION_PURE_PRESENT


def test_session_import_allowlist() -> None:
    files = _files("session")
    assert files
    bad: dict[str, list[str]] = {}
    for f in files:
        internal = _hits(_imports(f), ("aios_daemon",))
        outside = [i for i in internal if not _hits({i}, SESSION_ALLOWED_INTERNAL)]
        if outside:
            bad[f.relative_to(PKG).as_posix()] = outside
    assert bad == {}


def test_session_never_imports_concrete_drivers_or_core() -> None:
    forbidden = (
        *CONCRETE_DRIVERS,
        "aios_daemon.core",
        "aios_daemon.lab",
        "aios_daemon.config",
        "aios_daemon.api",
    )
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in _files("session")
        if (h := _hits(_imports(f), forbidden))
    }
    assert bad == {}


@pytest.mark.parametrize("layer", ["core", "lab", "drivers", "context", "config", "workspace"])
def test_core_lab_drivers_context_never_import_session(layer: str) -> None:
    files = _files(layer)
    assert files
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in files
        if (h := _hits(_imports(f), ("aios_daemon.session",)))
    }
    assert bad == {}


@pytest.mark.parametrize("module", SESSION_PURE_PRESENT)
def test_session_pure_modules_import_nothing_impure(module: str) -> None:
    path = PKG / module
    imports = _imports(path)
    assert _hits(imports, SESSION_PURE_IMPURE) == []
    internal = _hits(imports, ("aios_daemon",))
    allowed = (
        "aios_daemon.contracts",
        "aios_daemon.workspace.globs",
        *("aios_daemon." + m.removesuffix(".py").replace("/", ".") for m in SESSION_PURE_MODULES),
    )
    assert [i for i in internal if not _hits({i}, allowed)] == []
    external = [i for i in imports if not i.startswith("aios_daemon")]
    assert [i for i in external if not _hits({i}, SESSION_PURE_STDLIB)] == []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert calls & CLOCK_CALLS == set()


def test_session_modules_closed_world() -> None:
    known = set(SESSION_PURE_MODULES) | set(SESSION_IO_MODULES)
    unknown = sorted(
        f.relative_to(PKG).as_posix()
        for f in _files("session")
        if f.relative_to(PKG).as_posix() not in known
    )
    assert unknown == [], f"session/ altında sınıflandırılmamış modül: {unknown}"
    assert set(SESSION_PURE_MODULES).isdisjoint(SESSION_IO_MODULES)


def test_session_never_touches_worktrees() -> None:
    """Oturumlar worktree açmaz (ADR-008 D1): worktree/integrator import'u ve `worktree`
    git alt komutu çağrısı yok (AST ile)."""
    forbidden = ("aios_daemon.workspace.worktree", "aios_daemon.workspace.integrator")
    for f in _files("session"):
        assert _hits(_imports(f), forbidden) == [], f
        tree = ast.parse(f.read_text(encoding="utf-8"))
        literals: set[str] = set()
        for n in ast.walk(tree):
            # Yalnız çağrı argümanları ve liste/demet/küme elemanları: docstring yanlış pozitif
            # üretmez (docstring bir ifade deyimidir, kapsayıcı değil).
            if isinstance(n, ast.Call):
                elts: list[ast.expr] = [*n.args, *(k.value for k in n.keywords)]
            elif isinstance(n, ast.List | ast.Tuple | ast.Set):
                elts = list(n.elts)
            else:
                continue
            literals |= {
                e.value for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
            }
        assert "worktree" not in literals, f


def test_session_rules_catch_violations() -> None:
    assert _hits({"aios_daemon.core.orchestrator"}, SESSION_PURE_IMPURE) != []
    assert _hits({"aios_daemon.drivers.claude_cli"}, CONCRETE_DRIVERS) != []
    assert _hits({"aios_daemon.drivers.google_cli"}, CONCRETE_DRIVERS) != []
    assert _hits({"aios_daemon.drivers.pool"}, SESSION_ALLOWED_INTERNAL) != []
    assert _hits({"aios_daemon.drivers.mock"}, SESSION_ALLOWED_INTERNAL) == []
    assert _hits({"aios_daemon.workspace.git"}, SESSION_ALLOWED_INTERNAL) != []
    assert _hits({"aios_daemon.workspace.worktree"}, SESSION_ALLOWED_INTERNAL) == []


# --- ADR-009 D2: system/ katmanı (core/ ile kardeş), saf modüller, kapalı dünya, cli --
SYSTEM_PURE_MODULES = (
    "system/report.py",
    "system/detect.py",
    "system/routing_defaults.py",
)
SYSTEM_IO_MODULES = (
    "system/__init__.py",
    "system/ports.py",
    "system/doctor.py",
    "system/initializer.py",
    "system/bootstrap.py",
    "system/providers.py",
)
# system/ yalnız bunları import eder; core/session/lab/api/context yasak.
SYSTEM_ALLOWED_INTERNAL = (
    "aios_daemon.contracts",
    "aios_daemon.osutil",
    "aios_daemon.config",
    "aios_daemon.workspace.git",
    "aios_daemon.workspace.globs",
    "aios_daemon.system",
)
SYSTEM_FORBIDDEN = (
    "aios_daemon.core",
    "aios_daemon.session",
    "aios_daemon.lab",
    "aios_daemon.api",
    "aios_daemon.context",
    "aios_daemon.drivers",
    "aios_daemon.cli",
)
SYSTEM_PURE_IMPURE = (
    *(i for i in IMPURE_IMPORTS if i not in ("aios_daemon.lab", "aios_daemon.drivers")),
    *SYSTEM_FORBIDDEN,
    "aios_daemon.config",
    "aios_daemon.drivers",
    "aios_daemon.osutil",
    "aios_daemon.workspace",
    "aios_daemon.system.ports",
    "aios_daemon.system.doctor",
    "aios_daemon.system.initializer",
    "aios_daemon.system.bootstrap",
    "aios_daemon.system.providers",
)
SYSTEM_PURE_STDLIB = SESSION_PURE_STDLIB
SYSTEM_PURE_PRESENT = [m for m in SYSTEM_PURE_MODULES if (PKG / m).is_file()]
CLI_ALLOWED_INTERNAL = (
    "aios_daemon.system",
    "aios_daemon.config",
    "aios_daemon.contracts",
    "aios_daemon.osutil",
    "aios_daemon.cli",
)
CLI_FORBIDDEN = ("aios_daemon.api", "aios_daemon.core", "aios_daemon.session")


def test_system_layer_exists() -> None:
    assert (PKG / "system" / "__init__.py").is_file()
    assert set(SYSTEM_PURE_PRESENT) == set(SYSTEM_PURE_MODULES)  # saf modüller Ö+A1'de mevcut


def test_system_import_allowlist() -> None:
    bad: dict[str, list[str]] = {}
    for f in _files("system"):
        internal = _hits(_imports(f), ("aios_daemon",))
        outside = [i for i in internal if not _hits({i}, SYSTEM_ALLOWED_INTERNAL)]
        if outside:
            bad[f.relative_to(PKG).as_posix()] = outside
    assert bad == {}


def test_system_never_imports_forbidden_layers() -> None:
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in _files("system")
        if (h := _hits(_imports(f), SYSTEM_FORBIDDEN))
    }
    assert bad == {}


@pytest.mark.parametrize("layer", ["core", "session", "lab", "drivers", "context", "config"])
def test_lower_layers_never_import_system(layer: str) -> None:
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in _files(layer)
        if (h := _hits(_imports(f), ("aios_daemon.system",)))
    }
    assert bad == {}


@pytest.mark.parametrize("module", SYSTEM_PURE_PRESENT)
def test_system_pure_modules_import_nothing_impure(module: str) -> None:
    path = PKG / module
    imports = _imports(path)
    assert _hits(imports, SYSTEM_PURE_IMPURE) == []
    internal = _hits(imports, ("aios_daemon",))
    allowed = (
        "aios_daemon.contracts",
        *("aios_daemon." + m.removesuffix(".py").replace("/", ".") for m in SYSTEM_PURE_MODULES),
    )
    assert [i for i in internal if not _hits({i}, allowed)] == []
    external = [i for i in imports if not i.startswith("aios_daemon")]
    assert [i for i in external if not _hits({i}, SYSTEM_PURE_STDLIB)] == []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert calls & CLOCK_CALLS == set()


def test_system_modules_closed_world() -> None:
    known = set(SYSTEM_PURE_MODULES) | set(SYSTEM_IO_MODULES)
    unknown = sorted(
        f.relative_to(PKG).as_posix()
        for f in _files("system")
        if f.relative_to(PKG).as_posix() not in known
    )
    assert unknown == [], f"system/ altında sınıflandırılmamış modül: {unknown}"
    assert set(SYSTEM_PURE_MODULES).isdisjoint(SYSTEM_IO_MODULES)


def test_cli_is_top_entry_layer() -> None:
    """cli.py (varsa) yalnız system/config/contracts/osutil import eder; kimse onu import etmez."""
    cli = PKG / "cli.py"
    if cli.is_file():
        imports = _imports(cli)
        assert _hits(imports, CLI_FORBIDDEN) == []
        internal = _hits(imports, ("aios_daemon",))
        assert [i for i in internal if not _hits({i}, CLI_ALLOWED_INTERNAL)] == []
    bad = {
        f.relative_to(PKG).as_posix(): h
        for f in sorted(PKG.rglob("*.py"))
        if f != cli and (h := _hits(_imports(f), ("aios_daemon.cli",)))
    }
    assert bad == {}


def test_system_rules_catch_violations() -> None:
    assert _hits({"aios_daemon.core.orchestrator"}, SYSTEM_FORBIDDEN) != []
    assert _hits({"aios_daemon.session.store"}, SYSTEM_FORBIDDEN) != []
    assert _hits({"aios_daemon.drivers.registry"}, SYSTEM_FORBIDDEN) != []
    assert _hits({"aios_daemon.drivers.claude_cli"}, SYSTEM_ALLOWED_INTERNAL) == []
    assert _hits({"aios_daemon.drivers.registry"}, SYSTEM_ALLOWED_INTERNAL) == []
    assert _hits({"aios_daemon.drivers.pool"}, SYSTEM_ALLOWED_INTERNAL) == []
    assert _hits({"aios_daemon.workspace.git"}, SYSTEM_ALLOWED_INTERNAL) != []
    assert _hits({"aios_daemon.system.doctor"}, SYSTEM_PURE_IMPURE) != []
    assert _hits({"aios_daemon.system.report"}, SYSTEM_PURE_IMPURE) == []
    assert _hits({"aios_daemon.api.app"}, CLI_FORBIDDEN) != []
