"""Oturum hizmeti (ADR-008 D5, D7-D10, D13, D15; ADR-012 D2-D4): ASK/DESIGN/CHAT tur yaşam
döngüsü, olay yayını, sohbetten görev (BUILD hattı ``RunStarter`` portuyla).

G/Ç modülü. ``api/`` bu sınıfı sarar (REST/WS); servis ``core/``, ``lab/``, ``config/``, ``api/``
ve somut sürücü import etmez, yalnız ``ProviderPool`` ile konuşur. Başlıca sözleşmeler:

* Bir oturumda aynı anda TEK tur (``SessionError(409, "turn_in_progress")``).
* Kalıcı olaylar ``store.append_event`` ile yazılıp yayılır; ``message_delta`` KALICI DEĞİLDİR:
  adapter ``on_adapter_event`` geri çağrısından doğrudan alınır (``core._bridge`` kullanılmaz),
  bellek içi halkada (``SessionLimits.delta_ring_chars``) tutulur.
* Sessiz yedek yok: oturumun seçili modeli tek adaylı geçici profille çağrılır; kota/hata
  ``turn_failed(error_kind)`` olur, otomatik yeniden deneme yoktur.
* Her gerçek sağlayıcı çağrısı ``session_calls``'a yazılır; ``result.provider == ""`` ise yazılmaz.
* Saat ``Clock`` portundan gelir.
"""

import asyncio
import contextlib
import logging
import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig, SessionLimits
from aios_daemon.contracts.drivers import (
    InvokeRequest,
    InvokeResult,
    ModelFamily,
    NormalizedEvent,
)
from aios_daemon.contracts.models import LOCAL_HTTP_DRIVER, ModelSource, has_file_tools
from aios_daemon.contracts.session import (
    TASK_REQUEST_MAX_CHARS,
    ChatTurn,
    CritiqueCard,
    DecisionLedger,
    InFlightTurn,
    PromoteConfirmRequest,
    PromotePlan,
    PromotePrepareRequest,
    PromoteResponse,
    Session,
    SessionCall,
    SessionEvent,
    SessionMode,
    SessionSnapshot,
    SessionStatus,
    SessionTask,
    SessionTime,
    SessionUsage,
    TaskAutoSkipped,
    TaskAutoSkipReason,
    TaskProposal,
    TaskStarted,
    TaskStartFailed,
)
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.session.ask_runner import AskInputError, run_ask
from aios_daemon.session.chat_prompt import (
    ReadAccess,
    build_chat_prompt,
    chat_system_prompt,
    should_compress_chat,
)
from aios_daemon.session.context_builder import build_design_prompt
from aios_daemon.session.critique import (
    FindingApplyError,
    apply_finding,
    critic_profile,
    run_critique,
)
from aios_daemon.session.drafts import DraftPathError, DraftStore
from aios_daemon.session.families import (
    family_changed,
    family_for,
    pick_cross_family,
    resolve_candidates,
)
from aios_daemon.session.ledger import (
    DATA_NOTE,
    decisions_diff,
    empty_ledger,
    revert_to,
    should_compress,
)
from aios_daemon.session.ledger_compressor import CompressOutcome, compress_ledger
from aios_daemon.session.ports import (
    Clock,
    ModelDiscovery,
    PolicyProvider,
    ProjectRef,
    ProjectResolver,
    RunActivity,
    RunStarter,
)
from aios_daemon.session.promoter import PromoteError, Promoter
from aios_daemon.session.store import SessionStore
from aios_daemon.session.task_proposal import (
    manual_task_request,
    parse_task_block,
    title_from_text,
)

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER = "claude_cli"
DEFAULT_MODEL = "sonnet"
CHAT_DEFAULT_PROFILE = "chat_default"  # ADR-012 D2 (K6)
LEDGER_COMPRESSOR_PROFILE = "ledger_compressor"
FALLBACK_COMPRESSOR_PROFILES = ("triage",)
DEFAULT_COMPRESSOR = ModelRef(provider="claude_cli", model="haiku")
ALLOWED_MODES = frozenset({"text_only", "read_only"})  # workspace_write yasak (D5, D15)
SUBSCRIPTION_MAX_BUFFER = 5_000
HISTORY_FETCH_LIMIT = 200
PRIOR_REFERENCED_MAX = 50

DESIGN_SYSTEM_PROMPT = (
    "Sen deneyimli bir yazılım mimarı ve tasarım ortağısın. Kullanıcıyla repodan bağımsız bir "
    "tasarım üzerinde çalışıyorsun: seçenekleri tart, ödünleşimleri açıkça söyle, kararları "
    "kısa ve net yaz. Dosya değişikliği önerme/uygulama; yalnız metinle yanıt ver. "
    "Yanıtı Markdown olarak yaz."
)


