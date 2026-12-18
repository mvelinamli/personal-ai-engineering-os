"""Salt okunur proje dosya erişimi: `tree` ve `file` uçları (ADR-010 D7, P6a).

Güvenlik: yol proje köküne göre çözülür; mutlak yol, `..` ve herhangi bir `.git` bileşeni
reddedilir. Semboliktir bağlar tümüyle reddedilir (yoldaki hiçbir bileşen symlink olamaz,
listelerde de görünmezler): kökten kaçış kontrolü yerine "hiç izleme" daha güvenli tercihtir.
Yazma yoktur. `.gitignore` uyumu `git check-ignore` ile (workspace/git; stdout/stderr ayrı).

TOCTOU (P6b): yol, kök fd'sinden başlayıp her bileşen için `lstat(dir_fd=)` + `O_NOFOLLOW` ile
açılan fd zinciriyle yürünür; dosya/dizin fd üzerinden okunur (yarış anında symlink'e dönüşse de
izlenmez). Gizli yollar (`HIDDEN_NAMES`, `.aios/worktrees`, `.gitignore` ile yok sayılanlar) `tree`,
`file` ve `search` için 403 `path_hidden` döner: listelerde görünmeyen şey API'den okunamaz.
"""

import asyncio
import errno
import logging
import os
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, overload

from fastapi import APIRouter, Depends, Query

from aios_daemon.api.deps import get_projects
from aios_daemon.api.errors import ApiException
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.contracts.api import ProjectFile, ProjectFileList, ProjectTree, TreeEntry
from aios_daemon.osutil.proc import is_windows
from aios_daemon.workspace.git import git

log = logging.getLogger(__name__)

MAX_TREE_ENTRIES = 2000
MAX_FILE_BYTES = 1024 * 1024
MAX_QUICK_OPEN = 200
MAX_WALK_FILES = 50_000  # git yokken yürüyüş tavanı
BINARY_SNIFF_BYTES = 8192
# Her zaman gizlenen dizin adları (liste dışı bırakılır; `.git` ayrıca her yolda yasaktır).
HIDDEN_NAMES = frozenset({".git", "node_modules", ".venv", "__pycache__"})
HIDDEN_PATHS = frozenset({".aios/worktrees"})
_HIDDEN_FOLDED = frozenset(n.casefold() for n in HIDDEN_NAMES)
# `tree`: ad listesi ucuzdur (stat yok); yalnız sıralanmış ilk 4×tavan aday stat/check-ignore görür.
TREE_PREFILTER_FACTOR = 4
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)

router = APIRouter(prefix="/api/projects", tags=["project-files"])
Registry = Annotated[ProjectRegistry, Depends(get_projects)]


def _bad(code: str, message: str, status: int = 400) -> ApiException:
    return ApiException(status, code, message)


# Windows: ayrılmış aygıt adları (uzantılı biçimleri de, örn. `NUL.txt`) ve NTFS 8.3 kısa ad
# takma adları (`GIT~1` == `.git`, `NODEMO~1` == `node_modules`). Yol denetimi ad tabanlıdır
# (Windows'ta O_NOFOLLOW/dir_fd zinciri yok); kısa adı gerçek ada çözmek yerine `~<rakam>` içeren
# her bileşen güvenli tarafta reddedilir (ADR-014 D7).
_WIN_RESERVED = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{d}{i}" for d in ("com", "lpt") for i in "123456789¹²³"}
)
_SHORT_NAME = re.compile(r"~\d")


def _windows_bad_component(part: str) -> bool:
    if ":" in part or part != part.rstrip(". "):
        return True  # C:x, ADS, "a."
    if _SHORT_NAME.search(part):
        return True
    return part.split(".", 1)[0].rstrip(" ").casefold() in _WIN_RESERVED


def parse_rel(raw: str) -> tuple[str, ...]:
    """İstemci yolunu doğrular; bileşen demeti döner (boş = kök)."""
    if "\x00" in raw or "\\" in raw:
        raise _bad("invalid_path", "path contains forbidden characters")
    if raw.startswith(("/", "~")) or PurePosixPath(raw).is_absolute():
        raise _bad("invalid_path", "path must be relative to the project root")
    parts = tuple(p for p in raw.split("/") if p not in ("", "."))
    for part in parts:
        if is_windows() and _windows_bad_component(part):
            raise _bad("invalid_path", "path contains forbidden characters")
        if part == "..":
            raise _bad("invalid_path", "path must not contain '..'")
        if part.lower() == ".git":
            raise _bad("invalid_path", "access to .git is not allowed")
    return parts


