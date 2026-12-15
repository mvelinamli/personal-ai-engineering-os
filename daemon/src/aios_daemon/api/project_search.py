"""Salt okunur içerik araması: `GET /api/projects/{id}/search` (ADR-010 D7, P6b).

Motor: `git grep --untracked --exclude-standard` (izlenen + izlenmeyen ama yok sayılmayan
dosyalar; izlenen dosyalar `.gitignore`'da olsa da aranır, `tree`/`check-ignore` ile aynı).
Varsayılan sabit dize (`-F`); `regex=true` iken POSIX ERE (`-E`). Kalıp her zaman `-e <kalıp>`
ile, yollar `--` sonrasında `:(literal)`/`:(exclude)` pathspec'leriyle verilir (seçenek
enjeksiyonu yok). `git` yoksa ya da proje repo değilse saf Python yürüyüşüne düşülür (yalnız
sabit dize; `regex=true` → 400 `regex_unsupported`, kullanıcı regex'i süreç içinde çalıştırılmaz:
ReDoS riski; aynı gizleme kuralları, ikili/büyük dosyalar atlanır, symlink izlenmez, dir_fd ile).
Zaman aşımı → kısmi sonuç + `truncated`. Alt süreç: `osutil.proc.run` (start_new_session,
stdout/stderr ayrı).
"""

import asyncio
import os
import stat
import time
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from aios_daemon.api.deps import get_projects
from aios_daemon.api.errors import ApiException
from aios_daemon.api.project_files import (
    BINARY_SNIFF_BYTES,
    HIDDEN_NAMES,
    MAX_FILE_BYTES,
    ensure_visible,
    is_hidden,
    open_path,
    parse_rel,
)
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.contracts.api import ProjectSearch, SearchMatch
from aios_daemon.osutil.proc import run
from aios_daemon.workspace.git import AIOS_IDENTITY

MAX_QUERY_CHARS = 500
MAX_LIMIT = 1000
MAX_LINE_CHARS = 400
SEARCH_TIMEOUT = 10.0
_MAX_DEPTH = 40

router = APIRouter(prefix="/api/projects", tags=["project-search"])
Registry = Annotated[ProjectRegistry, Depends(get_projects)]


class _Enough(Exception):
    """Sonuç tavanına ulaşıldı: git grep'i erken öldürmek için `on_stdout_line`'dan atılır."""


def _bad(code: str, message: str, status: int = 400) -> ApiException:
    return ApiException(status, code, message)


def _char_column(text: str, byte_col: int) -> int:
    """git'in 1 tabanlı bayt sütununu karakter sütununa çevirir."""
    return (
        len(
            text.encode("utf-8", errors="replace")[: max(byte_col - 1, 0)].decode("utf-8", "ignore")
        )
        + 1
    )


def _git_pathspecs(parts: tuple[str, ...]) -> list[str]:
    spec = [":(literal)" + "/".join(parts)] if parts else ["."]
    spec += [f":(exclude,glob)**/{n}/**" for n in sorted(HIDDEN_NAMES)]
    spec.append(":(exclude,literal).aios/worktrees")
    return spec


async def _git_search(
    root: Path, q: str, parts: tuple[str, ...], regex: bool, case: bool, limit: int
) -> ProjectSearch | None:
    """None → git yok / repo değil (fallback). Geçersiz ERE → 400 `invalid_query`."""
    args = [
        "git",
        *AIOS_IDENTITY,
        "--no-optional-locks",
        "grep",
        "--untracked",
        "--exclude-standard",
        "--no-color",
        "-n",
        "--column",
        "-I",
        "-z",
        "-E" if regex else "-F",
    ]
    if not case:
        args.append("-i")
    args += ["-e", q, "--", *_git_pathspecs(parts)]
    matches: list[SearchMatch] = []
    truncated = False

    def on_line(line: str) -> None:
        fields = line.split("\0", 3)
        if len(fields) != 4 or not fields[1].isdigit() or not fields[2].isdigit():
            return
        path, ln, col, text = fields
        if is_hidden(tuple(path.split("/"))):  # savunma: pathspec'e ek, asla sızdırma
            return
        if len(matches) >= limit:
            raise _Enough
        matches.append(
            SearchMatch(
                path=path,
                line=int(ln),
                column=_char_column(text, int(col)),
                text=text[:MAX_LINE_CHARS],
            )
        )

    try:
        res = await run(
            args, cwd=root, timeout=SEARCH_TIMEOUT, on_stdout_line=on_line, line_strip="\n"
        )
    except (
        _Enough,
        ValueError,
    ):  # ValueError: tek satır akış sınırını aştı (süreç grubu öldürüldü)
        truncated = True
    except OSError:  # git yok
        return None
    else:
        if res.timed_out:
            truncated = True
        elif res.exit_code == 128:
            if "not a git repository" in res.stderr:
                return None
            raise _bad("invalid_query", "invalid search expression")
        elif res.exit_code not in (0, 1):
            raise _bad("search_failed", "search failed", 500)
    matches.sort(key=lambda m: (m.path, m.line))
    return ProjectSearch(
        query=q, path="/".join(parts), matches=matches, truncated=truncated, engine="git"
    )


