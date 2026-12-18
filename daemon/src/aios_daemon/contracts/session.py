"""ASK / DESIGN / CHAT oturum şemaları (Faz 7.5, ADR-008; ``chat`` ADR-012 D3). Yalnız Pydantic +
saf yardımcılar; I/O yok, iç modül olarak yalnız ``contracts/``.

Oturumlar ``Run`` değildir: kendi deposu (``sessions.db``), kendi olay zarfı (``SessionEvent``;
``OSEvent`` değişmez, ADR-008 D10) ve kendi uçları vardır.
"""

import logging
import re
from collections.abc import Iterable
from fnmatch import fnmatchcase
from typing import Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.limits import INT_MAX

_log = logging.getLogger(__name__)

# Saat portu (session/ports.Clock) için tür takma adı: saf modüller datetime import etmez.
SessionTime = AwareDatetime
# ``chat`` (ADR-012 D3): yeni oturumların tek modu; ``ask``/``design`` eski oturumlar için (R9).
SessionMode = Literal["ask", "design", "chat"]
SessionStatus = Literal["active", "archived"]
TurnRole = Literal["user", "assistant", "critique"]
TurnStatus = Literal["streaming", "complete", "failed", "interrupted"]
LedgerReason = Literal["llm", "window_degrade", "finding", "manual"]
CallKind = Literal["ask", "design", "chat", "ledger_compress", "design_critique"]
Severity = Literal["critical", "tradeoff", "simplification"]
SessionEventType = Literal[
    "session.turn_started",
    "session.message_delta",
    "session.turn_completed",
    "session.turn_failed",
    "session.ledger_updated",
    "session.critique_ready",
    "session.model_changed",
    "session.limit_warning",
    "session.task_proposed",  # ADR-012 D4: payload = TaskProposal
    "session.task_started",  # ADR-012 D4: payload = TaskStarted
    "session.task_start_failed",  # ADR-013 D2: payload = TaskStartFailed
    "session.task_auto_skipped",  # ADR-013 D6: payload = TaskAutoSkipped
]
# Kalıcı olaylar (session_events tablosuna seq ile yazılır). message_delta yalnız canlıdır (D10).
PERSISTENT_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "session.turn_started",
        "session.turn_completed",
        "session.turn_failed",
        "session.ledger_updated",
        "session.critique_ready",
        "session.model_changed",
        "session.limit_warning",
        "session.task_proposed",
        "session.task_started",
        "session.task_start_failed",
        "session.task_auto_skipped",
    }
)

SESSION_ID_RE = re.compile(r"[0-9a-f]{12}")
SPEC_FILENAME_RE = re.compile(r"[A-Za-z0-9._-]+\.md")

# StartRunRequest.request üst sınırı (contracts/api.py ile aynı; Promote metni bunun içine sığar).
PROMOTE_REQUEST_MAX_CHARS = 20_000
TASK_REQUEST_MAX_CHARS = PROMOTE_REQUEST_MAX_CHARS  # ADR-012 D4: görev tanımı (aios-task bloğu)
TASK_TITLE_MAX_CHARS = 200
LEDGER_SPEC_MAX_CHARS = 16_000  # request sınırından küçük (başlık + kararlar payı)
SUMMARY_MAX_CHARS = 600

# --- gizli dosya desenleri (ADR-008 D6, K2) ------------------------------------------------------
# ASK'te model dosya araçlarıyla repoyu okuyabildiği için: (a) AST dilimine giden dosya listesinden
# bu desenler çıkarılır (dilimleyici bunu kendisi yapmaz), (b) claude çağrısına bu desenler için
# `--disallowedTools Read(...)` deny kuralları eklenir. Gitignore tarzı: yol ayracı içermeyen desen
# her derinlikte dosya adına uyar.
SECRET_FILE_GLOBS: tuple[str, ...] = (
    ".env*",
    "*.pem",
    "*.key",
    "*.p8",
    "*.p12",
    "*.pfx",
    "*.ppk",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "credentials*",
    "secrets*",
    "*.tfstate",
    "*.tfstate.*",
    ".npmrc",
    ".netrc",
    ".pypirc",
    ".pgpass",
    ".git-credentials",
    ".htpasswd",
)


