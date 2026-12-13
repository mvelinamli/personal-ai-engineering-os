"""tree-sitter ile imza (gövdesiz) ve import çıkarımı + `(path, content_sha256)` önbelleği.

0 token: LLM yok. Saat/rastgelelik yok. I/O yalnızca önbellek dizinine okuma/yazma.
Ayrıştırma hatası koşuyu düşürmez: `FileIndex.parse_error=True` ile çıkarılabilenler döner.
"""

import contextlib
import hashlib
import os
import re
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path

import tree_sitter_javascript as ts_javascript
import tree_sitter_python as ts_python
import tree_sitter_typescript as ts_typescript
from pydantic import ValidationError
from tree_sitter import Language, Node, Parser

from aios_daemon.contracts.context import FileIndex, SourceLanguage, SymbolKind, SymbolSignature

# Çıkarım mantığı değişirse artırılır; eski önbellek girdileri kendiliğinden ıskalanır.
INDEX_VERSION = "1"

LANGUAGE_BY_SUFFIX: dict[str, SourceLanguage] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
}

_MAX_SIGNATURE = 300  # tek imza satırı üst sınırı (interface/type gövdesi uzun olabilir)
_MAX_SUMMARY = 120
_OPEN_PAREN_SPACE = re.compile(r"([(\[{]) ")
_TRAILING_COMMA = re.compile(r",? ([)\]}])")


def language_for(path: str) -> SourceLanguage | None:
    return LANGUAGE_BY_SUFFIX.get(Path(path).suffix.lower())


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@cache
def _parser(lang: SourceLanguage) -> Parser:
    capsule = {
        "python": ts_python.language,
        "typescript": ts_typescript.language_typescript,
        "tsx": ts_typescript.language_tsx,
        "javascript": ts_javascript.language,
    }[lang]()
    return Parser(Language(capsule))


# --- yardımcılar -----------------------------------------------------------------------------


def _text(src: bytes, node: Node) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _compact(text: str, limit: int = _MAX_SIGNATURE) -> str:
    one = " ".join(text.split())
    # Çok satırlı parametre listesi: "( self, a, )" → "(self, a)"
    one = _TRAILING_COMMA.sub(r"\1", _OPEN_PAREN_SPACE.sub(r"\1", one))
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _head(src: bytes, node: Node, body: Node | None) -> str:
    """Düğümün gövdeden önceki kısmı (imza)."""
    end = body.start_byte if body is not None else node.end_byte
    return src[node.start_byte : end].decode("utf-8", errors="replace")


def _sig(kind: SymbolKind, name: str, signature: str, node: Node) -> SymbolSignature:
    return SymbolSignature(
        kind=kind,
        name=name,
        signature=_compact(signature),
        line_start=node.start_point[0] + 1,
        line_end=node.end_point[0] + 1,
    )


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed(cur.named_children))


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip().strip("*/#").strip()
        if line:
            return _compact(line, _MAX_SUMMARY)
    return ""


def _is_public_py(name: str) -> bool:
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


# --- Python ------------------------------------------------------------------------------------


def _py_def(src: bytes, node: Node, kind: SymbolKind) -> SymbolSignature | None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    name = _text(src, name_node)
    if not _is_public_py(name):
        return None
    head = _head(src, node, node.child_by_field_name("body")).rstrip().removesuffix(":")
    return _sig(kind, name, head, node)


def _unwrap_decorated(node: Node) -> Node:
    if node.type == "decorated_definition":
        inner = node.child_by_field_name("definition")
        if inner is not None:
            return inner
    return node


def _python(src: bytes, root: Node) -> tuple[list[SymbolSignature], list[str], str]:
    sigs: list[SymbolSignature] = []
    for child in root.named_children:
        node = _unwrap_decorated(child)
        if node.type == "function_definition":
            if (s := _py_def(src, node, "function")) is not None:
                sigs.append(s)
        elif node.type == "class_definition":
            cls = _py_def(src, node, "class")
            if cls is None:
                continue
            sigs.append(cls)
            body = node.child_by_field_name("body")
            for member in body.named_children if body is not None else []:
                m = _unwrap_decorated(member)
                if m.type == "function_definition" and (s := _py_def(src, m, "method")):
                    sigs.append(s)
        elif node.type == "type_alias_statement":
            text = _text(src, node)
            name = text.split()[1].split("[")[0].split("=")[0] if len(text.split()) > 1 else ""
            if name and _is_public_py(name):
                sigs.append(_sig("type", name, text, node))

    imports: list[str] = []
    for node in _walk(root):
        if node.type == "import_statement":
            for n in node.children_by_field_name("name"):
                target = n.child_by_field_name("name") if n.type == "aliased_import" else n
                if target is not None:
                    imports.append(_text(src, target))
        elif node.type == "import_from_statement":
            mod_node = node.child_by_field_name("module_name")
            if mod_node is None:
                continue
            mod = _text(src, mod_node)
            imports.append(mod)
            # `from pkg import sub` alt modül de olabilir; var olmayan aday çözümlemede düşer.
            for n in node.children_by_field_name("name"):
                target = n.child_by_field_name("name") if n.type == "aliased_import" else n
                if target is not None:
                    sep = "" if mod.endswith(".") else "."
                    imports.append(f"{mod}{sep}{_text(src, target)}")

    summary = ""
    first = root.named_children[0] if root.named_children else None
    if first is not None and first.type == "expression_statement":
        expr = first.named_children[0] if first.named_children else None
        if expr is not None and expr.type == "string":
            content = [c for c in expr.named_children if c.type == "string_content"]
            summary = _first_line("".join(_text(src, c) for c in content))
    return sigs, imports, summary


