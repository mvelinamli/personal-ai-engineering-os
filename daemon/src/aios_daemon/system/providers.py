"""Sağlayıcı tespiti, bağlantı denetimi ve ``providers.local.yaml`` yönetimi (ADR-011).

0 token: yalnız ``which``, ``--version``, ``agy login --status``, ``agy models`` ve yerel sunucuda
``GET /models``. Alt süreç/HTTP/``which`` enjekte edilen portlarla yapılır (``system/ports.py``);
LLM çağrısı hiçbir yolda yoktur. Çıktılarda ortam değişkeni değeri, token ya da kimlik bilgisi
bulunmaz. ``config.yaml`` bu modülde ASLA yazılmaz; yazılan tek dosya katmandır
(``config/overlay.py``, atomik, 0600).

DOĞRULANMADI (Antigravity CLI, resmi belge araştırması; canlı sınanmadı): ikili adı ``agy``,
kurulum konumu (``~/.local/bin`` varsayımı), ``agy login --status`` (çıkış 0 = açık, 1 = kapalı),
``agy models`` çıktı biçimi (satır başına model kimliği varsayılır), varsayılan model kimlikleri.
"""

import asyncio
import hashlib
import json
import os
import re
import sys
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from aios_daemon.config.env_resolver import resolve_login_env
from aios_daemon.config.overlay import OverlayLoad, load_overlay, write_overlay
from aios_daemon.contracts.config import (
    GOOGLE_MODEL_ID_RE,
    DriverName,
    ProviderConfig,
)
from aios_daemon.contracts.system import (
    AuthState,
    CliId,
    ConfiguredProvider,
    DetectedCli,
    DetectedLocalServer,
    ProviderCheck,
    ProviderDetection,
    ProviderUpsert,
)
from aios_daemon.system.ports import CommandRunner, HttpProbe, ProbeError, Which

CMD_TIMEOUT_SEC = 5.0
STATUS_TIMEOUT_SEC = 8.0
LOCAL_TIMEOUT_SEC = 2.0
MODELS_MAX = 50
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
_VERSION_RE = re.compile(r"\d+\.\d+")
_MODEL_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
_ALIAS_STRIP_RE = re.compile(r"[^a-z0-9]+")
# GUI'den başlayan daemon'un PATH'inde olmayabilen yaygın kurulum dizinleri (DOĞRULANMADI: agy).
EXTRA_BIN_DIRS: tuple[str, ...] = (".local/bin", ".npm-global/bin", ".claude/local")
# Windows (ADR-014 D4): npm genel kurulumları `%APPDATA%\\npm` altına `.cmd` kısayolları bırakır.
WINDOWS_EXTRA_BIN_DIRS: tuple[str, ...] = ("AppData/Roaming/npm", ".local/bin", ".claude/local")


def extra_bin_dirs(windows: bool | None = None) -> tuple[str, ...]:
    win = sys.platform == "win32" if windows is None else windows
    return WINDOWS_EXTRA_BIN_DIRS if win else EXTRA_BIN_DIRS


LoginEnvResolver = Callable[[], Awaitable[Mapping[str, str]]]


# Resmî kurulum komutları (ADR-011 D3). agy: DOĞRULANMADI (resmi belge, canlı sınanmadı).
def install_hints(windows: bool) -> dict[str, str]:
    """Platforma göre kurulum komutları. Windows `agy` kurulumu DOĞRULANMADI (kabuk betiği yok)."""
    agy = (
        "install Antigravity CLI from https://antigravity.google/cli, then: agy login"
        if windows
        else "curl -fsSL https://antigravity.google/cli/install.sh | bash && agy login"
    )
    return {
        "claude": "npm i -g @anthropic-ai/claude-code && claude login",
        "codex": "npm i -g @openai/codex && codex login",
        "agy": agy,
        "gemini": "npm i -g @google/gemini-cli (paid API key only; personal accounts: use agy)",
    }


INSTALL_HINTS: dict[str, str] = install_hints(sys.platform == "win32")
GEMINI_NOTE = (
    "Gemini CLI no longer serves personal Google accounts (free / AI Pro / Ultra) since "
    "2026-06-18; only paid API keys and Code Assist Standard/Enterprise work. "
    "Personal accounts: use Antigravity CLI (agy)."
)


