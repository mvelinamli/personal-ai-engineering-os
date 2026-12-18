"""Faz 6A düzeltme turu: dilimleyici/dizinleyici sertleştirmeleri (ADR-004)."""

import os
import stat
import sys
import threading
from pathlib import Path

import pytest

from aios_daemon.context.ast_indexer import (
    AstIndexer,
    IndexCache,
    cache_key_version,
    language_for,
    parse_source,
)
from aios_daemon.context.slicer import (
    EDITABLE_TAG,
    compute_slice,
    import_graph,
    read_text_file,
    slice_repo,
)


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def _sig_texts(path: str, text: str) -> dict[str, str]:
    lang = language_for(path)
    assert lang is not None
    return {s.name: s.signature for s in parse_source(path, text, lang).signatures}


# --- 1: kök dışı okuma -------------------------------------------------------------------------


def test_files_through_symlinked_parent_cannot_escape_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write(repo, {"main.py": "x = 1\n"})
    _write(tmp_path / "outside", {"secret.py": "TOKEN = 'gizli'\n"})
    (repo / "link").symlink_to(Path("..") / "outside")
    s = slice_repo(
        repo,
        allowed_paths=["**"],
        context_files=[],
        indexer=AstIndexer(),
        files=["main.py", "link/secret.py"],
    )
    assert "gizli" not in s.rendered
    seen = {*s.full_files, *s.signature_map, *s.summary_files, *s.omitted_files}
    assert seen == {"main.py"}


