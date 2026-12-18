"""Faz 6A DoD: AST bağlam dilimleyici (ADR-004).

Python ve TypeScript küçük test repolarında 0/1/2 halka, bütçe + ölçülen tasarruf, önbellek hit,
ayrıştırma hatası, .gitignore/ikili/büyük dosya atlama ve determinizm.
"""

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from aios_daemon.context.ast_indexer import AstIndexer, IndexCache, parse_source
from aios_daemon.context.slicer import (
    compute_slice,
    discover_files,
    parse_gitignore,
    slice_for_task,
    slice_repo,
)
from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.context import RepoMapSlice


def _body(n: int, ret: str = "x") -> str:
    """Gövde uzunluğu: imzaya göre ham dökümün ne kadar şiştiğini simüle eder."""
    lines = [f"    step_{i} = {i} * 2  # ara hesap {i}" for i in range(n)]
    return "\n".join([*lines, f"    return {ret}"]) + "\n"


def _write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")


def _py_repo(root: Path) -> None:
    _write(
        root,
        {
            ".gitignore": "build/\n*.log\n",
            "app/__init__.py": '"""Uygulama paketi."""\n',
            "app/core.py": (
                '"""Çekirdek iş mantığı."""\n'
                "from app.models import User\n"
                "from .util import slugify\n\n\n"
                "class Service:\n"
                '    """Hizmet."""\n\n'
                "    def __init__(self, name: str) -> None:\n"
                "        self.name = slugify(name)\n\n"
                "    async def run(self, user: User) -> str:\n" + _body(30, "user.name") + "\n\n"
                "def _gizli() -> None:\n    pass\n"
            ),
            "app/models.py": (
                '"""Veri modelleri."""\n\n\n'
                "class User:\n"
                "    def __init__(\n        self,\n        name: str,\n    ) -> None:\n"
                "        self.name = name\n\n"
                "    def _priv(self) -> None:\n        pass\n\n\n"
                "def make_user(name: str) -> User:\n" + _body(40, "User(name)") + "\n\n"
                "type UserId = int\n"
            ),
            "app/util.py": "def slugify(s: str) -> str:\n" + _body(40, "s.lower()"),
            "app/api.py": (
                "from app.core import Service\n\n\n"
                "def handler() -> Service:\n" + _body(40, "Service('a')")
            ),
            "app/unrelated.py": (
                '"""Bağımsız yardımcılar."""\n\n\ndef helper(a: int) -> int:\n' + _body(60, "a")
            ),
            "docs/notes.md": "# Notlar\n" + "metin satırı\n" * 80,
            "build/generated.py": "def gen() -> None:\n    pass\n",
            "debug.log": "log\n",
            "assets/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00binary",
        },
    )


def _ts_repo(root: Path) -> None:
    _write(
        root,
        {
            "src/index.ts": (
                "// Giriş noktası.\n"
                'import { add, type Vec } from "./math.js";\n\n'
                "export function main(v: Vec): number {\n"
                + "".join(f"  const s{i} = add(v.x, {i});\n" for i in range(30))
                + "  return add(v.x, v.y);\n}\n"
            ),
            "src/math.ts": (
                "export interface Vec {\n  x: number;\n  y: number;\n}\n\n"
                "export function add(a: number, b: number): number {\n"
                + "".join(f"  const t{i} = a + {i};\n" for i in range(30))
                + "  return a + b;\n}\n\n"
                "export const mul = async (a: number, b: number): Promise<number> => {\n"
                + "".join(f"  const m{i} = a * {i};\n" for i in range(30))
                + "  return a * b;\n};\n\n"
                "function internal(): void {}\n\n"
                "export class Calc {\n"
                "  private secret(): void {}\n"
                "  sum(xs: number[]): number {\n    return xs.reduce(add, 0);\n  }\n}\n"
            ),
            "src/ui/button.tsx": (
                'import { main } from "../index";\n\n'
                "export function Button(props: { label: string }): JSX.Element {\n"
                + "".join(f"  const b{i} = {i};\n" for i in range(30))
                + "  return <button>{props.label}{main({ x: 1, y: 2 })}</button>;\n}\n"
            ),
            "src/legacy.js": (
                '/** Eski yardımcılar. */\nconst fs = require("fs");\n'
                "function readAll(p) {\n"
                + "".join(f"  const r{i} = {i};\n" for i in range(40))
                + "  return fs.readFileSync(p);\n}\nmodule.exports = { readAll };\n"
            ),
            "package.json": '{"name": "demo", "version": "1.0.0"}\n',
        },
    )


def _indexer(tmp_path: Path) -> AstIndexer:
    return AstIndexer(IndexCache(tmp_path / "cache"))


def _savings(s: RepoMapSlice) -> float:
    return 1 - s.estimated_chars / s.raw_chars


# --- halkalar ------------------------------------------------------------------------------------


