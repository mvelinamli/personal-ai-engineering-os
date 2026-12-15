"""``aios doctor`` çekirdeği (ADR-009 D3): 0 token, deterministik, hata fırlatmaz, yazmaz.

Tüm dış dünya enjekte edilen portlardan gelir (``system/ports.py``). Sürücü/registry import edilmez;
sağlayıcı → ikili eşlemesi aşağıdaki sabit tablodadır (U4). Çıktıda ortam değişkeni değeri,
token ya da ``Authorization`` bulunmaz.
"""

import json
import os
import re
import sys
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, cast

from aios_daemon.config.env_resolver import resolve_login_env
from aios_daemon.config.loader import (
    ConfigError,
    load_app_config,
    load_routing_policy,
    validate_cross,
)
from aios_daemon.contracts.config import AppConfig, DaemonSettings, ProviderConfig
from aios_daemon.contracts.system import (
    DoctorCategory,
    DoctorCheckItem,
    DoctorReport,
    DoctorStatus,
)
from aios_daemon.system.ports import CommandRunner, HttpProbe, ProbeError, Which
from aios_daemon.system.report import aggregate

MIN_GIT = (2, 30)
MIN_PYTHON = (3, 12)
CMD_TIMEOUT_SEC = 5.0
LOCAL_TIMEOUT_SEC = 3.0
DAEMON_TIMEOUT_SEC = 3.0
HINT_BOOTSTRAP = "aios bootstrap"

