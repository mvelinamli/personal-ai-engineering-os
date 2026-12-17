"""Promote to Build (ADR-008 D12; K3, K4): DESIGN oturumunun şartnamesini BUILD'e köprüler.

İki aşama: ``prepare`` (doğrular, hiçbir şey yazmaz) → ``confirm`` (yolları yeniden doğrular, yazar,
gerekirse ``git init`` + ilk commit, proje kaydı, koşu başlatma). Orkestratöre bağlanmaz: yalnız
``RunStarter`` / ``ProjectRegistrar`` portları. Mevcut repoda COMMIT YAPILMAZ (K3): şartname
``<hedef>/.aios/specs/<ad>`` olarak yazılır, içerik BUILD isteğine gömülür.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import stat
import tempfile
import unicodedata
import uuid
from collections import Counter
from collections.abc import AsyncGenerator, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

import yaml
from pydantic import ValidationError

from aios_daemon.contracts.config import ProjectConfig
from aios_daemon.contracts.session import (
    PROMOTE_REQUEST_MAX_CHARS,
    SPEC_FILENAME_RE,
    DecisionLedger,
    PromoteConfirmRequest,
    PromotePlan,
    PromotePrepareRequest,
    PromoteResponse,
    Session,
)
from aios_daemon.session.ports import Clock, ProjectRegistrar, RunStarter
from aios_daemon.workspace.git import GitError, git, git_out

SPECS_REL = Path(".aios") / "specs"
PROJECT_YAML_REL = Path(".aios") / "project.yaml"
INITIAL_COMMIT_MESSAGE = "aios: initial commit (Promote: .aios/project.yaml + spec)"
SPECS_PROTECTED_GLOB = ".aios/specs/**"
PLAN_TTL = timedelta(minutes=15)
MAX_PLANS = 64
MAX_BACKUP_BYTES = 2 * 1024 * 1024  # force ile ezilen spec yedeği üst sınırı (bellekte tutulur)
MAX_PROMOTED_MEMO = 1024  # confirm ile service.bağ arasındaki pencereyi kapatan bellek içi küme


class PromoteError(Exception):
    """Promote hatası; ``api/`` ``status``/``code``'u HTTP'ye eşler."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ProjectLookup(Protocol):
    """İsteğe bağlı: yol zaten kayıtlıysa proje kimliği (gerçeği ``ProjectRegistry``)."""

    def find(self, path: str) -> str | None: ...


# --- saf işlevler -------------------------------------------------------------------------------


def truncate_request(header: str, spec: str, path_hint: str, limit: int) -> tuple[str, bool]:
    """``header + spec`` ≤ ``limit`` ise olduğu gibi; değilse spec **satır sınırından** kırpılıp
    sabit not eklenir. Başlık hiçbir zaman kırpılmaz; sonuç her zaman ≤ ``limit``."""
    if len(header) + len(spec) <= limit:
        return header + spec, False
    note = (
        f"\n\n[... kırpıldı; tam metin: {path_hint} — bu yol salt okunur referanstır; dosya "
        "worktree'de yoktur; oluşturma/yazma, gerekirse kullanıcıya sor]"
    )
    budget = max(0, limit - len(header) - len(note))
    cut = spec[:budget]
    if spec[budget : budget + 1] != "\n":
        idx = cut.rfind("\n")
        cut = cut[:idx] if idx >= 0 else ""
    return header + cut + note, True


def build_spec_document(session_id: str, ledger: DecisionLedger, now: datetime) -> str:
    """Diske yazılan ve isteğe gömülen şartname metni (üst bilgi + spec + karar özetleri)."""
    parts = [
        f"<!-- aios promote: oturum {session_id}, defter rev {ledger.revision}, "
        f"{now.isoformat(timespec='seconds')} -->",
        "",
        ledger.active_spec_markdown.strip(),
    ]
    if ledger.decided_items:
        parts += ["", "## Kesinleşen kararlar", *(f"- {x}" for x in ledger.decided_items)]
    if ledger.rejected_ideas:
        parts += ["", "## Reddedilen fikirler", *(f"- {x}" for x in ledger.rejected_ideas)]
    return "\n".join(parts) + "\n"


