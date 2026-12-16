"""``aios init``: bir git deposunu aios projesi olarak hazırlar (ADR-009 D6).

Yazdıkları: ``.aios/project.yaml`` (``detect`` çıktısından), ``.aios/context.md`` taslağı ve
``.gitignore``'a idempotent ``.aios/runs/`` satırı. Commit atılmaz; kapı komutu çalıştırılmaz.
Kayıt (``ProjectRegistry``) ``api/`` tarafındadır: ``registered`` burada hep ``False``.

Bloklayan bir işlevdir; API ``asyncio.to_thread`` ile çağırır. İçeride git için ``asyncio.run``
kullanıldığından çalışan bir olay döngüsü iş parçacığından DOĞRUDAN çağrılmamalıdır. Süreç içi
sıralama ``threading.Lock`` ile, süreçler arası koruma ``O_EXCL``/``os.link`` ile sağlanır.
"""

import asyncio
import contextlib
import os
import threading
import uuid
from pathlib import Path

import yaml

from aios_daemon.contracts.config import ProjectConfig
from aios_daemon.contracts.system import ProjectInitRequest, ProjectInitResult
from aios_daemon.osutil.fsperm import write_private_new
from aios_daemon.system.detect import Detection, detect_project
from aios_daemon.workspace.git import GitError, git, git_out

# İşaret dosyası okuma üst sınırı (bayt): dev dosyalar bellek/CPU harcamasın.
MAX_MARKER_BYTES = 256 * 1024
FILE_MODE = 0o644
GITIGNORE_LINE = ".aios/runs/"
_GITIGNORE_EQUIVALENTS = frozenset({".aios/runs/", ".aios/runs", "/.aios/runs/", "/.aios/runs"})
PROJECT_YAML = ".aios/project.yaml"
CONTEXT_MD = ".aios/context.md"
GITIGNORE = ".gitignore"
_LOCK = threading.Lock()


