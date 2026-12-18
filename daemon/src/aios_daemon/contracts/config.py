"""Üç katmanlı yapılandırma şemaları: config.yaml, routing_policy.yaml, project.yaml."""

import re
from collections.abc import Sequence
from string import Formatter
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from aios_daemon.contracts.blackboard import TaskCategory
from aios_daemon.contracts.control import VerificationPolicy

DriverName = Literal[
    "claude_code_cli",
    "openai_codex_cli",
    "openai_compatible_http",
    "google_gemini_cli",
    "google_antigravity_cli",  # ADR-011: Antigravity CLI (`agy`), Gemini CLI halefi
    "mock",
]

# Google sürücüsünün stdout biçimi (ADR-006 D2); {output_format} sırasıyla
# stream-json / json / text olur.
ParserMode = Literal["stream_json", "json", "text"]
# command_template yer tutucuları kapalı kümedir (ADR-006 D1). İstem asla argv'ye girmez
# (ps/günlükte görünürlük, ARG_MAX): her zaman stdin'den gider. Onay kipi yer tutucu değildir:
# güvenlik bayraklarını sürücü kendisi ekler (google_enforced_args).
COMMAND_TEMPLATE_PLACEHOLDERS: frozenset[str] = frozenset({"binary", "model", "output_format"})
# Yalnız bu sürücüler command_template / parser_mode / gemini_* alanlarını okur.
TEMPLATED_DRIVERS: frozenset[str] = frozenset({"google_gemini_cli", "google_antigravity_cli"})
_TEMPLATED_FIELDS: tuple[str, ...] = (
    "command_template",
    "parser_mode",
    "gemini_extensions",
    "gemini_mcp_servers",
)
# Yalnız google_gemini_cli (gemini'ye özgü eklenti/MCP bayrakları; agy için anlamsız, ADR-011 D2).
_GEMINI_ONLY_FIELDS: tuple[str, ...] = ("gemini_extensions", "gemini_mcp_servers")

# Sürücünün şablondan bağımsız olarak HER çağrıda argv[1:]'e (ikiliden hemen sonra, şablonun geri
# kalanından önce) eklediği sabit güvenlik argümanları (ADR-006 D1, K1 yalnız okuma). Eklenti ve
# MCP argümanları ``google_enforced_args`` ile bunlara eklenir (K9 revize).
GOOGLE_BASE_ENFORCED_ARGS: tuple[str, ...] = ("--approval-mode", "plan", "--skip-trust")
# K9 (revize, kullanıcı onayı 2026-12-14): eklentiler ve MCP sunucuları varsayılan kapalı; yalnız
# yapılandırmada adı yazılanlar açılır. gemini 0.73.0: ``-e none`` tek öğe iken tüm eklentileri
# kapatır (ExtensionEnablementManager.isEnabled); ``--allowed-mcp-server-names`` verildiğinde
# yalnız listedeki adlar başlar (isBlockedBySettings), var olmayan tek ad → hiçbiri.
GEMINI_EXTENSIONS_NONE = "none"
GEMINI_MCP_NONE = "__aios_none__"
# Eklenti/MCP adı: '-' ile başlamaz (argv'de bayrak sanılmasın), virgül yok (gemini virgülle böler),
# boşluk/kontrol karakteri yok. 'none' ve '__aios_none__' ayrılmıştır (büyük/küçük harf duyarsız).
GEMINI_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_GEMINI_RESERVED_NAMES: frozenset[str] = frozenset({GEMINI_EXTENSIONS_NONE, GEMINI_MCP_NONE})


def google_enforced_args(
    extensions: Sequence[str] = (), mcp_servers: Sequence[str] = ()
) -> tuple[str, ...]:
    """Sürücünün her çağrıda ikiliden hemen sonra eklediği argümanlar (saf; ADR-006 D1, K9).

    Adların ``gemini_name_errors`` ile geçerli olduğu varsayılır. Her ad ayrı bir bayrak + değer
    çiftidir (yargs ``type: array, nargs: 1``: yinelenen bayrak birikir).
    """
    ext = list(extensions) or [GEMINI_EXTENSIONS_NONE]
    mcp = list(mcp_servers) or [GEMINI_MCP_NONE]
    return (
        *GOOGLE_BASE_ENFORCED_ARGS,
        *(arg for name in ext for arg in ("-e", name)),
        *(arg for name in mcp for arg in ("--allowed-mcp-server-names", name)),
    )