class SessionError(Exception):
    """Servis hatası; ``api/`` ``status``/``code``'u HTTP'ye eşler (``PromoteError`` biçimi)."""

    def __init__(self, status: int, code: str, message: str, *, error_kind: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.error_kind = error_kind


class SubscriptionOverflowError(Exception):
    """Yavaş abone arabelleği taştı (WS katmanı 1013 ile kapatır; tur etkilenmez)."""


@dataclass(frozen=True)
class TurnStarted:
    """``send_turn`` sonucu (REST 202: ``turn_id`` = asistan turu = ``in_flight.turn_id``)."""

    turn_id: str  # asistan turu
    user_turn_id: str
    user_idx: int
    assistant_idx: int


@dataclass(frozen=True)
class TaskStartResult:
    """``start_task`` sonucu (REST: ``StartTaskResponse``)."""

    run_id: str
    proposal_id: str
    title: str


@dataclass(frozen=True)
class ApplyFindingResult:
    ledger: DecisionLedger
    added: bool  # False → "zaten var" (defter değişmedi, revizyon artmadı)
    message: str


class Subscription:
    """``subscribe`` sonucu: önce replay (kalıcı olaylar + uçuştaki turun delta halkası), sonra
    canlı akış. Tek tüketici; ``async for`` ile okunur, ``close()`` ile bırakılır."""

    def __init__(self, svc: "SessionService", session_id: str, backlog: list[SessionEvent]) -> None:
        self._svc = svc
        self.session_id = session_id
        self._buf: deque[SessionEvent] = deque(backlog)
        self._wake = asyncio.Event()
        self._closed = False
        self._overflowed = False

    def push(self, ev: SessionEvent) -> None:
        if self._closed:
            return
        if len(self._buf) >= SUBSCRIPTION_MAX_BUFFER:
            self._overflowed = True
            self._buf.clear()
        else:
            self._buf.append(ev)
        self._wake.set()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._svc._drop_subscription(self)  # pyright: ignore[reportPrivateUsage]
        self._wake.set()

    def __aiter__(self) -> "Subscription":
        return self

    async def __anext__(self) -> SessionEvent:
        while True:
            if self._overflowed:
                raise SubscriptionOverflowError(self.session_id)
            if self._buf:
                return self._buf.popleft()
            if self._closed:
                raise StopAsyncIteration
            self._wake.clear()
            await self._wake.wait()

    async def __aenter__(self) -> "Subscription":
        return self

    async def __aexit__(self, *_: object) -> None:
        self.close()


@dataclass
class _InFlight:
    session_id: str
    turn_id: str
    user_turn_id: str
    idx: int
    kind: str  # "ask" | "design" | "chat"
    task: "asyncio.Task[None] | None" = None
    chunks: list[str] = field(default_factory=lambda: [])
    chars: int = 0
    ring: deque[SessionEvent] = field(default_factory=lambda: deque())
    ring_chars: int = 0
    ring_limit: int = 200_000
    cancel_reason: str | None = None
    finalized: bool = False

    @property
    def text(self) -> str:
        return "".join(self.chunks)


@dataclass
class _Outcome:
    ok: bool
    text: str = ""
    error_kind: str = "none"
    detail: str = ""
    result: InvokeResult | None = None
    referenced: list[str] = field(default_factory=lambda: [])
    warnings: list[dict[str, Any]] = field(default_factory=lambda: [])


def _single(provider: str, model: str) -> Profile:
    """Sessiz yedeği önleyen tek adaylı geçici profil (D5)."""
    return Profile(primary=ModelRef(provider=provider, model=model))


def _hints_for(error_kind: str) -> list[str]:
    if error_kind == "workspace_refusal":
        return ["disable_ask_tools", "change_model"]
    if error_kind in ("quota_limit", "unavailable", "auth"):
        return ["change_model"]
    return []


class SessionService:
    def __init__(
        self,
        store: SessionStore,
        pool: ProviderPool,
        *,
        policy: PolicyProvider,
        resolver: ProjectResolver,
        clock: Clock,
        drafts: DraftStore,
        providers: Mapping[str, ProviderConfig],
        promoter: Promoter | None = None,
        context_cache_dir: Path | None = None,
        run_starter: RunStarter | None = None,
        run_activity: RunActivity | None = None,
        discovery: ModelDiscovery | None = None,
    ) -> None:
        self.store = store
        self.pool = pool
        self._policy = policy
        self._resolver = resolver
        self._clock = clock
        self._drafts = drafts
        self._providers = providers
        self._promoter = promoter
        self._cache_dir = context_cache_dir
        self._run_starter = run_starter  # ADR-012 D4: sohbetten görev
        self._run_activity = run_activity  # ADR-013 D6: etkin koşu sorgusu
        self._discovery = discovery  # ADR-012 D2: keşfedilen yerel modeller
        # başlatılmakta olan görevler: (oturum, anahtar) — çift başlatma ve silme yarışı (409)
        self._starting: set[tuple[str, str]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._active: dict[str, _InFlight] = {}
        self._busy: set[str] = set()  # model değişimi gibi tek seferde bir işlem
        self._feeds: dict[str, set[Subscription]] = {}
        self._bg: set[asyncio.Task[Any]] = set()
        self._compressing: set[str] = set()
        self._compress_tasks: dict[str, asyncio.Task[Any]] = {}  # oturum → arka plan sıkıştırma
        self._sess_tasks: dict[
            str, set[asyncio.Task[Any]]
        ] = {}  # oturuma bağlı arka plan görevleri
        self._deleting: set[str] = set()  # silinmekte olan oturumlar (409 session_deleting)
        self._critiquing: set[str] = set()  # oturum başına tek eleştiri
        self._stale: set[str] = set()  # sıkıştırma başarısız → pencere modu (K1)
        self._compress_failed_at: dict[str, int] = {}  # oturum → başarısızlıktaki kullanıcı turu
        self._closing = False

    # --- yardımcılar ---------------------------------------------------------------------------

    def _limits(self) -> SessionLimits:
        return self._policy.current().sessions

    def _now(self) -> SessionTime:
        return self._clock.now()

    def _family(self, provider: str, model: str) -> ModelFamily | None:
        return self.pool.family_of(provider) or family_for(provider, model)

    def _with_family(self, s: Session) -> Session:
        return s.model_copy(
            update={"active_family": self._family(s.active_provider, s.active_model)}
        )

    def _require(self, session_id: str) -> Session:
        s = self.store.get_session(session_id)
        if s is None:
            raise SessionError(404, "session_not_found", "session not found")
        return s

    def _track(self, task: "asyncio.Task[Any]") -> None:
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def _spawn(self, coro: Any, session_id: str | None = None) -> "asyncio.Task[Any]":
        """Arka plan görevi başlatır. Bitişte istisna varsa (iptal hariç) oturum id'si ve istisna
        türü loglanır (içerik/token loglanmaz). ``session_id`` verilirse görev oturuma bağlanır
        (``delete_session`` iptal eder)."""
        task = asyncio.get_running_loop().create_task(coro)
        self._track(task)
        if session_id is not None:
            self._sess_tasks.setdefault(session_id, set()).add(task)

        def _done(t: "asyncio.Task[Any]") -> None:
            if session_id is not None:
                group = self._sess_tasks.get(session_id)
                if group is not None:
                    group.discard(t)
                    if not group:
                        del self._sess_tasks[session_id]
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.error(
                    "background task failed (session=%s, exception=%s)",
                    session_id or "-",
                    type(exc).__name__,
                )

        task.add_done_callback(_done)
        return task

    def _drop_subscription(self, sub: Subscription) -> None:
        subs = self._feeds.get(sub.session_id)
        if subs is not None:
            subs.discard(sub)
            if not subs:
                del self._feeds[sub.session_id]

    # --- olay yayını ---------------------------------------------------------------------------

    def _fan_out(self, ev: SessionEvent) -> None:
        for sub in tuple(self._feeds.get(ev.session_id, ())):
            sub.push(ev)

    def _emit(self, session_id: str, type_: str, payload: dict[str, Any]) -> SessionEvent | None:
        """Kalıcı olay: depoya yaz (oturum başına seq), sonra abonelere ilet."""
        ts = self._now()
        try:
            seq = self.store.append_event(session_id, type_, payload, ts)
        except KeyError:  # oturum bu sırada silindi
            return None
        ev = SessionEvent.model_validate(
            {"session_id": session_id, "seq": seq, "type": type_, "payload": payload, "ts": ts}
        )
        self._fan_out(ev)
        return ev

    def _warn(self, session_id: str, code: str, message: str, **extra: Any) -> None:
        self._emit(session_id, "session.limit_warning", {"code": code, "message": message, **extra})

    def _on_adapter_event(self, fl: _InFlight, ev: NormalizedEvent) -> None:
        """Adapter geri çağrısı: olay döngüsü dışı iş parçacığından da gelebilir."""
        if ev.kind != "message_delta":
            return
        loop = self._loop
        if loop is None:
            return
        try:
            running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._delta(fl, ev)
        else:
            loop.call_soon_threadsafe(self._delta, fl, ev)

    def _delta(self, fl: _InFlight, ev: NormalizedEvent) -> None:
        if fl.finalized or self._active.get(fl.session_id) is not fl or not ev.summary:
            return
        raw_off: Any = ev.raw_meta.get("offset")
        offset = raw_off if isinstance(raw_off, int) and raw_off >= 0 else fl.chars
        fl.chunks.append(ev.summary)
        fl.chars = max(fl.chars, offset) + len(ev.summary)
        sev = SessionEvent(
            session_id=fl.session_id,
            seq=None,
            type="session.message_delta",
            payload={"turn_id": fl.turn_id, "text": ev.summary, "offset": offset},
            ts=self._now(),
        )
        fl.ring.append(sev)
        fl.ring_chars += len(ev.summary)
        while fl.ring and fl.ring_chars > fl.ring_limit:
            old = fl.ring.popleft()
            fl.ring_chars -= len(str(old.payload["text"]))
        self._fan_out(sev)

    def subscribe(
        self, session_id: str, since_seq: int = 0, *, replay_deltas: bool = True
    ) -> Subscription:
        """Replay + canlı akış. ``since_seq``'ten SONRAKİ kalıcı olaylar boşluksuz/tekrarsız
        oynatılır; ardından (varsa) uçuştaki turun delta halkası (``replay_deltas``; istemci
        ``offset`` ile tekrarı atar) ve canlı olaylar gelir. Senkron: kayıt ile okuma arasında
        ``await`` yoktur, olay kaçmaz. Bilinmeyen oturum → ``SessionError(404)``."""
        self._require(session_id)
        backlog: list[SessionEvent] = []
        cursor = since_seq
        while True:
            rows = self.store.events_after(session_id, cursor, 1000)
            for seq, type_, payload, ts in rows:
                try:
                    backlog.append(
                        SessionEvent.model_validate(
                            {
                                "session_id": session_id,
                                "seq": seq,
                                "type": type_,
                                "payload": payload,
                                "ts": ts,
                            }
                        )
                    )
                except ValidationError:
                    logger.warning("session event skipped (%s #%s)", session_id, seq)
            if len(rows) < 1000:
                break
            cursor = rows[-1][0]
        fl = self._active.get(session_id)
        if replay_deltas and fl is not None:
            backlog.extend(fl.ring)
        sub = Subscription(self, session_id, backlog)
        self._feeds.setdefault(session_id, set()).add(sub)
        return sub

    def in_flight(self, session_id: str) -> InFlightTurn | None:
        fl = self._active.get(session_id)
        if fl is None:
            return None
        return InFlightTurn(turn_id=fl.turn_id, text_so_far=fl.text, offset=fl.chars)

    # --- oturum yaşam döngüsü ------------------------------------------------------------------

    def _default_model(self, mode: SessionMode) -> tuple[str, str]:
        """ask → ``ask_default``; design → ``design_default``; chat → ``chat_default`` sonra
        ``design_default`` (ADR-012 D2/K6); hiçbiri yoksa claude sonnet."""
        if mode == "ask":
            names: tuple[str, ...] = ("ask_default",)
        elif mode == "chat":
            names = (CHAT_DEFAULT_PROFILE, "design_default")
        else:
            names = ("design_default",)
        profiles = self._policy.current().profiles
        for name in names:
            prof = profiles.get(name)
            if prof is not None:
                chain = prof.chain()
                if chain:
                    return chain[0].provider, chain[0].model
        return DEFAULT_PROVIDER, DEFAULT_MODEL

    def default_chat_model(self) -> tuple[str, str]:
        """Model kataloğunun ``default`` işareti için (ADR-012 D1)."""
        return self._default_model("chat")

    def _ensure_runtime_model(self, session: Session) -> None:
        """Keşfedilmiş yerel modeli havuza yeniden kaydeder (yeniden başlatma sonrası da çalışsın;
        ADR-012 D2). Yalnız ``model_source="discovered"`` oturumlar: yapılandırmadan kaldırılmış
        bir takma ad ham model kimliği olarak gönderilmez (ADR-008 D5) — havuz bilinmeyen modeli
        reddeder ve tur ``turn_failed`` olur."""
        if session.model_source != "discovered":
            return
        cfg = self._providers.get(session.active_provider)
        if (
            cfg is not None
            and cfg.driver == LOCAL_HTTP_DRIVER
            and session.active_model not in cfg.models
        ):
            self.pool.allow_runtime_model(session.active_provider, session.active_model)

    def _read_access(self, session: Session, project: ProjectRef | None) -> ReadAccess:
        """CHAT okuma kipi (ADR-012 D3): proje + ``ask_tools`` + sürücü dosya aracı → tools;
        proje + ``ask_tools`` ama araçsız sürücü (yerel) → slice; aksi none."""
        if project is None or not session.ask_tools:
            return "none"
        cfg = self._providers.get(session.active_provider)
        if (
            cfg is not None
            and has_file_tools(cfg.driver)
            and self.pool.supports_readonly_sandbox(session.active_provider)
        ):
            return "tools"
        return "slice"

    def _validate_model(self, provider: str, model: str) -> ModelSource:
        """ADR-008 D5 + ADR-012 D2: model ya takma ad ya da (yalnız ``local_http``) katalogda
        keşfedilmiş somut kimlik olmalı; sessizce başka modele/aileye düşülmez. Kaynağı döner."""
        source: ModelSource = "config"
        cfg = self._providers.get(provider)
        if cfg is None:
            raise SessionError(422, "unknown_provider", f"unknown provider: {provider}")
        if model not in cfg.models:
            discovered = (
                cfg.driver == LOCAL_HTTP_DRIVER
                and self._discovery is not None
                and self._discovery.is_discovered(provider, model)
            )
            if not discovered:
                raise SessionError(422, "unknown_model", f"unknown model for {provider}: {model}")
            self.pool.allow_runtime_model(provider, model)
            source = "discovered"
        if not self.pool.supports_readonly_sandbox(provider):
            raise SessionError(
                422,
                "provider_unsupported",
                f"{provider} does not support read-only/text-only mode",
            )
        return source

    def create_session(
        self,
        mode: SessionMode,
        *,
        title: str = "",
        project_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        ask_tools: bool | None = None,
    ) -> Session:
        if mode == "ask" and project_id is None:
            raise SessionError(422, "project_required", "ask oturumu project_id gerektirir")
        if project_id is not None and self._resolver.resolve(project_id) is None:
            raise SessionError(404, "project_not_found", f"project not registered: {project_id}")
        d_provider, d_model = self._default_model(mode)
        prov = provider or d_provider
        mod = model or (d_model if provider is None else None)
        if mod is None:
            raise SessionError(422, "model_required", "model is required when provider is given")
        source = self._validate_model(prov, mod)
        now = self._now()
        s = Session(
            session_id=uuid.uuid4().hex[:12],
            mode=mode,
            title=title,
            project_id=project_id,
            active_provider=prov,
            active_model=mod,
            model_source=source,
            ask_tools=self._limits().ask_tools_default if ask_tools is None else ask_tools,
            created_at=now,
            updated_at=now,
        )
        self.store.create_session(s)
        if mode == "design" or (mode == "chat" and project_id is None):
            self._drafts.ensure(s.session_id)  # nötr çalışma dizini (0700)
        return self._with_family(s)

    def get_session(self, session_id: str) -> Session:
        return self._with_family(self._require(session_id))

    def list_sessions(
        self,
        *,
        mode: SessionMode | None = None,
        project_id: str | None = None,
        status: SessionStatus | None = None,
        drafts_only: bool = False,
        limit: int = 200,
    ) -> list[Session]:
        rows = self.store.list_sessions(
            mode=mode, project_id=project_id, status=status, drafts_only=drafts_only, limit=limit
        )
        return [self._with_family(s) for s in rows]

    def list_turns(
        self, session_id: str, *, before_idx: int | None = None, limit: int = 50
    ) -> list[ChatTurn]:
        self._require(session_id)
        return self.store.list_turns(session_id, before_idx=before_idx, limit=limit)

    def snapshot(self, session_id: str, *, turn_limit: int = 50) -> SessionSnapshot:
        s = self.get_session(session_id)
        return SessionSnapshot(
            session=s,
            turns=self.store.list_turns(session_id, limit=turn_limit),
            ledger=self.store.get_ledger(session_id),
            last_seq=self.store.last_seq(session_id),
            in_flight=self.in_flight(session_id),
            critiques=self.store.list_critiques(session_id),
            tasks=self.store.list_tasks(session_id),
        )

    def update_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        status: SessionStatus | None = None,
        ask_tools: bool | None = None,
    ) -> Session:
        """Başlık / kapatma (``status="archived"``) / ``ask_tools``. Uçuşta tur varken
        ``ask_tools`` değişmez (409)."""
        s = self._require(session_id)
        fields: dict[str, Any] = {}
        if title is not None:
            fields["title"] = title[:200]
        if status is not None:
            fields["status"] = status
        if ask_tools is not None:
            if session_id in self._active:
                raise SessionError(
                    409, "turn_in_progress", "ask_tools cannot change while a turn is in flight"
                )
            fields["ask_tools"] = ask_tools
        if fields:
            self.store.update_session(session_id, self._now(), **fields)
            s = self._require(session_id)
        return self._with_family(s)

    async def delete_session(self, session_id: str) -> list[str]:
        """Uçuştaki turu iptal eder, satırları ve taslak dizinini siler. Taslakta beklenmeyen
        dosya kaldıysa adlarını döner (dizine dokunulmaz). Proje/koşu etkilenmez. Oturumda
        başlatılmakta olan görev varsa 409 ``task_starting`` (beklenmez; koşu sahipsiz kalmasın —
        başlatma bitince silme yeniden denenir)."""
        self._require(session_id)
        if session_id in self._deleting:
            raise SessionError(409, "session_deleting", "oturum siliniyor")
        if any(sid == session_id for sid, _ in self._starting):
            raise SessionError(409, "task_starting", "a task is being started in this session")
        self._deleting.add(session_id)
        try:
            fl = self._active.get(session_id)
            if fl is not None:
                await self._interrupt_turn(fl, "cancelled")
            # arka plan sıkıştırma/eleştiri görevleri iptal edilir ve beklenir
            me = asyncio.current_task()
            bg = [t for t in self._sess_tasks.get(session_id, ()) if t is not me and not t.done()]
            for t in bg:
                t.cancel()
            if bg:
                await asyncio.wait(bg)
            self._compress_tasks.pop(session_id, None)
            self.store.delete_session(session_id)
        finally:
            self._deleting.discard(session_id)
        for sub in tuple(self._feeds.get(session_id, ())):
            sub.close()
        self._stale.discard(session_id)
        self._compress_failed_at.pop(session_id, None)
        try:
            return self._drafts.remove(session_id)
        except (DraftPathError, OSError):
            logger.warning("taslak dizini silinemedi (%s)", session_id)
            logger.debug("draft directory deletion detail (%s)", session_id, exc_info=True)
            return []

    async def startup(self) -> int:
        """Açılış temizliği (D15): ``streaming`` turlar ``interrupted`` (``daemon_restart``)."""
        self._loop = asyncio.get_running_loop()
        return self.store.interrupt_streaming_turns()

    async def shutdown(self) -> None:
        """Uçuştaki turları ve arka plan işlerini iptal eder, bekler; yarım turlar
        ``interrupted`` yazılır; aboneler kapanır."""
        self._closing = True
        for fl in tuple(self._active.values()):
            fl.cancel_reason = "daemon_shutdown"
        tasks = list(self._bg)
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.wait(tasks)
        for fl in tuple(self._active.values()):
            self._finalize_interrupted(fl, "daemon_shutdown")
        for subs in tuple(self._feeds.values()):
            for sub in tuple(subs):
                sub.close()

    async def wait_idle(self, session_id: str | None = None) -> None:
        """Arka plan işleri (tur/sıkıştırma/eleştiri) bitene dek bekler (test/kapanış)."""
        while True:
            pending = [t for t in self._bg if not t.done()]
            if not pending:
                return
            await asyncio.wait(pending)

    # --- tur yaşam döngüsü ---------------------------------------------------------------------

    def send_turn(self, session_id: str, content: str) -> TurnStarted:
        """Doğrular, kullanıcı turunu + ``streaming`` asistan turunu yazar, ``turn_started``
        yayar ve turu arka planda başlatır (REST 202). Hatalar ``SessionError``:
        404 session_not_found, 409 session_archived / turn_in_progress / turn_limit_reached /
        project_dir_missing, 404 project_not_found, 413 message_too_large, 422 empty_message,
        409 session_deleting, 429 too_many_turns, 503 shutting_down."""
        if self._closing:
            raise SessionError(503, "shutting_down", "daemon is shutting down")
        self._loop = asyncio.get_running_loop()
        session = self._require(session_id)
        limits = self._limits()
        if session_id in self._deleting:
            raise SessionError(409, "session_deleting", "oturum siliniyor")
        if session.status != "active":
            raise SessionError(409, "session_archived", "session is archived")
        if session_id in self._active or session_id in self._busy:
            raise SessionError(409, "turn_in_progress", "a turn is already running in this session")
        if not content.strip():
            raise SessionError(422, "empty_message", "message is empty")
        if len(content) > limits.max_user_turn_chars:
            raise SessionError(
                413,
                "message_too_large",
                f"message exceeds {limits.max_user_turn_chars} characters ({len(content)})",
            )
        if len(self._active) >= limits.max_concurrent_turns:
            raise SessionError(429, "too_many_turns", "concurrent turn limit reached")
        if self.store.count_turns(session_id, "user") >= limits.max_turns_per_session:
            raise SessionError(
                409, "turn_limit_reached", f"session turn limit: {limits.max_turns_per_session}"
            )
        if session.mode in ("ask", "chat") and session.project_id is not None:
            proj = self._resolver.resolve(session.project_id)
            if proj is None:
                raise SessionError(404, "project_not_found", "session's project is not registered")
            if not Path(proj.path).is_dir():
                raise SessionError(
                    409, "project_dir_missing", f"project directory missing: {proj.path}"
                )

        history = self.store.list_turns(session_id, limit=HISTORY_FETCH_LIMIT)
        now = self._now()
        idx = self.store.next_turn_idx(session_id)
        user = ChatTurn(
            turn_id=uuid.uuid4().hex,
            session_id=session_id,
            idx=idx,
            role="user",
            content=content,
            created_at=now,
        )
        asst = ChatTurn(
            turn_id=uuid.uuid4().hex,
            session_id=session_id,
            idx=idx + 1,
            role="assistant",
            content="",
            provider=session.active_provider,
            model_name=session.active_model,
            status="streaming",
            created_at=now,
        )
        self._ensure_runtime_model(session)
        self.store.add_turn(user)
        self.store.add_turn(asst)
        fl = _InFlight(
            session_id=session_id,
            turn_id=asst.turn_id,
            user_turn_id=user.turn_id,
            idx=asst.idx,
            kind=session.mode,
            ring_limit=limits.delta_ring_chars,
        )
        self._active[session_id] = fl
        self._emit(
            session_id,
            "session.turn_started",
            {
                "turn_id": asst.turn_id,
                "user_turn_id": user.turn_id,
                "user_idx": user.idx,
                "idx": asst.idx,
                "provider": session.active_provider,
                "model": session.active_model,
            },
        )
        self._usage_warnings(session_id, history, content, limits)
        fl.task = self._spawn(self._run_turn(fl, session, content, history, limits), session_id)
        return TurnStarted(asst.turn_id, user.turn_id, user.idx, asst.idx)

    def _usage_warnings(
        self, session_id: str, history: list[ChatTurn], content: str, limits: SessionLimits
    ) -> None:
        est = (sum(len(t.content) for t in history) + len(content)) // 4
        if est > limits.max_session_est_tokens:
            self._warn(
                session_id,
                "session_est_tokens",
                "session estimated token limit exceeded; confirmation required for a new turn",
                est_tokens=est,
                limit=limits.max_session_est_tokens,
            )
        since = self._now() - timedelta(days=1)
        calls = self.store.count_calls_since(since)
        if calls >= limits.max_calls_per_day:
            self._warn(
                session_id,
                "daily_calls",
                "daily call warning limit exceeded",
                calls=calls,
                limit=limits.max_calls_per_day,
            )

    async def _run_turn(
        self,
        fl: _InFlight,
        session: Session,
        content: str,
        history: list[ChatTurn],
        limits: SessionLimits,
    ) -> None:
        try:
            if fl.kind == "ask":
                out = await self._exec_ask(fl, session, content, history, limits)
            elif fl.kind == "chat":
                out = await self._exec_chat(fl, session, content, history, limits)
            else:
                out = await self._exec_design(fl, session, content, history, limits)
        except asyncio.CancelledError:
            self._finalize_interrupted(fl, fl.cancel_reason or "cancelled")
            raise
        except Exception as exc:
            logger.error(
                "session turn raised an unexpected error (session=%s, exception=%s)",
                fl.session_id,
                type(exc).__name__,
            )
            logger.debug("session turn error detail (%s)", fl.session_id, exc_info=True)
            out = _Outcome(ok=False, error_kind="internal_error", detail=type(exc).__name__)
        self._finalize(fl, session, out)

    def _invoke_req(
        self, session: Session, system: str, prompt: str, limits: SessionLimits
    ) -> InvokeRequest:
        req = InvokeRequest(
            prompt=prompt,
            system_prompt=system,
            workdir=self._drafts.ensure(session.session_id),
            mode="text_only",
            timeout_sec=limits.ask_timeout_sec,
            stream_text=True,
        )
        if req.mode not in ALLOWED_MODES:  # pragma: no cover - sabit; D15 savunması
            raise SessionError(
                500, "forbidden_mode", f"mode forbidden for session call: {req.mode}"
            )
        return req

    async def _exec_design(
        self,
        fl: _InFlight,
        session: Session,
        content: str,
        history: list[ChatTurn],
        limits: SessionLimits,
    ) -> _Outcome:
        ledger = self.store.get_ledger(session.session_id)
        dp = build_design_prompt(
            system_prompt=DESIGN_SYSTEM_PROMPT,
            ledger=ledger,
            turns=history,
            new_message=content,
            limits=limits,
            ledger_stale=session.session_id in self._stale,
        )
        out = _Outcome(ok=False)
        if dp.over_budget:
            self._warn(
                session.session_id,
                "prompt_over_budget",
                "design prompt exceeds the budget (ledger/message too large)",
                chars=dp.chars,
                limit=limits.design_prompt_chars,
            )
        req = self._invoke_req(session, dp.system_prompt, dp.prompt, limits)
        res = await self.pool.invoke(
            _single(session.active_provider, session.active_model),
            req,
            on_adapter_event=lambda ev: self._on_adapter_event(fl, ev),
        )
        self._record_call(session.session_id, fl.turn_id, "design", res)
        out.result = res
        out.ok = res.ok
        out.error_kind = res.error_kind
        out.detail = res.error_detail
        out.text = res.raw_output if res.ok else (fl.text or res.raw_output)
        return out

    async def _exec_chat(
        self,
        fl: _InFlight,
        session: Session,
        content: str,
        history: list[ChatTurn],
        limits: SessionLimits,
    ) -> _Outcome:
        """CHAT turu (ADR-012 D3): pencere + defter özeti; proje bağlı + okuma açıksa AST dilimi
        (+ sürücü destekliyorsa ``read_only`` dosya araçları, proje kökü, gizli deny kuralları),
        aksi ``text_only`` + taslak dizini. ``workspace_write`` asla kullanılmaz."""
        sid = session.session_id
        project: ProjectRef | None = None
        if session.project_id is not None:
            project = self._resolver.resolve(session.project_id)
            if project is None:
                return _Outcome(
                    ok=False, error_kind="project_not_found", detail="project not registered"
                )
        ledger = self.store.get_ledger(sid)
        stale = sid in self._stale
        access = self._read_access(session, project)
        system = chat_system_prompt(
            self._project_label(project) if project is not None else None, access
        )
        built: list[Any] = []

        def compose(rendered: str) -> str:
            dp = build_chat_prompt(
                system_prompt=system,
                ledger=ledger,
                turns=history,
                new_message=content,
                limits=limits,
                ledger_stale=stale,
                rendered_slice=rendered,
            )
            built.append(dp)
            return dp.prompt

        if project is None or access == "none":
            prompt = compose("")
            req = self._invoke_req(session, built[-1].system_prompt, prompt, limits)
            self._chat_budget_warning(sid, built[-1], limits)
            res = await self.pool.invoke(
                _single(session.active_provider, session.active_model),
                req,
                on_adapter_event=lambda ev: self._on_adapter_event(fl, ev),
            )
            self._record_call(sid, fl.turn_id, "chat", res)
            return _Outcome(
                ok=res.ok,
                text=res.raw_output if res.ok else (fl.text or res.raw_output),
                error_kind=res.error_kind,
                detail=res.error_detail,
                result=res,
            )
        prior: list[str] = []
        for t in history:
            for f in t.referenced_files:
                if f not in prior:
                    prior.append(f)
        neutral = self._drafts.path_for(sid) if access == "tools" else self._drafts.ensure(sid)
        try:
            ar = await run_ask(
                self.pool,
                session=session,
                project=project,
                question=content,
                limits=limits,
                neutral_dir=neutral,
                history=history,
                prior_referenced=prior[-PRIOR_REFERENCED_MAX:],
                context_cache_dir=self._cache_dir,
                timeout_sec=limits.ask_timeout_sec,
                on_adapter_event=lambda ev: self._on_adapter_event(fl, ev),
                # build_chat_prompt ile aynı sistem istemi (DATA_NOTE eklenmiş biçim)
                system_prompt=system if DATA_NOTE in system else f"{system}\n\n{DATA_NOTE}",
                compose=compose,
                file_tools=access == "tools",
            )
        except AskInputError as exc:
            return _Outcome(ok=False, error_kind="invalid_input", detail=str(exc))
        if built:
            self._chat_budget_warning(sid, built[-1], limits)
        self._record_call(sid, fl.turn_id, "chat", ar.result)
        ok = ar.error_kind == "none" and ar.result.ok
        return _Outcome(
            ok=ok,
            text=ar.result.raw_output if ok else (fl.text or ar.result.raw_output),
            error_kind=ar.error_kind,
            detail=ar.result.error_detail,
            result=ar.result,
            referenced=list(ar.referenced_files),
        )

    @staticmethod
    def _project_label(project: ProjectRef) -> str:
        return Path(project.path).name or project.project_id

    def _chat_budget_warning(self, session_id: str, dp: Any, limits: SessionLimits) -> None:
        if dp.uncovered_dropped > 0:
            # P1-F F4: defter (henüz) kapsamadığı turlar pencereden/bütçeden düştü → uyarı
            self._warn(
                session_id,
                "context_truncated",
                "older chat turns are not in the prompt and not yet summarised in the ledger",
                dropped_turns=dp.uncovered_dropped,
                window_turns=limits.chat_window_turns,
            )
        if dp.over_budget:
            self._warn(
                session_id,
                "prompt_over_budget",
                "chat prompt exceeds the budget (ledger/message too large)",
                chars=dp.chars,
                limit=limits.design_prompt_chars,
            )

    async def _exec_ask(
        self,
        fl: _InFlight,
        session: Session,
        content: str,
        history: list[ChatTurn],
        limits: SessionLimits,
    ) -> _Outcome:
        assert session.project_id is not None
        project = self._resolver.resolve(session.project_id)
        if project is None:
            return _Outcome(
                ok=False, error_kind="project_not_found", detail="project not registered"
            )
        neutral = (
            self._drafts.path_for(session.session_id)
            if session.ask_tools
            else self._drafts.ensure(session.session_id)
        )
        prior: list[str] = []
        for t in history:
            for f in t.referenced_files:
                if f not in prior:
                    prior.append(f)
        try:
            ar = await run_ask(
                self.pool,
                session=session,
                project=project,
                question=content,
                limits=limits,
                neutral_dir=neutral,
                history=history,
                prior_referenced=prior[-PRIOR_REFERENCED_MAX:],
                context_cache_dir=self._cache_dir,
                timeout_sec=limits.ask_timeout_sec,
                on_adapter_event=lambda ev: self._on_adapter_event(fl, ev),
            )
        except AskInputError as exc:
            return _Outcome(ok=False, error_kind="invalid_input", detail=str(exc))
        self._record_call(session.session_id, fl.turn_id, "ask", ar.result)
        ok = ar.error_kind == "none" and ar.result.ok
        return _Outcome(
            ok=ok,
            text=ar.result.raw_output if ok else (fl.text or ar.result.raw_output),
            error_kind=ar.error_kind,  # "workspace_refusal" ErrorKind değildir: olduğu gibi taşınır
            detail=ar.result.error_detail,
            result=ar.result,
            referenced=list(ar.referenced_files),
        )

    def _record_call(
        self, session_id: str, turn_id: str | None, kind: Any, result: InvokeResult
    ) -> None:
        """``provider == ""`` (havuz hiç çağırmadı) → satır YAZILMAZ (D9 S5 notu)."""
        if not result.provider:
            return
        try:
            self.store.record_call(
                SessionCall(
                    call_id=uuid.uuid4().hex,
                    session_id=session_id,
                    turn_id=turn_id,
                    kind=kind,
                    provider=result.provider,
                    model_name=result.model or "",
                    tokens_in=result.tokens_in,
                    tokens_out=result.tokens_out,
                    cached_tokens=result.cached_tokens,
                    duration_ms=max(result.duration_ms, 0),
                    error_kind=result.error_kind if result.error_kind != "none" else "none",
                    created_at=self._now(),
                )
            )
        except KeyError:  # oturum silindi
            return

    def _finalize(self, fl: _InFlight, session: Session, out: _Outcome) -> None:
        """Turu kapatır. Depo/yayın hatası olsa bile ``_active`` temizlenir (oturum kilitlenmez);
        hata durumunda tur en iyi çabayla ``failed``/``internal_error`` işaretlenir."""
        if fl.finalized:
            return
        fl.finalized = True
        sid = fl.session_id
        ok = False
        try:
            self._finalize_body(fl, session, out)
            ok = out.ok
        except Exception as exc:
            logger.error("could not close turn (session=%s, exception=%s)", sid, type(exc).__name__)
            logger.debug("could not close turn detail (%s)", sid, exc_info=True)
            self._mark_internal_failure(fl)
        finally:
            if self._active.get(sid) is fl:
                del self._active[sid]
        if ok and session.mode in ("design", "chat") and not self._closing:
            ctask = self._spawn(self._compress(sid, family_changed_=False), sid)
            self._compress_tasks[sid] = ctask

            def _forget(t: "asyncio.Task[Any]", sid: str = sid) -> None:
                if self._compress_tasks.get(sid) is t:
                    del self._compress_tasks[sid]

            ctask.add_done_callback(_forget)

    def _mark_internal_failure(self, fl: _InFlight) -> None:
        """En iyi çaba: tur ``failed``/``internal_error`` yazılır, olay yayılır; hatalar yutulur."""
        sid = fl.session_id
        try:
            self.store.update_turn(
                fl.turn_id, status="failed", error_kind="internal_error", content=fl.text
            )
        except Exception as exc:
            logger.error(
                "could not mark turn failed (session=%s, exception=%s)", sid, type(exc).__name__
            )
            logger.debug("turn failed detail (%s)", sid, exc_info=True)
            return
        try:
            self._emit(
                sid,
                "session.turn_failed",
                {
                    "turn_id": fl.turn_id,
                    "idx": fl.idx,
                    "error_kind": "internal_error",
                    "detail": "internal error while closing turn",
                    "partial_text": fl.text,
                    "interrupted": False,
                    "hints": _hints_for("internal_error"),
                },
            )
        except Exception as exc:
            logger.error(
                "could not emit turn_failed (session=%s, exception=%s)", sid, type(exc).__name__
            )
            logger.debug("turn_failed detail (%s)", sid, exc_info=True)

    def _finalize_body(self, fl: _InFlight, session: Session, out: _Outcome) -> None:
        sid = fl.session_id
        res = out.result
        fields: dict[str, Any] = {"content": out.text}
        if res is not None:
            fields.update(
                tokens_in=res.tokens_in,
                tokens_out=res.tokens_out,
                provider=res.provider or session.active_provider,
                model_name=res.model or session.active_model,
            )
        if out.ok:
            fields.update(status="complete", referenced_files=out.referenced)
            self.store.update_turn(fl.turn_id, **fields)
            self.store.update_session(sid, self._now())
            self._emit(
                sid,
                "session.turn_completed",
                {
                    "turn_id": fl.turn_id,
                    "idx": fl.idx,
                    "content": out.text,
                    "provider": fields.get("provider", session.active_provider),
                    "model": fields.get("model_name", session.active_model),
                    "tokens_in": res.tokens_in if res else None,
                    "tokens_out": res.tokens_out if res else None,
                    "referenced_files": out.referenced,
                },
            )
            if session.mode == "chat" and session.project_id is not None:
                self._propose_task(sid, fl.turn_id, out.text)
        else:
            fields.update(status="failed", error_kind=out.error_kind[:64])
            self.store.update_turn(fl.turn_id, **fields)
            self.store.update_session(sid, self._now())
            self._emit(
                sid,
                "session.turn_failed",
                {
                    "turn_id": fl.turn_id,
                    "idx": fl.idx,
                    "error_kind": out.error_kind,
                    "detail": out.detail[:500],
                    "partial_text": out.text,
                    "interrupted": False,
                    "hints": _hints_for(out.error_kind),
                },
            )

    def _propose_task(self, session_id: str, turn_id: str, text: str) -> None:
        """ADR-012 D4: yanıtta geçerli ``aios-task`` bloğu varsa öneri kaydı + kalıcı
        ``session.task_proposed`` olayı (blok metinde kalır; UI kart çizer). Hata turu bozmaz."""
        parsed = parse_task_block(text)
        if parsed is None:
            return
        task = SessionTask(
            proposal_id=uuid.uuid4().hex[:12],
            session_id=session_id,
            turn_id=turn_id,
            source="model",
            title=parsed.title,
            request=parsed.request,
            created_at=self._now(),
        )
        try:
            self.store.add_task(task)
        except KeyError:  # oturum silindi
            return
        payload = TaskProposal(
            proposal_id=task.proposal_id,
            turn_id=turn_id,
            title=task.title,
            request=task.request,
        )
        self._emit(session_id, "session.task_proposed", payload.model_dump(mode="json"))
        # ADR-013 D1: onay beklemeden BUILD hattında başlat (kapalıysa / kapanıyorsa kart + elle).
        if self._limits().auto_start_tasks and not self._closing and self._run_starter is not None:
            self._spawn(self._auto_start_task(session_id, task.proposal_id, turn_id), session_id)

    def _auto_skip_reason(self, session_id: str) -> TaskAutoSkipReason | None:
        """ADR-013 D6: otomatik başlatmayı engelleyen sınır (yoksa ``None``)."""
        session = self.store.get_session(session_id)
        if session is None or session.status != "active":
            return "session_not_active"
        if any(sid == session_id for sid, _ in self._starting):
            return "task_running"
        tasks = self.store.list_tasks(session_id)
        if self._run_activity is not None and any(
            t.run_id is not None and self._run_activity.is_active(t.run_id) for t in tasks
        ):
            return "task_running"
        started = sum(1 for t in tasks if t.source == "model" and t.run_id is not None)
        if started >= self._limits().max_auto_tasks_per_session:
            return "auto_limit"
        return None

    async def _auto_start_task(self, session_id: str, proposal_id: str, turn_id: str) -> None:
        """Otomatik başlatma (ADR-013 D1/D2/D6). Sınırlara takılırsa başlatmaz, kalıcı
        ``session.task_auto_skipped`` yayar. Çift başlatma ``start_task``'ın 409'uyla engellenir
        (sessiz); başka hata kalıcı ``session.task_start_failed`` olur (yeniden deneme yok)."""
        skip = self._auto_skip_reason(session_id)
        if skip is not None:
            skipped = TaskAutoSkipped(proposal_id=proposal_id, turn_id=turn_id, reason=skip)
            try:
                self.store.set_task_note(session_id, proposal_id, skip_reason=skip)
                self._emit(session_id, "session.task_auto_skipped", skipped.model_dump(mode="json"))
            except Exception as exc:
                logger.error(
                    "could not record task_auto_skipped (session=%s, exception=%s)",
                    session_id,
                    type(exc).__name__,
                )
            return
        try:
            await self.start_task(session_id, proposal_id=proposal_id)
        except SessionError as exc:
            if exc.code in ("task_already_started", "session_not_found", "shutting_down"):
                return
            code = exc.code
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(
                "auto task start crashed (session=%s, exception=%s)", session_id, type(exc).__name__
            )
            code = "internal_error"
        else:
            return
        failed = TaskStartFailed(proposal_id=proposal_id, turn_id=turn_id, code=code)
        try:
            self.store.set_task_note(session_id, proposal_id, start_error=code)
            self._emit(session_id, "session.task_start_failed", failed.model_dump(mode="json"))
        except Exception as exc:
            logger.error(
                "could not emit task_start_failed (session=%s, exception=%s)",
                session_id,
                type(exc).__name__,
            )

    def _finalize_interrupted(self, fl: _InFlight, reason: str) -> None:
        """İptal/kapanış: yarım metin ``interrupted`` olarak saklanır. Idempotent."""
        if fl.finalized:
            return
        fl.finalized = True
        sid = fl.session_id
        try:
            self.store.update_turn(
                fl.turn_id, content=fl.text, status="interrupted", error_kind=reason[:64]
            )
            self.store.update_session(sid, self._now())
            self._emit(
                sid,
                "session.turn_failed",
                {
                    "turn_id": fl.turn_id,
                    "idx": fl.idx,
                    "error_kind": reason,
                    "detail": "tur iptal edildi",
                    "partial_text": fl.text,
                    "interrupted": True,
                    "hints": [],
                },
            )
        finally:
            if self._active.get(sid) is fl:
                del self._active[sid]

    async def _interrupt_turn(self, fl: _InFlight, reason: str) -> None:
        fl.cancel_reason = reason
        if fl.task is not None and not fl.task.done():
            fl.task.cancel()
            await asyncio.wait({fl.task})
        self._finalize_interrupted(fl, reason)  # henüz başlamamış görev için de güvenli

    async def cancel_turn(self, session_id: str) -> None:
        """Uçuştaki turu iptal eder (alt süreç grubu havuz/sürücü iptalinde sonlanır); yarım metin
        ``interrupted`` + ``error_kind="cancelled"``. Tur yoksa 409 ``no_turn_in_progress``."""
        self._require(session_id)
        fl = self._active.get(session_id)
        if fl is None:
            raise SessionError(409, "no_turn_in_progress", "no turn to cancel")
        await self._interrupt_turn(fl, "cancelled")

    # --- model değiştirme ----------------------------------------------------------------------

    async def change_model(self, session_id: str, provider: str, model: str) -> Session:
        """DESIGN'da aile değişirse ÖNCE sıkıştırma (D8), sonra model değişir. Uçuşta tur varsa
        409; geçersiz sağlayıcı/model 422; kapanışta 503 shutting_down; silinirken 409
        session_deleting."""
        if self._closing:
            raise SessionError(503, "shutting_down", "daemon is shutting down")
        s = self._require(session_id)
        if session_id in self._deleting:
            raise SessionError(409, "session_deleting", "oturum siliniyor")
        if session_id in self._active or session_id in self._busy:
            raise SessionError(
                409, "turn_in_progress", "model cannot change while a turn is in flight"
            )
        source = self._validate_model(provider, model)
        if (provider, model) == (s.active_provider, s.active_model):
            return self._with_family(s)
        old_fam = self._family(s.active_provider, s.active_model)
        new_fam = self._family(provider, model)
        changed = family_changed(old_fam, new_fam)
        self._busy.add(session_id)
        try:
            if s.mode in ("design", "chat") and changed:
                # süren arka plan sıkıştırması bitmeden model değişmez (D8: önce sıkıştır)
                bg = self._compress_tasks.get(session_id)
                if bg is not None and not bg.done():
                    await asyncio.wait({bg})
                    self._check_alive(session_id)  # iptal edilen bg "sıkıştırma yapıldı" sayılmaz
                # izlenen görev: shutdown/delete_session iptal edebilir (yarış penceresi yok:
                # _check_alive ile _spawn arasında await yok)
                task = self._spawn(self._compress(session_id, family_changed_=True), session_id)
                try:
                    await asyncio.wait({task})
                except asyncio.CancelledError:
                    # çağıran koptu: izlenen sıkıştırma yetim kalmasın, _busy erken açılmasın
                    task.cancel()
                    # görevin gerçekten bitmesini bekle (aksi halde _busy bir tur erken açılır)
                    with contextlib.suppress(asyncio.CancelledError):
                        await asyncio.wait({task})
                    raise
                self._check_alive(session_id)
                if task.cancelled():
                    raise SessionError(503, "shutting_down", "compression cancelled")
                try:
                    task.result()
                except SessionError:
                    raise
                except Exception as exc:
                    logger.error(
                        "compression unexpected error (%s): %s", session_id, type(exc).__name__
                    )
                    logger.debug("compression error detail (%s)", session_id, exc_info=True)
                    raise SessionError(500, "internal_error", "compression failed") from None
            self.store.update_session(
                session_id,
                self._now(),
                active_provider=provider,
                active_model=model,
                model_source=source,
            )
            self._emit(
                session_id,
                "session.model_changed",
                {
                    "provider": provider,
                    "model": model,
                    "family": new_fam,
                    "previous_provider": s.active_provider,
                    "previous_model": s.active_model,
                    "previous_family": old_fam,
                    "family_changed": changed,
                },
            )
        finally:
            self._busy.discard(session_id)
        return self.get_session(session_id)

    # --- Karar Defteri -------------------------------------------------------------------------

    def _check_alive(self, session_id: str) -> None:
        """Bekleme sonrası: kapanış 503, silinme 409, silinmiş 404."""
        if self._closing:
            raise SessionError(503, "shutting_down", "daemon is shutting down")
        if session_id in self._deleting:
            raise SessionError(409, "session_deleting", "oturum siliniyor")
        if self.store.get_session(session_id) is None:
            raise SessionError(404, "session_not_found", "session not found")

    def _compressor_profile(self) -> Profile:
        profiles = self._policy.current().profiles
        for name in (LEDGER_COMPRESSOR_PROFILE, *FALLBACK_COMPRESSOR_PROFILES):
            p = profiles.get(name)
            if p is not None and p.chain():
                return p
        return Profile(primary=DEFAULT_COMPRESSOR)

    def _persist_draft(self, session_id: str, ledger: DecisionLedger) -> None:
        try:
            self._drafts.write_spec(session_id, ledger.active_spec_markdown)
            self._drafts.write_ledger(session_id, ledger.model_dump_json(indent=2))
        except (OSError, DraftPathError):
            logger.warning("could not write draft files (%s)", session_id)
            logger.debug("draft write detail (%s)", session_id, exc_info=True)

    async def _compress(self, session_id: str, *, family_changed_: bool) -> CompressOutcome | None:
        """Tetik denetimi + tek sıkıştırma denemesi. ``None`` → denenmedi. Oturum başına tek
        sıkıştırma; başarısızlıktan sonra en az 1 yeni kullanıcı turu gelmeden yeniden denenmez."""
        if session_id in self._compressing:
            return None
        session = self.store.get_session(session_id)
        if session is None or session.mode not in ("design", "chat"):
            return None
        limits = self._limits()
        turns = self.store.list_turns(session_id, limit=10_000)
        ledger = self.store.get_ledger(session_id)
        if session.mode == "chat":
            # ADR-012 D3: yalnız pencereden düşen tur varken (aile değişimi dahil; P1 notu)
            if not should_compress_chat(turns, ledger, limits):
                return None
        elif not should_compress(turns, ledger, limits, family_changed=family_changed_):
            return None
        users = self.store.count_turns(session_id, "user")
        failed_at = self._compress_failed_at.get(session_id)
        if failed_at is not None and users <= failed_at:
            return None
        self._compressing.add(session_id)
        try:
            out = await compress_ledger(
                self.pool,
                self._compressor_profile(),
                limits,
                prev=ledger,
                turns=turns,
                workdir=self._drafts.ensure(session_id),
                now=self._now(),
            )
            if out.result is not None:
                self._record_call(session_id, None, "ledger_compress", out.result)
            self._handle_compress(session_id, ledger, out, users)
            return out
        finally:
            self._compressing.discard(session_id)

    def _handle_compress(
        self, session_id: str, prev: DecisionLedger | None, out: CompressOutcome, users: int
    ) -> None:
        if out.status == "updated" and out.ledger is not None:
            try:
                self.store.save_ledger(session_id, out.ledger, "llm")
            except (
                ValueError
            ):  # araya başka revizyon girdi (ör. bulgu işlendi): sonraki tetikte yeniden
                logger.info("ledger conflict, compression result discarded (%s)", session_id)
                return
            except KeyError:
                return
            self._stale.discard(session_id)
            self._compress_failed_at.pop(session_id, None)
            self._persist_draft(session_id, out.ledger)
            diff = decisions_diff(prev or empty_ledger(out.ledger.updated_at), out.ledger)
            self._emit(
                session_id,
                "session.ledger_updated",
                {
                    "revision": out.ledger.revision,
                    "reason": "llm",
                    "based_on_turn_idx": out.ledger.based_on_turn_idx,
                    "added": diff.added,
                    "removed": diff.removed,
                    "dropped": list(out.dropped),
                },
            )
        elif out.degraded:
            self._stale.add(session_id)
            self._compress_failed_at[session_id] = users
            self._warn(
                session_id,
                "ledger_degraded",
                "ledger compression failed; fell back to sliding window",
                detail=out.detail,
            )
        elif out.status == "rejected":
            self._warn(
                session_id,
                "ledger_update_rejected",
                "rejected because compression would silently drop decisions; old ledger kept",
                dropped=list(out.dropped),
            )
        # invalid / skipped: eski defter korunur, olay yok (D8 bozulma koruması 1)

    def get_ledger(self, session_id: str) -> DecisionLedger | None:
        self._require(session_id)
        return self.store.get_ledger(session_id)

    def ledger_revisions(self, session_id: str) -> list[Any]:
        self._require(session_id)
        return list(self.store.list_ledger_revisions(session_id))

    def revert_ledger(self, session_id: str, revision: int) -> DecisionLedger:
        """Eski revizyonun içeriğiyle YENİ revizyon üretir (``reason="manual"``)."""
        self._require(session_id)
        current = self.store.get_ledger(session_id)
        target = self.store.get_ledger_revision(session_id, revision)
        if current is None or target is None:
            raise SessionError(404, "revision_not_found", f"revision not found: {revision}")
        new = revert_to(current, target, self._now())
        self.store.save_ledger(session_id, new, "manual")
        self._persist_draft(session_id, new)
        self._emit(
            session_id,
            "session.ledger_updated",
            {
                "revision": new.revision,
                "reason": "manual",
                "based_on_turn_idx": new.based_on_turn_idx,
                "added": [],
                "removed": [],
                "dropped": [],
            },
        )
        return new

    # --- eleştiri ------------------------------------------------------------------------------

    def _begin_critique(self, session_id: str) -> None:
        if session_id in self._critiquing:
            raise SessionError(
                409, "critique_in_progress", "a critique is already running in this session"
            )
        self._critiquing.add(session_id)

    def _preflight_critique(self, session: Session) -> DecisionLedger:
        if self._closing:
            raise SessionError(503, "shutting_down", "daemon is shutting down")
        if session.session_id in self._deleting:
            raise SessionError(409, "session_deleting", "oturum siliniyor")
        if session.mode not in ("design", "chat"):
            raise SessionError(
                422, "not_design_session", "critique is only available in a design/chat session"
            )
        ledger = self.store.get_ledger(session.session_id)
        if ledger is None:
            raise SessionError(422, "no_ledger", "no Decision Ledger to critique yet")
        profile = critic_profile(self._policy.current().profiles)
        active = self._family(session.active_provider, session.active_model)
        registered = [r for r in profile.chain() if self.pool.family_of(r.provider) is not None]
        cands = resolve_candidates(registered, self.pool.family_of)
        if pick_cross_family(active, cands) is None:
            raise SessionError(409, "no_cross_family", "no cross-family critic available")
        return ledger

    async def _do_critique(self, session: Session, ledger: DecisionLedger) -> CritiqueCard:
        sid = session.session_id
        limits = self._limits()
        if self.store.get_session(sid) is None:  # silinmiş oturum için taslak dizini yaratılmaz
            raise SessionError(404, "session_not_found", "session not found")
        out = await run_critique(
            self.pool,
            critic_profile(self._policy.current().profiles),
            limits,
            session_id=sid,
            critique_id=uuid.uuid4().hex,
            ledger=ledger,
            active_provider=session.active_provider,
            active_model=session.active_model,
            workdir=self._drafts.ensure(sid),
            now=self._now(),
        )
        if out.result is not None:
            self._record_call(sid, None, "design_critique", out.result)
        if out.conflict:
            raise SessionError(
                409, "no_cross_family", out.detail or "no cross-family critic available"
            )
        if out.status == "schema_error":
            raise SessionError(
                502, "critique_schema_error", out.detail or "critic returned invalid output"
            )
        if out.status != "ok" or out.card is None:
            raise SessionError(
                502,
                "critique_failed",
                f"{out.error_kind}: {out.detail}"[:300],
                error_kind=out.error_kind,
            )
        card = out.card
        self.store.add_critique(card)
        turn = ChatTurn(
            turn_id=uuid.uuid4().hex,
            session_id=sid,
            idx=self.store.next_turn_idx(sid),
            role="critique",
            content=card.summary,
            provider=card.critic_provider,
            model_name=card.critic_model_name,
            created_at=card.created_at,
        )
        self.store.add_turn(turn)
        self._emit(
            sid,
            "session.critique_ready",
            {"critique_id": card.critique_id, "card": card.model_dump(mode="json")},
        )
        return card

    async def critique(self, session_id: str) -> CritiqueCard:
        """Çapraz aile eleştirisi (bekler). 409 no_cross_family, 422 no_ledger/not_design_session,
        409 critique_in_progress/session_deleting, 502 critique_failed/critique_schema_error,
        503 shutting_down."""
        session = self._require(session_id)
        ledger = self._preflight_critique(session)
        self._begin_critique(session_id)
        try:
            return await self._do_critique(session, ledger)
        finally:
            self._critiquing.discard(session_id)

    def start_critique(self, session_id: str) -> None:
        """REST 202: ön denetimler SENKRON (409/422 hemen), eleştiri arka planda; kart
        ``critique_ready`` ile gelir, hata ``limit_warning(code="critique_failed")`` olur."""
        self._loop = asyncio.get_running_loop()
        session = self._require(session_id)
        ledger = self._preflight_critique(session)
        self._begin_critique(session_id)

        async def _bg() -> None:
            try:
                await self._do_critique(session, ledger)
            except SessionError as exc:
                self._warn(session_id, "critique_failed", exc.message, error_code=exc.code)
            except Exception as exc:
                logger.error(
                    "critique raised an unexpected error (session=%s, exception=%s)",
                    session_id,
                    type(exc).__name__,
                )
                logger.debug("critique error detail (%s)", session_id, exc_info=True)
                self._warn(session_id, "critique_failed", "unexpected error", error_code="internal")

        # temizlik done-callback'te: görev ilk adımdan önce iptal edilse de çalışır
        coro = _bg()
        try:
            task = self._spawn(coro, session_id)
        except BaseException:
            coro.close()
            self._critiquing.discard(session_id)
            raise
        task.add_done_callback(lambda _t: self._critiquing.discard(session_id))

    def apply_critique_finding(
        self, session_id: str, critique_id: str, finding_index: int
    ) -> ApplyFindingResult:
        """Karar Defterine İşle: eklendiyse yeni revizyon (``reason="finding"``); benzeri varsa
        defter değişmez, ``added=False`` ("zaten var")."""
        self._require(session_id)
        card = self.store.get_critique(session_id, critique_id)
        if card is None:
            raise SessionError(404, "critique_not_found", "critique not found")
        if not 0 <= finding_index < len(card.findings):
            raise SessionError(422, "finding_index_out_of_range", "invalid finding index")
        ledger = self.store.get_ledger(session_id)
        if ledger is None:
            raise SessionError(422, "no_ledger", "no Decision Ledger")
        now = self._now()
        try:
            new, added = apply_finding(ledger, card.findings[finding_index], now)
        except FindingApplyError as exc:
            raise SessionError(409, "ledger_full", str(exc)) from exc
        if not added:
            return ApplyFindingResult(ledger, False, "This item is already in the ledger")
        self.store.save_ledger(session_id, new, "finding")
        self._persist_draft(session_id, new)
        self._emit(
            session_id,
            "session.ledger_updated",
            {
                "revision": new.revision,
                "reason": "finding",
                "based_on_turn_idx": new.based_on_turn_idx,
                "added": [],
                "removed": [],
                "dropped": [],
                "critique_id": critique_id,
                "finding_index": finding_index,
            },
        )
        return ApplyFindingResult(new, True, "Finding applied to the ledger")

    # --- Promote -------------------------------------------------------------------------------

    def _need_promoter(self) -> Promoter:
        if self._promoter is None:
            raise SessionError(503, "promote_unavailable", "Promote is not configured")
        return self._promoter

    async def promote_prepare(self, session_id: str, req: PromotePrepareRequest) -> PromotePlan:
        promoter = self._need_promoter()
        session = self._require(session_id)
        ledger = self.store.get_ledger(session_id) or empty_ledger(self._now())
        try:
            return await promoter.prepare(session, ledger, req)
        except PromoteError as exc:
            raise SessionError(exc.status, exc.code, exc.message) from exc

    async def promote_confirm(self, session_id: str, req: PromoteConfirmRequest) -> PromoteResponse:
        """Başarılıysa ``sessions.promoted_project_id`` (proje kimliği) ve koşu başladıysa
        ``promoted_run_id`` yazılır."""
        promoter = self._need_promoter()
        session = self._require(session_id)
        try:
            resp = await promoter.confirm(session, req)
        except PromoteError as exc:
            raise SessionError(exc.status, exc.code, exc.message) from exc
        fields: dict[str, Any] = {}
        if resp.run_id:
            fields["promoted_run_id"] = resp.run_id
        if resp.project_id:
            fields["promoted_project_id"] = resp.project_id
        if fields:
            self.store.update_session(session_id, self._now(), **fields)
        return resp

    # --- sohbetten görev (ADR-012 D4) -----------------------------------------------------------

    def list_tasks(self, session_id: str) -> list[SessionTask]:
        self._require(session_id)
        return self.store.list_tasks(session_id)

    def _task_source(
        self,
        session_id: str,
        proposal_id: str | None,
        turn_id: str | None,
        request: str | None,
    ) -> tuple[str, SessionTask | None, str, str, str | None]:
        """(çift başlatma anahtarı, mevcut öneri | None, başlık, istek, tur kimliği)."""
        given = [x for x in (proposal_id, turn_id, request) if x is not None]
        if len(given) != 1:
            raise SessionError(
                422,
                "invalid_task_request",
                "exactly one of proposal_id, turn_id or request must be given",
            )
        if proposal_id is not None:
            task = self.store.get_task(session_id, proposal_id)
            if task is None:
                raise SessionError(404, "proposal_not_found", "task proposal not found")
            if task.run_id is not None:
                raise SessionError(409, "task_already_started", "task already started")
            return f"p:{proposal_id}", task, task.title, task.request, task.turn_id
        if turn_id is not None:
            turn = self.store.get_turn(turn_id)
            if turn is None or turn.session_id != session_id:
                raise SessionError(404, "turn_not_found", "turn not found")
            if turn.role != "user":
                raise SessionError(422, "not_user_turn", "only a user message can become a task")
            existing = self.store.task_for_turn(session_id, turn_id, "manual")
            if existing is not None and existing.run_id is not None:
                raise SessionError(409, "task_already_started", "task already started")
            ledger = self.store.get_ledger(session_id)
            spec = ledger.active_spec_markdown if ledger is not None else ""
            text = manual_task_request(turn.content, spec)
            if not text.strip():
                raise SessionError(422, "empty_task", "task request is empty")
            return f"t:{turn_id}", existing, title_from_text(turn.content), text, turn_id
        assert request is not None
        text = request.strip()
        if not text:
            raise SessionError(422, "empty_task", "task request is empty")
        if len(text) > TASK_REQUEST_MAX_CHARS:
            raise SessionError(
                413, "task_too_large", f"task request exceeds {TASK_REQUEST_MAX_CHARS} characters"
            )
        return f"r:{uuid.uuid4().hex}", None, title_from_text(text), text, None

    async def start_task(
        self,
        session_id: str,
        *,
        proposal_id: str | None = None,
        turn_id: str | None = None,
        request: str | None = None,
    ) -> TaskStartResult:
        """Onaylanan görevi BUILD hattında başlatır (``RunStarter``; ADR-012 D4). Hatalar:
        404 session_not_found/proposal_not_found/turn_not_found/project_not_found,
        409 project_required/task_already_started/session_deleting, 413 task_too_large,
        (silme ucu bu sırada 409 task_starting döner),
        422 invalid_task_request/not_user_turn/empty_task, 502 build_start_failed,
        503 tasks_unavailable/shutting_down. Onaysız koşu başlamaz (yalnız bu uç başlatır)."""
        if self._closing:
            raise SessionError(503, "shutting_down", "daemon is shutting down")
        session = self._require(session_id)
        if session_id in self._deleting:
            raise SessionError(409, "session_deleting", "oturum siliniyor")
        if self._run_starter is None:
            raise SessionError(503, "tasks_unavailable", "task start is not configured")
        if session.project_id is None:
            raise SessionError(
                409, "project_required", "a task needs a session bound to a registered project"
            )
        if self._resolver.resolve(session.project_id) is None:
            raise SessionError(404, "project_not_found", "session's project is not registered")
        key, existing, title, text, src_turn = self._task_source(
            session_id, proposal_id, turn_id, request
        )
        slot = (session_id, key)
        if slot in self._starting:
            raise SessionError(409, "task_already_started", "task is already being started")
        self._starting.add(slot)
        try:
            try:
                run_id = await self._run_starter.start(session.project_id, text)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "task start failed (session=%s, exception=%s)", session_id, type(exc).__name__
                )
                raise SessionError(
                    502, "build_start_failed", f"could not start BUILD: {type(exc).__name__}"
                ) from exc
            now = self._now()
            if existing is None:
                existing = SessionTask(
                    proposal_id=uuid.uuid4().hex[:12],
                    session_id=session_id,
                    turn_id=src_turn,
                    source="manual",
                    title=title,
                    request=text,
                    created_at=now,
                )
                try:
                    self.store.add_task(existing)
                except KeyError:
                    raise SessionError(404, "session_not_found", "session not found") from None
            try:
                self.store.mark_task_started(session_id, existing.proposal_id, run_id, now)
            except KeyError:  # oturum bu sırada silindi (koşu başladı; kayıt yok)
                raise SessionError(404, "session_not_found", "session not found") from None
            except ValueError:
                raise SessionError(409, "task_already_started", "task already started") from None
            payload = TaskStarted(
                proposal_id=existing.proposal_id,
                turn_id=existing.turn_id,
                source=existing.source,
                run_id=run_id,
                project_id=session.project_id,
                title=existing.title,
            )
            self._emit(session_id, "session.task_started", payload.model_dump(mode="json"))
        finally:
            self._starting.discard(slot)
        return TaskStartResult(
            run_id=run_id, proposal_id=existing.proposal_id, title=existing.title
        )

    # --- kullanım ------------------------------------------------------------------------------

    def usage(self, days: int = 7) -> SessionUsage:
        return self.store.usage(self._now() - timedelta(days=days))


__all__ = [
    "ApplyFindingResult",
    "SessionError",
    "SessionService",
    "Subscription",
    "SubscriptionOverflowError",
    "TaskStartResult",
    "TurnStarted",
]