# --- TypeScript / JavaScript -------------------------------------------------------------------

_TS_FUNCS = {"function_declaration", "generator_function_declaration"}
_TS_CLASSES = {"class_declaration", "abstract_class_declaration"}
_TS_SHAPES: dict[str, SymbolKind] = {
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "type",
}
_TS_FUNC_VALUES = {"arrow_function", "function_expression", "function", "generator_function"}


def _string_value(src: bytes, node: Node | None) -> str | None:
    if node is None or node.type != "string":
        return None
    frag = [c for c in node.named_children if c.type == "string_fragment"]
    return _text(src, frag[0]) if frag else ""


def _ts_members(src: bytes, body: Node) -> list[SymbolSignature]:
    out: list[SymbolSignature] = []
    for m in body.named_children:
        if m.type not in {"method_definition", "method_signature", "abstract_method_signature"}:
            continue
        name_node = m.child_by_field_name("name")
        if name_node is None or name_node.type == "private_property_identifier":
            continue
        if any(
            c.type == "accessibility_modifier" and _text(src, c) == "private"
            for c in m.named_children
        ):
            continue
        head = _head(src, m, m.child_by_field_name("body")).rstrip().removesuffix(";")
        out.append(_sig("method", _text(src, name_node), head, m))
    return out


def _ts_decl(src: bytes, node: Node) -> list[SymbolSignature]:
    """Tek bir bildirimden imzalar (export sarmalayıcısı çözülmüş olarak)."""
    t = node.type
    if t == "ambient_declaration":
        return [s for c in node.named_children for s in _ts_decl(src, c)]
    name_node = node.child_by_field_name("name")
    if t in _TS_FUNCS or t == "function_signature":
        if name_node is None:
            return []
        head = _head(src, node, node.child_by_field_name("body")).rstrip().removesuffix(";")
        return [_sig("function", _text(src, name_node), head, node)]
    if t in _TS_CLASSES:
        body = node.child_by_field_name("body")
        name = _text(src, name_node) if name_node is not None else "default"
        out = [_sig("class", name, _head(src, node, body), node)]
        if body is not None:
            out.extend(_ts_members(src, body))
        return out
    if t in _TS_SHAPES:
        if name_node is None:
            return []
        return [_sig(_TS_SHAPES[t], _text(src, name_node), _text(src, node), node)]
    if t in {"lexical_declaration", "variable_declaration"}:
        keyword = _text(src, node.children[0]) if node.children else "const"
        out: list[SymbolSignature] = []
        for decl in node.named_children:
            if decl.type != "variable_declarator":
                continue
            value = decl.child_by_field_name("value")
            dname = decl.child_by_field_name("name")
            if value is None or dname is None or value.type not in _TS_FUNC_VALUES:
                continue
            body = value.child_by_field_name("body")
            end = body.start_byte if body is not None else value.end_byte
            head = src[decl.start_byte : end].decode("utf-8", errors="replace").rstrip()
            head = head.removesuffix("=>").rstrip()
            out.append(_sig("function", _text(src, dname), f"{keyword} {head}", decl))
        return out
    return []


def _decl_names(src: bytes, node: Node) -> set[str]:
    names: set[str] = set()
    n = node.child_by_field_name("name")
    if n is not None:
        names.add(_text(src, n))
    for decl in node.named_children:
        if decl.type == "variable_declarator" and (d := decl.child_by_field_name("name")):
            names.add(_text(src, d))
    return names