def gemini_name_errors(field: str, names: Sequence[str], *, case_insensitive: bool) -> list[str]:
    """``gemini_extensions`` / ``gemini_mcp_servers`` ad listesi kuralı (saf; ADR-006 D1, K9).

    ``case_insensitive``: yineleme denetimi (gemini eklenti adlarını küçük harfe çevirir; MCP
    adlarını tam eşleştirir)."""
    errors: list[str] = []
    seen: set[str] = set()
    for i, name in enumerate(names):
        at = f"{field}[{i}]"
        if not GEMINI_NAME_RE.fullmatch(name):
            errors.append(
                f"{at}: invalid name (pattern {GEMINI_NAME_RE.pattern}; must not start with '-', "
                "no commas/spaces/control characters)"
            )
            continue
        if name.lower() in _GEMINI_RESERVED_NAMES:
            errors.append(f"{at}: '{name}' is a reserved name")
            continue
        key = name.lower() if case_insensitive else name
        if key in seen:
            errors.append(f"{at}: '{name}' is duplicated")
        seen.add(key)
    return errors


# google_antigravity_cli için varsayılan şablon (ADR-011 D2, değişiklik 2026-12-16). Gerçek agy
# 1.5.32 sınaması: `agy -p` stdin'i YOK SAYAR; istemin tamamı `-p` değeri olarak argv'ye girer
# (`{prompt}` yer tutucusu). Onay/yetki bayrağı İÇERMEZ ve şablon dilbilgisi (yalnız -m/-o/-p
# yuvaları) `--dangerously-skip-permissions` gibi bayrakları reddeder.
ANTIGRAVITY_DEFAULT_COMMAND_TEMPLATE: tuple[str, ...] = (
    "{binary}",
    "--model={model}",
    "--output-format={output_format}",
    "-p",
    "{prompt}",
)
# command_template None iken sürücünün kullandığı şablon (google_enforced_args ayrıca eklenir).
GOOGLE_DEFAULT_COMMAND_TEMPLATE: tuple[str, ...] = (
    "{binary}",
    "--model={model}",
    "--output-format={output_format}",
    "-p",
    "Follow the instructions above.",
)
# Sabit şablon dilbilgisi (ADR-006 D1 kural 5): öğe 0 tam olarak '{binary}'; ardından yalnız şu
# yuvalar, her biri EN FAZLA BİR KEZ, herhangi bir sırada. Konumsal öğe yoktur: gemini (yargs)
# alt komutu ilk konumsal öğeden seçer ('mcp add …', 'extensions install …'); bu yüzden şablonda
# ayrı konumsal öğe, alt komut ya da tek başına yer tutucu yasaktır. Bayrak adları tam eşleşir
# (büyük/küçük harf, '_'/'-' normalizasyonu yok); eş adlar aynı yuvadır. Güvenlik bayraklarını
# (google_enforced_args: -e, --allowed-mcp-server-names dahil) şablon içeremez: tek kaynak
# sürücüdür.
TEMPLATE_SLOT_FLAGS: dict[str, str] = {
    "-m": "model",
    "--model": "model",
    "-o": "output_format",
    "--output-format": "output_format",
    "-p": "prompt",
    "--prompt": "prompt",
}
# Değeri yer tutucu olan yuvalar: değer TAM OLARAK bu yer tutucudur (sabit metin değil).
_PLACEHOLDER_SLOTS: frozenset[str] = frozenset({"model", "output_format"})
# Zorunlu yuva: model her çağrıda yönlendiriciden gelir; şablon onu atlarsa CLI kendi varsayılan
# modelini sessizce çalıştırır (ADR-006 D1). output_format yalnız parser_mode != text iken zorunlu.
_REQUIRED_SLOTS: frozenset[str] = frozenset({"model"})
# C0 (\x00-\x1f), DEL, C1 (\x80-\x9f) ve Unicode satır/paragraf ayırıcıları (U+2028/U+2029).
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# google_gemini_cli model kimlikleri: '-' ile başlayamaz (argv'de bayrak sanılmasın).
GOOGLE_MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")

ARCHITECT_PROFILE = "architect_wide_context"  # ADR-006 D10
DEFAULT_CONTEXT_BUDGET_CHARS = 400_000  # ≈100 k token (ADR-006 D10, K7)