@dataclass(frozen=True)
class CliSpec:
    id: CliId
    label: str
    driver: DriverName
    binary: str
    login_hint: str
    default_name: str
    suggested_models: Mapping[str, str]
    note: str | None = None
    status_argv: tuple[str, ...] | None = None  # çıkış 0 = oturum açık (yalnız agy)
    models_argv: tuple[str, ...] | None = None  # model listesi (yalnız agy)
    parser_mode: str | None = None  # katmana yazılırken (None → varsayılan)


CLI_SPECS: tuple[CliSpec, ...] = (
    CliSpec(
        "claude",
        "Claude Code",
        "claude_code_cli",
        "claude",
        "claude login",
        "claude_cli",
        {
            "fable": "claude-fable-5-2",
            "opus": "claude-opus-5-5",
            "sonnet": "claude-sonnet-5-5",
            "haiku": "claude-haiku-5-5",
        },
    ),
    CliSpec(
        "codex",
        "Codex",
        "openai_codex_cli",
        "codex",
        "codex login",
        "codex_cli",
        {"default": "gpt-5.3-codex"},
    ),
    CliSpec(
        "agy",
        "Antigravity CLI",
        "google_antigravity_cli",
        "agy",
        "agy login",
        "antigravity_cli",
        # DOĞRULANMADI: örnek kimlikler; `agy models` listesi varsa o kullanılır (UI seçtirir).
        {"pro": "gemini-4-neon-high", "flash": "gemini-4-neon-low"},
        note="Read-only roles only (planner/verifier/architect/triage); cannot edit files.",
        status_argv=("login", "--status"),
        models_argv=("models",),
        parser_mode="json",
    ),
    CliSpec(
        "gemini",
        "Gemini CLI (API key)",
        "google_gemini_cli",
        "gemini",
        "export GEMINI_API_KEY=... (paid API key)",
        "google_cli",
        {"pro": "gemini-2.5-pro", "flash": "gemini-2.5-flash"},
        note=GEMINI_NOTE,
    ),
)
CLI_BY_DRIVER: dict[str, CliSpec] = {s.driver: s for s in CLI_SPECS}


@dataclass(frozen=True)
class LocalSpec:
    id: str
    label: str
    base_url: str
    default_name: str


LOCAL_SPECS: tuple[LocalSpec, ...] = (
    LocalSpec("ollama", "Ollama", "http://127.0.0.1:11434/v1", "local_ollama"),
    LocalSpec("lmstudio", "LM Studio", "http://127.0.0.1:1234/v1", "local_lmstudio"),
    LocalSpec("llamacpp", "llama.cpp", "http://127.0.0.1:8080/v1", "local_llamacpp"),
)


# --- yardımcılar (saf) ------------------------------------------------------------------------


def model_ids(payload: Any) -> set[str]:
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


def model_present(model: str, ids: set[str]) -> bool:
    return model in ids or f"{model}:latest" in ids


def parse_model_lines(text: str) -> list[str]:
    """``agy models`` çıktısı: satır başına ilk model kimliği benzeri sözcük (DOĞRULANMADI)."""
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip().lstrip("-*• ").strip()
        m = _MODEL_TOKEN_RE.match(stripped)
        if m and GOOGLE_MODEL_ID_RE.fullmatch(m.group(0)) and m.group(0) not in out:
            out.append(m.group(0))
        if len(out) >= MODELS_MAX:
            break
    return out


def model_alias(model_id: str, taken: set[str]) -> str:
    """Model kimliğinden benzersiz takma ad (``qwen2.5-coder:7b`` → ``qwen2_5_coder_7b``)."""
    base = _ALIAS_STRIP_RE.sub("_", model_id.lower()).strip("_") or "model"
    alias, n = base, 2
    while alias in taken:
        alias, n = f"{base}_{n}", n + 1
    return alias


def is_loopback_url(url: str) -> bool:
    """http(s) + loopback ana makine; kullanıcı bilgisi (``user:pw@``), ters bölü ve kontrol
    karakterleri reddedilir (``evil.com\\@127.0.0.1`` gibi ayrıştırıcı kaçamakları)."""
    if "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return False
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        return False
    return parts.scheme in ("http", "https") and (parts.hostname or "") in LOOPBACK_HOSTS