def _typescript(src: bytes, root: Node) -> tuple[list[SymbolSignature], list[str], str]:
    top = root.named_children
    exports = [c for c in top if c.type == "export_statement"]
    exported_names: set[str] = set()
    for e in exports:
        for clause in e.named_children:
            if clause.type == "export_clause":
                for spec in clause.named_children:
                    n = spec.child_by_field_name("name")
                    if n is not None:
                        exported_names.add(_text(src, n))

    sigs: list[SymbolSignature] = []
    for child in top:
        if child.type == "export_statement":
            decl = child.child_by_field_name("declaration")
            if decl is None:  # export default class/function ... alan adı olmadan gelebilir
                decl = next(
                    (c for c in child.named_children if c.type in _TS_FUNCS | _TS_CLASSES), None
                )
            if decl is not None:
                sigs.extend(_ts_decl(src, decl))
        elif not exports or (_decl_names(src, child) & exported_names):
            sigs.extend(_ts_decl(src, child))

    imports: list[str] = []
    for node in _walk(root):
        if node.type in {"import_statement", "export_statement"}:
            spec = _string_value(src, node.child_by_field_name("source"))
            if spec:
                imports.append(spec)
        elif node.type == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is None or args is None or not args.named_children:
                continue
            if fn.type == "import" or (fn.type == "identifier" and _text(src, fn) == "require"):
                spec = _string_value(src, args.named_children[0])
                if spec:
                    imports.append(spec)

    summary = ""
    if top and top[0].type == "comment":
        summary = _first_line(_text(src, top[0]))
    return sigs, imports, summary


_EXTRACTORS: dict[
    SourceLanguage, Callable[[bytes, Node], tuple[list[SymbolSignature], list[str], str]]
] = {
    "python": _python,
    "typescript": _typescript,
    "tsx": _typescript,
    "javascript": _typescript,
}


def _fallback_summary(sigs: list[SymbolSignature]) -> str:
    names = [s.name for s in sigs if s.kind != "method"]
    if not names:
        return ""
    more = ", …" if len(names) > 5 else ""
    return _compact(f"{len(names)} sembol: {', '.join(names[:5])}{more}", _MAX_SUMMARY)


def parse_source(path: str, text: str, lang: SourceLanguage) -> FileIndex:
    """Saf ayrıştırma: önbelleğe bakmaz. Hata koşuyu düşürmez."""
    sha = content_sha256(text)
    base = FileIndex(path=path, content_sha256=sha, language=lang, size_chars=len(text))
    src = text.encode("utf-8")
    try:
        tree = _parser(lang).parse(src)
        sigs, imports, summary = _EXTRACTORS[lang](src, tree.root_node)
    except Exception:  # tree-sitter/çıkarım beklenmedik hatası: dosya yalnız yol olarak kalır
        return base.model_copy(update={"parse_error": True})
    return base.model_copy(
        update={
            "signatures": sigs,
            "imports": list(dict.fromkeys(imports)),  # sıra korunarak tekilleştir
            "summary": summary or _fallback_summary(sigs),
            "parse_error": tree.root_node.has_error,
        }
    )


# --- önbellek ----------------------------------------------------------------------------------


def default_cache_dir(aios_home: str = "~/.aios") -> Path:
    """Varsayılan yerel önbellek: `<aios_home>/context_cache/` (0700)."""
    return Path(aios_home).expanduser() / "context_cache"


class IndexCache:
    """Disk önbelleği: her `(INDEX_VERSION, path, content_sha256)` için bir JSON dosyası.

    Bozuk/okunamayan girdi ıskalama sayılır; yazma hatası yutulur (önbellek en iyi çabadır).
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def _file(self, path: str, sha: str) -> Path:
        key = hashlib.sha256(f"{INDEX_VERSION}\0{path}\0{sha}".encode()).hexdigest()
        return self.root / key[:2] / f"{key}.json"

    def get(self, path: str, sha: str) -> FileIndex | None:
        f = self._file(path, sha)
        try:
            idx = FileIndex.model_validate_json(f.read_bytes())
        except (OSError, ValidationError, ValueError):
            return None
        return idx if idx.path == path and idx.content_sha256 == sha else None

    def put(self, idx: FileIndex) -> None:
        f = self._file(idx.path, idx.content_sha256)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            f.parent.mkdir(exist_ok=True, mode=0o700)
            tmp.write_text(idx.model_dump_json(), encoding="utf-8")
            os.replace(tmp, f)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()


class AstIndexer:
    """Önbellekli dizinleyici. `parsed`/`cache_hits` ölçüm ve test içindir."""

    def __init__(self, cache: IndexCache | None = None) -> None:
        self.cache = cache
        self.parsed: list[str] = []
        self.cache_hits: list[str] = []

    def index(self, path: str, text: str) -> FileIndex | None:
        """Desteklenmeyen dil → None (dosya yine 0./2. halkada yol/içerik olarak kullanılabilir)."""
        lang = language_for(path)
        if lang is None:
            return None
        sha = content_sha256(text)
        if self.cache is not None and (hit := self.cache.get(path, sha)) is not None:
            self.cache_hits.append(path)
            return hit
        idx = parse_source(path, text, lang)
        self.parsed.append(path)
        if self.cache is not None:
            self.cache.put(idx)
        return idx