def _slot_value_error(
    slot: str, value: str, separate: bool, *, prompt_arg: bool = False
) -> str | None:
    """Yuva değerinin kuralını denetler (saf); None → geçerli. ``prompt_arg``: istem argv'dedir
    (agy): prompt değeri TAM OLARAK ``{prompt}`` olmalıdır."""
    if slot == "prompt" and prompt_arg:
        if value != "{prompt}":
            return "prompt value must be exactly the '{prompt}' placeholder (agy ignores stdin)"
        return None
    if slot in _PLACEHOLDER_SLOTS:
        if value != f"{{{slot}}}":
            return f"{slot} value may only be the '{{{slot}}}' placeholder, not '{value}'"
        return None
    if not value:
        return "prompt value must not be empty"
    if separate and value.startswith("-"):
        return (
            "prompt value must not start with '-' as a separate item (it would be taken for a flag)"
        )
    try:
        fields = [f for _, f, _, _ in Formatter().parse(value) if f is not None]
    except ValueError as exc:
        return f"invalid curly brace in prompt value: {exc}"
    if fields:
        return (
            "prompt value must not contain placeholders "
            "(the prompt goes via stdin; literal braces are '{{' '}}')"
        )
    return None


def command_template_errors(
    template: list[str], parser_mode: ParserMode, *, prompt_arg: bool = False
) -> list[str]:
    """Şablonu sabit dilbilgisine göre tek geçişte denetler (saf); boş → geçerli. ADR-006 D1.

    ``prompt_arg`` (yalnız google_antigravity_cli): istem ``-p {prompt}`` ile argv'den gider."""
    if not template:
        return ["command_template must not be empty"]
    errors = [
        f"command_template[{i}]: must not contain control characters (\\t, \\n, NUL ...)"
        for i, part in enumerate(template)
        if _CONTROL_CHARS.search(part)
    ]
    if template[0] != "{binary}":
        errors.append("command_template first item must be exactly '{binary}'")
    seen: set[str] = set()
    i = 1
    while i < len(template):
        part = template[i]
        at = f"command_template[{i}]"
        if not part.startswith("-"):
            errors.append(
                f"{at}: positional item '{part}' is forbidden (subcommand/free text/bare "
                "placeholder); only the -m/--model, -o/--output-format, -p/--prompt slots "
                "are allowed"
            )
            i += 1
            continue
        name, eq, inline = part.partition("=")
        slot = TEMPLATE_SLOT_FLAGS.get(name)
        if slot is None:
            errors.append(
                f"{at}: '{name}' is forbidden: the template allows only -m/--model, "
                "-o/--output-format, -p/--prompt (exact match); the driver adds the safety flags"
            )
            i += 1
            continue
        if eq:
            value, separate, i = inline, False, i + 1
            if slot in _PLACEHOLDER_SLOTS and not name.startswith("--"):
                errors.append(
                    f"{at}: the '{name}=' form is forbidden; "
                    f"use '--...={{{slot}}}' or a separate item"
                )
                continue
        elif i + 1 < len(template):
            value, separate, i = template[i + 1], True, i + 2
        else:
            errors.append(f"{at}: '{name}' expects a value")
            break
        if slot in seen:
            errors.append(f"{at}: '{name}' is a duplicate slot ({slot}); each slot at most once")
        seen.add(slot)
        reason = _slot_value_error(slot, value, separate, prompt_arg=prompt_arg)
        if reason is not None:
            errors.append(f"{at}: {reason}")
    required = set(_REQUIRED_SLOTS)
    if prompt_arg:
        required.add("prompt")
    errors += [
        f"command_template requires the '{{{slot}}}' slot" for slot in sorted(required - seen)
    ]
    if parser_mode != "text" and "output_format" not in seen:
        errors.append(
            f"command_template must contain '{{output_format}}' when parser_mode is '{parser_mode}'"
        )
    return errors


def binary_errors(binary: str) -> list[str]:
    """``ProviderConfig.binary`` kuralı (saf; tüm sürücüler, ADR-006 D1): '/' içermeyen yalın ad
    (PATH araması) ya da mutlak yol. Göreli yol reddedilir: alt süreç cwd'si worktree olduğundan
    ``bin/gemini`` / ``./node_modules/.bin/gemini`` incelenen reponun dosyasını çalıştırabilir."""
    if not binary.strip():
        return ["binary must not be empty"]
    if _CONTROL_CHARS.search(binary):
        return ["binary must not contain control characters"]
    if binary.startswith("~") and "/" in binary:
        return [
            f"binary '{binary}': '~' is not expanded; use an absolute path (no shell; e.g. "
            "/Users/name/bin/gemini) or a bare name without '/' (PATH)"
        ]
    if "/" in binary and not binary.startswith("/"):
        return [
            f"binary '{binary}' must not be a relative path (cwd is the worktree): use a bare name "
            "without '/' (PATH) or an absolute path"
        ]
    return []