def is_hidden(parts: tuple[str, ...]) -> bool:
    """Sabit gizleme kuralları (büyük/küçük harf duyarsız: macOS dosya sistemi)."""
    if any(p.casefold() in _HIDDEN_FOLDED for p in parts):
        return True
    joined = "/".join(parts).casefold()
    return any(joined == h or joined.startswith(h + "/") for h in HIDDEN_PATHS)


# `DirRef`: Unix'te açık dizin fd'si (TOCTOU'suz fd zinciri); Windows'ta dizin tanıtıcısı açılamaz
# ve `dir_fd` yoktur → mutlak yol dizgesi (ADR-014 D7: her bileşen `lstat` + yeniden-ayrıştırma
# noktası denetimi; denetim ile açma arasındaki yarış penceresi Windows'ta kabul edilmiştir).
DirRef = int | str
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_O_BINARY = getattr(os, "O_BINARY", 0)


def _is_link(st: os.stat_result) -> bool:
    """Symlink ya da (Windows) yeniden-ayrıştırma noktası (junction, mount point)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def entry_is_link(e: os.DirEntry[str]) -> bool:
    """`scandir` girdisi Windows'ta junction/symlink mi (Unix'te sembolik bağlar zaten ayrı)."""
    if not is_windows():
        return False
    try:
        return e.is_symlink() or bool(getattr(e, "is_junction", lambda: False)())
    except OSError:
        return True


def lstat_in(ref: DirRef, name: str) -> os.stat_result:
    if isinstance(ref, int):
        return os.lstat(name, dir_fd=ref)
    return os.lstat(os.path.join(ref, name))


def open_dir_in(ref: DirRef, name: str) -> DirRef:
    """`ref` altındaki alt dizini izlemeden açar (Unix: fd, Windows: yol)."""
    if isinstance(ref, int):
        return os.open(name, _DIR_FLAGS, dir_fd=ref)
    return os.path.join(ref, name)


def open_file_in(ref: DirRef, name: str) -> int:
    if isinstance(ref, int):
        return os.open(name, _FILE_FLAGS, dir_fd=ref)
    return os.open(os.path.join(ref, name), os.O_RDONLY | _O_BINARY)


def close_ref(ref: DirRef) -> None:
    if isinstance(ref, int):
        os.close(ref)


def _open_child(dirfd: DirRef, name: str, kind: str, last: bool) -> DirRef:
    """`dirfd` altındaki `name`'i izlemeden açar; `kind` yalnız son bileşende `dir|file`."""
    want_dir = kind == "dir" or not last
    try:
        st = lstat_in(dirfd, name)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _bad("not_found", "path not found", 404) from exc
    except OSError as exc:
        raise _bad("invalid_path", "path is not accessible") from exc
    if _is_link(st):
        raise _bad("symlink_rejected", "symbolic links are not followed")
    if want_dir and not stat.S_ISDIR(st.st_mode):
        if not last:
            raise _bad("not_found", "path not found", 404)
        raise _bad("not_a_directory", "path is not a directory")
    if not want_dir and not stat.S_ISREG(st.st_mode):
        raise _bad("not_a_file", "path is not a regular file")
    try:
        fd = open_dir_in(dirfd, name) if want_dir else open_file_in(dirfd, name)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise _bad("symlink_rejected", "symbolic links are not followed") from exc
        raise _bad("invalid_path", "path is not readable") from exc
    if not isinstance(fd, int):  # Windows dizini: yol dizgesi, fstat yok
        return fd
    ok = stat.S_ISDIR if want_dir else stat.S_ISREG
    try:
        good = ok(os.fstat(fd).st_mode)
    except BaseException:
        os.close(fd)
        raise
    if not good:  # lstat ile open arasında değişti
        os.close(fd)
        raise _bad("invalid_path", "path changed while being opened")
    return fd