def secret_read_deny_rules(globs: tuple[str, ...] = SECRET_FILE_GLOBS) -> tuple[str, ...]:
    """claude ``--disallowedTools`` değerleri: her desen için ``Read(**/<desen>)`` (saf).

    macOS dosya sistemi büyük/küçük harfe duyarsız olabildiğinden her desenin BÜYÜK harf varyantı
    da eklenir (``.env*`` → ``.ENV*``). Karışık harf (``.Env``) deny kuralıyla kapsanmaz; bu
    kalan risktir (ADR-008 D6) — AST süzgeci (``is_secret_path``) tam casefold eşleştirir."""
    seen: dict[str, None] = {}
    for g in globs:
        seen[g] = None
        seen[g.upper()] = None
    return tuple(f"Read(**/{g})" for g in seen)


def is_secret_path(path: str, globs: tuple[str, ...] = SECRET_FILE_GLOBS) -> bool:
    """Dosya yolu gizli mi? Saf; yolun HER bileşeni casefold + ``fnmatchcase`` ile desenlere
    karşılaştırılır (dizin adı ``secrets/``, ``.env.d/`` da gizli sayılır: güvenli yön)."""
    folded = tuple(g.casefold() for g in globs)
    for part in path.replace("\\", "/").split("/"):
        name = part.casefold()
        if name and any(fnmatchcase(name, g) for g in folded):
            return True
    return False


def filter_secret_paths(
    paths: Iterable[str], globs: tuple[str, ...] = SECRET_FILE_GLOBS
) -> list[str]:
    """Gizli desene uyan yolları çıkarır (AST dilimi dosya listesi süzgeci; saf)."""
    return [p for p in paths if not is_secret_path(p, globs)]


def clamp_text(text: str, limit: int) -> str:
    """``limit`` karakteri aşan metni kırpar (LLM çıktısı doğrulamayı düşürmesin; ADR-008 D4)."""
    return text if len(text) <= limit else text[: max(limit - 1, 0)] + "…"


# --- oturum ----------------------------------------------------------------------------------


class Session(BaseModel):
    session_id: str
    mode: SessionMode
    title: str = Field(default="", max_length=200)
    project_id: str | None = None  # kayıtlı proje; serbest yol yok (U5)
    active_provider: str
    active_model: str  # ProviderConfig.models takma adı
    # ADR-012 D2 (P1-F F3): modelin seçildiği kaynak. "discovered" yalnız ``local_http``'de
    # yapılandırmada olmayan, katalogda keşfedilmiş somut kimliktir; yeniden başlatmadan sonra
    # yalnız bu kaynaklı kimlik havuza yeniden kaydedilir (kaldırılan takma ad ham kimlik olmaz).
    model_source: Literal["config", "discovered"] = "config"
    # Türetilir (pool.family_of); depoda tutulmaz, servis doldurur.
    active_family: ModelFamily | None = None
    # K2: ASK'te dosya araçları (read_only + proje kökü). False → text_only + nötr dizin.
    ask_tools: bool = True
    status: SessionStatus = "active"
    ledger_rev: int = Field(default=0, ge=0)
    promoted_run_id: str | None = None
    promoted_project_id: str | None = None  # Promote confirm'de kullanılan/kaydedilen proje
    # ADR-012 D4: sohbetten başlatılan BUILD koşuları (başlatma sırasıyla).
    task_run_ids: list[str] = Field(default_factory=list[str])
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @field_validator("session_id")
    @classmethod
    def _id_shape(cls, v: str) -> str:
        if not SESSION_ID_RE.fullmatch(v):
            raise ValueError("session_id must be 12 lowercase hex digits")
        return v

    @model_validator(mode="after")
    def _ask_needs_project(self) -> Self:
        if self.mode == "ask" and self.project_id is None:
            raise ValueError("an ask session requires project_id")
        return self


class ChatTurn(BaseModel):
    turn_id: str
    session_id: str
    idx: int = Field(ge=0)
    role: TurnRole
    content: str
    provider: str | None = None
    model_name: str | None = None
    referenced_files: list[str] = Field(default_factory=list[str])  # yalnız ASK
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    status: TurnStatus = "complete"
    # ErrorKind + oturuma özgü etiketler (ör. "workspace_refusal", "cancelled"); serbest metin.
    error_kind: str | None = Field(default=None, max_length=64)
    created_at: AwareDatetime