def test_fifo_is_skipped_without_blocking(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write(repo, {"main.py": "x = 1\n"})
    if sys.platform == "win32":
        pytest.skip("POSIX gerektirir (ADR-014 D8)")
    os.mkfifo(repo / "pipe.py")
    assert read_text_file(repo / "pipe.py", root=repo) is None
    s = slice_repo(
        repo,
        allowed_paths=["**"],
        context_files=[],
        indexer=AstIndexer(),
        files=["main.py", "pipe.py"],
    )
    assert s.full_files == ["main.py"]


def test_symlinked_root_itself_is_allowed(tmp_path: Path) -> None:
    real = tmp_path / "real"
    _write(real, {"a.py": "def f() -> None: ...\n"})
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    assert read_text_file(alias / "a.py", root=alias) is not None


# --- 2: imzaya yorum sızmaz ----------------------------------------------------------------------


def test_python_signature_excludes_body_comments() -> None:
    sigs = _sig_texts(
        "m.py",
        "def f(a):  # satir sonu\n    # SECRET\n    x = 1\n\n"
        "class C(  # taban\n    Base,\n):\n    # GIZLI\n"
        "    def m(self) -> int:  # x\n        return 1\n",
    )
    assert sigs["f"] == "def f(a)"
    assert sigs["C"] == "class C(Base)"
    assert sigs["m"] == "def m(self) -> int"
    assert all("SECRET" not in v and "GIZLI" not in v and "#" not in v for v in sigs.values())


def test_ts_signature_excludes_trailing_comment() -> None:
    sigs = _sig_texts(
        "a.ts",
        "export function f(a: number) // trailing\n{\n  // SECRET\n  return a;\n}\n"
        "export interface I {\n  // GIZLI\n  x: number;\n}\n",
    )
    assert sigs["f"] == "export function f(a: number)".removeprefix("export ")
    assert "GIZLI" not in sigs["I"] and "x: number;" in sigs["I"]


# --- NIT: decorator'lar --------------------------------------------------------------------------


def test_python_decorators_in_signature() -> None:
    sigs = parse_source(
        "d.py",
        "class C:\n    @property\n    def v(self) -> int:\n        return 1\n\n"
        "    @staticmethod\n    def s() -> None: ...\n",
        "python",
    ).signatures
    by = {s.name: s for s in sigs}
    assert by["v"].signature == "@property def v(self) -> int"
    assert by["s"].signature == "@staticmethod def s() -> None"
    assert by["v"].line_start == 2


# --- 3: Python tek segmentli / stdlib importlar --------------------------------------------------


def test_python_stdlib_and_single_segment_imports_not_suffix_matched() -> None:
    files = {
        "app/main.py": "import logging\nimport json\nimport helpers\nimport config\n",
        "app/logging.py": "",
        "tools/json.py": "",
        "app/helpers.py": "",  # betik çalıştırmada aynı dizin sys.path[0]
        "lib/config.py": "",  # başka paketteki tek segmentli ad: eşleşmez
    }
    idx = {p: parse_source(p, t, "python") for p, t in files.items()}
    assert import_graph(idx, files)["app/main.py"] == {"app/helpers.py"}


def test_python_single_segment_root_and_src_modules_resolve() -> None:
    files = {
        "pkg/main.py": "import settings\nimport core.db\n",
        "settings.py": "",
        "src/core/db.py": "",
    }
    idx = {p: parse_source(p, t, "python") for p, t in files.items()}
    assert import_graph(idx, files)["pkg/main.py"] == {"settings.py", "src/core/db.py"}


def test_python_stdlib_shadowed_at_root_resolves() -> None:
    files = {"main.py": "import json\n", "json.py": ""}
    idx = {p: parse_source(p, t, "python") for p, t in files.items()}
    assert import_graph(idx, files)["main.py"] == {"json.py"}


# --- 4: anonim default export --------------------------------------------------------------------


def test_ts_anonymous_default_exports() -> None:
    for code, kind, expect in (
        ("export default class {\n  run(): void {}\n}\n", "class", "export default class"),
        (
            "export default function () {\n  return 1;\n}\n",
            "function",
            "export default function ()",
        ),
        ("export default (a: number) => a;\n", "function", "export default (a: number)"),
    ):
        sigs = parse_source("x.ts", code, "typescript").signatures
        assert sigs[0].name == "default" and sigs[0].kind == kind
        assert sigs[0].signature == expect


# --- NIT: .mts/.cts ve ESM uzantı eşlemesi -------------------------------------------------------


def test_ts_esm_extension_mapping() -> None:
    files = {
        "a.mts": "import { b } from './b.mjs';\nimport c from './c.js';\nexport const x = 1;\n",
        "b.mts": "export const b = 1;\n",
        "c.jsx": "export default function () {}\n",
        "d.cts": "const e = require('./e.cjs');\n",
        "e.cts": "export = 1;\n",
    }
    assert language_for("a.mts") == "typescript" and language_for("z.cjs") == "javascript"
    idx = {p: parse_source(p, t, language_for(p) or "typescript") for p, t in files.items()}
    g = import_graph(idx, files)
    assert g["a.mts"] == {"b.mts", "c.jsx"}
    assert g["d.cts"] == {"e.cts"}


# --- NIT: 0. halkadan düşürülen dosya işareti ----------------------------------------------------


def test_demoted_ring0_file_is_marked_editable() -> None:
    big = "def keep(a: int) -> int:\n" + "    a += 1\n" * 400 + "    return a\n"
    s = compute_slice(
        {"edit.py": big},
        {"edit.py": parse_source("edit.py", big, "python")},
        allowed_paths=["edit.py"],
        context_files=[],
        max_context_chars=300,
    )
    assert "edit.py" in s.signature_map
    assert f"--- edit.py ---{EDITABLE_TAG}" in s.rendered


# --- 5, 6, 7, 8: önbellek ------------------------------------------------------------------------


def test_cache_concurrent_put_get_threads(tmp_path: Path) -> None:
    cache = IndexCache(tmp_path / "cache")
    idx = parse_source("a.py", "def f() -> None:\n    pass\n", "python")
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            for _ in range(50):
                cache.put(idx)
                got = cache.get("a.py", idx.content_sha256)
                assert got is None or got == idx
        except BaseException as e:  # pragma: no cover - teşhis
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert cache.get("a.py", idx.content_sha256) == idx
    assert not list((tmp_path / "cache").rglob("*.tmp"))


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_cache_permissions_tightened_on_existing_dirs(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    cache = IndexCache(root)
    idx = parse_source("a.py", "x = 1\n", "python")
    cache.put(idx)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    files = list(root.rglob("*.json"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(files[0].parent.stat().st_mode) == 0o700


def test_cache_prune_keeps_recent_entries(tmp_path: Path) -> None:
    cache = IndexCache(tmp_path / "cache", max_entries=10)
    idxs = [parse_source(f"m{i}.py", f"x = {i}\n", "python") for i in range(12)]
    # Sınırı aşmak için önce geniş sınırlı bir örnekle doldur.
    filler = IndexCache(tmp_path / "cache", max_entries=10_000)
    for idx in idxs:
        filler.put(idx)
    for n, p in enumerate(sorted(filler.entries(), key=lambda p: p.name)):
        os.utime(p, (1_000 + n, 1_000 + n))
    newest = max(filler.entries(), key=lambda p: p.stat().st_mtime)
    removed = cache.prune()
    left = cache.entries()
    assert removed == 12 - 8 and len(left) == 8
    assert newest in left


def test_cache_key_includes_grammar_versions() -> None:
    v = cache_key_version()
    assert v.startswith("2;") and "tree-sitter-python=" in v and "tree-sitter=" in v