@overload
def open_path(root: Path, parts: tuple[str, ...], kind: Literal["file"]) -> int: ...
@overload
def open_path(root: Path, parts: tuple[str, ...], kind: Literal["dir"]) -> DirRef: ...
def open_path(root: Path, parts: tuple[str, ...], kind: Literal["file", "dir"]) -> DirRef:
    """Kökten `parts`'a iner. `kind=file` → açık fd (çağıran kapatır); `kind=dir` → `DirRef`
    (Unix: fd; Windows: yol) — `close_ref` ile bırakılır."""
    if kind == "file" and not parts:
        raise _bad("not_a_file", "path is not a file")
    fd: DirRef
    if is_windows():
        if not root.is_dir():
            raise _bad("not_found", "project directory not found", 404)
        fd = os.fspath(root)
    else:
        try:
            fd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError as exc:
            raise _bad("not_found", "project directory not found", 404) from exc
    try:
        for i, part in enumerate(parts):
            nfd = _open_child(fd, part, kind, i == len(parts) - 1)
            close_ref(fd)
            fd = nfd
    except BaseException:
        close_ref(fd)
        raise
    return fd


def _list(root: Path, parts: tuple[str, ...]) -> tuple[list[TreeEntry], int]:
    """(sıralı ilk 4×tavan aday girişi, toplam aday sayısı); dizinler stat edilmez (d_type)."""
    fd = open_path(root, parts, "dir")
    try:
        cands: list[tuple[str, bool]] = []
        with os.scandir(fd) as it:
            for e in it:
                rel = (*parts, e.name)
                if is_hidden(rel) or entry_is_link(e):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        cands.append((e.name, True))
                    elif e.is_file(follow_symlinks=False):
                        cands.append((e.name, False))
                except OSError:
                    continue
        cands.sort(key=lambda c: (0 if c[1] else 1, c[0].casefold(), c[0]))
        keep = cands[: TREE_PREFILTER_FACTOR * MAX_TREE_ENTRIES]
        entries: list[TreeEntry] = []
        for name, is_dir in keep:
            rel_path = "/".join((*parts, name))
            if is_dir:
                entries.append(TreeEntry(name=name, path=rel_path, kind="dir"))
                continue
            try:
                size = lstat_in(fd, name).st_size
            except OSError:
                continue
            entries.append(TreeEntry(name=name, path=rel_path, kind="file", size=size))
        return entries, len(cands)
    except OSError as exc:
        raise _bad("invalid_path", "directory is not readable") from exc
    finally:
        close_ref(fd)


async def _ignored(root: Path, paths: list[str]) -> set[str]:
    """`git check-ignore` ile yok sayılan yollar; git yoksa/başarısızsa boş küme."""
    if not paths:
        return set()
    try:
        res = await git(
            root,
            "check-ignore",
            "-z",
            "--stdin",
            check=False,
            timeout=10.0,
            stdin=("\0".join(paths) + "\0").encode(),
        )
    except Exception:  # git yok/çöktü: süzme atlanır, liste yine döner
        return set()
    if res.exit_code not in (0, 1):  # 128 = repo değil / hata
        return set()
    return {p for p in res.stdout.split("\0") if p}


async def ensure_visible(root: Path, parts: tuple[str, ...], *, is_dir: bool) -> None:
    """Gizli ya da `.gitignore` ile yok sayılan yol → 403 `path_hidden` (tree/file/search)."""
    if is_hidden(parts):
        raise _bad("path_hidden", "path is hidden", 403)
    if parts:
        rel = "/".join(parts) + ("/" if is_dir else "")
        if await _ignored(root, [rel]):
            raise _bad("path_hidden", "path is ignored by .gitignore", 403)


def _sort_key(e: TreeEntry) -> tuple[int, str, str]:
    return (0 if e.kind == "dir" else 1, e.name.casefold(), e.name)


@router.get("/{project_id}/tree")
async def project_tree(
    project_id: str, projects: Registry, path: Annotated[str, Query()] = ""
) -> ProjectTree:
    root = Path(projects.get(project_id).path)
    parts = parse_rel(path)
    await ensure_visible(root, parts, is_dir=True)
    entries, total = await asyncio.to_thread(_list, root, parts)
    ignored = await _ignored(root, [e.path + "/" if e.kind == "dir" else e.path for e in entries])
    entries = [e for e in entries if (e.path + "/" if e.kind == "dir" else e.path) not in ignored]
    entries.sort(key=_sort_key)
    truncated = len(entries) > MAX_TREE_ENTRIES or total > TREE_PREFILTER_FACTOR * MAX_TREE_ENTRIES
    return ProjectTree(
        path="/".join(parts), entries=entries[:MAX_TREE_ENTRIES], truncated=truncated
    )