class SessionCall(BaseModel):
    """Maliyet/kota görünürlüğü (K5): Lab telemetrisinden ayrı, ``session_calls`` tablosu."""

    call_id: str
    session_id: str
    turn_id: str | None = None
    kind: CallKind
    provider: str
    model_name: str
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    cached_tokens: int | None = Field(default=None, ge=0)
    duration_ms: int = Field(default=0, ge=0)
    error_kind: str = Field(default="none", max_length=64)
    created_at: AwareDatetime


# --- Karar Defteri -----------------------------------------------------------------------------

LEDGER_LIST_MAX = 60
LEDGER_ITEM_MAX_CHARS = 400


class DecisionLedger(BaseModel):
    """Sıkıştırılmış tasarım durumu (ADR-008 D7, D8). Sınırlar: kod ``clamped`` ile kırpar."""

    revision: int = Field(default=0, ge=0)
    updated_at: AwareDatetime
    # Bu defterin kapsadığı son ham tur idx'i (-1: hiç tur yok); sıkıştırma yarışında kaybı önler.
    based_on_turn_idx: int = Field(default=-1, ge=-1)
    decided_items: list[str] = Field(default_factory=list[str], max_length=LEDGER_LIST_MAX)
    rejected_ideas: list[str] = Field(default_factory=list[str], max_length=LEDGER_LIST_MAX)
    open_questions: list[str] = Field(default_factory=list[str], max_length=LEDGER_LIST_MAX)
    # Önceki bir kararı bilerek değiştiren/düşüren öğelerin gerekçesi (D8 silme koruması).
    revised_decisions: list[str] = Field(default_factory=list[str], max_length=LEDGER_LIST_MAX)
    active_spec_markdown: str = Field(default="", max_length=LEDGER_SPEC_MAX_CHARS)

    @field_validator("decided_items", "rejected_ideas", "open_questions", "revised_decisions")
    @classmethod
    def _item_len(cls, v: list[str]) -> list[str]:
        if any(len(x) > LEDGER_ITEM_MAX_CHARS for x in v):
            raise ValueError(f"ledger item must not exceed {LEDGER_ITEM_MAX_CHARS} characters")
        return v

    @classmethod
    def clamped(cls, data: dict[str, Any]) -> Self:
        """Sıkıştırıcı çıktısını sınırlara kırparak doğrular (aşım defteri düşürmez; D4)."""
        out = dict(data)
        for key in ("decided_items", "rejected_ideas", "open_questions", "revised_decisions"):
            raw = out.get(key)
            if raw is None:  # LLM çıktısında null → boş liste
                out[key] = []
            elif isinstance(raw, list):
                items = [x for x in raw if isinstance(x, str)]  # pyright: ignore[reportUnknownVariableType]
                dropped = len(raw) - len(items)  # pyright: ignore[reportUnknownArgumentType]
                if dropped:
                    _log.warning("ledger: dropped %d non-str item(s) in field %s", dropped, key)
                out[key] = [clamp_text(x, LEDGER_ITEM_MAX_CHARS) for x in items[:LEDGER_LIST_MAX]]
        spec = out.get("active_spec_markdown")
        if spec is None:
            out["active_spec_markdown"] = ""
        elif isinstance(spec, str):
            out["active_spec_markdown"] = clamp_text(spec, LEDGER_SPEC_MAX_CHARS)
        return cls.model_validate(out)


# --- çapraz aile eleştirisi ------------------------------------------------------------------


class CritiqueFinding(BaseModel):
    severity: Severity
    title: str = Field(max_length=200)
    detail: str = Field(default="", max_length=2000)