def test_python_rings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _py_repo(repo)
    s = slice_repo(
        repo, allowed_paths=["app/core.py"], context_files=[], indexer=_indexer(tmp_path)
    )
    assert s.full_files == ["app/core.py"]
    # core.py → models, util (import ettiği); api.py → core (0. halkayı import eden)
    assert sorted(s.signature_map) == ["app/api.py", "app/models.py", "app/util.py"]
    assert s.summary_files == [".gitignore", "app/__init__.py", "app/unrelated.py", "docs/notes.md"]
    assert s.summaries["app/unrelated.py"] == "Bağımsız yardımcılar."
    assert s.omitted_files == []

    models = {sig.name: sig for sig in s.signature_map["app/models.py"]}
    assert set(models) == {"User", "__init__", "make_user", "UserId"}  # _priv gizli
    assert models["make_user"].signature == "def make_user(name: str) -> User"
    assert models["__init__"].signature == "def __init__(self, name: str) -> None"
    assert models["__init__"].kind == "method"
    assert models["UserId"].kind == "type"
    # İmza halkasında gövde yok.
    ring1 = s.rendered.split("=== HALKA 1")[1].split("=== HALKA 2")[0]
    assert "step_" not in ring1
    assert "def make_user(name: str) -> User  # L" in ring1


def test_typescript_rings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _ts_repo(repo)
    s = slice_repo(
        repo, allowed_paths=["src/index.ts"], context_files=[], indexer=_indexer(tmp_path)
    )
    assert s.full_files == ["src/index.ts"]
    # "./math.js" → math.ts (TS ESM); button.tsx "../index" ile index.ts'yi import ediyor.
    assert sorted(s.signature_map) == ["src/math.ts", "src/ui/button.tsx"]
    assert s.summary_files == ["package.json", "src/legacy.js"]
    assert s.summaries["src/legacy.js"] == "Eski yardımcılar."

    math = {sig.name: sig for sig in s.signature_map["src/math.ts"]}
    assert set(math) == {"Vec", "add", "mul", "Calc", "sum"}  # internal/secret dışa açık değil
    assert math["add"].signature == "function add(a: number, b: number): number"
    assert math["mul"].signature == "const mul = async (a: number, b: number): Promise<number>"
    assert math["Vec"].kind == "interface"
    assert math["sum"].kind == "method"
    assert "const t1" not in s.rendered.split("=== HALKA 1")[1]


def test_context_files_join_ring0_and_glob_allowed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _py_repo(repo)
    s = slice_repo(
        repo,
        allowed_paths=["app/u*.py"],
        context_files=["docs"],  # dizin → altındaki dosyalar
        indexer=_indexer(tmp_path),
    )
    # Önce düzenlenecekler (allowed), sonra salt-okuma bağlamı.
    assert s.full_files == ["app/unrelated.py", "app/util.py", "docs/notes.md"]
    assert sorted(s.signature_map) == ["app/core.py"]  # util.py'yi import eden