def _walk_files(root: Path) -> list[str]:
    """git yokken: gizli kurallara uyan, symlink izlemeyen yürüyüş (tavanlı)."""
    out: list[str] = []
    stack: list[tuple[Path, tuple[str, ...]]] = [(root, ())]
    while stack and len(out) < MAX_WALK_FILES:
        base, parts = stack.pop()
        try:
            with os.scandir(base) as it:
                for e in it:
                    rel = (*parts, e.name)
                    if is_hidden(rel) or entry_is_link(e):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append((Path(e.path), rel))
                        elif e.is_file(follow_symlinks=False):
                            out.append("/".join(rel))
                    except OSError:
                        continue
        except OSError:
            continue
    return out


async def _candidate_files(root: Path) -> list[str]:
    """İzlenen + izlenmeyen ama yok sayılmayan dosyalar (`git ls-files`); git yoksa yürüyüş."""
    try:
        res = await git(
            root,
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            check=False,
            timeout=10.0,
        )
    except Exception as exc:
        log.warning("git ls-files başarısız (%s); dizin yürüyüşüne düşülüyor", type(exc).__name__)
        res = None
    if res is not None and res.ok:
        names = [p for p in res.stdout.split("\0") if p]
    else:
        if res is not None:
            log.warning("git ls-files çıkış kodu %s; dizin yürüyüşüne düşülüyor", res.exit_code)
        names = await asyncio.to_thread(_walk_files, root)
    return sorted({n for n in names if not is_hidden(tuple(n.split("/")))})


def _subseq_score(query: str, path: str) -> int | None:
    """Küçük = iyi; alt dizi (ad içinde en iyi) → harf sırası eşleşmesi; yoksa None."""
    q = query.casefold().replace(" ", "")
    if not q:
        return 0
    p = path.casefold()
    base_at = p.rfind("/") + 1
    sub = p.find(q, base_at)
    if sub >= 0:
        return sub - base_at
    sub = p.find(q)
    if sub >= 0:
        return 100 + sub
    at = -1
    gaps = 0
    for ch in q:
        nxt = p.find(ch, at + 1)
        if nxt < 0:
            return None
        gaps += nxt - at - 1 if at >= 0 else 0
        at = nxt
    return 1000 + gaps


def _regular_files(root: Path, paths: list[str]) -> list[str]:
    """Symlink/özel dosyaları ayıklar (tree/file ile aynı kural: izlenmez)."""
    keep: list[str] = []
    for rel in paths:
        try:
            st = os.lstat(root / rel)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            keep.append(rel)
    return keep


@router.get("/{project_id}/files")
async def project_files(
    project_id: str,
    projects: Registry,
    query: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=MAX_QUICK_OPEN)] = 50,
) -> ProjectFileList:
    """Hızlı açma için dosya yolları: tree ile aynı gizleme/.gitignore kuralları, tavanlı."""
    root = Path(projects.get(project_id).path)
    if "\x00" in query:
        raise _bad("invalid_path", "query contains forbidden characters")
    names = await _candidate_files(root)
    scored: list[tuple[int, str]] = []
    for n in names:
        sc = _subseq_score(query, n)
        if sc is not None:
            scored.append((sc, n))
    scored.sort(key=lambda x: (x[0], len(x[1]), x[1]))
    # Fazladan aday al: symlink'ler ayıklanınca limit dolsun.
    picked = await asyncio.to_thread(_regular_files, root, [n for _, n in scored[: limit * 2 + 20]])
    return ProjectFileList(paths=picked[:limit], truncated=len(scored) > limit)


def _read(root: Path, parts: tuple[str, ...]) -> ProjectFile:
    fd = open_path(root, parts, "file")
    with os.fdopen(fd, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        data = fh.read(MAX_FILE_BYTES)
    rel = "/".join(parts)
    truncated = size > len(data)
    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        return ProjectFile(path=rel, size=size, binary=True, content=None, truncated=False)
    return ProjectFile(
        path=rel,
        size=size,
        binary=False,
        content=data.decode("utf-8", errors="replace"),
        truncated=truncated,
    )


@router.get("/{project_id}/file")
async def project_file(
    project_id: str, projects: Registry, path: Annotated[str, Query(min_length=1)]
) -> ProjectFile:
    root = Path(projects.get(project_id).path)
    parts = parse_rel(path)
    await ensure_visible(root, parts, is_dir=False)
    return await asyncio.to_thread(_read, root, parts)


__all__ = ["MAX_FILE_BYTES", "MAX_QUICK_OPEN", "MAX_TREE_ENTRIES", "router"]
