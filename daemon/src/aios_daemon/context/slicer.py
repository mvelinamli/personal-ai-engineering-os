"""3 halkalı bağlam dilimleyici (ADR-004).

* 0. halka: `allowed_paths` + `context_files` → tam içerik
* 1. halka: 0. halkanın import ettiği veya 0. halkayı import eden dosyalar → yalnız imzalar
* 2. halka: kalan dosyalar → yol + tek satır özet

`max_context_chars` bütçesine içten dışa açgözlü paketlenir; sığmayan 0. halka dosyası önce
imzalara, sonra özete düşürülür, o da sığmazsa `omitted_files`'a yazılır. Sıralama deterministiktir.
`compute_slice` saftır (I/O yok); `slice_repo` yalnızca dosya okur + önbelleği kullanır.
"""

import os
import posixpath
import re
import stat
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from aios_daemon.context.ast_indexer import AstIndexer
from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.context import FileIndex, RepoMapSlice, SymbolSignature

DEFAULT_MAX_CONTEXT_CHARS = 60_000
DEFAULT_MAX_FILE_BYTES = 256 * 1024
_BINARY_SNIFF = 8192
# .gitignore olmasa da asla taranmayan dizinler.
_ALWAYS_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__", ".mypy_cache"})

_TS_EXTS = (".ts", ".tsx", ".d.ts", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
# TS ESM: içe aktarma belirteci derlenmiş uzantıyı yazar; kaynak dosya başka uzantıda olabilir.
_TS_EMIT_SOURCES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (".js", (".ts", ".tsx", ".jsx")),
    (".jsx", (".tsx",)),
    (".mjs", (".mts",)),
    (".cjs", (".cts",)),
)
_STDLIB = frozenset(sys.stdlib_module_names)
# Tek segmentli / stdlib adlı mutlak importlar yalnız bu kaynak köklerinde aranır.
_PY_SOURCE_ROOTS = ("", "src/")

H0 = "=== HALKA 0: TAM İÇERİK ===\n"
H1 = "=== HALKA 1: İMZALAR ===\n"
H2 = "=== HALKA 2: DOSYA HARİTASI ===\n"


# --- glob (workspace/globs.py ile aynı anlam: `**` dizin aşar, `*` aşmaz) ----------------------


