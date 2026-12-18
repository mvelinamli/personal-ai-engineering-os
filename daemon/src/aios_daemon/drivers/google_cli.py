"""Google Gemini CLI sürücüsü (ADR-006 D1, D2, D4).

argv = [biçimlenmiş şablon[0] (ikili), *google_enforced_args(eklentiler, mcp),
*biçimlenmiş şablon[1:]]; istem ve sistem istemi yalnız stdin'den gider. Çıktı biçimi
``parser_mode`` ile seçilir (stream_json | json | text).

DOĞRULANMADI: gemini (0.73.0) olay/alan şekilleri, hata metinleri, çıkış kodları (41/42/53) ve
sessiz model düşürme canlı doğrulanmadı (ADR-006 "Riskler"; G'deki ``AIOS_LIVE=1`` smoke testinde
sabitlenir). Ayrıştırıcılar bilinmeyen olay türlerini/alanları ve JSON olmayan satırları atlar.

Yalıtım (ADR-006 D1 "Çalışma alanı yalıtımı", K9 revize; gemini 0.73.0 paket kodundan doğrulandı).
Kullanıcının kendi ``~/.gemini`` ayarları/notları yüklenir; eklentiler ve MCP sunucuları yalnız
yapılandırmada adı yazılanlarla açılır (``-e`` / ``--allowed-mcp-server-names``). Repo içi yalıtım:
``--skip-trust`` çalışma alanını güvenilir yapar; güvenilir alanda gemini ``<cwd>/.gemini/
settings.json``'ı (``tools.discoveryCommand``, ``hooks``, ``mcpServers``, ``general.plan``) ve
cwd'den köke ``.env`` dosyalarını yükler. ``GEMINI_CLI_SYSTEM_SETTINGS_PATH`` ile daemon'a ait bir
system ayar dosyası kullanılamaz: gemini dosyanın ve tüm üst dizinlerinin root'a ait olmasını
ister, değilse dosyayı atlar. Bu yüzden sürücü (1) bu dosyalardan biri çalışma dizininde ya da
ev dizinine kadar üst dizinlerinde varsa gemini'yi HİÇ başlatmaz (``workspace_hazards``), (2)
K1'i ya da repo yalıtımını delen ortam değişkenlerini kaldırır (kişisel tercihler korunur) ve
güvenlik değişkenlerini en son kendisi koyar (``self.env`` ezemez).
"""

import asyncio
import contextlib
import json
import os
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from aios_daemon.contracts.config import (
    GOOGLE_DEFAULT_COMMAND_TEMPLATE,
    GOOGLE_MODEL_ID_RE,
    ParserMode,
    command_template_errors,
    gemini_name_errors,
    google_enforced_args,
)
from aios_daemon.contracts.drivers import (
    AdapterCapabilities,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
    QuotaScope,
)
from aios_daemon.drivers.base import (
    EventCallback,
    ProviderAdapter,
    apply_schema_check,
    extract_json,
)
from aios_daemon.osutil import proc

OUTPUT_FORMATS: dict[ParserMode, str] = {
    "stream_json": "stream-json",
    "json": "json",
    "text": "text",
}

# DOĞRULANMADI: dosya yazan gemini araç adları → NormalizedEvent(file_change).
_FILE_TOOLS = frozenset({"write_file", "replace", "edit", "smart_edit", "write_todos_file"})