_LANG_BY_EXT = {
    "py": "python",
    "ts": "typescript",
    "tsx": "typescript",
    "js": "javascript",
    "jsx": "javascript",
    "rs": "rust",
    "go": "go",
    "java": "java",
    "kt": "kotlin",
    "swift": "swift",
    "rb": "ruby",
    "cs": "csharp",
    "cpp": "cpp",
    "php": "php",
}
_EXT_RE = re.compile(r"\.(" + "|".join(_LANG_BY_EXT) + r")\b")


def guess_language(spec: str, existing_names: Iterable[str] = ()) -> str:
    """Spec metnindeki ve (varsa) dizindeki dosya uzantılarından sezgisel dil; yoksa ``unknown``."""
    counts: Counter[str] = Counter(_LANG_BY_EXT[m] for m in _EXT_RE.findall(spec))
    for name in existing_names:
        ext = name.rsplit(".", 1)[-1] if "." in name else ""
        if ext in _LANG_BY_EXT:
            counts[_LANG_BY_EXT[ext]] += 1
    return counts.most_common(1)[0][0] if counts else "unknown"


def render_project_yaml(config: ProjectConfig) -> str:
    return yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
        config.model_dump(mode="json"),
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


def skeleton_project_config(name: str, language: str) -> ProjectConfig:
    """Kapısız iskelet; ``model_validate`` ile doğrulanır (geçersiz iskelet yazılmaz)."""
    try:
        base = ProjectConfig.model_validate({"project_name": name, "primary_language": language})
        return ProjectConfig.model_validate(
            {
                "project_name": name,
                "primary_language": language,
                "base_branch": "main",
                "gates": [],
                "protected_paths": [*base.protected_paths, SPECS_PROTECTED_GLOB],
            }
        )
    except ValidationError as exc:  # pragma: no cover - sabit girdi, savunma
        raise PromoteError(422, "config_invalid", f"invalid project.yaml skeleton: {exc}") from exc


# --- yol doğrulama ------------------------------------------------------------------------------


def _is_system_root_symlink(path: Path) -> bool:
    """macOS'un ``/var``, ``/tmp``, ``/etc`` gibi sistem sahipli kök bağları kaçış değildir."""
    return path.parent == Path(path.anchor) and str(path.resolve()).startswith("/private/")


def _cf_parts(p: Path) -> tuple[str, ...]:
    """Harf duyarsız (macOS APFS/HFS+) karşılaştırma anahtarı: NFC + casefold bileşenleri."""
    return tuple(unicodedata.normalize("NFC", x).casefold() for x in p.parts)