@lru_cache(maxsize=256)
def _compile_glob(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _norm(p: str) -> str | None:
    if not p or p.startswith("/") or "\\" in p or "\0" in p:
        return None
    n = posixpath.normpath(p)
    return None if n in (".", "..") or n.startswith("../") else n


def _matches(path: str, patterns: Iterable[str]) -> bool:
    for raw in patterns:
        pat = _norm(raw)
        if pat is None:
            continue
        # Dizin verilmişse (ör. "src/pkg") altındaki her dosya da eşleşir.
        if _compile_glob(pat).match(path) or path.startswith(pat.rstrip("/") + "/"):
            return True
    return False


# --- .gitignore ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _IgnoreRule:
    regex: re.Pattern[str]
    negate: bool
    dir_only: bool
    anchored: bool


def _gitignore_regex(pat: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("/**", i) and i + 3 == len(pat):
            out.append("/.*")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        elif pat[i] == "[":
            j = pat.find("]", i + 1)
            if j == -1:
                out.append(re.escape("["))
                i += 1
            else:
                body = pat[i + 1 : j].replace("\\", "\\\\")
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = j + 1
        elif pat[i] == "\\" and i + 1 < len(pat):
            out.append(re.escape(pat[i + 1]))
            i += 2
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return "".join(out)


def parse_gitignore(text: str) -> list[_IgnoreRule]:
    """Git'in yaygın alt kümesi: yorum, `!` olumsuzlama, sondaki `/`, baştaki `/`, `**`."""
    rules: list[_IgnoreRule] = []
    for line in text.splitlines():
        line = line.rstrip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        if negate or line.startswith("\\"):
            line = line[1:]
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        if not line:
            continue
        anchored = "/" in line
        line = line.lstrip("/")
        try:
            regex = re.compile(_gitignore_regex(line) + r"\Z")
        except re.error:
            continue
        rules.append(_IgnoreRule(regex, negate, dir_only, anchored))
    return rules


def _ignored(rel: str, is_dir: bool, stack: Sequence[tuple[str, list[_IgnoreRule]]]) -> bool:
    """Son eşleşen kural kazanır (üst dizinden alt dizine sırayla)."""
    result = False
    for base, rules in stack:
        if base and not rel.startswith(base + "/"):
            continue
        sub = rel[len(base) + 1 :] if base else rel
        name = sub.rsplit("/", 1)[-1]
        for r in rules:
            if r.dir_only and not is_dir:
                continue
            if r.regex.match(sub if r.anchored else name):
                result = not r.negate
    return result


def discover_files(root: Path) -> list[str]:
    """Repo-göreli, sıralı dosya listesi. `.gitignore`'a uyanlar, symlink'ler ve
    `_ALWAYS_SKIP_DIRS` atlanır. Hariç tutulan dizinin içine inilmez (git davranışı)."""
    found: list[str] = []
    stack: list[tuple[str, list[_IgnoreRule]]] = []

    def visit(rel_dir: str) -> None:
        abs_dir = root / rel_dir if rel_dir else root
        gi = abs_dir / ".gitignore"
        pushed = False
        if gi.is_file() and not gi.is_symlink():
            try:
                stack.append((rel_dir, parse_gitignore(gi.read_text(encoding="utf-8"))))
                pushed = True
            except (OSError, UnicodeDecodeError):
                pass
        try:
            entries = sorted(os.scandir(abs_dir), key=lambda e: e.name)
        except OSError:
            entries = []
        for e in entries:
            rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
            if e.is_symlink():
                continue
            if e.is_dir():
                if e.name in _ALWAYS_SKIP_DIRS or _ignored(rel, True, stack):
                    continue
                visit(rel)
            elif e.is_file() and not _ignored(rel, False, stack):
                found.append(rel)
        if pushed:
            stack.pop()

    visit("")
    return found


def read_text_file(
    path: Path, max_bytes: int = DEFAULT_MAX_FILE_BYTES, *, root: Path | None = None
) -> str | None:
    """Metin dosyasını okur; ikili (NUL / UTF-8 değil), çok büyük ya da okunamaz → None.

    Symlink (son bileşen) ve düzenli olmayan dosyalar (FIFO, aygıt…) okunmaz; FIFO'da bloklamamak
    için `O_NONBLOCK` ile açılıp `fstat` ile `S_ISREG` doğrulanır. `root` verilirse gerçek yol
    (`resolve`) kökün içinde değilse okunmaz — symlink'li üst dizin üzerinden kaçış kapanır.
    """
    try:
        if root is not None and not path.resolve(strict=True).is_relative_to(root.resolve()):
            return None
        fd = os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
                return None
            data = fh.read(max_bytes + 1)
    except (OSError, RuntimeError):  # RuntimeError: resolve döngüsü (eski Python)
        return None
    if len(data) > max_bytes:
        return None
    if b"\0" in data[:_BINARY_SNIFF]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# --- import çözümleme --------------------------------------------------------------------------


def _py_module_map(paths: Iterable[str]) -> dict[str, list[str]]:
    """Noktalı modül adının her son eki → dosyalar (kaynak kökü bilinmediği için)."""
    out: dict[str, list[str]] = {}
    for p in paths:
        if not p.endswith(".py"):
            continue
        parts = p[:-3].split("/")
        if parts[-1] == "__init__":
            parts.pop()
        for k in range(len(parts)):
            out.setdefault(".".join(parts[k:]), []).append(p)
    for v in out.values():
        # Belirsizlikte en kısa kök öneki (en "üst" paket), sonra yol.
        v.sort(key=lambda p: (p.count("/"), p))
    return out


def _py_anchored(stem: str, roots: Iterable[str], files: set[str]) -> str | None:
    for r in roots:
        for cand in (f"{r}{stem}.py", f"{r}{stem}/__init__.py"):
            if cand in files:
                return cand
    return None


def _resolve_py(
    importer: str, spec: str, modmap: Mapping[str, list[str]], files: set[str]
) -> str | None:
    if not spec.startswith("."):
        parts = spec.split(".")
        stem = "/".join(parts)
        if parts[0] in _STDLIB:
            # `import logging` / `json.decoder`: stdlib; yalnız kökte/`src/`'de gölgelenmişse yerel.
            return _py_anchored(stem, _PY_SOURCE_ROOTS, files)
        if len(parts) == 1:
            # Tek segment: son ek eşlemesi `app/x.py`'yi her yerde yakalardı. Yalnız kaynak kökü
            # ve betik çalıştırmada `sys.path[0]` olan import eden dosyanın dizini kabul edilir.
            here = posixpath.dirname(importer)
            return _py_anchored(stem, [*_PY_SOURCE_ROOTS, f"{here}/" if here else ""], files)
        hits = modmap.get(spec)
        return hits[0] if hits else None
    level = len(spec) - len(spec.lstrip("."))
    rest = spec[level:]
    pkg = importer.split("/")[:-1]
    if level - 1 > len(pkg):
        return None
    base = pkg[: len(pkg) - (level - 1)]
    parts = [*base, *(rest.split(".") if rest else [])]
    if not parts:
        return None
    stem = "/".join(parts)
    for cand in (f"{stem}.py", f"{stem}/__init__.py"):
        if cand in files:
            return cand
    return None


def _resolve_ts(importer: str, spec: str, files: set[str]) -> str | None:
    if not spec.startswith("."):
        return None  # paket / yol takma adı: dış bağımlılık sayılır
    base = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
    if base.startswith("../") or base == "..":
        return None
    stems = [base]
    for js, tss in _TS_EMIT_SOURCES:
        if base.endswith(js):  # TS ESM: "./x.js" aslında x.ts olabilir
            stems.extend(base[: -len(js)] + t for t in tss)
    cands = [*stems, *(base + e for e in _TS_EXTS), *(f"{base}/index{e}" for e in _TS_EXTS)]
    return next((c for c in cands if c in files), None)


def import_graph(indexes: Mapping[str, FileIndex], files: Iterable[str]) -> dict[str, set[str]]:
    """Dosya → import ettiği repo içi dosyalar."""
    fileset = set(files)
    modmap = _py_module_map(sorted(fileset))
    graph: dict[str, set[str]] = {}
    for path in sorted(indexes):
        idx = indexes[path]
        deps: set[str] = set()
        for spec in idx.imports:
            if idx.language == "python":
                target = _resolve_py(path, spec, modmap, fileset)
            else:
                target = _resolve_ts(path, spec, fileset)
            if target is not None and target != path:
                deps.add(target)
        graph[path] = deps
    return graph


# --- render + paketleme ------------------------------------------------------------------------


def _render_full(path: str, text: str) -> str:
    body = text if text.endswith("\n") else text + "\n"
    return f"--- {path} ---\n{body}"


# 0. halkadan bütçe nedeniyle düşürülen dosyanın başlık işareti (işçi ayırt edebilsin).
EDITABLE_TAG = " [düzenlenebilir; bütçe nedeniyle kırpıldı]"
CONTEXT_TAG = " [bağlam; bütçe nedeniyle kırpıldı]"


def _render_sigs(path: str, sigs: Sequence[SymbolSignature], tag: str = "") -> str:
    lines = [f"--- {path} ---{tag}"]
    for s in sigs:
        indent = "    " if s.kind == "method" else ""
        lines.append(f"{indent}{s.signature}  # L{s.line_start}-{s.line_end}")
    return "\n".join(lines) + "\n"


def _render_summary(path: str, summary: str, tag: str = "") -> str:
    return f"{path}{tag} — {summary}\n" if summary else f"{path}{tag}\n"


def compute_slice(
    sources: Mapping[str, str],
    indexes: Mapping[str, FileIndex],
    *,
    allowed_paths: Sequence[str],
    context_files: Sequence[str],
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
) -> RepoMapSlice:
    """Saf dilimleme. `sources`: aday metin dosyaları (yol → içerik); `indexes`: AST özetleri."""
    paths = sorted(sources)
    allowed = [p for p in paths if _matches(p, allowed_paths)]
    allowed_set = set(allowed)
    ctx = [p for p in paths if p not in allowed_set and _matches(p, context_files)]
    ring0 = [*allowed, *ctx]  # önce düzenlenecek dosyalar, sonra salt-okuma bağlamı
    ring0_set = set(ring0)

    graph = import_graph(indexes, paths)
    score: dict[str, int] = {}
    for src, deps in graph.items():
        for dst in deps:
            if src in ring0_set and dst not in ring0_set:
                score[dst] = score.get(dst, 0) + 1  # 0. halkanın import ettiği
            if dst in ring0_set and src not in ring0_set:
                score[src] = score.get(src, 0) + 1  # 0. halkayı import eden
    ring1 = sorted((p for p in score if p in indexes), key=lambda p: (-score[p], p))
    ring1_set = set(ring1)
    ring2 = [p for p in paths if p not in ring0_set and p not in ring1_set]

    full: list[str] = []
    sig_map: dict[str, list[SymbolSignature]] = {}
    summary_files: list[str] = []
    summaries: dict[str, str] = {}
    omitted: list[str] = []
    parts: dict[int, list[str]] = {0: [], 1: [], 2: []}
    headers = {0: H0, 1: H1, 2: H2}
    used = 0

    def fits(ring: int, chunk: str) -> bool:
        nonlocal used
        cost = len(chunk) + (len(headers[ring]) if not parts[ring] else 0)
        if used + cost > max_context_chars:
            return False
        used += cost
        parts[ring].append(chunk)
        return True

    def summary_of(p: str) -> str:
        idx = indexes.get(p)
        return idx.summary if idx is not None else ""

    def place_sigs_or_summary(p: str, tag: str = "") -> None:
        idx = indexes.get(p)
        if idx is not None and fits(1, _render_sigs(p, idx.signatures, tag)):
            sig_map[p] = list(idx.signatures)
        elif fits(2, _render_summary(p, summary_of(p), tag)):
            summary_files.append(p)
            if s := summary_of(p):
                summaries[p] = s
        else:
            omitted.append(p)

    for p in ring0:
        if fits(0, _render_full(p, sources[p])):
            full.append(p)
        else:
            place_sigs_or_summary(p, EDITABLE_TAG if p in allowed_set else CONTEXT_TAG)
    for p in ring1:
        place_sigs_or_summary(p)
    for p in ring2:
        if fits(2, _render_summary(p, summary_of(p))):
            summary_files.append(p)
            if s := summary_of(p):
                summaries[p] = s
        else:
            omitted.append(p)

    rendered = "".join(headers[r] + "".join(parts[r]) for r in (0, 1, 2) if parts[r])
    return RepoMapSlice(
        full_files=full,
        signature_map=sig_map,
        summary_files=summary_files,
        summaries=summaries,
        omitted_files=omitted,
        estimated_chars=len(rendered),
        budget_chars=max_context_chars,
        raw_chars=sum(len(t) for t in sources.values()),
        rendered=rendered,
    )


def slice_repo(
    root: Path,
    *,
    allowed_paths: Sequence[str],
    context_files: Sequence[str],
    indexer: AstIndexer,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    files: Sequence[str] | None = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> RepoMapSlice:
    """Diskten okur, dizinler (önbellekli) ve `compute_slice` çağırır.

    `files` verilirse (ör. `git ls-files` çıktısı) keşif atlanır; verilmezse `discover_files`.
    İkili / çok büyük / okunamayan dosyalar aday kümesine girmez.
    """
    candidates = sorted(files) if files is not None else discover_files(root)
    real_root = root.resolve()
    sources: dict[str, str] = {}
    indexes: dict[str, FileIndex] = {}
    for rel in candidates:
        norm = _norm(rel)
        if norm is None:
            continue
        text = read_text_file(root / norm, max_file_bytes, root=real_root)
        if text is None:
            continue
        sources[norm] = text
        idx = indexer.index(norm, text)
        if idx is not None:
            indexes[norm] = idx
    return compute_slice(
        sources,
        indexes,
        allowed_paths=allowed_paths,
        context_files=context_files,
        max_context_chars=max_context_chars,
    )


def slice_for_task(
    root: Path,
    task: TaskContract,
    indexer: AstIndexer,
    *,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    files: Sequence[str] | None = None,
) -> RepoMapSlice:
    """Bağlama noktası için ince sarmalayıcı (Faz 6A'da henüz çağrılmaz)."""
    return slice_repo(
        root,
        allowed_paths=task.allowed_paths,
        context_files=task.context_files,
        indexer=indexer,
        max_context_chars=max_context_chars,
        files=files,
    )