# --- yalıtım (ADR-006 D1, K9) --------------------------------------------------------------------
# Güvenilir çalışma alanında gemini'nin cwd'den (ve .env için üst dizinlerden) yüklediği adlar
# (0.73.0: Storage.getGeminiDir → <cwd>/.gemini; Storage.getAgentsDir → <cwd>/.agents (skills/
# güvenilir alanda yüklenir); findEnvFile cwd'den köke .env ve .gemini/.env arar; FileDiscovery
# <proje>/.geminiignore'u okuma araçlarına (read_file/glob/grep) uygular). Herhangi biri varsa
# çağrı reddedilir; ``.gemini``/``.agents`` tümüyle sayılır: alt kümeyi seçmek yeni sürümlerde eksik
# kalır. ``.geminiignore``: incelenen dal kendi dosyalarını denetçinin okuma araçlarından
# gizleyebilir (denetimden kaçma) → ret, havuz yedeğe geçer (ADR-006 D1).
WORKSPACE_HAZARD_NAMES: tuple[str, ...] = (".gemini", ".agents", ".env", ".geminiignore")
# health_check (``gemini --version``) çalışma dizini: gemini sürüm çıktısından önce cwd'den
# .env/ayar okur; daemon cwd'si ya da ev dizini yerine sabit, root'a ait dizin (ADR-006 D1).
HEALTH_CHECK_CWD = Path("/")
# Kullanıcı/login ortamından (ve self.env'den) HER ZAMAN kaldırılan değişkenler (ADR-006 D1 ortam
# tablosu, K9 revize): yalnız K1'i (Gemini yalnız okur) ya da repo yalıtımını delenler. Kişisel
# tercihler (telemetri, kimlik, GEMINI_MODEL, NODE_OPTIONS …) korunur; GEMINI_CLI_HOME yalnız mutlak
# yolsa korunur (``GEMINI_PATH_ENV``).
GEMINI_STRIPPED_ENV: frozenset[str] = frozenset(
    {
        # ayar/güven çözümlemesi
        "GEMINI_CLI_SYSTEM_SETTINGS_PATH",  # en yüksek öncelikli kapsam: plan/hook ayarını ezer
        "GEMINI_CLI_SYSTEM_DEFAULTS_PATH",  # ayar katmanı ekler
        "GEMINI_CLI_TRUSTED_FOLDERS_PATH",  # güven kararını başka dosyadan okur
        "GEMINI_RESTRICTED_MODE",  # alanı güvenilmez yapar → başsızda çıkış 55
        "GEMINI_CLI_INTEGRATION_TEST",  # klasör güvenini ve güvenlik denetimlerini kapatır
        # IDE köprüsü: başka bir çalışma alanını okuma kapsamına ekler / komut başlatır
        "GEMINI_CLI_IDE_WORKSPACE_PATH",
        "GEMINI_CLI_IDE_SERVER_PORT",
        "GEMINI_CLI_IDE_PID",
        "GEMINI_CLI_IDE_AUTH_TOKEN",
        "GEMINI_CLI_IDE_SERVER_STDIO_COMMAND",
        "GEMINI_CLI_IDE_SERVER_STDIO_ARGS",
        # sandbox: gemini'yi konteyner/seatbelt içinde yeniden başlatır (bağlama/bayrak/komut)
        "GEMINI_SANDBOX",
        "GEMINI_SANDBOX_IMAGE",
        "GEMINI_SANDBOX_PROXY_COMMAND",
        "SANDBOX",
        "SANDBOX_ENV",
        "SANDBOX_FLAGS",
        "SANDBOX_MOUNTS",
        "SANDBOX_PORTS",
        "SANDBOX_SET_UID_GID",
        "SEATBELT_PROFILE",
        # iç yeniden başlatma durumu (üst gemini sürecinin çocuğa bıraktığı değişkenler)
        "GEMINI_CLI_AUTH_OVERRIDE",
        "GEMINI_CLI_WORKTREE_HANDLED",
        "GEMINI_CLI_NO_RELAUNCH",
    }
)
# Kişisel tercih olarak KORUNAN yol değişkenleri; ancak gemini göreli yolu cwd'ye (worktree) göre
# çözdüğünden göreli değer repo dosyasını sistem istemi olarak okur ya da worktree'ye yazar (K1,
# repo yalıtımı) → yalnız mutlak yol korunur, göreli değer kaldırılır. ``GEMINI_SYSTEM_MD`` /
# ``GEMINI_WRITE_SYSTEM_MD``: '~/' gemini'de genişletilir; '0'/'false' (kapalı) korunur, '1'/'true'
# anahtarı varsayılan ``<cwd>/.gemini/system.md`` yolunu kullandığından kaldırılır.
# ``GEMINI_CLI_HOME``: göreli değer cwd'ye göre çözülür →
# ``<worktree>/<değer>/.gemini/settings.json`` kullanıcı ayarı sayılırdı (repo dosyası
# ayar/hook/izin olur: K1 ve repo yalıtımı delinir).
GEMINI_PATH_ENV: frozenset[str] = frozenset(
    {
        "GEMINI_CLI_HOME",
        "GEMINI_SYSTEM_MD",
        "GEMINI_WRITE_SYSTEM_MD",
        "GEMINI_DEBUG_LOG_FILE",
        "GEMINI_CONTEXT_TRACE_DIR",
        "GEMINI_CLI_ACTIVITY_LOG_TARGET",
    }
)
_SYSTEM_MD_ENV = frozenset({"GEMINI_SYSTEM_MD", "GEMINI_WRITE_SYSTEM_MD"})


def keep_path_env(key: str, value: str) -> bool:
    """``GEMINI_PATH_ENV`` değeri korunur mu (saf)? Yalnız cwd'den bağımsız değerler.

    ``GEMINI_SYSTEM_MD``/``GEMINI_WRITE_SYSTEM_MD`` dışındaki değişkenlerde gemini'ye giden HAM
    değer ``/`` ile başlamalıdır (``" /x"`` gibi boşluklu değer göreli yol olarak çözülürdü).
    """
    if key not in _SYSTEM_MD_ENV:
        return value.startswith("/")
    v = value.strip()
    if not v:
        return False
    if v.lower() in ("0", "false"):
        return True
    if v.lower() in ("1", "true"):
        return False
    return v == "~" or v.startswith("~/") or v.startswith("/")


# Sürücünün EN SON koyduğu değişkenler (os.environ ve self.env bunları ezemez).
# GEMINI_CLI_TRUST_WORKSPACE=true, --skip-trust ile aynıdır; "false" (self.env'den) başsız
# modda çıkış 55 verirdi.
GEMINI_FORCED_ENV: dict[str, str] = {"NO_COLOR": "1", "GEMINI_CLI_TRUST_WORKSPACE": "true"}

# Delik 1 (ADR-006 "Riskler"): kip belirtmeyen kullanıcı izinleri plan kipindeki reddi ezer.
_USER_PERMISSIVE_WARNING = (
    "Gemini: the user configuration has permissions that could override plan mode ({found}); "
    "write/shell tools may run without approval (ADR-006 Risks, Hole 1)"
)