# --- ~/.aios/config.yaml ------------------------------------------------------------------------


DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "tauri://localhost",
)


class DaemonSettings(BaseModel):
    host: str = "127.0.0.1"  # yalnız loopback kabul edilir (api/security.ensure_loopback)
    port: int = Field(default=7337, ge=1, le=65535)
    aios_home: str = "~/.aios"  # tek örnek kilidi (daemon.lock); dizin 0700 açılır
    worktree_root: str = "~/.aios/worktrees"
    lab_db_path: str = "~/.aios/lab.db"
    runs_db_path: str = "~/.aios/runs.db"  # koşu durumu + proje kaydı
    sessions_db_path: str = "~/.aios/sessions.db"  # ASK/DESIGN oturumları (ADR-008 D3), 0600
    drafts_dir: str = "~/.aios/drafts"  # oturum taslak/nötr çalışma dizinleri (0700)
    token_path: str = "~/.aios/daemon.token"  # her açılışta yeniden üretilir, 0600
    routing_policy_path: str = "~/.aios/routing_policy.yaml"
    allowed_origins: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_ORIGINS))


class ProviderConfig(BaseModel):
    driver: DriverName
    binary: str | None = None  # CLI sürücüleri
    base_url: str | None = None  # HTTP sürücüleri
    thinking: bool | None = Field(default=None, strict=True)
    max_tokens: int | None = Field(default=None, strict=True, ge=1)
    json_mode: Literal["json_schema", "json_object", "none"] = "json_schema"
    max_concurrency: int = Field(default=1, ge=1)
    cooldown_on_quota_sec: int = 900
    # Kısa vadeli hız sınırı (quota_scope="rate") geri çekilmesi: base · 2^(n−1), tavan max
    # (ADR-006 D6, K4: 60 → 120, tavan 120 s).
    rate_backoff_base_sec: int = Field(default=60, ge=1)
    rate_backoff_max_sec: int = Field(default=120, ge=1)
    # Yalnız google_gemini_cli / google_antigravity_cli: argüman listesi (kabuk yok); None →
    # sürücünün varsayılan şablonu (GOOGLE_/ANTIGRAVITY_DEFAULT_COMMAND_TEMPLATE).
    # Şablon sabit dilbilgisine uyar (TEMPLATE_SLOT_FLAGS); sürücü google_enforced_args'ı ekler.
    command_template: list[str] | None = None
    parser_mode: ParserMode = "stream_json"
    # Yalnız google_gemini_cli (ADR-006 K9 revize): açılacak gemini eklentileri ve MCP sunucuları.
    # Boş → hepsi kapalı (-e none / --allowed-mcp-server-names __aios_none__). Adı yazılanlar plan
    # kipinde de kendi süreçlerini/hook'larını çalıştırabilir (K1 istisnası; kullanıcı kabul etti).
    # Bir eklentinin MCP sunucusu da gemini_mcp_servers'ta adıyla yazılmalıdır.
    gemini_extensions: list[str] = Field(default_factory=list[str])
    gemini_mcp_servers: list[str] = Field(default_factory=list[str])
    models: dict[str, str]  # takma ad → somut model kimliği

    @model_validator(mode="after")
    def _check_driver_options(self) -> Self:
        errors: list[str] = []
        if self.driver != "openai_compatible_http" and (
            self.thinking is not None or self.max_tokens is not None
        ):
            errors.append("thinking and max_tokens require openai_compatible_http")
        if self.binary is not None:
            errors += binary_errors(self.binary)
        if self.driver not in TEMPLATED_DRIVERS:
            errors += [
                f"{name} is only used with the google_gemini_cli or google_antigravity_cli driver"
                for name in _TEMPLATED_FIELDS
                if name in self.model_fields_set
            ]
        else:
            if self.command_template is not None:
                errors += command_template_errors(self.command_template, self.parser_mode)
            if self.driver != "google_gemini_cli":
                errors += [
                    f"{name} is only used with the google_gemini_cli driver"
                    for name in _GEMINI_ONLY_FIELDS
                    if name in self.model_fields_set
                ]
            errors += gemini_name_errors(
                "gemini_extensions", self.gemini_extensions, case_insensitive=True
            )
            errors += gemini_name_errors(
                "gemini_mcp_servers", self.gemini_mcp_servers, case_insensitive=False
            )
            errors += [
                f"models.{alias}: model id '{model_id}' is invalid "
                f"(pattern {GOOGLE_MODEL_ID_RE.pattern}; must not start with '-')"
                for alias, model_id in self.models.items()
                if not GOOGLE_MODEL_ID_RE.fullmatch(model_id)
            ]
        if self.rate_backoff_max_sec < self.rate_backoff_base_sec:
            errors.append("rate_backoff_max_sec must not be smaller than rate_backoff_base_sec")
        if errors:
            raise ValueError("; ".join(errors))
        return self