def _samefile(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def same_path(a: Path, b: Path) -> bool:
    """Aynı dizin mi: harf duyarsız bileşen eşitliği ya da dosya sistemi kimliği (samefile)."""
    return _cf_parts(a) == _cf_parts(b) or _samefile(a, b)


def paths_overlap(target: Path, root: Path) -> bool:
    """``target``, ``root``un altında/üstünde ya da aynısı mı (her iki yön). Harf duyarsız ve
    var olan atalar için dosya sistemi kimliğiyle (``~/.AIOS/x`` yasak kökü atlatamaz)."""
    t, r = _cf_parts(target), _cf_parts(root)
    if t[: len(r)] == r or r[: len(t)] == t:
        return True
    return any(_samefile(a, root) for a in (target, *target.parents)) or any(
        _samefile(a, target) for a in (root, *root.parents)
    )


def check_spec_filename(name: str) -> str:
    if (
        not SPEC_FILENAME_RE.fullmatch(name)
        or name.startswith(".")
        or ".." in name
        or len(name) > 120
    ):
        raise PromoteError(
            422, "invalid_spec_filename", "spec_filename may only be [A-Za-z0-9._-]+.md"
        )
    return name


def check_target_path(
    raw: str, *, forbidden_roots: Iterable[Path], home: Path
) -> tuple[Path, Path | None]:
    """Hedef yolun dosya-sistemi doğrulaması (git yok). ``(hedef, en yakın var olan ata)`` döner;
    hedef varsa ata ``None``. Reddedilirse ``PromoteError`` — hiçbir şey yazılmaz."""
    if "\x00" in raw:
        raise PromoteError(422, "invalid_path", "path must not contain a NUL character")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise PromoteError(422, "invalid_path", f"path must be absolute: {raw}")
    if ".." in candidate.parts:
        raise PromoteError(422, "invalid_path", "path must not contain a '..' component")
    # Sembolik bağ: hedefin ya da var olan en yakın atasının hiçbir bileşeni olamaz (lstat).
    probe = Path(candidate.anchor)
    existing_ancestor: Path | None = None
    for part in candidate.parts[1:]:
        probe = probe / part
        try:
            if probe.is_symlink():
                if _is_system_root_symlink(probe):
                    continue
                raise PromoteError(422, "symlink_not_allowed", f"path contains a symlink: {probe}")
            if not probe.exists():
                break
        except OSError as exc:
            raise PromoteError(422, "invalid_path", f"could not read path: {probe}") from exc
        existing_ancestor = probe
    target = candidate.resolve(strict=False)
    exists = target.exists()
    if exists and not target.is_dir():
        raise PromoteError(422, "invalid_path", f"not a directory: {target}")
    if target == Path(target.anchor) or same_path(target, home.expanduser().resolve()):
        raise PromoteError(
            422, "forbidden_path", f"root or home directory cannot be a target: {target}"
        )
    for root in forbidden_roots:
        r = root.expanduser().resolve()
        if paths_overlap(target, r):
            raise PromoteError(422, "forbidden_path", f"overlaps aios directories: {target}")
    if exists:
        return target, None
    anc = existing_ancestor.resolve() if existing_ancestor is not None else Path(target.anchor)
    if not anc.is_dir():
        raise PromoteError(422, "invalid_path", f"parent is not a directory: {anc}")
    return target, anc


def spec_path_in(target: Path, spec_filename: str) -> Path:
    """``<hedef>/.aios/specs/<ad>``; ``resolve`` sonrası specs dizini altında kalmalı, ara
    bileşenler (``.aios``, ``specs``, dosyanın kendisi) sembolik bağ olamaz."""
    check_spec_filename(spec_filename)
    specs = target / SPECS_REL
    for p in (target / ".aios", specs, specs / spec_filename):
        if p.is_symlink():
            raise PromoteError(422, "symlink_not_allowed", f"symlink: {p}")
    path = specs / spec_filename
    if not path.resolve(strict=False).is_relative_to(target.resolve() / SPECS_REL):
        raise PromoteError(422, "invalid_path", "spec path escapes .aios/specs")
    return path


# --- plan ve çalıştırıcı --------------------------------------------------------------------------


@dataclass
class _Plan:
    plan_id: str
    session_id: str
    request: PromotePrepareRequest
    document: str
    expires: datetime
    registered_id: str | None
    warnings: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class _Target:
    path: Path
    spec_path: Path
    exists: bool
    is_git: bool
    will_init: bool
    will_write_yaml: bool
    project_name: str
    existing_names: tuple[str, ...]
    warnings: tuple[str, ...]


class Promoter:
    def __init__(
        self,
        *,
        forbidden_roots: Iterable[Path],
        home: Path,
        run_starter: RunStarter,
        registrar: ProjectRegistrar,
        clock: Clock,
        lookup: ProjectLookup | None = None,
    ) -> None:
        self.forbidden = tuple(forbidden_roots)
        self.home = home
        self.run_starter = run_starter
        self.registrar = registrar
        self.clock = clock
        self.lookup = lookup
        self._plans: dict[str, _Plan] = {}
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}
        self._session_locks: dict[str, tuple[asyncio.Lock, int]] = {}
        # Başarılı (koşu başlatılan) confirm'ler: çağıran ``promoted_run_id``'yi bağlayana dek
        # ``session`` nesnesi bayat kalır; aynı oturumun yarışan ikinci confirm'ü bunu görür.
        self._promoted: dict[str, None] = {}

    # -- doğrulama (yazmaz) --------------------------------------------------------------------

    async def _inspect(self, req: PromotePrepareRequest) -> _Target:
        name = check_spec_filename(req.spec_filename)
        target, ancestor = check_target_path(
            req.target_project_path, forbidden_roots=self.forbidden, home=self.home
        )
        exists = ancestor is None
        warnings: list[str] = []
        probe_dir = target if exists else ancestor
        assert probe_dir is not None
        top = await _toplevel(probe_dir)
        is_git = exists and top is not None and same_path(top, target)
        if top is not None and not is_git:
            raise PromoteError(
                409,
                "not_repo_root",
                f"target is inside another git repo or is not its root: {top}",
            )
        spec_path = spec_path_in(target, name)
        for p in (target / ".aios", target / SPECS_REL):
            if p.exists() and not p.is_dir():
                raise PromoteError(422, "invalid_path", f"must be a directory but is a file: {p}")
        if spec_path.exists() and not spec_path.is_file():
            raise PromoteError(422, "invalid_path", f"spec path is not a file: {spec_path}")
        if is_git:
            if await _is_tracked(target, SPECS_REL / name):
                raise PromoteError(
                    409,
                    "spec_tracked",
                    f"{SPECS_REL / name} is a tracked file; will not be modified",
                )
            warnings.append(
                "Files will be written to the existing repo (NOT committed; "
                "tracked files are unchanged)."
            )
        elif exists:
            if not req.init_git_if_missing:
                raise PromoteError(409, "not_git_repo", f"not a git repo: {target}")
            foreign = _foreign_entries(target, name)
            if foreign:
                raise PromoteError(
                    409,
                    "dir_not_empty",
                    f"git init is not run in a non-empty non-git directory: "
                    f"{', '.join(foreign[:5])}",
                )
        elif not req.init_git_if_missing:
            raise PromoteError(
                409, "not_git_repo", f"directory missing and git init not requested: {target}"
            )
        will_init = not is_git
        yaml_path = target / PROJECT_YAML_REL
        if yaml_path.is_symlink():
            raise PromoteError(422, "symlink_not_allowed", f"symlink: {yaml_path}")
        will_write_yaml = not yaml_path.exists()
        if not will_write_yaml:
            try:
                ProjectConfig.model_validate(yaml.safe_load(yaml_path.read_text("utf-8")))
            except (OSError, ValueError, yaml.YAMLError):
                warnings.append(".aios/project.yaml exists but looks invalid; left untouched.")
        else:
            warnings.append(
                "No gates: run verification relies on the reviewer only (gates: [] skeleton)."
            )
        names = _shallow_names(target) if exists else ()
        return _Target(
            path=target,
            spec_path=spec_path,
            exists=exists,
            is_git=is_git,
            will_init=will_init,
            will_write_yaml=will_write_yaml,
            project_name=target.name,
            existing_names=names,
            warnings=tuple(warnings),
        )

    # -- aşama 1 -------------------------------------------------------------------------------

    async def prepare(
        self, session: Session, ledger: DecisionLedger, req: PromotePrepareRequest
    ) -> PromotePlan:
        """Yalnız doğrular ve plan döner; diske/depoya/kayda HİÇBİR ŞEY yazmaz."""
        if session.mode not in ("design", "chat"):  # ADR-012 D3: chat de defter tutar
            raise PromoteError(
                422, "not_design_session", "only a design/chat session can be promoted"
            )
        if not ledger.active_spec_markdown.strip():
            raise PromoteError(422, "empty_spec", "no active spec in the Decision Ledger")
        tgt = await self._inspect(req)
        now = self.clock.now()
        document = build_spec_document(session.session_id, ledger, now)
        rel = f"{SPECS_REL.as_posix()}/{req.spec_filename}"
        request_text, truncated = _request_text(document, rel)
        warnings = list(tgt.warnings)
        if session.promoted_run_id is not None:
            warnings.append("This session was already promoted; force is required to redo it.")
        if tgt.spec_path.exists():
            warnings.append(f"{rel} already exists; rejected on confirm without force.")
        if truncated:
            warnings.append(
                f"Spec exceeds the {PROMOTE_REQUEST_MAX_CHARS} character limit: a truncated "
                "version is "
                "embedded in the BUILD request (full text is in the file, not in the worktree)."
            )
        registered = self._registered_id(tgt.path)
        will_register = registered is None and req.register_project
        if registered is None and not req.register_project:
            warnings.append("Project is not registered: registration is required to start BUILD.")
        plan = _Plan(
            plan_id=uuid.uuid4().hex,
            session_id=session.session_id,
            request=req,
            document=document,
            expires=now + PLAN_TTL,
            registered_id=registered,
            warnings=warnings,
        )
        self._remember(plan, now)
        summary = _summary(tgt, rel, will_register, truncated, warnings)
        return PromotePlan(
            plan_id=plan.plan_id,
            target_path=str(tgt.path),
            spec_path=rel,
            will_init_git=tgt.will_init,
            will_register_project=will_register,
            will_write_project_yaml=tgt.will_write_yaml,
            spec_chars=len(document),
            request_chars=len(request_text),
            spec_truncated=truncated,
            warnings=warnings,
            summary_markdown=summary,
        )

    # -- aşama 2 -------------------------------------------------------------------------------

    async def confirm(self, session: Session, req: PromoteConfirmRequest) -> PromoteResponse:
        """Planı tek kullanımlık tüketir, yolları yeniden doğrular, yazar, koşuyu başlatır.
        Çağıran (S5) dönen ``run_id``'yi ``promoted_run_id``'ye bağlar ve kalıcı olayı yazar.

        Plan, oturum/süre doğrulaması GEÇTİKTEN sonra tüketilir (başka oturum planı yakalayamaz);
        sonraki her hata (already_promoted, spec_exists, ...) planı tüketmiş olur → yeniden prepare.
        Aynı hedef yoluna (harf duyarsız) eşzamanlı confirm'ler sıraya girer."""
        now = self.clock.now()
        plan = self._plans.get(req.plan_id)
        if plan is None or plan.session_id != session.session_id:
            raise PromoteError(404, "plan_not_found", "plan not found or expired")
        if plan.expires < now:
            del self._plans[req.plan_id]
            raise PromoteError(404, "plan_not_found", "plan not found or expired")
        del self._plans[req.plan_id]
        # Oturum düzeyinde kilit: aynı oturum farklı spec adı/hedefle yarışsa da already_promoted
        # kontrolü ve yazım/başlatma tek confirm'e açıktır (ADR-008 D12 T2).
        async with self._hold(self._session_locks, session.session_id):
            if (
                session.promoted_run_id is not None or session.session_id in self._promoted
            ) and not req.force:
                raise PromoteError(
                    409,
                    "already_promoted",
                    "session was already promoted (force with a new spec name)",
                )
            key = _lock_key(plan.request.target_project_path)
            async with self._hold(self._locks, key):
                res = await self._confirm_locked(plan, req)
            if res.run_id is not None:
                self._promoted.pop(session.session_id, None)
                self._promoted[session.session_id] = None
                while len(self._promoted) > MAX_PROMOTED_MEMO:
                    del self._promoted[next(iter(self._promoted))]
            return res

    @contextlib.asynccontextmanager
    async def _hold(
        self, locks: dict[str, tuple[asyncio.Lock, int]], key: str
    ) -> AsyncGenerator[None]:
        """Anahtar başına ``asyncio.Lock`` (sayaçla; boşalınca sözlükten silinir)."""
        lock, n = locks.get(key) or (asyncio.Lock(), 0)
        locks[key] = (lock, n + 1)
        try:
            async with lock:
                yield
        finally:
            lk, n = locks[key]
            if n <= 1:
                del locks[key]
            else:
                locks[key] = (lk, n - 1)

    async def _confirm_locked(self, plan: _Plan, req: PromoteConfirmRequest) -> PromoteResponse:
        pr = plan.request
        tgt = await self._inspect(pr)  # yazmadan önce, kilit altında yeniden doğrula
        if tgt.spec_path.exists() and not req.force:
            raise PromoteError(
                409, "spec_exists", f"{tgt.spec_path.name} already exists (with force)"
            )
        project_id = self._registered_id(tgt.path)
        if project_id is None and req.start_build and not pr.register_project:
            raise PromoteError(
                422,
                "project_not_registered",
                "project registration is required for BUILD (register_project)",
            )
        created = _Created()
        try:
            if tgt.will_init:
                await _write_new_repo(tgt, plan.document, created)
            else:
                _write_into_existing(tgt, plan.document, created)
        except PromoteError:
            created.rollback()
            raise
        except (OSError, GitError) as exc:
            created.rollback()
            raise PromoteError(500, "promote_write_failed", f"write failed: {exc}") from exc
        except BaseException:  # CancelledError/KeyboardInterrupt dahil: yarım yazım kalmaz
            created.rollback()
            raise
        # Bundan sonraki hatalarda dosyalar KALIR (ADR-008 D12; kullanıcı yeniden deneyebilir).
        if project_id is None and pr.register_project:
            try:
                project_id = await self.registrar.register(str(tgt.path), tgt.project_name)
            except PromoteError:
                raise
            except Exception as exc:
                raise PromoteError(
                    502,
                    "register_failed",
                    f"project registration failed (files left in place): {exc}",
                ) from exc
        rel = f"{SPECS_REL.as_posix()}/{pr.spec_filename}"
        request_text, truncated = _request_text(plan.document, rel)
        run_id: str | None = None
        if req.start_build:
            assert project_id is not None
            try:
                run_id = await self.run_starter.start(project_id, request_text)
            except PromoteError:
                raise
            except Exception as exc:
                raise PromoteError(
                    502, "build_start_failed", f"could not start BUILD (files left in place): {exc}"
                ) from exc
        return PromoteResponse(
            project_id=project_id or "",
            spec_path=rel,
            run_id=run_id,
            created_repo=tgt.will_init,
            spec_truncated=truncated,
        )

    # -- yardımcılar ---------------------------------------------------------------------------

    def _registered_id(self, path: Path) -> str | None:
        return self.lookup.find(str(path)) if self.lookup is not None else None

    def _remember(self, plan: _Plan, now: datetime) -> None:
        for pid in [k for k, p in self._plans.items() if p.expires < now]:
            del self._plans[pid]
        while len(self._plans) >= MAX_PLANS:
            del self._plans[next(iter(self._plans))]
        self._plans[plan.plan_id] = plan