def _strip_jsonc(text: str) -> str:
    """``//`` ve ``/* */`` yorumlarını dize dışında atar (gemini settings.json JSONC'dir)."""
    out: list[str] = []
    i, n, in_str = 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


# Kullanıcı ayar dosyası okuma tavanı (Delik 1 uyarısı yalnız bilgi amaçlıdır).
USER_SETTINGS_MAX_BYTES = 1024 * 1024
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _read_regular_file(path: Path, limit: int) -> str | None:
    """Düzenli dosyayı (sembolik bağ hedefi dahil) en çok ``limit`` bayt okur; FIFO/aygıt/dizin,
    tavanı aşan ya da okunamayan dosya ⇒ ``None``.

    ``O_NONBLOCK`` ile açılıp AÇILAN tanımlayıcı ``fstat`` ile denetlenir (``context/slicer.
    read_text_file`` deseni): ``stat`` → ``open`` arasında dosyanın FIFO ile değiştirilmesi
    (TOCTOU) ``open``'ı bloklayamaz, ``S_ISREG`` denetimi okunan nesnenin kendisine uygulanır."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                return None
            data = fh.read(limit + 1)
        if len(data) > limit:
            return None
        return data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _parse_settings(text: str) -> Any:
    """JSONC: yorumlar atılır; çözümlenemezse sondaki virgüller (``,}`` / ``,]``) temizlenip bir
    kez daha denenir (ucuz tolerans; dize içindeki ``,}`` nadirdir, yalnız ikinci denemede)."""
    stripped = _strip_jsonc(text)
    try:
        return json.loads(stripped)
    except ValueError:
        return json.loads(_TRAILING_COMMA_RE.sub(r"\1", stripped))


def _has_policy_toml(policies: Path) -> bool:
    try:
        if not stat.S_ISDIR(policies.stat().st_mode):
            return False
        for p in policies.iterdir():
            if p.suffix != ".toml":
                continue
            with contextlib.suppress(OSError):
                if stat.S_ISREG(p.stat().st_mode):
                    return True
    except OSError:
        return False
    return False


def user_permissive_config(gemini_dir: Path) -> list[str]:
    """Kullanıcının plan reddini ezebilecek ayarlarının VARLIĞI (I/O: okuma; ADR-006 Delik 1).

    ``settings.json``'da boş olmayan ``tools.allowed`` / ``policyPaths`` anahtarı ve
    ``policies/*.toml`` düzenli dosyası. Yalnız sabit etiketler döner; dosya içeriği
    döndürülmez/loglanmaz. Düzenli olmayan (FIFO/aygıt, hedefi düzenli olmayan sembolik bağ),
    ``USER_SETTINGS_MAX_BYTES``'ı aşan, okunamayan ya da çözümlenemeyen dosya sessizce atlanır;
    beklenmeyen hiçbir hata dışarı sızmaz (uyarı yalnız bilgi amaçlıdır, çağrıyı düşürmez).
    """
    found: list[str] = []
    try:
        raw: Any = None
        text = _read_regular_file(gemini_dir / "settings.json", USER_SETTINGS_MAX_BYTES)
        if text is not None:
            with contextlib.suppress(ValueError, RecursionError):
                raw = _parse_settings(text)
        settings = _as_dict(raw)
        if _as_dict(settings.get("tools")).get("allowed"):
            found.append("settings.json tools.allowed")
        if settings.get("policyPaths"):
            found.append("settings.json policyPaths")
        if _has_policy_toml(gemini_dir / "policies"):
            found.append("policies/*.toml")
    except Exception:  # uyarı mantığı invoke'u asla düşürmez
        return found
    return found


# --- D4 hata sınıflandırma tablosu (DOĞRULANMADI; sıra önemlidir) ------------------------------
# Kota sinyali (tür ne olursa olsun). Çıplak "limit reached" yok: gemini'nin "Execution limit
# reached" ve OTel "eventCountLimit reached" metinleri kota değildir.
_QUOTA_RE = re.compile(
    r"\b429\b|RESOURCE_EXHAUSTED|quota|rate[\s_-]?limit|too many requests|usage limit",
    re.IGNORECASE,
)
# Kısa vadeli hız sınırı (RPM/TPM) → rate.
_RATE_RE = re.compile(
    r"per[\s_-]?minute|\bRPM\b|\bTPM\b|rateLimitExceeded",
    re.IGNORECASE,
)
# Günlük / abonelik penceresi → window.
_WINDOW_RE = re.compile(r"per[\s_-]?day|daily|usage limit|\bRPD\b", re.IGNORECASE)
# Dar ifadeler: çıplak "login"/"authentication" (ör. "login.py", "authentication middleware")
# kimlik hatası sayılmaz.
_AUTH_RE = re.compile(
    r"FatalAuthenticationError|GEMINI_API_KEY|set an auth method|not logged in"
    r"|please (?:re-?)?(?:log ?in|authenticate)|log ?in again|login required"
    r"|failed to authenticate|authentication (?:failed|required|consent|timed out)"
    r"|\b401\b|UNAUTHENTICATED|unauthori[sz]ed|invalid api key|api key not valid"
    r"|OAuth (?:error|state mismatch|callback not received)",
    re.IGNORECASE,
)
_FORBIDDEN_RE = re.compile(r"\b403\b|PERMISSION_DENIED", re.IGNORECASE)
# "retryDelay": "23s" / retryDelay: 23.5s / kaçışlı \"retryDelay\":\"23s\" / "Please retry in
# 23.4s" / "retry in 500ms".
_RETRY_RE = re.compile(
    r"retry[_ ]?delay\W{0,8}(\d+(?:\.\d+)?)\s*(ms|s)?\b|retry in\s+(\d+(?:\.\d+)?)\s*(ms|s)?\b",
    re.IGNORECASE,
)
# Aşırı büyük retryDelay (timedelta OverflowError → kota sinyali kaybı) bu tavana kırpılır.
RETRY_DELAY_MAX_SEC = 7 * 86400
# DOĞRULANMADI: gemini FatalAuthenticationError çıkış kodu. Metin sinyali yoksa yedek olarak.
_AUTH_EXIT_CODES = frozenset({41})
_DETAIL_MAX = 2000


def _as_dict(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _first_int(obj: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        v = _opt_int(obj.get(key))
        if v is not None:
            return v
    return None


def _clip(value: Any, limit: int = 200) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…"


def _norm_model(model: str) -> str:
    return model.removeprefix("models/")


# --- komut ---------------------------------------------------------------------------------------


def build_command(
    binary: str,
    model: str,
    parser_mode: ParserMode,
    template: Sequence[str] | None = None,
    *,
    extensions: Sequence[str] = (),
    mcp_servers: Sequence[str] = (),
) -> list[str]:
    """Şablonu biçimler ve güvenlik argümanlarını ikiliden hemen sonra ekler (saf).

    Şablonun ``command_template_errors`` ile, adların ``gemini_name_errors`` ile geçerli olduğu
    varsayılır (yalnız ``{binary}``, ``{model}``, ``{output_format}`` yuva değerleri; istem
    metninde ``{{``/``}}`` düz parantez).
    """
    tpl = list(template) if template is not None else list(GOOGLE_DEFAULT_COMMAND_TEMPLATE)
    values = {"binary": binary, "model": model, "output_format": OUTPUT_FORMATS[parser_mode]}
    formatted = [part.format(**values) for part in tpl]
    return [formatted[0], *google_enforced_args(extensions, mcp_servers), *formatted[1:]]


# --- D4 sınıflandırma ----------------------------------------------------------------------------


def classify_error(text: str, exit_code: int | None = None) -> tuple[ErrorKind, QuotaScope | None]:
    """Hata metnini (hata nesnesi + stderr) ve çıkış kodunu D4 tablosuna göre sınıflandırır.

    Sinyal yoksa ``("crash", None)``. Saf fonksiyon.
    """
    if _QUOTA_RE.search(text):
        # Günlük/pencere sinyali öncelikli: hem PerDay hem PerMinute geçiyorsa uzun bekleme
        # güvenli taraftır (kısa geri çekilme günlük kotada boşa deneme fırtınası yapar).
        if _WINDOW_RE.search(text):
            return "quota_limit", "window"
        if _RATE_RE.search(text):
            return "quota_limit", "rate"
        return "quota_limit", None
    if _AUTH_RE.search(text) or _FORBIDDEN_RE.search(text):
        return "auth_error", None
    if exit_code in _AUTH_EXIT_CODES:
        return "auth_error", None
    return "crash", None


def retry_delay_seconds(text: str) -> float | None:
    """``retryDelay``/"retry in N s" ifadesinden saniye (saf); yoksa None.

    Sonuç ``RETRY_DELAY_MAX_SEC`` (7 gün) ile sınırlanır."""
    m = _RETRY_RE.search(text)
    if m is None:
        return None
    number = m.group(1) or m.group(3)
    unit = (m.group(2) or m.group(4) or "s").lower()
    try:
        seconds = float(number)
    except ValueError:
        return None
    seconds = seconds / 1000.0 if unit == "ms" else seconds
    return min(seconds, float(RETRY_DELAY_MAX_SEC))


def workspace_hazards(workdir: Path, home: Path | None = None) -> list[Path]:
    """Gemini'nin güvenilir alanda yükleyeceği ``WORKSPACE_HAZARD_NAMES`` girdileri (I/O: lstat).

    ``workdir``'den başlayıp üst dizinlere çıkar; ev dizinine (kullanıcının kendi ``~/.gemini``
    ve ``~/.env``'i) varınca durur, ev dizini dışındaysa köke kadar bakar. Kırık sembolik bağ da
    sayılır (``os.path.lexists``).
    """
    stop = (home or Path.home()).resolve()
    found: list[Path] = []
    current = workdir.resolve()
    while current != stop:
        found.extend(
            current / name for name in WORKSPACE_HAZARD_NAMES if os.path.lexists(current / name)
        )
        if current.parent == current:
            break
        current = current.parent
    return found


def _error_text(err: Any) -> str:
    """``error{type, message, code}`` nesnesini (ya da düz metni) arama metnine çevirir."""
    if isinstance(err, dict):
        e = cast("dict[str, Any]", err)
        parts = [e.get("type"), e.get("status"), e.get("code"), e.get("message"), e.get("details")]
        return " ".join(
            json.dumps(p, ensure_ascii=False) if isinstance(p, dict | list) else str(p)
            for p in parts
            if p not in (None, "")
        )
    return "" if err is None else str(err)


# --- ayrıştırıcılar (D2) -------------------------------------------------------------------------


@dataclass
class Usage:
    tokens_in: int | None = None
    tokens_out: int | None = None
    cached: int | None = None
    model: str | None = None  # istatistiklerden okunan gerçek model (varsa)


def _usage_from_models(models: dict[str, Any], requested: str) -> Usage:
    """``stats.models{<id>{tokens{prompt, candidates, cached, thoughts}}}`` → toplam kullanım.

    Birden çok model (ör. CLI'nin iç yönlendirme modeli) varsa token'lar toplanır; gerçek model,
    istenen model listede varsa odur, yoksa en çok token harcayan modeldir.
    """
    tin = tout = cached = None
    best: tuple[int, str] | None = None
    names: list[str] = []
    for name, entry in models.items():
        tokens = _as_dict(_as_dict(entry).get("tokens"))
        if not tokens:
            continue
        names.append(name)
        prompt = _opt_int(tokens.get("prompt"))
        cand = _opt_int(tokens.get("candidates"))
        thoughts = _opt_int(tokens.get("thoughts"))
        cache = _opt_int(tokens.get("cached"))
        if prompt is not None:
            tin = (tin or 0) + prompt
        if cand is not None or thoughts is not None:
            tout = (tout or 0) + (cand or 0) + (thoughts or 0)
        if cache is not None:
            cached = (cached or 0) + cache
        total = _opt_int(tokens.get("total")) or (prompt or 0) + (cand or 0) + (thoughts or 0)
        if best is None or total > best[0]:
            best = (total, name)
    model: str | None = None
    if requested and any(_norm_model(n) == _norm_model(requested) for n in names):
        model = requested
    elif best is not None:
        model = best[1]
    return Usage(tin, tout, cached, model)


def usage_from_stats(stats: Any, requested: str) -> Usage:
    """Akış ``result.stats`` (düz alanlar) ya da JSON ``stats.models`` biçiminden kullanım."""
    s = _as_dict(stats)
    if not s:
        return Usage()
    flat = Usage(
        tokens_in=_first_int(s, "input_tokens", "input", "prompt_tokens"),
        tokens_out=_first_int(s, "output_tokens", "output", "candidates_tokens"),
        cached=_first_int(s, "cached", "cached_tokens", "cached_input_tokens"),
        model=str(s["model"]) if isinstance(s.get("model"), str) and s.get("model") else None,
    )
    models = _as_dict(s.get("models"))
    if not models:
        return flat
    nested = _usage_from_models(models, requested)
    return Usage(
        tokens_in=flat.tokens_in if flat.tokens_in is not None else nested.tokens_in,
        tokens_out=flat.tokens_out if flat.tokens_out is not None else nested.tokens_out,
        cached=flat.cached if flat.cached is not None else nested.cached,
        model=flat.model or nested.model,
    )


def downgrade_warning(requested: str, actual: str) -> NormalizedEvent:
    return NormalizedEvent(
        kind="warning",
        summary=f"model downgraded: {requested} → {actual}",
        raw_meta={"requested_model": requested, "actual_model": actual},
    )


@dataclass
class StreamState:
    """``stream-json`` (JSONL) akışının biriken durumu. Bozuk/bilinmeyen satır atlanır."""

    requested_model: str = ""
    model: str | None = None  # init/stats'tan gerçek model
    result: dict[str, Any] | None = None
    # Asistan metin parçaları: art arda gelen delta parçaları tek parçada birleşir; araç çağrısı
    # ya da tam (delta olmayan) mesaj yeni parça başlatır.
    segments: list[str] = field(default_factory=list[str])
    errors: list[str] = field(default_factory=list[str])
    downgrade_reported: bool = False
    delta_open: bool = False
    stream_text: bool = False
    _offset: int = 0

    @property
    def text(self) -> str:
        return "\n".join(self.segments)

    def feed(self, line: str) -> list[NormalizedEvent]:
        text = line.strip()
        if not text.startswith("{"):
            return []
        try:
            raw: Any = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(raw, dict):
            return []
        obj = cast("dict[str, Any]", raw)
        etype = obj.get("type")
        if etype == "init":
            model = obj.get("model")
            return self._set_model(model) if isinstance(model, str) and model else []
        if etype == "message":
            return self._message(obj)
        if etype == "tool_use":
            return [*self._flush_delta(), self._tool_use(obj)]
        if etype == "error":
            msg = _error_text(obj.get("message") or obj.get("error") or "error")
            self.errors.append(msg)
            return [NormalizedEvent(kind="warning", summary=_clip(msg), raw_meta=obj)]
        if etype == "result":
            self.result = obj
            stats_model = usage_from_stats(obj.get("stats"), self.requested_model).model
            new = self._flush_delta()
            if stats_model:
                new += self._set_model(stats_model)
            return new
        return []  # tool_result ve bilinmeyen türler: ilerleme olayı yok

    def _set_model(self, model: str) -> list[NormalizedEvent]:
        self.model = model
        if (
            self.requested_model
            and not self.downgrade_reported
            and _norm_model(model) != _norm_model(self.requested_model)
        ):
            self.downgrade_reported = True
            return [downgrade_warning(self.requested_model, model)]
        return []

    def _message(self, obj: dict[str, Any]) -> list[NormalizedEvent]:
        if obj.get("role") != "assistant":
            return []
        content = obj.get("content")
        if not isinstance(content, str):
            return []
        if obj.get("delta") is True:
            if self.delta_open:
                self.segments[-1] += content
            else:
                self.segments.append(content)
                self.delta_open = True
            return self._delta(content)
        new = self._flush_delta()
        self.segments.append(content)
        # Delta'sız tam mesaj: stream_text iken tek delta (degrade, ADR-008 D10).
        return [
            *new,
            *self._delta(content),
            NormalizedEvent(kind="message", summary=_clip(content)),
        ]

    def _delta(self, chunk: str) -> list[NormalizedEvent]:
        if not self.stream_text or not chunk:
            return []
        ev = NormalizedEvent(kind="message_delta", summary=chunk, raw_meta={"offset": self._offset})
        self._offset += len(chunk)
        return [ev]

    def _flush_delta(self) -> list[NormalizedEvent]:
        """Biriken delta parçasını tek bir ``message`` olayı olarak yayınlar."""
        if not self.delta_open:
            return []
        self.delta_open = False
        return [NormalizedEvent(kind="message", summary=_clip(self.segments[-1]))]

    def _tool_use(self, obj: dict[str, Any]) -> NormalizedEvent:
        name = str(obj.get("tool_name") or obj.get("name") or "")
        params = _as_dict(obj.get("parameters") or obj.get("args") or obj.get("input"))
        target = params.get("file_path") or params.get("path") or params.get("pattern") or ""
        return NormalizedEvent(
            kind="file_change" if name in _FILE_TOOLS else "tool_call",
            summary=f"{name} {target}".strip(),
            raw_meta={"tool": name, "input": params},
        )


def parse_stream(
    lines: Sequence[str], requested_model: str = "", *, stream_text: bool = False
) -> tuple[StreamState, list[NormalizedEvent]]:
    """Saf yardımcı: tüm satırları işler (testler ve toplu ayrıştırma için)."""
    state = StreamState(requested_model=requested_model, stream_text=stream_text)
    events: list[NormalizedEvent] = []
    for line in lines:
        events.extend(state.feed(line))
    return state, events


def parse_json(text: str) -> dict[str, Any] | None:
    """``json`` kipi stdout'u: önce tüm metin, olmazsa son ``{`` ile başlayan satırdan sona kadar,
    olmazsa ``extract_json`` (saf)."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        whole: Any = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        whole = None
    if isinstance(whole, dict):
        return cast("dict[str, Any]", whole)
    lines = stripped.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("{"):
            try:
                tail: Any = json.loads("\n".join(lines[i:]))
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(tail, dict):
                return cast("dict[str, Any]", tail)
    return extract_json(stripped)


def parse_text(text: str) -> str:
    return text.strip()


# --- sürücü --------------------------------------------------------------------------------------


class GoogleCliAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        *,
        binary: str = "gemini",
        models: dict[str, str] | None = None,
        env: Mapping[str, str] | None = None,
        command_template: Sequence[str] | None = None,
        parser_mode: ParserMode = "stream_json",
        gemini_extensions: Sequence[str] = (),
        gemini_mcp_servers: Sequence[str] = (),
        now: Callable[[], datetime] | None = None,
        home: Path | None = None,
    ) -> None:
        errors: list[str] = []
        if command_template is not None:
            errors += command_template_errors(list(command_template), parser_mode)
        errors += gemini_name_errors("gemini_extensions", gemini_extensions, case_insensitive=True)
        errors += gemini_name_errors(
            "gemini_mcp_servers", gemini_mcp_servers, case_insensitive=False
        )
        if errors:
            raise ValueError(f"provider '{name}': " + "; ".join(errors))
        self.name = name
        self.binary = binary
        self.models = dict(models or {})
        self.env = dict(env) if env is not None else None
        self.command_template = list(command_template) if command_template is not None else None
        self.parser_mode: ParserMode = parser_mode
        self.gemini_extensions = list(gemini_extensions)
        self.gemini_mcp_servers = list(gemini_mcp_servers)
        self._now = now or (lambda: datetime.now(UTC))
        self._home = home  # workspace_hazards durma noktası (None → Path.home(); testler için)
        self.capabilities = AdapterCapabilities(
            # K1 (a): plan kipi; kabuk aracının kapatılması canlı doğrulanmadı.
            can_edit_files=False,
            supports_readonly_sandbox=True,
            supports_json_schema=False,  # CLI'de yapılandırılmış çıktı bayrağı yok (D2)
            reports_exact_tokens=parser_mode != "text",
            model_family="google",
        )

    def _environ(self) -> dict[str, str]:
        """login ortamı + ``self.env``; ardından ``GEMINI_STRIPPED_ENV`` ve göreli
        ``GEMINI_PATH_ENV`` değerleri kaldırılır, ``GEMINI_FORCED_ENV`` en son konur (ADR-006
        D1)."""
        env = {**os.environ, **(self.env or {})}
        for key in GEMINI_STRIPPED_ENV:
            env.pop(key, None)
        for key in GEMINI_PATH_ENV:
            if key in env and not keep_path_env(key, env[key]):
                del env[key]
        env.update(GEMINI_FORCED_ENV)
        return env

    def _gemini_dir(self, env: Mapping[str, str]) -> Path:
        """Gemini'nin kullanıcı dizini: ``$GEMINI_CLI_HOME/.gemini`` ya da ``~/.gemini``
        (testlerde ``home``). ``GEMINI_CLI_HOME`` yalnız mutlak yolsa sayılır (``keep_path_env``;
        ``_environ`` göreli/boş değeri zaten kaldırır — gemini ile aynı kural)."""
        if self._home is not None:
            return self._home / ".gemini"
        cli_home = env.get("GEMINI_CLI_HOME")
        if cli_home is not None and keep_path_env("GEMINI_CLI_HOME", cli_home):
            return Path(cli_home) / ".gemini"
        return Path.home() / ".gemini"

    def permissive_config_warning(self) -> NormalizedEvent | None:
        """Delik 1 uyarısı (ADR-006 Riskler): kullanıcı izinleri plan reddini ezebiliyorsa."""
        found = user_permissive_config(self._gemini_dir(self._environ()))
        if not found:
            return None
        return NormalizedEvent(
            kind="warning",
            summary=_USER_PERMISSIVE_WARNING.format(found=", ".join(found)),
            raw_meta={"user_permissive_config": found},
        )

    def workspace_refusal(self, workdir: Path) -> str | None:
        """Yalıtım reddi (ADR-006 D1, D4): ``workspace_hazards`` boş değilse neden metni.

        Denetlenemeyen alan (OSError) da reddedilir. Havuz bu metni görünce adayı çağırmadan atlar.
        """
        try:
            hazards = workspace_hazards(workdir, self._home)
        except OSError as exc:
            return f"Gemini rejected: could not inspect the workspace: {exc}"
        if not hazards:
            return None
        listed = ", ".join(str(p) for p in hazards[:5])
        return (
            "Gemini rejected: the workspace contains files that gemini would load as a "
            "trusted folder "
            f"({listed}); under --skip-trust settings/hooks/.env/skills would run, or "
            ".geminiignore files would hide files from the read tools"
        )

    def _model_id(self, req: InvokeRequest) -> str:
        return self.models.get(req.model, req.model)

    async def health_check(self) -> bool:
        try:
            res = await proc.run(
                [self.binary, "--version"], HEALTH_CHECK_CWD, timeout=15.0, env=self._environ()
            )
        except OSError:
            return False
        return res.ok

    def _result(
        self,
        model: str,
        kind: ErrorKind,
        detail: str = "",
        *,
        exit_code: int | None = None,
        duration_ms: int = 0,
        raw: str = "",
        usage: Usage | None = None,
        scope: QuotaScope | None = None,
        resets_at: datetime | None = None,
    ) -> InvokeResult:
        u = usage or Usage()
        quota = kind == "quota_limit"
        return InvokeResult(
            provider=self.name,
            model=u.model or model,
            raw_output=raw,
            parsed_json=extract_json(raw) if kind == "none" and raw else None,
            exit_code=exit_code,
            duration_ms=duration_ms,
            tokens_in=u.tokens_in,
            tokens_out=u.tokens_out,
            cached_tokens=u.cached,
            error_kind=kind,
            error_detail=detail[:_DETAIL_MAX],
            quota_scope=scope if quota else None,
            quota_resets_at=resets_at if quota else None,
        )

    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult:
        model = self._model_id(req)
        if req.mode == "workspace_write":
            # K1 (a): devre açmaz (crash ∉ yedek türleri); havuz zaten can_edit=False adayı atlar.
            return self._result(
                model,
                "crash",
                "Gemini cannot be used in workspace_write mode: only --approval-mode plan "
                "(read_only/text_only) is supported; disabling the shell tool is not verified",
            )
        if not GOOGLE_MODEL_ID_RE.fullmatch(model):
            return self._result(model, "crash", f"invalid Gemini model id: '{model}'")
        if not req.workdir.is_dir():
            # Eksik cwd de FileNotFoundError verir; ikili yok (unavailable) sanılıp devre açılmasın.
            return self._result(model, "crash", f"working directory does not exist: {req.workdir}")
        refusal = self.workspace_refusal(req.workdir)
        if refusal is not None:
            # Savunma: havuz bu adayı zaten çağırmadan atlar (ProviderPool, ADR-006 D4); doğrudan
            # çağrıda gemini hiç başlatılmaz. crash devre açmaz.
            return self._result(model, "crash", refusal)
        try:
            return await self._invoke(req, model, on_event)
        except Exception as exc:  # sözleşme: invoke asla raise etmez
            return self._result(model, "crash", f"{type(exc).__name__}: {exc}")

    async def _invoke(
        self, req: InvokeRequest, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        cmd = build_command(
            self.binary,
            model,
            self.parser_mode,
            self.command_template,
            extensions=self.gemini_extensions,
            mcp_servers=self.gemini_mcp_servers,
        )
        if on_event is not None:
            warning: NormalizedEvent | None = None
            with contextlib.suppress(Exception):  # bilgi amaçlı uyarı çağrıyı düşürmez
                warning = await asyncio.to_thread(self.permissive_config_warning)
            if warning is not None:
                on_event(warning)
        prompt = f"{req.system_prompt}\n\n{req.prompt}" if req.system_prompt else req.prompt
        state = StreamState(requested_model=model, stream_text=req.stream_text)
        streaming = self.parser_mode == "stream_json"

        def on_line(line: str) -> None:
            if not streaming:
                return
            for ev in state.feed(line):
                if on_event is not None:
                    on_event(ev)

        try:
            res = await proc.run(
                cmd,
                req.workdir,
                timeout=float(req.timeout_sec),
                env=self._environ(),
                stdin=prompt.encode("utf-8"),
                on_stdout_line=on_line,
            )
        except (FileNotFoundError, PermissionError) as exc:
            return self._result(model, "unavailable", f"could not start gemini: {exc}")

        if res.timed_out:
            return self._result(
                model,
                "timeout",
                f"did not finish within {req.timeout_sec}s",
                duration_ms=res.duration_ms,
                usage=Usage(model=state.model),
            )
        if self.parser_mode == "stream_json":
            result = self._from_stream(res, model, state)
        elif self.parser_mode == "json":
            result = self._from_json(res, model, on_event)
        else:
            result = self._from_text(res, model)
        return apply_schema_check(result, req)

    def _failure(
        self,
        res: proc.ProcResult,
        model: str,
        error_text: str,
        *,
        raw: str = "",
        usage: Usage | None = None,
        warnings: Sequence[str] = (),
    ) -> InvokeResult:
        """Hata metni (hata nesnesi + stderr; yalnız arama için birleşir) → D4 sonucu.

        Akıştaki ara ``error`` olayları (``warnings``, ör. yeniden denenmiş bir 429) yalnız asıl
        hata + stderr sinyal vermezse aramaya katılır; asıl nedeni gölgelemesinler.
        """
        stderr = res.stderr.strip()
        search = f"{error_text}\n{stderr}".strip()
        kind, scope = classify_error(search, res.exit_code)
        if kind == "crash" and warnings:
            search = "\n".join([search, *warnings]).strip()
            kind, scope = classify_error(search, res.exit_code)
        resets_at: datetime | None = None
        if kind == "quota_limit":
            delay = retry_delay_seconds(search)
            if delay is not None:
                resets_at = self._now() + timedelta(seconds=delay)
        detail = error_text.strip() or stderr or f"exit code {res.exit_code}"
        return self._result(
            model,
            kind,
            detail,
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=raw,
            usage=usage,
            scope=scope,
            resets_at=resets_at,
        )

    def _from_stream(self, res: proc.ProcResult, model: str, state: StreamState) -> InvokeResult:
        result = state.result
        if result is None:
            if res.exit_code != 0:
                return self._failure(res, model, "", warnings=state.errors)
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "no result event",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                usage=Usage(model=state.model),
            )
        usage = usage_from_stats(result.get("stats"), model)
        usage.model = state.model or usage.model
        status = str(result.get("status") or "")
        err = result.get("error")
        if (status and status != "success") or err:
            text = _error_text(err) or f"result.status={status}"
            return self._failure(
                res, model, text, raw=state.text, usage=usage, warnings=state.errors
            )
        if res.exit_code != 0:
            return self._result(
                model,
                "crash",
                res.stderr.strip() or f"exit code {res.exit_code}",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                raw=state.text,
                usage=usage,
            )
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=state.text.strip(),
            usage=usage,
        )

    def _from_json(
        self, res: proc.ProcResult, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        obj = parse_json(res.stdout)
        if obj is None:
            if res.exit_code != 0:
                return self._failure(res, model, "")
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "no JSON output",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
            )
        usage = usage_from_stats(obj.get("stats"), model)
        if usage.model and _norm_model(usage.model) != _norm_model(model) and on_event is not None:
            on_event(downgrade_warning(model, usage.model))
        response = obj.get("response")
        raw = response if isinstance(response, str) else ""
        err = obj.get("error")
        if err:
            return self._failure(res, model, _error_text(err), raw=raw, usage=usage)
        if not isinstance(response, str):
            if res.exit_code != 0:
                return self._failure(res, model, "", usage=usage)
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "no response field",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                usage=usage,
            )
        if res.exit_code != 0:
            return self._result(
                model,
                "crash",
                res.stderr.strip() or f"exit code {res.exit_code}",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                raw=raw,
                usage=usage,
            )
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=raw.strip(),
            usage=usage,
        )

    def _from_text(self, res: proc.ProcResult, model: str) -> InvokeResult:
        if res.exit_code != 0:
            return self._failure(res, model, "")
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=parse_text(res.stdout),
        )


__all__ = [
    "GEMINI_FORCED_ENV",
    "GEMINI_PATH_ENV",
    "GEMINI_STRIPPED_ENV",
    "HEALTH_CHECK_CWD",
    "OUTPUT_FORMATS",
    "RETRY_DELAY_MAX_SEC",
    "USER_SETTINGS_MAX_BYTES",
    "WORKSPACE_HAZARD_NAMES",
    "GoogleCliAdapter",
    "StreamState",
    "Usage",
    "build_command",
    "classify_error",
    "keep_path_env",
    "parse_json",
    "parse_stream",
    "parse_text",
    "retry_delay_seconds",
    "usage_from_stats",
    "user_permissive_config",
    "workspace_hazards",
]