def test_slice_for_task_uses_contract_fields(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _ts_repo(repo)
    task = TaskContract(
        task_id="T1",
        title="t",
        objective="o",
        context_files=["package.json"],
        allowed_paths=["src/math.ts"],
        acceptance_criteria=["a"],
        task_category="feature",
        assigned_profile="p",
    )
    s = slice_for_task(repo, task, _indexer(tmp_path))
    assert s.full_files == ["src/math.ts", "package.json"]
    assert sorted(s.signature_map) == ["src/index.ts"]


# --- bütçe ve tasarruf ---------------------------------------------------------------------------


_REPOS: dict[str, tuple[Callable[[Path], None], str]] = {
    "python": (_py_repo, "app/core.py"),
    "typescript": (_ts_repo, "src/index.ts"),
}


@pytest.mark.parametrize("lang", sorted(_REPOS))
def test_budget_respected_and_savings_measured(tmp_path: Path, lang: str) -> None:
    make, allowed = _REPOS[lang]
    repo = tmp_path / "repo"
    make(repo)
    s = slice_repo(repo, allowed_paths=[allowed], context_files=[], indexer=_indexer(tmp_path))
    assert s.estimated_chars == len(s.rendered) <= s.budget_chars
    # Ham döküm = tüm aday dosyaların tam içeriği. Ölçülen tasarruf en az %40.
    assert s.raw_chars > 0
    assert _savings(s) >= 0.40, f"tasarruf {_savings(s):.1%} ({s.estimated_chars}/{s.raw_chars})"


def test_tight_budget_degrades_ring0_then_omits(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _py_repo(repo)
    ix = _indexer(tmp_path)
    core_len = len((repo / "app/core.py").read_text(encoding="utf-8"))
    budget = core_len // 2  # 0. halka tam içerik sığmaz
    s = slice_repo(
        repo, allowed_paths=["app/core.py"], context_files=[], indexer=ix, max_context_chars=budget
    )
    assert s.estimated_chars == len(s.rendered) <= budget
    assert s.full_files == []
    assert "app/core.py" in s.signature_map  # imzalara düşürüldü
    tiny = slice_repo(
        repo, allowed_paths=["app/core.py"], context_files=[], indexer=ix, max_context_chars=10
    )
    assert tiny.rendered == "" and tiny.estimated_chars == 0
    assert "app/core.py" in tiny.omitted_files


def test_deterministic(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _py_repo(repo)
    a = slice_repo(repo, allowed_paths=["app/core.py"], context_files=[], indexer=AstIndexer())
    b = slice_repo(
        repo, allowed_paths=["app/core.py"], context_files=[], indexer=_indexer(tmp_path)
    )
    assert a == b


# --- önbellek ------------------------------------------------------------------------------------


def test_cache_hit_only_changed_file_reparsed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _py_repo(repo)
    cache_dir = tmp_path / "cache"

    def run(ix: AstIndexer) -> RepoMapSlice:
        return slice_repo(repo, allowed_paths=["app/core.py"], context_files=[], indexer=ix)

    first = AstIndexer(IndexCache(cache_dir))
    s1 = run(first)
    py_files = sorted(p for p in discover_files(repo) if p.endswith(".py"))
    assert sorted(first.parsed) == py_files and first.cache_hits == []

    second = AstIndexer(IndexCache(cache_dir))  # yeni süreç gibi: yalnız disk önbelleği
    s2 = run(second)
    assert second.parsed == [] and sorted(second.cache_hits) == py_files
    assert s1 == s2

    util = repo / "app/util.py"
    util.write_text(
        util.read_text(encoding="utf-8") + "\n\ndef extra() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    third = AstIndexer(IndexCache(cache_dir))
    s3 = run(third)
    assert third.parsed == ["app/util.py"]
    assert sorted(third.cache_hits) == [p for p in py_files if p != "app/util.py"]
    assert "extra" in {sig.name for sig in s3.signature_map["app/util.py"]}


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_cache_dir_private_and_corrupt_entry_is_miss(tmp_path: Path) -> None:
    cache = IndexCache(tmp_path / "cache")
    idx = parse_source("a.py", "def f() -> None:\n    pass\n", "python")
    cache.put(idx)
    assert (tmp_path / "cache").stat().st_mode & 0o777 == 0o700
    assert cache.get("a.py", idx.content_sha256) == idx
    assert cache.get("b.py", idx.content_sha256) is None  # anahtar yol içerir
    for f in (tmp_path / "cache").rglob("*.json"):
        f.write_text("{bozuk", encoding="utf-8")
    assert cache.get("a.py", idx.content_sha256) is None


# --- hata ve atlama davranışı --------------------------------------------------------------------


def test_parse_error_does_not_fail_run(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write(
        repo,
        {
            "ok.py": "import broken\n\ndef good() -> int:\n    return 1\n",
            "broken.py": "def ok_part(a: int) -> int:\n    return a\n\ndef bad(:\n  ))) (\n",
        },
    )
    s = slice_repo(repo, allowed_paths=["ok.py"], context_files=[], indexer=AstIndexer())
    assert s.full_files == ["ok.py"]
    assert "broken.py" in s.signature_map
    idx = parse_source("broken.py", (repo / "broken.py").read_text(encoding="utf-8"), "python")
    assert idx.parse_error is True
    assert "ok_part" in {sig.name for sig in idx.signatures}


def test_skips_ignored_binary_large_and_symlinks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _py_repo(repo)
    (repo / "huge.py").write_text("x = 1\n" * 100_000, encoding="utf-8")
    (repo / "latin1.txt").write_bytes(b"caf\xe9 \xe7a")
    (repo / "link.py").symlink_to(repo / "app/util.py")
    files = discover_files(repo)
    assert "build/generated.py" not in files and "debug.log" not in files
    assert "link.py" not in files
    s = slice_repo(
        repo, allowed_paths=["**"], context_files=[], indexer=AstIndexer(), max_file_bytes=64_000
    )
    seen = {*s.full_files, *s.signature_map, *s.summary_files, *s.omitted_files}
    assert "assets/logo.png" not in seen  # ikili
    assert "huge.py" not in seen  # çok büyük
    assert "latin1.txt" not in seen  # UTF-8 değil
    assert "app/core.py" in seen


def test_gitignore_rules() -> None:
    rules = parse_gitignore("# yorum\n*.pyc\n/top.txt\nlogs/\n!keep.pyc\ndocs/**/gen\n")
    from aios_daemon.context.slicer import _ignored  # pyright: ignore[reportPrivateUsage]

    stack = [("", rules)]
    assert _ignored("a/b.pyc", False, stack)
    assert not _ignored("keep.pyc", False, stack)
    assert _ignored("top.txt", False, stack)
    assert not _ignored("sub/top.txt", False, stack)  # baştaki / kökü sabitler
    assert _ignored("x/logs", True, stack) and not _ignored("x/logs", False, stack)
    assert _ignored("docs/a/b/gen", False, stack) and _ignored("docs/gen", False, stack)


def test_unsupported_language_is_path_only() -> None:
    s = compute_slice(
        {"a.rs": "fn main() {}\n", "b.py": "import a\n"},
        {},
        allowed_paths=["b.py"],
        context_files=[],
    )
    assert s.full_files == ["b.py"] and s.summary_files == ["a.rs"]