def _walk_search(
    root: Path, q: str, parts: tuple[str, ...], regex: bool, case: bool, limit: int
) -> ProjectSearch:
    if regex:  # kullanıcı regex'i kesilemez ve GIL'i tutar (ReDoS) → yalnız git motorunda
        raise _bad("regex_unsupported", "Regex search requires a git repository")
    needle = q if case else q.lower()
    deadline = time.monotonic() + SEARCH_TIMEOUT
    matches: list[SearchMatch] = []
    state = {"truncated": False}

    def stop() -> bool:
        if len(matches) >= limit or time.monotonic() > deadline:
            state["truncated"] = True
            return True
        return False

    def scan_file(dirfd: int, name: str, rel: str) -> None:
        try:
            st = os.lstat(name, dir_fd=dirfd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
                return
            fd = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
                dir_fd=dirfd,
            )
        except OSError:
            return
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return
            data = fh.read(MAX_FILE_BYTES)
        if b"\x00" in data[:BINARY_SNIFF_BYTES]:
            return
        for no, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            if stop():
                return
            idx = (line if case else line.lower()).find(needle)
            if idx >= 0:
                matches.append(
                    SearchMatch(path=rel, line=no, column=idx + 1, text=line[:MAX_LINE_CHARS])
                )

    def scan_dir(dirfd: int, rel: tuple[str, ...], depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        with os.scandir(dirfd) as it:
            entries = sorted(it, key=lambda e: e.name)
            names = [(e.name, e.is_dir(follow_symlinks=False)) for e in entries]
        for name, is_dir in names:
            if stop():
                return
            sub = (*rel, name)
            if is_hidden(sub):
                continue
            if is_dir:
                try:
                    nfd = os.open(
                        name,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=dirfd,
                    )
                except OSError:
                    continue
                try:
                    scan_dir(nfd, sub, depth + 1)
                finally:
                    os.close(nfd)
            else:
                scan_file(dirfd, name, "/".join(sub))

    fd = open_path(root, parts, "dir")
    try:
        scan_dir(fd, parts, 0)
    except OSError:
        state["truncated"] = True
    finally:
        os.close(fd)
    return ProjectSearch(
        query=q,
        path="/".join(parts),
        matches=matches,
        truncated=state["truncated"],
        engine="walk",
    )


@router.get("/{project_id}/search")
async def project_search(
    project_id: str,
    projects: Registry,
    q: Annotated[str, Query(min_length=1, max_length=MAX_QUERY_CHARS)],
    path: Annotated[str, Query()] = "",
    regex: Annotated[bool, Query()] = False,
    case: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 200,
) -> ProjectSearch:
    """`case=true` büyük/küçük harfe duyarlı; varsayılan duyarsız."""
    root = Path(projects.get(project_id).path)
    if any(c in q for c in "\x00\n\r"):
        raise _bad("invalid_query", "query must be a single line without NUL characters")
    parts = parse_rel(path)
    await ensure_visible(root, parts, is_dir=True)
    # Kapsam dizini var mı / symlink mi: fd zinciriyle doğrula (git pathspec'i symlink izlemez ama
    # hata kodları tutarlı olsun).
    await asyncio.to_thread(lambda: os.close(open_path(root, parts, "dir")))
    found = await _git_search(root, q, parts, regex, case, limit)
    if found is not None:
        return found
    return await asyncio.to_thread(_walk_search, root, q, parts, regex, case, limit)


__all__ = ["MAX_LIMIT", "MAX_QUERY_CHARS", "router"]