def _first_line(text: str, limit: int = 120) -> str:
    lines = text.strip().splitlines()
    return lines[0].strip()[:limit] if lines else ""


def routing_snippet(name: str, cfg: ProviderConfig) -> str | None:
    """``routing_policy.yaml``'a elle eklenebilecek, doğrulanmış örnek (ADR-011 D1).

    Yönlendirme dosyası asla sessizce değiştirilmez; yeni sağlayıcı yalnız kullanıcı onun adını
    bir profile yazarsa kullanılır. Düzenleyemeyen sürücüler işçi (coder_*) olamaz.
    """
    if not cfg.models:
        return None
    alias = next(iter(cfg.models))
    ref = f'{{ provider: "{name}", model: "{alias}" }}'
    if cfg.driver == "google_antigravity_cli" or cfg.driver == "google_gemini_cli":
        return (
            "# Optional (read-only roles). Under profiles: add as a verifier candidate (keep a\n"
            "# different-provider fallback after it), an architect fallback and a design critic:\n"
            f"#   verifier_full:\n#     candidates: [{ref}, ...]\n"
            f"#   verifier_light:\n#     candidates: [{ref}, ...]  # use a fast/low model alias\n"
            f"#   architect_wide_context:\n#     fallback: [{ref}]\n"
            f"#   design_critic:\n#     candidates: [{ref}]"
        )
    if cfg.driver == "openai_compatible_http":
        return (
            "# Optional (cheap roles; local models cannot edit files). Under profiles:\n"
            f"#   triage:\n#     fallback: [{ref}]\n"
            f"#   err_compressor:\n#     fallback: [{ref}]"
        )
    if cfg.driver == "openai_codex_cli":
        return (
            "# Optional. Under profiles: add as a (cross-family) verifier candidate:\n"
            f"#   verifier_full:\n#     candidates: [{ref}, ...]\n"
            f"#   verifier_light:\n#     candidates: [{ref}, ...]"
        )
    return None


# --- tespit -----------------------------------------------------------------------------------


@dataclass
class Probe:
    """Tespit/denetim için enjekte edilen bağlam (portlar + arama PATH'i)."""

    home: Path
    runner: CommandRunner
    http: HttpProbe
    which: Which
    run_env: dict[str, str] = field(default_factory=dict[str, str])
    search_path: str = ""

    async def find(self, binary: str) -> str | None:
        if binary.startswith("/"):
            return binary if await asyncio.to_thread(os.access, binary, os.X_OK) else None
        return self.which(binary, self.search_path)

    async def version(self, found: str) -> str | None:
        res = await self.runner.run(
            [found, "--version"], timeout=CMD_TIMEOUT_SEC, cwd=self.home, env=self.run_env
        )
        if not res.ok:
            return None
        line = _first_line(res.stdout) or _first_line(res.stderr)
        return line if _VERSION_RE.search(line) else (line or None)


async def make_probe(
    *,
    home: Path,
    env: Mapping[str, str],
    runner: CommandRunner,
    http: HttpProbe,
    which: Which,
    login_env_resolver: LoginEnvResolver | None = None,
) -> Probe:
    try:
        login_env = dict(await (login_env_resolver or resolve_login_env)())
    except Exception:
        login_env = {}
    gui_path = env.get("PATH", "")
    extra = [str(home / d) for d in extra_bin_dirs()]
    search = os.pathsep.join(p for p in (login_env.get("PATH", ""), gui_path, *extra) if p)
    run_env = {**env, "PATH": search}
    return Probe(home, runner, http, which, run_env, search)


async def _auth_state(probe: Probe, found: str, spec: CliSpec) -> AuthState:
    if spec.status_argv is None:
        return "unknown"
    res = await probe.runner.run(
        [found, *spec.status_argv], timeout=STATUS_TIMEOUT_SEC, cwd=probe.home, env=probe.run_env
    )
    if res.timed_out:
        return "unknown"
    if res.returncode == 0:
        return "signed_in"
    return "signed_out" if res.returncode == 1 else "unknown"


