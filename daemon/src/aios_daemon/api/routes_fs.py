"""Salt okunur klasör gezgini: `GET /api/fs/dirs` (klasör seçici; yalnız ev dizini içinde).

Yalnız DİZİN adları döner, dosya içeriği asla. Güvenlik: yol mutlak olmalı; `resolve` edilip ev
dizininin içinde kaldığı doğrulanır (dışarı çıkan symlink'ler listelenmez, doğrudan istenirse
403); `forbidden_roots` (~/.aios vb.) ve içindeki her şey yasaktır. Okunamayan dizin 403
`dir_unreadable` (500 değil). Gizli (nokta) dizinler `show_hidden=true` olmadıkça süzülür.
"""

import asyncio
import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from aios_daemon.api.deps import get_projects
from aios_daemon.api.errors import ApiException
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.contracts.api import FsBreadcrumb, FsEntry, FsListing

MAX_FS_ENTRIES = 1000

router = APIRouter(prefix="/api/fs", tags=["fs"])
Registry = Annotated[ProjectRegistry, Depends(get_projects)]


def _err(status: int, code: str, message: str) -> ApiException:
    return ApiException(status, code, message)


def _in_forbidden(path: Path, forbidden: tuple[Path, ...]) -> bool:
    return any(path == f or path.is_relative_to(f) for f in forbidden)


def _resolve(raw: str | None, home: Path, forbidden: tuple[Path, ...]) -> Path:
    if raw is None or raw == "":
        return home
    if "\x00" in raw:
        raise _err(400, "invalid_path", "path contains forbidden characters")
    cand = Path(raw)
    if not cand.is_absolute():
        raise _err(400, "invalid_path", "path must be absolute")
    try:
        path = cand.resolve(strict=True)
    except FileNotFoundError as exc:
        raise _err(404, "not_found", "path not found") from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise _err(400, "invalid_path", "path cannot be resolved") from exc
    if path != home and not path.is_relative_to(home):
        raise _err(
            403, "path_outside_home", "only folders inside your home directory can be browsed"
        )
    if _in_forbidden(path, forbidden):
        raise _err(403, "forbidden_path", "this folder is reserved by aios")
    if not path.is_dir():
        raise _err(400, "not_a_directory", "path is not a directory")
    return path


def _breadcrumbs(path: Path, home: Path) -> list[FsBreadcrumb]:
    crumbs = [FsBreadcrumb(name="~", path=str(home))]
    cur = home
    for part in path.relative_to(home).parts:
        cur = cur / part
        crumbs.append(FsBreadcrumb(name=part, path=str(cur)))
    return crumbs


def _list(
    path: Path,
    home: Path,
    forbidden: tuple[Path, ...],
    registered: frozenset[str],
    show_hidden: bool,
) -> FsListing:
    found: list[tuple[str, Path]] = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if not show_hidden and e.name.startswith("."):
                    continue
                try:
                    if not e.is_dir():  # symlink'li dizin de burada dizindir
                        continue
                    real = Path(e.path).resolve(strict=True)
                except (OSError, RuntimeError, ValueError):
                    continue
                # Ev dışına kaçan symlink ve yasak köklerin içi listelenmez.
                if not (real == home or real.is_relative_to(home)) or _in_forbidden(
                    real, forbidden
                ):
                    continue
                found.append((e.name, real))
    except PermissionError as exc:
        raise _err(403, "dir_unreadable", "permission denied for this folder") from exc
    except FileNotFoundError as exc:
        raise _err(404, "not_found", "path not found") from exc
    except OSError as exc:
        raise _err(403, "dir_unreadable", "this folder cannot be read") from exc
    found.sort(key=lambda c: (c[0].casefold(), c[0]))
    entries = [
        FsEntry(
            name=name,
            path=str(real),
            is_git_repo=(real / ".git").exists(),
            is_registered=str(real) in registered,
        )
        for name, real in found[:MAX_FS_ENTRIES]
    ]
    return FsListing(
        path=str(path),
        parent=None if path == home else str(path.parent),
        home=str(home),
        breadcrumbs=_breadcrumbs(path, home),
        entries=entries,
        truncated=len(found) > MAX_FS_ENTRIES,
        is_git_repo=(path / ".git").exists(),
        is_registered=str(path) in registered,
    )


@router.get("/dirs")
async def list_dirs(
    projects: Registry,
    path: Annotated[str | None, Query(max_length=4096)] = None,
    show_hidden: Annotated[bool, Query()] = False,
) -> FsListing:
    home = projects.home
    forbidden = projects.forbidden
    registered = frozenset(str(Path(p.path)) for p in projects.list_all())

    def work() -> FsListing:
        resolved = _resolve(path, home, forbidden)
        return _list(resolved, home, forbidden, registered, show_hidden)

    return await asyncio.to_thread(work)


__all__ = ["MAX_FS_ENTRIES", "router"]