class CritiqueCard(BaseModel):
    critique_id: str
    session_id: str
    based_on_ledger_rev: int = Field(ge=0)
    critic_provider: str
    critic_model_name: str
    critic_model_family: ModelFamily
    summary: str = Field(max_length=SUMMARY_MAX_CHARS)
    findings: list[CritiqueFinding] = Field(default_factory=list[CritiqueFinding], max_length=20)
    created_at: AwareDatetime

    @classmethod
    def clamped(cls, data: dict[str, Any]) -> Self:
        """``summary`` 600'e, bulgu başlık/ayrıntısı sınırlara kırpılır (U13)."""
        out = dict(data)
        summary = out.get("summary")
        if summary is None:
            out["summary"] = ""
        elif isinstance(summary, str):
            out["summary"] = clamp_text(summary, SUMMARY_MAX_CHARS)
        findings = out.get("findings")
        if findings is None:
            out["findings"] = []
        elif isinstance(findings, list):
            fixed: list[Any] = []
            for f in findings[:20]:  # pyright: ignore[reportUnknownVariableType]
                if isinstance(f, dict):
                    g: dict[str, Any] = dict(f)  # pyright: ignore[reportUnknownArgumentType]
                    if g.get("detail") is None:
                        g["detail"] = ""
                    if isinstance(g.get("title"), str):
                        g["title"] = clamp_text(g["title"], 200)
                    if isinstance(g.get("detail"), str):
                        g["detail"] = clamp_text(g["detail"], 2000)
                    fixed.append(g)
                else:
                    fixed.append(f)  # pyright: ignore[reportUnknownArgumentType]
            out["findings"] = fixed
        return cls.model_validate(out)


# --- olay zarfı (WS-yalnız; ADR-008 D10) ---------------------------------------------------------


class SessionEvent(BaseModel):
    session_id: str
    seq: int | None = None  # kalıcı olaylarda oturum başına monotonik; delta'da None
    type: SessionEventType
    payload: dict[str, Any] = Field(default_factory=dict[str, Any])
    ts: AwareDatetime

    @model_validator(mode="after")
    def _seq_matches_persistence(self) -> Self:
        if (self.type in PERSISTENT_EVENT_TYPES) != (self.seq is not None):
            raise ValueError("a persistent event must have a seq; message_delta must not")
        return self


class SessionHello(BaseModel):
    type: Literal["hello"] = "hello"
    last_seq: int


class SessionPing(BaseModel):
    type: Literal["ping"] = "ping"
    last_seq: int


# --- REST gövdeleri ----------------------------------------------------------------------------


class CreateSessionRequest(BaseModel):
    mode: SessionMode = "chat"  # ADR-012 D3: varsayılan tek mod
    title: str = Field(default="", max_length=200)
    project_id: str | None = None
    provider: str | None = None
    model: str | None = None
    ask_tools: bool | None = None  # None → SessionLimits.ask_tools_default


class SendTurnRequest(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)  # asıl sınır SessionLimits (servis)


class ChangeModelRequest(BaseModel):
    provider: str
    model: str


class UpdateSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    status: SessionStatus | None = None
    ask_tools: bool | None = None


class ApplyFindingRequest(BaseModel):
    finding_index: int = Field(ge=0, le=INT_MAX)


class InFlightTurn(BaseModel):
    turn_id: str
    text_so_far: str
    offset: int = Field(ge=0)


# --- sohbetten görev (ADR-012 D4) ----------------------------------------------------------

TaskSource = Literal["model", "manual"]


class TaskProposal(BaseModel):
    """``session.task_proposed`` olay yükü: asistan yanıtındaki ``aios-task`` bloğu."""

    proposal_id: str
    turn_id: str  # öneriyi içeren asistan turu
    title: str = Field(min_length=1, max_length=TASK_TITLE_MAX_CHARS)
    request: str = Field(min_length=1, max_length=TASK_REQUEST_MAX_CHARS)


class TaskStarted(BaseModel):
    """``session.task_started`` olay yükü (koşu durumu UI'da ``/ws/events``'ten okunur)."""

    proposal_id: str
    turn_id: str | None = None  # model önerisinde asistan turu, elle görevde kullanıcı turu
    source: TaskSource
    run_id: str
    project_id: str
    title: str


class TaskStartFailed(BaseModel):
    """``session.task_start_failed`` olay yükü (ADR-013 D2): otomatik başlatma başarısız oldu."""

    proposal_id: str
    turn_id: str | None = None
    code: str  # SessionError.code (ör. build_start_failed, project_not_found)


TaskAutoSkipReason = Literal["session_not_active", "task_running", "auto_limit"]