async def _list_models(probe: Probe, found: str, spec: CliSpec) -> list[str]:
    if spec.models_argv is None:
        return []
    res = await probe.runner.run(
        [found, *spec.models_argv], timeout=STATUS_TIMEOUT_SEC, cwd=probe.home, env=probe.run_env
    )
    return parse_model_lines(res.stdout) if res.ok else []


def _configured_with(providers: Mapping[str, ProviderConfig], driver: str) -> list[str]:
    return sorted(n for n, c in providers.items() if c.driver == driver)


async def _detect_cli(
    probe: Probe, spec: CliSpec, providers: Mapping[str, ProviderConfig]
) -> DetectedCli:
    found = await probe.find(spec.binary)
    version: str | None = None
    state: AuthState = "unknown"
    models: list[str] = []
    if found is not None:
        version = await probe.version(found)
        state = await _auth_state(probe, found, spec)
        if state == "signed_in":
            models = await _list_models(probe, found, spec)
    return DetectedCli(
        id=spec.id,
        label=spec.label,
        driver=spec.driver,
        binary=spec.binary,
        installed=found is not None,
        version=version,
        auth=state,
        install_hint=INSTALL_HINTS[spec.binary],
        login_hint=spec.login_hint,
        note=spec.note,
        suggested_models=dict(spec.suggested_models),
        available_models=models,
        configured_as=_configured_with(providers, spec.driver),
    )


async def detect_default_providers(probe: Probe) -> list[str]:
    """Varsayılan doğrulayıcı zincirine girecek, makinede bulunan abonelik CLI'ları (0 token).

    Codex: ikili varsa; Antigravity: ikili varsa ve oturum AÇIK ya da bilinmiyor (``agy login
    --status`` çıkış 1 = kapalı → dışarıda: kimlik hatası kalıcı devre kesiciyi açardı).
    Claude her zaman vardır (şablonun kendisi)."""
    out: list[str] = []
    for spec in CLI_SPECS:
        if spec.default_name not in ("codex_cli", "antigravity_cli"):
            continue
        found = await probe.find(spec.binary)
        if found is None:
            continue
        if await _auth_state(probe, found, spec) == "signed_out":
            continue
        out.append(spec.default_name)
    return out


async def probe_local(probe: Probe, base_url: str) -> tuple[bool, list[str], str]:
    """(erişilebilir, model kimlikleri, ayrıntı): yalnız ``GET {base_url}/models``."""
    url = base_url.rstrip("/") + "/models"
    try:
        resp = await probe.http.get(url, timeout=LOCAL_TIMEOUT_SEC)
    except ProbeError as exc:
        return False, [], str(exc)
    if resp.status != 200:
        return False, [], f"HTTP {resp.status}"
    try:
        ids = sorted(model_ids(json.loads(resp.body)))
    except ValueError:
        return False, [], "not valid JSON"
    return True, ids[:MODELS_MAX], ""


async def _detect_local(
    probe: Probe, spec: LocalSpec, providers: Mapping[str, ProviderConfig]
) -> DetectedLocalServer:
    ok, ids, detail = await probe_local(probe, spec.base_url)
    return DetectedLocalServer(
        id=spec.id,
        label=spec.label,
        base_url=spec.base_url,
        reachable=ok,
        models=ids,
        configured_as=_same_url(providers, spec.base_url),
        detail=detail,
    )


def _same_url(providers: Mapping[str, ProviderConfig], url: str) -> list[str]:
    want = url.rstrip("/")
    return sorted(
        n
        for n, c in providers.items()
        if c.driver == "openai_compatible_http" and (c.base_url or "").rstrip("/") == want
    )


async def detect_providers(
    probe: Probe, providers: Mapping[str, ProviderConfig], scan_urls: Sequence[str] = ()
) -> ProviderDetection:
    """CLI'lar + bilinen yerel sunucular + (isteğe bağlı) elle girilen yerel adresler."""
    scan = [u for u in dict.fromkeys(scan_urls) if is_loopback_url(u)]
    known = {s.base_url.rstrip("/") for s in LOCAL_SPECS}
    custom = [
        LocalSpec(f"custom{i}", urlsplit(u).netloc, u, f"local_{i}")
        for i, u in enumerate(scan, 1)
        if u.rstrip("/") not in known
    ]
    clis, locals_ = await asyncio.gather(
        asyncio.gather(*(_detect_cli(probe, s, providers) for s in CLI_SPECS)),
        asyncio.gather(*(_detect_local(probe, s, providers) for s in (*LOCAL_SPECS, *custom))),
    )
    return ProviderDetection(clis=list(clis), local_servers=list(locals_))