class InitError(Exception):
    """API 4xx eşlemesi için ``code``: ``invalid_project`` (yol/dizin sorunu), ``forbidden_path``
    (kök/ev/aios dizini), ``not_git_repo``, ``unsafe_target`` (``.aios`` ya da hedef sembolik bağ),
    ``init_failed`` (git init / dosya yazımı başarısız)."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _resolve_target(raw: str, home: Path, aios_home: Path) -> Path:
    if "\x00" in raw:
        raise InitError("invalid_project", "path must not contain a NUL character")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise InitError("invalid_project", f"path must be absolute: {raw}")
    try:
        path = candidate.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise InitError("invalid_project", f"path not found: {raw}") from exc
    if not path.is_dir():
        raise InitError("invalid_project", f"not a directory: {path}")
    _check_forbidden(path, home, aios_home)
    return path


def _ident(p: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(p)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _chain_idents(p: Path) -> set[tuple[int, int]]:
    """``p`` ve tüm atalarının (var olanların) dosya sistemi kimlikleri."""
    out: set[tuple[int, int]] = set()
    for q in (p, *p.parents):
        ident = _ident(q)
        if ident is not None:
            out.add(ident)
    return out


def _check_forbidden(path: Path, home: Path, aios_home: Path) -> None:
    """Kök, ev, ``aios_home`` (altı/üstü) reddi. Karşılaştırma yol metniyle değil dosya sistemi
    kimliğiyle (st_dev, st_ino) yapılır: büyük/küçük harf duyarsız FS'te farklı harfli yol ya da
    sembolik bağ aynı dizini gösterse de yakalanır (ADR-009 D6)."""
    me = _ident(path)
    if me is None:
        raise InitError("invalid_project", f"path unreadable: {path}")
    root = _ident(Path(path.anchor))
    if me == root or me == _ident(home):
        raise InitError("forbidden_path", f"root or home directory cannot be a project: {path}")
    # path, aios_home'un kendisi ya da altında mı? (aios_home yoksa altında olamaz.)
    aios_ident = _ident(aios_home)
    if aios_ident is not None and aios_ident in _chain_idents(path):
        raise InitError("forbidden_path", f"overlaps with aios directories: {path}")
    # aios_home path'in altında mı (path ev dizini gibi bir üst dizin mi)? Var olmayan aios_home
    # için var olan en yakın atalarına bakılır. (Ev zincirini ayrıca taramak gereksizdir: ev
    # dizininin kendisi yukarıda reddedildi; ``aios_home`` ev altındayken ataları zaten ev
    # zincirini kapsar. ``aios_home`` ev dışına verilirse ev'in ataları bilerek reddedilmez.)
    # Zincirdeki bir halkada ``stat`` hatası (izin) o halkayı atlar (``_ident`` → None):
    # erişilemeyen bir ata içinde yazamayacağımız ve diğer halkalar/kök/ev denetimi yine
    # uygulandığı için güvenlik kaybı yoktur; hedefin kendisi okunamazsa yukarıda
    # ``invalid_project`` verilir.
    if me in _chain_idents(aios_home):
        raise InitError("forbidden_path", f"overlaps with aios directories: {path}")


def _read_text(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            return fh.read(MAX_MARKER_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""


DEFAULT_BASE_BRANCH = "main"


async def _git_state(path: Path, init_git: bool) -> tuple[bool, bool, str]:
    """(git_initialized_now, has_commit, geçerli dal). Depo kökü değilse ``not_git_repo``."""
    initialized = False
    # git dizininin içi (`.git`, `.git/hooks`) ya da çıplak (bare) depo proje olamaz: `git init`
    # iç içe `.git/.git` yaratırdı. Çalışma ağacı kökünü seçin.
    if ".git" in path.parts:
        raise InitError(
            "not_git_repo",
            f"a project cannot live inside a .git directory; select the worktree root: {path}",
        )
    for flag in ("--is-inside-git-dir", "--is-bare-repository"):
        try:
            res = await git(path, "rev-parse", flag, check=False)
        except OSError:
            continue
        if res.ok and res.stdout.strip() == "true":
            raise InitError(
                "not_git_repo",
                f"a .git directory or bare repository cannot be a project; "
                f"select the worktree root: {path}",
            )

    async def toplevel() -> Path | None:
        try:
            return Path(await git_out(path, "rev-parse", "--show-toplevel")).resolve()
        except (GitError, OSError):
            return None

    top = await toplevel()
    if top is None and init_git:
        try:
            await git(path, "init")
        except (GitError, OSError) as exc:
            raise InitError("init_failed", f"git init failed: {str(exc)[:300]}") from exc
        initialized = True
        top = await toplevel()
    if top is None:
        raise InitError("not_git_repo", f"not a git repository: {path}")
    if top != path:
        raise InitError("not_git_repo", f"must be the root of a git repository: {path}")
    try:
        head = await git(path, "rev-parse", "--verify", "-q", "HEAD", check=False)
        has_commit = head.ok
    except OSError:
        has_commit = False
    return initialized, has_commit, await _current_branch(path)


async def _current_branch(path: Path) -> str:
    """Deponun geçerli dalı (henüz commit yokken de çalışır); okunamazsa/detached ise ``main``."""
    try:
        name = (await git(path, "symbolic-ref", "--short", "-q", "HEAD", check=False)).stdout
    except OSError:
        return DEFAULT_BASE_BRANCH
    return name.strip() or DEFAULT_BASE_BRANCH


def _build_config(name: str, det: Detection, base_branch: str) -> ProjectConfig:
    return ProjectConfig.model_validate(
        {
            "project_name": name,
            "base_branch": base_branch,
            "primary_language": det.language,
            "autofix": list(det.autofix),
            "gates": [g.model_dump(mode="json") for g in det.gates],
        }
    )


def render_project_yaml(config: ProjectConfig) -> str:
    body = yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
        config.model_dump(mode="json"),
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )
    header = (
        "# aios project configuration (generated by `aios init`; ADR-009 D6).\n"
        "# Gate commands were auto-detected and not verified by running them: please review.\n"
    )
    return header + body


def render_context_md(config: ProjectConfig) -> str:
    gates = "\n".join(f"- `{g.name}`: `{g.command}`" for g in config.gates) or "- (none yet)"
    return (
        f"# {config.project_name} — aios context\n\n"
        f"- Language: {config.primary_language}\n"
        f"- Base branch: {config.base_branch}\n\n"
        f"## Gates\n{gates}\n\n"
        "## Notes\n"
        "This file is given to agents as project context. Write architecture rules, code style\n"
        "and off-limits areas here.\n"
    )


def _replace_file(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, FILE_MODE)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _write(path: Path, rel: str, data: str, overwrite: bool, result: ProjectInitResult) -> None:
    payload = data.encode("utf-8")
    if overwrite:
        _replace_file(path, payload)
        result.created_files.append(rel)
    elif write_private_new(path, payload, FILE_MODE):
        result.created_files.append(rel)
    else:
        result.skipped_files.append(rel)


def _update_gitignore(path: Path, result: ProjectInitResult) -> None:
    if path.is_symlink():
        result.hints.append(".gitignore is a symlink; add the `.aios/runs/` line manually")
        result.skipped_files.append(GITIGNORE)
        return
    existing = b""
    with contextlib.suppress(FileNotFoundError):
        existing = path.read_bytes()
    lines = {ln.strip() for ln in existing.decode("utf-8", errors="replace").splitlines()}
    if lines & _GITIGNORE_EQUIVALENTS:
        result.skipped_files.append(GITIGNORE)
        return
    prefix = b"\n" if existing and not existing.endswith(b"\n") else b""
    fd = os.open(
        path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), FILE_MODE
    )
    with os.fdopen(fd, "ab") as fh:
        fh.write(prefix + GITIGNORE_LINE.encode() + b"\n")
    result.created_files.append(GITIGNORE)


def init_project(
    req: ProjectInitRequest, *, home: Path | None = None, aios_home: Path | None = None
) -> ProjectInitResult:
    """Projeyi hazırlar; sorunlarda ``InitError``. ``home``/``aios_home`` yalnız test/CLI içindir
    (varsayılan: ``~`` ve ``~/.aios``)."""
    user_home = (home if home is not None else Path("~").expanduser()).resolve()
    aios = (aios_home if aios_home is not None else user_home / ".aios").resolve()
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise InitError(
            "init_failed",
            "init_project cannot be called from a running event loop; "
            "call it with asyncio.to_thread",
        )
    with _LOCK:
        path = _resolve_target(req.project_path, user_home, aios)
        aios_dir = path / ".aios"
        # Tüm reddetmeler `git init`'ten ÖNCE: reddedilen durumda yan etki (.git/.aios) kalmaz.
        if aios_dir.is_symlink():
            raise InitError("unsafe_target", f".aios is a symlink, rejected: {aios_dir}")
        if aios_dir.exists() and not aios_dir.is_dir():
            raise InitError("unsafe_target", f".aios is not a directory: {aios_dir}")
        git_initialized, has_commit, branch = asyncio.run(_git_state(path, req.init_git_if_missing))
        names = {p.name for p in path.iterdir() if p.is_file()}
        det = detect_project(
            names,
            pyproject=_read_text(path / "pyproject.toml") if "pyproject.toml" in names else "",
            package_json=_read_text(path / "package.json") if "package.json" in names else "",
        )
        config = _build_config(path.name, det, branch)
        result = ProjectInitResult(
            project_name=config.project_name,
            detected_language=det.language,
            detected_gates=[g.command for g in det.gates],
            git_initialized=git_initialized,
        )
        try:
            aios_dir.mkdir(exist_ok=True)
            _write(
                path / PROJECT_YAML,
                PROJECT_YAML,
                render_project_yaml(config),
                req.overwrite,
                result,
            )
            _write(path / CONTEXT_MD, CONTEXT_MD, render_context_md(config), req.overwrite, result)
            _update_gitignore(path / GITIGNORE, result)
        except OSError as exc:
            raise InitError("init_failed", f"could not write file: {exc.strerror or exc}") from exc
        if not has_commit:
            result.hints.append("initial commit required (`git commit --allow-empty -m init`)")
        if det.language == "unknown" or not det.gates:
            result.hints.append(
                "could not detect gate commands; add them to .aios/project.yaml manually"
            )
        return result