class TaskAutoSkipped(BaseModel):
    """``session.task_auto_skipped`` olay yükü (ADR-013 D6): otomatik başlatma güvenlik
    sınırı yüzünden atlandı; öneri kartta elle "Görevi başlat" olarak kalır."""

    proposal_id: str
    turn_id: str | None = None
    reason: TaskAutoSkipReason


class SessionTask(BaseModel):
    """Oturumdaki görev önerisi / başlatılmış görev (snapshot ``tasks``)."""

    proposal_id: str
    session_id: str
    turn_id: str | None = None
    source: TaskSource
    title: str = Field(max_length=TASK_TITLE_MAX_CHARS)
    request: str = Field(max_length=TASK_REQUEST_MAX_CHARS)
    run_id: str | None = None
    created_at: AwareDatetime
    started_at: AwareDatetime | None = None
    # ADR-013 D6: kalıcı otomatik başlatma sonucu (sayfa yenilenince de görünür).
    start_error: str | None = None  # SessionError.code (otomatik başlatma başarısız)
    skip_reason: TaskAutoSkipReason | None = None  # otomatik başlatma atlandı


class StartTaskRequest(BaseModel):
    """``POST /api/sessions/{id}/tasks``: TAM OLARAK biri verilir (aksi 422 invalid_task_request).

    ``proposal_id`` → modelin önerisi; ``turn_id`` → kullanıcının kendi mesajı ("Görev olarak
    başlat"; varsa Karar Defteri spec'i eklenir); ``request`` → serbest görev metni."""

    proposal_id: str | None = Field(default=None, max_length=64)
    turn_id: str | None = Field(default=None, max_length=64)
    # Uzunluk sınırı şemada DEĞİL serviste (P1-F N1): ``TASK_REQUEST_MAX_CHARS`` aşımı tek ve net
    # hata kodudur — 413 ``task_too_large`` (422 ``validation_error`` değil).
    request: str | None = None


class SessionSnapshot(BaseModel):
    session: Session
    turns: list[ChatTurn]
    ledger: DecisionLedger | None = None
    last_seq: int = 0
    in_flight: InFlightTurn | None = None
    critiques: list[CritiqueCard] = Field(default_factory=list[CritiqueCard])
    tasks: list[SessionTask] = Field(default_factory=list[SessionTask])  # ADR-012 D4


# --- Promote (iki aşama; ADR-008 D12, K3, K4) ------------------------------------------------


class PromotePrepareRequest(BaseModel):
    target_project_path: str = Field(min_length=1, max_length=4096)
    spec_filename: str = Field(max_length=120)
    init_git_if_missing: bool = False
    register_project: bool = False

    @field_validator("spec_filename")
    @classmethod
    def _spec_name(cls, v: str) -> str:
        if not SPEC_FILENAME_RE.fullmatch(v) or v.startswith(".") or ".." in v:
            raise ValueError(
                "spec_filename may only be [A-Za-z0-9._-]+.md (no directory separator)"
            )
        return v


class PromotePlan(BaseModel):
    """prepare çıktısı: hiçbir şey yazılmadan onay ekranı için özet (K4)."""

    plan_id: str
    target_path: str
    spec_path: str  # repo-göreli
    will_init_git: bool
    will_register_project: bool
    will_write_project_yaml: bool
    spec_chars: int = Field(ge=0)
    request_chars: int = Field(ge=0, le=PROMOTE_REQUEST_MAX_CHARS)
    spec_truncated: bool
    warnings: list[str] = Field(default_factory=list[str])
    summary_markdown: str = ""


class PromoteConfirmRequest(BaseModel):
    plan_id: str
    start_build: bool = True
    force: bool = False


class PromoteResponse(BaseModel):
    project_id: str
    spec_path: str  # repo-göreli
    run_id: str | None = None
    created_repo: bool = False
    spec_truncated: bool = False


class StartTaskResponse(BaseModel):
    run_id: str
    proposal_id: str
    title: str


class SessionUsage(BaseModel):
    """``GET /api/sessions/usage`` özeti (K5); Lab istatistiğine girmez."""

    since: AwareDatetime
    calls: int = Field(ge=0)
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    by_kind: dict[str, int] = Field(default_factory=dict[str, int])