# --- bağlantı denetimi ------------------------------------------------------------------------


async def check_provider(probe: Probe, name: str, cfg: ProviderConfig) -> ProviderCheck:
    """LLM çağrısı yapmadan bağlantıyı sınar (ikili/oturum/model ya da ``GET /models``)."""
    if cfg.driver == "mock":
        return ProviderCheck(name=name, status="ok", detail="mock driver (no real calls)")
    if cfg.driver == "openai_compatible_http":
        return await _check_local(probe, name, cfg)
    spec = CLI_BY_DRIVER.get(cfg.driver)
    if spec is None:
        return ProviderCheck(name=name, status="warn", detail=f"unknown driver {cfg.driver}")
    binary = cfg.binary or spec.binary
    found = await probe.find(binary)
    if found is None:
        return ProviderCheck(
            name=name,
            status="fail",
            detail=f"{Path(binary).name} not found",
            hint=INSTALL_HINTS.get(spec.binary),
        )
    version = await probe.version(found)
    if version is None:
        return ProviderCheck(
            name=name,
            status="fail",
            detail=f"{Path(binary).name} --version did not succeed",
            hint=f"{Path(binary).name} --version",
        )
    auth = await _auth_state(probe, found, spec)
    if auth == "signed_out":
        return ProviderCheck(
            name=name,
            status="warn",
            detail=f"{spec.label} {version}: not signed in",
            hint=spec.login_hint,
        )
    found_models: list[str] = []
    missing: list[str] = []
    if auth == "signed_in" and spec.models_argv is not None:
        listed = await _list_models(probe, found, spec)
        if listed:
            wanted = sorted(set(cfg.models.values()))
            found_models = [m for m in wanted if m in listed]
            missing = [m for m in wanted if m not in listed]
    if missing:
        return ProviderCheck(
            name=name,
            status="warn",
            detail=f"{spec.label} {version}: models not listed by the CLI: {', '.join(missing)}",
            hint="agy models",
            models_found=found_models,
            models_missing=missing,
        )
    suffix = "" if auth == "unknown" else ", signed in"
    return ProviderCheck(
        name=name,
        status="ok",
        detail=f"{spec.label} {version}{suffix}",
        models_found=found_models,
    )


async def _check_local(probe: Probe, name: str, cfg: ProviderConfig) -> ProviderCheck:
    if not cfg.base_url:
        return ProviderCheck(name=name, status="fail", detail="base_url not set")
    ok, ids, detail = await probe_local(probe, cfg.base_url)
    if not ok:
        return ProviderCheck(
            name=name,
            status="fail",
            detail=f"local server unreachable: {cfg.base_url} ({detail})",
            hint="start the local server (e.g. `ollama serve`) and check the port",
        )
    have = set(ids)
    wanted = sorted(set(cfg.models.values()))
    found = [m for m in wanted if model_present(m, have)]
    missing = [m for m in wanted if not model_present(m, have)]
    if not have:
        return ProviderCheck(
            name=name, status="warn", detail="server lists no models", hint="ollama pull <model>"
        )
    if missing:
        return ProviderCheck(
            name=name,
            status="warn",
            detail="models not installed: " + ", ".join(missing),
            hint=f"ollama pull {missing[0]}",
            models_found=found,
            models_missing=missing,
        )
    return ProviderCheck(
        name=name, status="ok", detail=f"{len(found)} model(s) ready", models_found=found
    )


# --- katman (providers.local.yaml) yönetimi ---------------------------------------------------


class ProviderConfigError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


_BARE_BINARY_RE = re.compile(r"^(?!\.+$)[A-Za-z0-9._-]+$")