def _lock_key(raw: str) -> str:
    try:
        resolved = str(Path(raw).expanduser().resolve(strict=False))
    except (ValueError, OSError, RuntimeError):
        resolved = raw
    return unicodedata.normalize("NFC", resolved).casefold()


def _request_text(document: str, rel: str) -> tuple[str, bool]:
    header = (
        f"Şu tasarımı uygula (kaynak: {rel}; bu yol salt okunur referanstır, dosya worktree'de "
        "yoktur; oluşturma/yazma):\n\n"
    )
    return truncate_request(header, document, rel, PROMOTE_REQUEST_MAX_CHARS)


def _summary(tgt: _Target, rel: str, register: bool, truncated: bool, warnings: list[str]) -> str:
    todo = [f"- Spec will be written: `{tgt.path / rel}`"]
    if tgt.will_init:
        todo.insert(0, "- `git init -b main` + ilk commit (yeni repo)")
    if tgt.will_write_yaml:
        todo.append("- `.aios/project.yaml` skeleton will be written")
    if register:
        todo.append("- Project will be registered")
    lines = [f"## Promote summary: `{tgt.path}`", "", *todo]
    if truncated:
        lines += ["", "The spec will be truncated when embedded in the BUILD request."]
    if warnings:
        lines += ["", "**Warnings**", *(f"- {w}" for w in warnings)]
    return "\n".join(lines)


