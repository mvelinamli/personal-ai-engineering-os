"""Proje kaydı: ajanlar yalnız kullanıcının açıkça eklediği git repolarında çalışır.

Servis (`ProjectRegistry`) + router (`GET/POST/DELETE /api/projects`). Kayıtlar runs.db'de
(`projects` tablosu); koşu → proje eşlemesi `run_projects` tablosunda.
"""

import asyncio
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Response

from aios_daemon.api.deps import get_hub, get_projects
from aios_daemon.api.errors import ApiException
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.contracts.api import ProjectCreate, ProjectInfo
from aios_daemon.contracts.config import GateSpec
from aios_daemon.contracts.errors import ProjectNotFound
from aios_daemon.contracts.run import RunState
from aios_daemon.core.state_machine import is_terminal_run
from aios_daemon.lab.run_store import RunStore
from aios_daemon.system.detect import detect_project
from aios_daemon.workspace.git import GitError, git, git_out


def _invalid(code: str, message: str) -> ApiException:
    return ApiException(422, code, message)


class ProjectRegistry:
    """Proje kaydı servis katmanı.

    `forbidden_roots`: içine ya da üstüne proje eklenemeyecek dizinler (~/.aios, worktree kökü,
    veritabanı/token dizinleri). `home`: ev dizininin kendisi proje olamaz.
    """

    def __init__(
        self, store: RunStore, *, forbidden_roots: Iterable[Path], home: Path | None = None
    ) -> None:
        self.store = store
        self.home = (home or Path.home()).expanduser().resolve()
        self.forbidden = tuple(sorted({p.expanduser().resolve() for p in forbidden_roots}, key=str))

    # --- okuma --------------------------------------------------------------------------------

    def list_all(self) -> list[ProjectInfo]:
        return self.store.list_projects()

    def get(self, project_id: str) -> ProjectInfo:
        """Kayıtsız kimlik → `ProjectNotFound` (404)."""
        project = self.store.get_project(project_id)
        if project is None:
            raise ProjectNotFound(project_id)
        return project

    # --- yazma --------------------------------------------------------------------------------

    async def validate_path(self, raw: str) -> Path:
        """Mutlak, var olan, yasak olmayan bir git reposunun kök dizini; gerçek yolu döner."""
        path = self.validate_location(raw)
        await self.require_git_root(path)
        return path

    def validate_location(self, raw: str) -> Path:
        """`validate_path`'in git dışı kısmı (mutlak/var/dizin/yasak yol); gerçek yolu döner."""
        if "\x00" in raw:
            raise _invalid("invalid_project", "path must not contain a NUL character")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            raise _invalid("invalid_project", f"path must be absolute: {raw}")
        try:
            path = candidate.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise _invalid("invalid_project", f"path not found: {raw}") from exc
        if not path.is_dir():
            raise _invalid("invalid_project", f"not a directory: {path}")
        if ".git" in path.parts:
            raise _invalid(
                "not_git_repo",
                f"a project cannot live inside a .git directory; select the worktree root: {path}",
            )
        if path == Path(path.anchor) or path == self.home:
            raise _invalid("forbidden_path", f"root or home directory cannot be a project: {path}")
        for root in self.forbidden:
            if path.is_relative_to(root) or root.is_relative_to(path):
                raise _invalid("forbidden_path", f"overlaps with aios directories: {path}")
        return path

    async def require_git_root(self, path: Path) -> None:
        """`path` bir git reposunun kök dizini değilse `not_git_repo`."""
        try:
            top = await git_out(path, "rev-parse", "--show-toplevel")
        except (GitError, OSError) as exc:
            raise _invalid("not_git_repo", f"not a git repository: {path}") from exc
        if not top or Path(top).resolve() != path:
            raise _invalid("not_git_repo", f"must be the root of a git repository: {path}")

    async def add(self, body: ProjectCreate) -> ProjectInfo:
        path = await self.validate_path(body.path)
        project = ProjectInfo(
            id=uuid4().hex[:12],
            name=(body.name or path.name).strip() or path.name,
            path=str(path),
            added_at=datetime.now(UTC),
        )
        try:
            self.store.add_project(project)
        except sqlite3.IntegrityError as exc:
            raise ApiException(
                409, "project_exists", f"project already registered: {path}"
            ) from exc
        return project

    def active_runs(self, project_id: str) -> list[str]:
        """Sonlanmamış (INTERRUPTED hariç) koşular: varken proje silinemez.

        Yeniden başlatma sonrası ESCALATED kalan koşu da sayılır (worktree'leri sürer); kullanıcı
        `POST /api/runs/{id}/abort` ile iptal edince (ABORTED, terminal) proje serbest kalır."""
        active: list[str] = []
        for run_id in self.store.runs_of_project(project_id):
            snap = self.store.load_run(run_id)
            if (
                snap is not None
                and not is_terminal_run(snap.state)
                and snap.state is not RunState.INTERRUPTED
            ):
                active.append(run_id)
        return active

    def remove(self, project_id: str) -> None:
        """Kaydı siler (repo ve worktree'lere dokunmaz). Etkin koşu varsa 409."""
        self.get(project_id)
        if active := self.active_runs(project_id):
            raise ApiException(409, "project_busy", f"project has active runs: {', '.join(active)}")
        self.store.delete_project(project_id)