def build_provider_config(
    body: ProviderUpsert, detected_paths: Collection[str] = ()
) -> ProviderConfig:
    """İstekten ``ProviderConfig`` üretir ve ``ProviderConfig`` doğrulamasından geçirir.

    ``binary`` yalnız çıplak komut adı ya da tam olarak ``detected_paths`` (algılamanın döndürdüğü
    yollar) içindeki bir yol olabilir; başka mutlak yol reddedilir (``invalid_binary``)."""
    if body.kind == "local":
        driver: DriverName = "openai_compatible_http"
        if body.driver not in (None, driver):
            raise ProviderConfigError("invalid_provider", "local providers use the HTTP driver")
        if not body.base_url or not is_loopback_url(body.base_url):
            raise ProviderConfigError(
                "invalid_provider", "base_url must be an http(s) loopback address (127.0.0.1)"
            )
        if body.binary is not None:
            raise ProviderConfigError("invalid_provider", "local providers have no binary")
        models = dict(body.models or {})
        if not models:
            raise ProviderConfigError("invalid_provider", "select at least one model")
        data: dict[str, Any] = {"driver": driver, "base_url": body.base_url, "models": models}
    else:
        spec = next((s for s in CLI_SPECS if s.driver == body.driver), None)
        if spec is None:
            raise ProviderConfigError(
                "invalid_provider",
                "driver must be one of " + ", ".join(s.driver for s in CLI_SPECS),
            )
        if body.base_url is not None:
            raise ProviderConfigError("invalid_provider", "CLI providers have no base_url")
        data = {
            "driver": spec.driver,
            "models": dict(body.models or spec.suggested_models),
        }
        if body.binary:
            if not _BARE_BINARY_RE.fullmatch(body.binary) and body.binary not in detected_paths:
                raise ProviderConfigError(
                    "invalid_binary",
                    "binary must be a bare command name or a path found by detection",
                )
            data["binary"] = body.binary
        if spec.parser_mode is not None:
            data["parser_mode"] = spec.parser_mode
    data.update(thinking=body.thinking, max_tokens=body.max_tokens)
    try:
        return ProviderConfig.model_validate(data)
    except ValueError as exc:  # pydantic ValidationError ValueError alt sınıfıdır
        raise ProviderConfigError("invalid_provider", _clip_error(exc)) from None


def _clip_error(exc: Exception) -> str:
    text = str(exc)
    return text.splitlines()[-1][:300] if "\n" in text else text[:300]


def expand_models(body: ProviderUpsert) -> ProviderUpsert:
    """``model_ids`` (yalnız kimlikler) → ``models`` takma ad sözlüğü."""
    if not body.model_ids:
        return body
    taken: set[str] = set(body.models or {})
    models = dict(body.models or {})
    for mid in body.model_ids:
        alias = model_alias(mid, taken)
        taken.add(alias)
        models[alias] = mid
    return body.model_copy(update={"models": models})


def to_view(name: str, cfg: ProviderConfig, source: str, *, removable: bool) -> ConfiguredProvider:
    return ConfiguredProvider(
        name=name,
        driver=cfg.driver,
        kind="local" if cfg.driver == "openai_compatible_http" else "cli",
        source="overlay" if source == "overlay" else "config",
        binary=cfg.binary,
        base_url=cfg.base_url,
        thinking=cfg.thinking,
        max_tokens=cfg.max_tokens,
        models=dict(cfg.models),
        removable=removable,
    )


def overlay_digest(overlay_path: Path) -> str:
    """Geçerli katman girdilerinin özeti (girdi yoksa ``""``); yeniden başlatma gerekliliği için."""
    providers = load_overlay(overlay_path).providers
    if not providers:
        return ""
    canon = json.dumps(
        {n: c.model_dump(mode="json") for n, c in sorted(providers.items())}, sort_keys=True
    )
    return hashlib.sha256(canon.encode()).hexdigest()


def save_overlay_provider(overlay_path: Path, name: str, cfg: ProviderConfig) -> None:
    current = load_overlay(overlay_path)
    current.providers[name] = cfg
    write_overlay(overlay_path, current.providers)


def remove_overlay_provider(overlay_path: Path, name: str) -> bool:
    current: OverlayLoad = load_overlay(overlay_path)
    if name not in current.providers:
        return False
    del current.providers[name]
    write_overlay(overlay_path, current.providers)
    return True


async def detected_binary_paths(probe: Probe) -> set[str]:
    """Algılamanın bulduğu CLI yolları (``binary`` için izin verilen mutlak yollar)."""
    found = [await probe.find(s.binary) for s in CLI_SPECS]
    return {f for f in found if f}
