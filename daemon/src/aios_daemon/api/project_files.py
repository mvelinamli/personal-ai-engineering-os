"""Salt okunur proje dosya erişimi: `tree` ve `file` uçları (ADR-010 D7, P6a).

Güvenlik: yol proje köküne göre çözülür; mutlak yol, `..` ve herhangi bir `.git` bileşeni
reddedilir. Semboliktir bağlar tümüyle reddedilir (yoldaki hiçbir bileşen symlink olamaz,
listelerde de görünmezler): kökten kaçış kontrolü yerine "hiç izleme" daha güvenli tercihtir.
Yazma yoktur. `.gitignore` uyumu `git check-ignore` ile (workspace/git; stdout/stderr ayrı).
"""

import asyncio
import os
import stat
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from aios_daemon.api.deps import get_projects
from aios_daemon.api.errors import ApiException
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.contracts.api import ProjectFile, ProjectTree, TreeEntry
from aios_daemon.workspace.git import git

MAX_TREE_ENTRIES = 2000
MAX_FILE_BYTES = 1024 * 1024
BINARY_SNIFF_BYTES = 8192
# Her zaman gizlenen dizin adları (liste dışı bırakılır; `.git` ayrıca her yolda yasaktır).
HIDDEN_NAMES = frozenset({".git", "node_modules", ".venv", "__pycache__"})
HIDDEN_PATHS = frozenset({".aios/worktrees"})

router = APIRouter(prefix="/api/projects", tags=["project-files"])
Registry = Annotated[ProjectRegistry, Depends(get_projects)]


def _bad(code: str, message: str, status: int = 400) -> ApiException:
    return ApiException(status, code, message)


def parse_rel(raw: str) -> tuple[str, ...]:
    """İstemci yolunu doğrular; bileşen demeti döner (boş = kök)."""
    if "\x00" in raw or "\\" in raw:
        raise _bad("invalid_path", "path contains forbidden characters")
    if raw.startswith(("/", "~")) or PurePosixPath(raw).is_absolute():
        raise _bad("invalid_path", "path must be relative to the project root")
    parts = tuple(p for p in raw.split("/") if p not in ("", "."))
    for part in parts:
        if part == "..":
            raise _bad("invalid_path", "path must not contain '..'")
        if part.lower() == ".git":
            raise _bad("invalid_path", "access to .git is not allowed")
    return parts


def _walk(root: Path, parts: tuple[str, ...]) -> tuple[Path, os.stat_result]:
    """Bileşenleri kökten tek tek `lstat` ile yürür; symlink → 400, yok → 404."""
    cur = root
    st = os.lstat(root)
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise _bad("not_found", "path not found", 404) from exc
        except OSError as exc:
            raise _bad("invalid_path", "path is not accessible") from exc
        if stat.S_ISLNK(st.st_mode):
            raise _bad("symlink_rejected", "symbolic links are not followed")
    return cur, st


def _scan(directory: Path, rel: tuple[str, ...]) -> list[TreeEntry]:
    out: list[TreeEntry] = []
    try:
        it = list(os.scandir(directory))
    except OSError as exc:
        raise _bad("invalid_path", "directory is not readable") from exc
    for e in it:
        rel_path = "/".join((*rel, e.name))
        if e.name in HIDDEN_NAMES or rel_path in HIDDEN_PATHS:
            continue
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            out.append(TreeEntry(name=e.name, path=rel_path, kind="dir"))
        elif stat.S_ISREG(st.st_mode):
            out.append(TreeEntry(name=e.name, path=rel_path, kind="file", size=st.st_size))
    return out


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


def _sort_key(e: TreeEntry) -> tuple[int, str, str]:
    return (0 if e.kind == "dir" else 1, e.name.casefold(), e.name)


@router.get("/{project_id}/tree")
async def project_tree(
    project_id: str, projects: Registry, path: Annotated[str, Query()] = ""
) -> ProjectTree:
    root = Path(projects.get(project_id).path)
    parts = parse_rel(path)

    def locate() -> list[TreeEntry]:
        directory, st = _walk(root, parts)
        if not stat.S_ISDIR(st.st_mode):
            raise _bad("not_a_directory", "path is not a directory")
        return _scan(directory, parts)

    entries = await asyncio.to_thread(locate)
    ignored = await _ignored(root, [e.path + "/" if e.kind == "dir" else e.path for e in entries])
    entries = [e for e in entries if (e.path + "/" if e.kind == "dir" else e.path) not in ignored]
    entries.sort(key=_sort_key)
    truncated = len(entries) > MAX_TREE_ENTRIES
    return ProjectTree(
        path="/".join(parts), entries=entries[:MAX_TREE_ENTRIES], truncated=truncated
    )


def _read(root: Path, parts: tuple[str, ...]) -> ProjectFile:
    if not parts:
        raise _bad("not_a_file", "path is not a file")
    target, st = _walk(root, parts)
    if not stat.S_ISREG(st.st_mode):
        raise _bad("not_a_file", "path is not a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        raise _bad("invalid_path", "file is not readable") from exc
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
    return await asyncio.to_thread(_read, root, parts)


__all__ = ["MAX_FILE_BYTES", "MAX_TREE_ENTRIES", "router"]