# Sürücü türü → varsayılan ikili (config'teki ``binary`` alanı varsa o kullanılır).
PROVIDER_BINARIES: dict[str, str] = {
    "claude_code_cli": "claude",
    "openai_codex_cli": "codex",
    "google_gemini_cli": "gemini",
}
_INSTALL_HINTS: dict[str, str] = {
    "claude": "npm i -g @anthropic-ai/claude-code && claude login",
    "codex": "npm i -g @openai/codex && codex login",
    "gemini": "npm i -g @google/gemini-cli && gemini",
}
_SECRET_KEY_RE = re.compile(r"(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.IGNORECASE)
_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

LoginEnvResolver = Callable[[], Awaitable[Mapping[str, str]]]


def _item(
    category: DoctorCategory, name: str, status: DoctorStatus, detail: str, hint: str | None = None
) -> DoctorCheckItem:
    return DoctorCheckItem(
        id=f"{category}.{name}",
        category=category,
        name=name,
        status=status,
        detail=detail,
        fix_hint=hint,
    )


def _expand(raw: str, home: Path) -> Path:
    if raw == "~":
        return home
    if raw.startswith("~/"):
        return home / raw[2:]
    return Path(raw)


def _first_line(text: str, limit: int = 120) -> str:
    lines = text.strip().splitlines()
    return lines[0].strip()[:limit] if lines else ""


def _scrub(text: str, env: Mapping[str, str]) -> str:
    """Sır görünümlü ortam değişkenlerinin değerlerini metinden siler."""
    for key, value in env.items():
        if len(value) >= 8 and _SECRET_KEY_RE.search(key):
            text = text.replace(value, "***")
    return text


def _parse_version(text: str) -> tuple[int, int] | None:
    m = _VERSION_RE.search(text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _writable_dir(path: Path) -> bool:
    return path.is_dir() and os.access(path, os.W_OK | os.X_OK)


class _Ctx:
    def __init__(
        self,
        home: Path,
        env: Mapping[str, str],
        runner: CommandRunner,
        http: HttpProbe,
        which: Which,
        search_path: str,
        run_env: dict[str, str],
    ) -> None:
        self.home = home
        self.env = env
        self.runner = runner
        self.http = http
        self.which = which
        self.search_path = search_path
        self.run_env = run_env

    async def version_of(self, binary: str) -> tuple[str | None, str]:
        """(çözülmüş yol | None, ilk satır sürüm metni | hata metni)."""
        binary = str(_expand(binary, self.home)) if binary.startswith("~") else binary
        found = self.which(binary, self.search_path)
        if found is None:
            return None, "bulunamadı"
        res = await self.runner.run(
            [found, "--version"], timeout=CMD_TIMEOUT_SEC, cwd=self.home, env=self.run_env
        )
        if res.timed_out:
            return found, f"--version {CMD_TIMEOUT_SEC:g} sn içinde yanıt vermedi"
        if not res.ok:
            return found, f"--version çıkış kodu {res.returncode}"
        line = _first_line(res.stdout) or _first_line(res.stderr) or "sürüm okunamadı"
        return found, _scrub(line, self.env)


async def _check_git(ctx: _Ctx) -> DoctorCheckItem:
    found, text = await ctx.version_of("git")
    if found is None:
        return _item("core", "git", "fail", "git bulunamadı", "brew install git")
    ver = _parse_version(text)
    if ver is None:
        return _item("core", "git", "fail", f"git sürümü okunamadı: {text}", "git --version")
    if ver < MIN_GIT:
        return _item(
            "core",
            "git",
            "fail",
            f"{text}; en az {MIN_GIT[0]}.{MIN_GIT[1]} gerekir",
            "brew upgrade git",
        )
    return _item("core", "git", "pass", text)


async def _check_uv(ctx: _Ctx) -> DoctorCheckItem:
    found, text = await ctx.version_of("uv")
    if found is None:
        return _item(
            "core", "uv", "fail", "uv bulunamadı", "curl -LsSf https://astral.sh/uv/install.sh | sh"
        )
    if _parse_version(text) is None:
        return _item("core", "uv", "fail", f"uv sürümü okunamadı: {text}", "uv --version")
    return _item("core", "uv", "pass", text)


def _check_python(version: tuple[int, int, int]) -> DoctorCheckItem:
    text = f"Python {version[0]}.{version[1]}.{version[2]}"
    if tuple(version[:2]) < MIN_PYTHON:
        return _item(
            "core",
            "python",
            "fail",
            f"{text}; en az {MIN_PYTHON[0]}.{MIN_PYTHON[1]} gerekir",
            "uv python install 3.12",
        )
    return _item("core", "python", "pass", text)


def _check_login_path(
    ctx: _Ctx, gui_path: str, login_path: str, binaries: list[str]
) -> DoctorCheckItem:
    if not login_path:
        return _item(
            "core",
            "login_path",
            "warn",
            "login-shell PATH çözülemedi; GUI PATH'i kullanılıyor",
            "echo $PATH  # kabuk profilinde PATH'i ayarlayın",
        )
    missing = [
        b
        for b in binaries
        if ctx.which(b, login_path) is not None and ctx.which(b, gui_path) is None
    ]
    if missing:
        return _item(
            "core",
            "login_path",
            "warn",
            "GUI PATH'inde yok, login-shell PATH'inde var: " + ", ".join(missing),
            "daemon'u terminalden başlatın: aios serve",
        )
    return _item("core", "login_path", "pass", "login-shell PATH ile GUI PATH uyumlu")


def _check_dir(name: str, label: str, path: Path) -> DoctorCheckItem:
    if not path.is_dir():
        return _item("config", name, "fail", f"{label} yok: {path}", HINT_BOOTSTRAP)
    if not os.access(path, os.W_OK | os.X_OK):
        return _item("config", name, "fail", f"{label} yazılamıyor: {path}", f"chmod u+rwx {path}")
    return _item("config", name, "pass", f"{label} hazır: {path}")


def _check_lab_db(path: Path) -> DoctorCheckItem:
    parent = path.parent
    if not _writable_dir(parent):
        return _item(
            "config",
            "lab_db",
            "fail",
            f"lab.db üst dizini yazılamıyor/yok: {parent}",
            HINT_BOOTSTRAP,
        )
    if path.exists() and not os.access(path, os.W_OK):
        return _item(
            "config", "lab_db", "fail", f"lab.db yazılamıyor: {path}", f"chmod u+rw {path}"
        )
    return _item("config", "lab_db", "pass", f"lab.db yolu yazılabilir: {path}")


def _config_error_detail(exc: ConfigError, env: Mapping[str, str]) -> str:
    return _scrub("; ".join(exc.errors[:3]), env)


def _check_config_files(
    app_path: Path, routing_path: Path, env: Mapping[str, str]
) -> tuple[list[DoctorCheckItem], AppConfig | None]:
    items: list[DoctorCheckItem] = []
    app: AppConfig | None = None
    if not app_path.is_file():
        items.append(
            _item("config", "app_config", "fail", f"config.yaml yok: {app_path}", HINT_BOOTSTRAP)
        )
    else:
        try:
            app = load_app_config(app_path)
            items.append(_item("config", "app_config", "pass", f"config.yaml geçerli: {app_path}"))
        except ConfigError as exc:
            items.append(
                _item(
                    "config",
                    "app_config",
                    "fail",
                    _config_error_detail(exc, env),
                    f"düzenleyin: {app_path}",
                )
            )
    if not routing_path.is_file():
        items.append(
            _item(
                "config",
                "routing_policy",
                "fail",
                f"routing_policy.yaml yok: {routing_path}",
                HINT_BOOTSTRAP,
            )
        )
        return items, app
    try:
        routing = load_routing_policy(routing_path)
    except ConfigError as exc:
        items.append(
            _item(
                "config",
                "routing_policy",
                "fail",
                _config_error_detail(exc, env),
                f"düzenleyin: {routing_path}",
            )
        )
        return items, app
    if app is None:
        items.append(
            _item(
                "config",
                "routing_policy",
                "pass",
                "routing_policy.yaml şeması geçerli (config.yaml geçersiz: çapraz denetim atlandı)",
            )
        )
        return items, app
    errors = validate_cross(app, routing)
    if errors:
        items.append(
            _item(
                "config",
                "routing_policy",
                "fail",
                _scrub("; ".join(errors[:3]), env),
                f"düzenleyin: {routing_path}",
            )
        )
    else:
        items.append(
            _item(
                "config", "routing_policy", "pass", f"routing_policy.yaml geçerli: {routing_path}"
            )
        )
    return items, app


def _provider_binary(cfg: ProviderConfig) -> str | None:
    return cfg.binary or PROVIDER_BINARIES.get(cfg.driver)


async def _check_provider(ctx: _Ctx, name: str, cfg: ProviderConfig) -> DoctorCheckItem:
    binary = _provider_binary(cfg)
    if binary is None:
        return _item(
            "provider", name, "warn", "ikili belirlenemedi", "config.yaml'a binary ekleyin"
        )
    base = Path(binary).name
    hint = _INSTALL_HINTS.get(base, f"{base} komutunu kurup PATH'e ekleyin")
    found, text = await ctx.version_of(binary)
    if found is None:
        return _item("provider", name, "warn", f"{base} bulunamadı", hint)
    if _parse_version(text) is None:
        return _item("provider", name, "warn", f"{base}: {text}", f"{base} --version")
    return _item("provider", name, "pass", f"{base} {text}")


def _model_ids(payload: Any) -> set[str]:
    """OpenAI (``data[].id``) ve Ollama yerel (``models[].name|model``) biçimleri."""
    ids: set[str] = set()
    if not isinstance(payload, dict):
        return ids
    top = cast("dict[str, Any]", payload)
    for key, fields in (("data", ("id",)), ("models", ("name", "model"))):
        raw: Any = top.get(key)
        if not isinstance(raw, list):
            continue
        for m in cast("list[Any]", raw):
            if isinstance(m, dict):
                entry = cast("dict[str, Any]", m)
                for f in fields:
                    if entry.get(f):
                        ids.add(str(entry[f]))
    return ids


def _model_present(model: str, ids: set[str]) -> bool:
    return model in ids or f"{model}:latest" in ids


async def _check_local(ctx: _Ctx, name: str, cfg: ProviderConfig) -> DoctorCheckItem:
    if not cfg.base_url:
        return _item(
            "local_llm", name, "warn", "base_url tanımlı değil", "config.yaml'a base_url ekleyin"
        )
    url = cfg.base_url.rstrip("/") + "/models"
    try:
        resp = await ctx.http.get(url, timeout=LOCAL_TIMEOUT_SEC)
    except ProbeError as exc:
        return _item(
            "local_llm",
            name,
            "warn",
            f"yerel sunucuya ulaşılamadı: {cfg.base_url} ({exc})",
            "yerel sunucuyu başlatın: ollama serve",
        )
    if resp.status != 200:
        hint = "yerel sunucuyu denetleyin: ollama serve"
        if resp.status == 404 and not cfg.base_url.rstrip("/").endswith("/v1"):
            hint = "base_url'e /v1 ekleyin (örn. http://127.0.0.1:11434/v1)"
        return _item("local_llm", name, "warn", f"{url} HTTP {resp.status} döndü", hint)
    try:
        payload: Any = json.loads(resp.body)
        ids = _model_ids(payload)
    except (ValueError, AttributeError):
        return _item("local_llm", name, "warn", f"{url} geçerli JSON döndürmedi", None)
    ids.discard("")
    wanted = sorted(set(cfg.models.values()))
    missing = [m for m in wanted if not _model_present(m, ids)]
    if not ids:
        first = wanted[0] if wanted else "<model>"
        return _item(
            "local_llm", name, "warn", "sunucu hiç model listelemiyor", f"ollama pull {first}"
        )
    if missing:
        return _item(
            "local_llm",
            name,
            "warn",
            "yüklü olmayan modeller: " + ", ".join(missing),
            f"ollama pull {missing[0]}",
        )
    return _item("local_llm", name, "pass", f"{len(wanted)} model hazır ({url})")


async def _check_daemon(ctx: _Ctx, settings: DaemonSettings) -> DoctorCheckItem:
    host = settings.host if settings.host in _LOOPBACK_HOSTS else "127.0.0.1"
    shown = f"[{host}]" if ":" in host else host  # `::1` → http://[::1]:port (IPv6 URL biçimi)
    url = f"http://{shown}:{settings.port}/api/health"
    try:
        resp = await ctx.http.get(url, timeout=DAEMON_TIMEOUT_SEC)
    except ProbeError:
        return _item("daemon", "health", "warn", f"daemon çalışmıyor ({url})", "aios serve")
    if resp.status != 200:
        return _item("daemon", "health", "warn", f"{url} HTTP {resp.status} döndü", "aios serve")
    mode = ""
    is_aios = False
    try:
        payload: Any = json.loads(resp.body)
        if isinstance(payload, dict):
            body = cast("dict[str, Any]", payload)
            is_aios = body.get("status") == "ok"  # contracts.api.HealthResponse
            mode = str(body.get("mode", ""))
    except ValueError:
        pass
    if not is_aios:
        return _item(
            "daemon",
            "health",
            "warn",
            f"{url} aios health şemasında yanıt vermedi; port başka bir servis tarafından "
            "kullanılıyor olabilir",
            "config.yaml'daki daemon.port değerini denetleyin",
        )
    if mode == "setup":
        return _item(
            "daemon",
            "health",
            "warn",
            "daemon kurulum modunda (config.yaml yok)",
            HINT_BOOTSTRAP,
        )
    return _item("daemon", "health", "pass", f"daemon çalışıyor ({url})")


async def _safe(
    category: DoctorCategory,
    name: str,
    fail_status: DoctorStatus,
    env: Mapping[str, str],
    make: Callable[[], Awaitable[DoctorCheckItem]],
) -> DoctorCheckItem:
    """Kalem denetimini sarar: istisna → ``fail_status`` + kırpılmış, sır içermeyen ``detail``."""
    try:
        return await make()
    except Exception as exc:
        detail = _scrub(f"denetim başarısız: {type(exc).__name__}: {exc}", env)
        return _item(category, name, fail_status, detail[:300])


async def run_doctor(
    *,
    home: Path,
    env: Mapping[str, str],
    runner: CommandRunner,
    http: HttpProbe,
    which: Which,
    python_version: tuple[int, int, int] | None = None,
    login_env_resolver: LoginEnvResolver | None = None,
) -> DoctorReport:
    """Altı+ kalemlik teşhis (sabit sıra: core → config → provider → local_llm → daemon).

    ``home``: kullanıcı ev dizini (``~/.aios`` buradan türetilir; ``~`` ifadeleri buna göre açılır).
    ``env``: GUI/süreç ortamı. ``login_env_resolver``: login-shell ortamını veren coroutine
    (varsayılan ``config.env_resolver.resolve_login_env``). Hata fırlatmaz.
    """
    try:
        return await _run(
            home, env, runner, http, which, python_version or _runtime_python(), login_env_resolver
        )
    except Exception as exc:  # son çare: beklenmedik iç hata da rapor olur
        detail = _scrub(f"doctor beklenmedik hata: {type(exc).__name__}: {exc}", env)
        return aggregate([_item("core", "doctor", "fail", detail[:300])])


def _runtime_python() -> tuple[int, int, int]:
    v = sys.version_info
    return (v.major, v.minor, v.micro)


async def _run(
    home: Path,
    env: Mapping[str, str],
    runner: CommandRunner,
    http: HttpProbe,
    which: Which,
    python_version: tuple[int, int, int],
    login_resolver: LoginEnvResolver | None,
) -> DoctorReport:
    try:
        login_env = dict(await (login_resolver or resolve_login_env)())
    except Exception:
        login_env = {}
    if not login_env:  # çözülemedi → enjekte edilen env (login PATH'i boş kalır → uyarı)
        login_env = {k: v for k, v in env.items() if k != "PATH"}
    gui_path = env.get("PATH", "")
    login_path = login_env.get("PATH", "")
    search_path = os.pathsep.join(p for p in (login_path, gui_path) if p)
    run_env = {**env, "PATH": search_path}
    ctx = _Ctx(home, env, runner, http, which, search_path, run_env)

    # Config (şema) önce okunur: sağlayıcı/yol bilgisi diğer kalemlere gerekir; çıktı sırası sabit.
    aios_home = home / ".aios"
    app_path = aios_home / "config.yaml"
    routing_path = aios_home / "routing_policy.yaml"
    default_settings = DaemonSettings()
    settings = default_settings
    app: AppConfig | None = None
    cfg_items: list[DoctorCheckItem] = []
    try:
        if app_path.is_file():
            try:
                app_peek = load_app_config(app_path)
                settings = app_peek.daemon
            except ConfigError:
                pass
        aios_dir = _expand(settings.aios_home, home)
        worktrees = _expand(settings.worktree_root, home)
        lab_db = _expand(settings.lab_db_path, home)
        routing_path = _expand(settings.routing_policy_path, home)
        if settings is default_settings:
            aios_dir, worktrees, lab_db = (
                aios_home,
                aios_home / "worktrees",
                aios_home / "lab.db",
            )
            routing_path = aios_home / "routing_policy.yaml"
        checks_cfg: list[DoctorCheckItem] = [
            _check_dir("aios_home", "~/.aios dizini", aios_dir),
            _check_dir("worktrees", "worktrees dizini", worktrees),
            _check_lab_db(lab_db),
        ]
        files, app = _check_config_files(app_path, routing_path, env)
        cfg_items = checks_cfg + files
    except Exception as exc:
        cfg_items = [
            _item("config", "files", "fail", _scrub(f"{type(exc).__name__}: {exc}", env)[:300])
        ]

    providers = app.providers if app is not None else {}
    cli = {n: c for n, c in providers.items() if c.driver in PROVIDER_BINARIES}
    local = {n: c for n, c in providers.items() if c.driver == "openai_compatible_http"}
    mock = [n for n, c in providers.items() if c.driver == "mock"]
    wanted_bins = ["git", "uv"] + [b for c in cli.values() if (b := _provider_binary(c))]

    items: list[DoctorCheckItem] = [
        await _safe("core", "git", "fail", env, lambda: _check_git(ctx)),
        await _safe("core", "uv", "fail", env, lambda: _check_uv(ctx)),
        _check_python(python_version),
    ]
    try:
        items.append(_check_login_path(ctx, gui_path, login_path, wanted_bins))
    except Exception as exc:
        items.append(_item("core", "login_path", "warn", f"{type(exc).__name__}"))
    items += cfg_items
    for name, cfg in cli.items():
        items.append(
            await _safe(
                "provider", name, "warn", env, lambda n=name, c=cfg: _check_provider(ctx, n, c)
            )
        )
    for name in mock:
        items.append(
            _item(
                "provider", name, "pass", "mock sürücü hazır (gerçek LLM çağrılmaz; yalnız deneme)"
            )
        )
    for name, cfg in local.items():
        items.append(
            await _safe(
                "local_llm", name, "warn", env, lambda n=name, c=cfg: _check_local(ctx, n, c)
            )
        )
    items.append(await _safe("daemon", "health", "warn", env, lambda: _check_daemon(ctx, settings)))
    return aggregate(items)