async def _toplevel(cwd: Path) -> Path | None:
    try:
        top = await git_out(cwd, "rev-parse", "--show-toplevel")
    except (GitError, OSError):
        return None
    return Path(top).resolve() if top else None


async def _is_tracked(repo: Path, rel: Path) -> bool:
    res = await git(repo, "ls-files", "--error-unmatch", "--", str(rel), check=False)
    return res.ok


def _foreign_entries(target: Path, spec_name: str) -> list[str]:
    """Hedefte promoter'ın yazacağı dosyalar dışındaki girdiler (``.aios`` altı dahil)."""
    allowed = {PROJECT_YAML_REL.as_posix(), (SPECS_REL / spec_name).as_posix()}
    allowed_dirs = {".aios", SPECS_REL.as_posix()}
    foreign: list[str] = []
    for dirpath, dirnames, filenames in os.walk(target):
        rel_dir = Path(dirpath).relative_to(target)
        for d in list(dirnames):
            rel = (rel_dir / d).as_posix()
            if rel not in allowed_dirs:
                foreign.append(rel + "/")
                dirnames.remove(d)
        foreign += [
            (rel_dir / f).as_posix() for f in filenames if (rel_dir / f).as_posix() not in allowed
        ]
    return sorted(foreign)


def _shallow_names(target: Path, cap: int = 500) -> tuple[str, ...]:
    names: list[str] = []
    try:
        for e in os.scandir(target):
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                with contextlib.suppress(OSError):
                    names += [c.name for c in os.scandir(e.path)][:cap]
            else:
                names.append(e.name)
            if len(names) >= cap:
                break
    except OSError:
        return ()
    return tuple(names[:cap])