class AppConfig(BaseModel):
    version: int = 1
    daemon: DaemonSettings = Field(default_factory=DaemonSettings)
    providers: dict[str, ProviderConfig]


# --- ~/.aios/routing_policy.yaml ----------------------------------------------------------------


class ModelRef(BaseModel):
    provider: str
    model: str  # ProviderConfig.models içindeki takma ad


class Profile(BaseModel):
    primary: ModelRef | None = None
    fallback: list[ModelRef] = Field(default_factory=list[ModelRef])
    candidates: list[ModelRef] = Field(default_factory=list[ModelRef])
    # Geniş bağlam bütçesi (karakter). Yalnız architect_wide_context çağrısı okur: 6A
    # dilimleyicisinin max_context_chars'ı (ADR-006 D10, K7). Diğer profillerde etkisizdir.
    context_budget_chars: int = Field(default=DEFAULT_CONTEXT_BUDGET_CHARS, ge=1000)

    def chain(self) -> list[ModelRef]:
        """Denenecek sıra: primary + fallback, ya da candidates."""
        head = [self.primary] if self.primary is not None else []
        return [*head, *self.fallback, *self.candidates]


class RoutingRules(BaseModel):
    fast_path_max_files: int = 1
    # triage.complexity == "complex" ya da estimated_files > bu değer → planlayıcı yerine
    # architect_wide_context (tanımlıysa; ADR-006 D10, K6).
    architect_min_files: int = Field(default=8, ge=0)
    by_category: dict[TaskCategory, str]


# Gölge deney sabitleri (ADR-007 D3, D4; K2 a, K4 b). Yapılandırılamaz: tavanı gevşetmek ADR ister.
SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT = 2  # gölge işçi + (kademe skip değilse) gölge denetçi
SHADOW_QUEUE_MAX = 20  # bellekteki gölge iş kuyruğu; dolunca en eski düşer ("dropped")
SHADOW_DEFAULT_CATEGORIES: tuple[TaskCategory, ...] = ("test", "refactor", "docs", "chore")
# lab.db okumalarında "revizyonu bilinmeyen" (policy_revision IS NULL, göç 3 öncesi) dilimini seçen
# işaret (ADR-007 D7). Gerçek revizyon adı olamaz: RoutingPolicy ve PolicyRevision bunu reddeder.
POLICY_REVISION_UNKNOWN = "__unknown__"


def reject_unknown_revision(value: str | None) -> str | None:
    """Revizyon adı ``POLICY_REVISION_UNKNOWN`` işareti olamaz (ADR-007 D7)."""
    if value == POLICY_REVISION_UNKNOWN:
        raise ValueError(
            f"'{POLICY_REVISION_UNKNOWN}' is a reserved marker; it cannot be a revision name"
        )
    return value


class LabExperiments(BaseModel):
    """routing_policy.yaml → ``lab_experiments`` (ADR-007 D4, D5, D8; K2 a, K8 b).

    Hepsi varsayılan kapalı/temkinli. Danışman bu bölümü asla değiştiremez (ADR-007 D9); yalnız
    kullanıcının "Gölge deneyleri" anahtarı (``source="manual_toggle"``) yazar.
    """

    shadow_enabled: bool = False
    shadow_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    # UTC günü başına en çok deney (K2 a). Deney başına en çok 2 LLM çağrısı (işçi + denetçi,
    # K4 b) → günde en çok 2 × shadow_max_per_day çağrı. Kota hatasında o gün durur (D3.5).
    shadow_max_per_day: int = Field(default=3, ge=0, le=50)
    # Yüksek riskli feature/bugfix varsayılan dışı.
    shadow_categories: list[TaskCategory] = Field(
        default_factory=lambda: list(SHADOW_DEFAULT_CATEGORIES)
    )
    # Birincil diff'i bundan büyük görevler örneklenmez.
    shadow_max_changed_lines: int = Field(default=200, ge=1)
    # K8 b: n < min_samples_display → dilim "az veri" (değer yine görünür); danışman yalnız
    # n ≥ min_samples_advise dilimlerden mutasyon üretir (kod düzeyinde).
    min_samples_display: int = Field(default=10, ge=1)
    min_samples_advise: int = Field(default=20, ge=1)
    # Gölge işçi adayları; sürücüsü dosya düzenleyebilmeli (config/loader.validate_cross).
    candidates: list[ModelRef] = Field(default_factory=list[ModelRef])

    @model_validator(mode="after")
    def _advise_not_below_display(self) -> Self:
        if self.min_samples_advise < self.min_samples_display:
            raise ValueError("min_samples_advise must not be smaller than min_samples_display")
        return self