# --- zenginleştirme (ADR-010 P6a): dal / temizlik / kapılar; hata → None, asla 500 ------------

_STATUS_TIMEOUT = 5.0
_MAX_MANIFEST_BYTES = 256 * 1024
_ENRICH_CONCURRENCY = 6  # çok projede aynı anda en fazla bu kadar `git status`


def _parse_status(out: str) -> tuple[str | None, bool]:
    """`git status --porcelain -b` çıktısından (dal, temiz mi)."""
    lines = out.splitlines()
    head = lines[0] if lines and lines[0].startswith("## ") else ""
    clean = len(lines) <= (1 if head else 0)
    name = head[3:]
    if name.startswith("No commits yet on "):
        name = name.removeprefix("No commits yet on ")
    elif name.startswith("HEAD (no branch)"):
        name = "HEAD"
    else:
        name = name.split("...", 1)[0]
    return (name or None), clean


async def _git_state(path: Path) -> tuple[str | None, bool | None]:
    try:
        # --no-optional-locks: status `.git/index`'i yenilemeye/yazmaya çalışmaz, çalışan
        # ajanların git işlemleriyle kilit çekişmesine girmez.
        res = await git(
            path,
            "--no-optional-locks",
            "status",
            "--porcelain",
            "-b",
            check=False,
            timeout=_STATUS_TIMEOUT,
        )
    except Exception:
        return None, None
    if not res.ok:
        return None, None
    return _parse_status(res.stdout)


def _detect_gates(path: Path) -> list[GateSpec] | None:
    try:
        names = {p.name for p in path.iterdir() if p.is_file()}

        def read(name: str) -> str:
            if name not in names:
                return ""
            with (path / name).open("rb") as fh:
                return fh.read(_MAX_MANIFEST_BYTES).decode("utf-8", errors="replace")

        det = detect_project(
            names, pyproject=read("pyproject.toml"), package_json=read("package.json")
        )
    except Exception:
        return None
    return list(det.gates)


async def enrich(project: ProjectInfo, sem: asyncio.Semaphore | None = None) -> ProjectInfo:
    path = Path(project.path)
    if sem is None:
        (branch, clean), gates = await asyncio.gather(
            _git_state(path), asyncio.to_thread(_detect_gates, path)
        )
    else:
        async with sem:
            (branch, clean), gates = await asyncio.gather(
                _git_state(path), asyncio.to_thread(_detect_gates, path)
            )
    return project.model_copy(update={"branch": branch, "clean": clean, "gates": gates})


# --- router -------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/projects", tags=["projects"])

Registry = Annotated[ProjectRegistry, Depends(get_projects)]
Hub = Annotated[OrchestratorHub, Depends(get_hub)]


@router.get("")
async def list_projects(projects: Registry) -> list[ProjectInfo]:
    sem = asyncio.Semaphore(_ENRICH_CONCURRENCY)  # döngüye bağlı: istek başına oluşturulur
    return list(await asyncio.gather(*(enrich(p, sem) for p in projects.list_all())))


@router.post("", status_code=201)
async def add_project(body: ProjectCreate, projects: Registry) -> ProjectInfo:
    return await projects.add(body)


@router.get("/{project_id}")
async def get_project(project_id: str, projects: Registry) -> ProjectInfo:
    return await enrich(projects.get(project_id))


@router.delete("/{project_id}", status_code=204)
async def delete_project(project_id: str, projects: Registry, hub: Hub) -> Response:
    # Proje kilidi: yürüyen bir start_run kaydını bitirmeden silme denetimi yapılmaz.
    async with hub.project_lock(project_id):
        projects.remove(project_id)
        hub.forget(project_id)
    return Response(status_code=204)