# Küresel hook/excludes etkisizleştirilir (yeni repo işlemleri).
_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.excludesFile=/dev/null")

# --- yazım ---------------------------------------------------------------------------------------


class _Created:
    """Bu çağrıda yazılan dosya/dizinler; hata olursa yalnız bunlar geri alınır."""

    def __init__(self) -> None:
        self.files: list[Path] = []
        self.dirs: list[Path] = []
        self.backups: list[tuple[Path, bytes, int]] = []  # (yol, içerik, dosya modu)
        self.repo_root: Path | None = None  # yalnız BU çağrının kendi git init'i yarattıysa set

    def rollback(self) -> None:
        if self.repo_root is not None and (self.repo_root / ".git").is_dir():
            shutil.rmtree(self.repo_root / ".git", ignore_errors=True)
        for f in reversed(self.files):
            with contextlib.suppress(OSError):
                f.unlink()
        for path, content, mode in reversed(self.backups):  # force ile ezilen spec geri gelir
            with contextlib.suppress(OSError):
                _restore_bytes(path, content, mode)
        for d in reversed(self.dirs):
            with contextlib.suppress(OSError):
                d.rmdir()


def _restore_bytes(path: Path, content: bytes, mode: int) -> None:
    """Yedeği atomik geri yazar (``tmp`` + ``os.replace``) ve özgün dosya modunu korur."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _mkdirs(path: Path, created: _Created) -> None:
    missing: list[Path] = []
    p = path
    while not p.exists():
        missing.append(p)
        p = p.parent
    for d in reversed(missing):
        d.mkdir(mode=0o755)
        created.dirs.append(d)


def atomic_write(path: Path, text: str, created: _Created | None = None) -> None:
    """``tmp`` + ``os.replace``, 0644. Hedef bir sembolik bağsa reddeder."""
    if path.is_symlink():
        raise PromoteError(422, "symlink_not_allowed", f"symlink: {path}")
    _mkdirs(path.parent, created or _Created())
    existed = path.exists()
    if existed and created is not None:
        st = path.stat()
        if st.st_size > MAX_BACKUP_BYTES:
            raise PromoteError(
                413,
                "backup_too_large",
                f"file to overwrite exceeds the backup limit "
                f"({st.st_size} > {MAX_BACKUP_BYTES}): {path}",
            )
        created.backups.append((path, path.read_bytes(), stat.S_IMODE(st.st_mode)))
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    if created is not None and not existed:
        created.files.append(path)


def _write_into_existing(tgt: _Target, document: str, created: _Created) -> None:
    """Mevcut repo: yalnız untracked yeni dosyalar; COMMIT YOK, izlenen dosyaya dokunulmaz."""
    if tgt.will_write_yaml:
        cfg = skeleton_project_config(
            tgt.project_name, guess_language(document, tgt.existing_names)
        )
        _mkdirs(tgt.path / ".aios", created)
        atomic_write(tgt.path / PROJECT_YAML_REL, render_project_yaml(cfg), created)
    _mkdirs(tgt.spec_path.parent, created)
    atomic_write(tgt.spec_path, document, created)


async def _write_new_repo(tgt: _Target, document: str, created: _Created) -> None:
    """Yeni repo (promoter yaratır): init -b main, iskelet, şartname, İLK COMMIT (U15)."""
    _mkdirs(tgt.path, created)
    if (tgt.path / ".git").exists():  # kilit altında: başkası araya girdiyse onun .git'ine dokunma
        raise PromoteError(409, "target_changed", f"hedefte .git belirdi: {tgt.path}")
    created.repo_root = tgt.path
    await git(tgt.path, *_SAFE, "init", "-q", "-b", "main")
    cfg = skeleton_project_config(tgt.project_name, guess_language(document, tgt.existing_names))
    if tgt.will_write_yaml:
        atomic_write(tgt.path / PROJECT_YAML_REL, render_project_yaml(cfg), created)
    atomic_write(tgt.spec_path, document, created)
    await git(tgt.path, *_SAFE, "add", "-f", "--", ".aios")
    await git(tgt.path, *_SAFE, "commit", "-q", "-m", INITIAL_COMMIT_MESSAGE)
    created.repo_root = None  # commit tamam: artık geri alınmaz