class SessionLimits(BaseModel):
    """routing_policy.yaml → ``sessions`` (ADR-008 D13). Hepsi varsayılanlı: eski politika dosyaları
    geçerli kalır. Danışman bu bölümü asla değiştiremez."""

    max_user_turn_chars: int = Field(default=8_000, ge=1)
    ask_context_chars: int = Field(default=60_000, ge=1_000)
    design_prompt_chars: int = Field(default=40_000, ge=1_000)
    ledger_every_n_turns: int = Field(default=4, ge=1)  # K1
    raw_tail_turns: int = Field(default=3, ge=0)
    fallback_window_turns: int = Field(default=6, ge=1)  # K1: sıkıştırma yoksa/başarısızsa
    critique_max_findings: int = Field(default=8, ge=1, le=20)
    max_turns_per_session: int = Field(default=300, ge=1)
    max_session_est_tokens: int = Field(default=600_000, ge=1)
    max_calls_per_day: int = Field(default=200, ge=1)  # aşılınca uyarı; sert engel değil
    max_concurrent_turns: int = Field(default=2, ge=1)
    delta_ring_chars: int = Field(default=200_000, ge=1_000)
    ledger_mode: Literal["llm", "window"] = "llm"  # K1
    ledger_max_dropped_decisions: int = Field(default=1, ge=0)
    ask_tools_default: bool = True  # K2: yeni ASK oturumlarında salt okunur dosya araçları açık
    # ADR-012 D3 (K5): chat turunda tam metin giden son kullanıcı turu (çift) sayısı; daha eskiler
    # Karar Defteri özetiyle temsil edilir.
    chat_window_turns: int = Field(default=12, ge=1)
    # ADR-013 D1: geçerli aios-task önerisi tur sonunda onaysız başlar (false: kart + elle).
    auto_start_tasks: bool = True
    # ADR-013 D6: oturum başına otomatik başlatma tavanı (aşınca kart elle başlatılır).
    max_auto_tasks_per_session: int = Field(default=3, ge=0)
    ask_timeout_sec: int = Field(default=300, ge=1)
    aux_timeout_sec: int = Field(default=120, ge=1)  # sıkıştırma / eleştiri

    @model_validator(mode="after")
    def _window_covers_tail(self) -> Self:
        if self.fallback_window_turns < self.raw_tail_turns:
            raise ValueError("fallback_window_turns must not be smaller than raw_tail_turns")
        return self


class RoutingPolicy(BaseModel):
    version: int = 1
    policy_revision: str
    profiles: dict[str, Profile]
    routing_rules: RoutingRules
    verification: VerificationPolicy = Field(default_factory=VerificationPolicy)
    lab_experiments: LabExperiments = Field(default_factory=LabExperiments)
    sessions: SessionLimits = Field(default_factory=SessionLimits)

    @field_validator("policy_revision")
    @classmethod
    def _revision_not_marker(cls, v: str) -> str:
        reject_unknown_revision(v)
        return v


# --- <proje>/.aios/project.yaml -----------------------------------------------------------------


class GateSpec(BaseModel):
    name: Literal["build", "lint", "typecheck", "test"]
    command: str
    required: bool = True
    timeout_sec: int = 600


class ProjectConfig(BaseModel):
    project_name: str
    primary_language: str
    base_branch: str = "main"
    context_file: str = ".aios/context.md"
    protected_paths: list[str] = Field(default_factory=lambda: [".env*", ".aios/project.yaml"])
    critical_paths: list[str] = Field(default_factory=list[str])
    autofix: list[str] = Field(default_factory=list[str])
    gates: list[GateSpec] = Field(default_factory=list[GateSpec])
    # Koşu başına aynı anda aktif (worktree açıldı → APPROVED) görev sayısı (ADR-005 D11).
    # Sağlayıcı semaforundan (drivers/pool.py) bağımsızdır.
    max_parallel_tasks: int = Field(default=3, ge=1)
