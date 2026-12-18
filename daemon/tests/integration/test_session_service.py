"""SessionService (ADR-008 S5): mock sürücülerle tur yaşam döngüsü, akış, sıkıştırma, eleştiri.

Gerçek LLM yok. ``claude_cli``/``antigravity_cli`` adlı iki MockAdapter (aileler anthropic/google):
varsayılan profil zincirleri (sonnet / haiku / google pro) gerçek adlarla çalışır.
"""

import asyncio
import json
import threading
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from aios_daemon.contracts.config import (
    ModelRef,
    Profile,
    ProviderConfig,
    RoutingPolicy,
    RoutingRules,
    SessionLimits,
)
from aios_daemon.contracts.drivers import (
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
)
from aios_daemon.contracts.session import (
    DecisionLedger,
    PromoteConfirmRequest,
    PromotePrepareRequest,
    PromoteResponse,
    Session,
    SessionEvent,
    SessionTime,
)
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter, MockStep
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.session.drafts import DraftStore
from aios_daemon.session.ports import ProjectRef
from aios_daemon.session.promoter import PromoteError, Promoter
from aios_daemon.session.service import (
    SessionError,
    SessionService,
    Subscription,
    SubscriptionOverflowError,
)
from aios_daemon.session.store import SessionStore

T0 = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
LEDGER_JSON: dict[str, Any] = {
    "decided_items": ["SQLite kullan"],
    "rejected_ideas": [],
    "open_questions": ["Kimlik doğrulama?"],
    "revised_decisions": [],
    "active_spec_markdown": "# Spec\nSQLite ile başla",
}
CRITIQUE_JSON: dict[str, Any] = {
    "summary": "özet",
    "findings": [
        {"severity": "critical", "title": "Tek nokta hatası", "detail": "yedek yok"},
        {"severity": "simplification", "title": "Kuyruğu kaldır", "detail": "gereksiz"},
    ],
}


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def now(self) -> SessionTime:
        self.t += timedelta(seconds=1)
        return self.t


class Policy:
    def __init__(self, limits: SessionLimits, profiles: dict[str, Profile]) -> None:
        self.limits = limits
        self.profiles = profiles

    def current(self) -> RoutingPolicy:
        return RoutingPolicy(
            policy_revision="r1",
            profiles=self.profiles,
            routing_rules=RoutingRules(by_category={}),
            sessions=self.limits,
        )


class Resolver:
    def __init__(self, projects: dict[str, ProjectRef]) -> None:
        self.projects = projects

    def resolve(self, project_id: str) -> ProjectRef | None:
        return self.projects.get(project_id)


def _text(provider: str, text: str, kind: ErrorKind = "none") -> InvokeResult:
    return InvokeResult(
        provider=provider,
        model="m",
        raw_output=text,
        exit_code=0 if kind == "none" else 1,
        duration_ms=7,
        tokens_in=10,
        tokens_out=5,
        error_kind=kind,
        error_detail="" if kind == "none" else f"{kind} detayı",
    )


class Brain:
    """claude_cli mock davranışı: istek türüne göre sohbet / sıkıştırma yanıtı."""

    def __init__(self) -> None:
        self.chat_error: ErrorKind = "none"
        self.compress_error: ErrorKind = "none"
        self.gate: asyncio.Event | None = None
        self.prompts: list[str] = []
        self.compress_calls = 0
        self.chat_calls = 0

    async def __call__(self, req: InvokeRequest) -> InvokeResult:
        if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
            self.compress_calls += 1
            if self.compress_error != "none":
                return _text("claude_cli", "", self.compress_error)
            return _text("claude_cli", json.dumps(LEDGER_JSON))
        self.chat_calls += 1
        self.prompts.append(req.prompt)
        if self.gate is not None:
            await self.gate.wait()
        if self.chat_error != "none":
            return _text("claude_cli", "", self.chat_error)
        return _text("claude_cli", f"yanıt-{self.chat_calls}")


def _set_script(adapter: MockAdapter, step: MockStep) -> None:
    adapter._script = [step]  # pyright: ignore[reportPrivateUsage]


def _const(provider: str, text: str, kind: ErrorKind = "none") -> MockStep:
    def step(req: InvokeRequest) -> InvokeResult:
        del req
        return _text(provider, text, kind)

    return step


class RefusingAdapter(MockAdapter):
    def workspace_refusal(self, workdir: Path) -> str | None:
        return "çalışma dizininde .gemini var"


class Env:
    def __init__(
        self,
        tmp: Path,
        *,
        limits: SessionLimits | None = None,
        profiles: dict[str, Profile] | None = None,
        deltas: tuple[str, ...] = (),
        google: bool = True,
        claude_cls: type[MockAdapter] = MockAdapter,
    ) -> None:
        self.tmp = tmp
        self.brain = Brain()
        self.claude = claude_cls("claude_cli", "anthropic", script=[self.brain], deltas=deltas)
        self.google_brain_calls = 0
        self.google = MockAdapter("antigravity_cli", "google", script=[self._google])
        adapters: dict[str, ProviderAdapter] = {"claude_cli": self.claude}
        cfgs = {
            "claude_cli": ProviderConfig(
                driver="mock", models={"sonnet": "s", "haiku": "h", "opus": "o"}
            ),
        }
        if google:
            adapters["antigravity_cli"] = self.google
            cfgs["antigravity_cli"] = ProviderConfig(
                driver="mock", models={"pro": "p", "flash": "f"}
            )
        self.pool = ProviderPool(adapters, cfgs)
        self.store = SessionStore(tmp / "sessions.db")
        self.clock = Clock()
        self.repo = tmp / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src" / "engine.py").write_text(
            "class Engine:\n    def start(self) -> int:\n        return 1\n", encoding="utf-8"
        )
        self.resolver = Resolver(
            {"demo": ProjectRef("demo", str(self.repo), (), ".aios/context.md")}
        )
        self.drafts = DraftStore(tmp / "drafts")
        self.policy = Policy(limits or SessionLimits(), profiles or {})
        self.svc = self.make(None)

    def make(self, promoter: Promoter | None) -> SessionService:
        return SessionService(
            self.store,
            self.pool,
            policy=self.policy,
            resolver=self.resolver,
            clock=self.clock,
            drafts=self.drafts,
            providers=self.pool_cfgs(),
            promoter=promoter,
            context_cache_dir=self.tmp / "cache",
        )

    def pool_cfgs(self) -> dict[str, ProviderConfig]:
        out = {
            "claude_cli": ProviderConfig(
                driver="mock", models={"sonnet": "s", "haiku": "h", "opus": "o"}
            )
        }
        if "antigravity_cli" in self.pool._adapters:  # pyright: ignore[reportPrivateUsage]
            out["antigravity_cli"] = ProviderConfig(
                driver="mock", models={"pro": "p", "flash": "f"}
            )
        return out

    def _google(self, req: InvokeRequest) -> InvokeResult:
        self.google_brain_calls += 1
        return _text("antigravity_cli", json.dumps(CRITIQUE_JSON))

    def design(self) -> Session:
        return self.svc.create_session("design")

    def ask(self, **kw: Any) -> Session:
        return self.svc.create_session("ask", project_id="demo", **kw)

    async def turn(self, sid: str, content: str = "merhaba") -> None:
        self.svc.send_turn(sid, content)
        await self.svc.wait_idle()

    def events(self, sid: str) -> list[tuple[int, str, dict[str, Any]]]:
        return [(s, t, p) for s, t, p, _ in self.store.events_after(sid, 0)]

    def types(self, sid: str) -> list[str]:
        return [t for _, t, _ in self.events(sid)]

    def calls(self) -> list[tuple[str, str, str]]:
        rows = self.store._db.execute(  # pyright: ignore[reportPrivateUsage]
            "SELECT kind, provider, error_kind FROM session_calls ORDER BY created_at, call_id"
        ).fetchall()
        return [(r["kind"], r["provider"], r["error_kind"]) for r in rows]


def run(fn: Callable[[Env], Coroutine[Any, Any, None]], tmp: Path, **kw: Any) -> None:
    async def main() -> None:
        env = Env(tmp, **kw)
        await env.svc.startup()
        try:
            await fn(env)
        finally:
            await env.svc.shutdown()
            env.store.close()

    asyncio.run(main())


async def _until(cond: Callable[[], bool], what: str = "koşul") -> None:
    for _ in range(6000):  # en çok ~30 sn
        if cond():
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"zaman aşımı: {what}")


async def _collect(sub: Subscription, until_type: str) -> list[SessionEvent]:
    out: list[SessionEvent] = []

    async def go() -> None:
        async for ev in sub:
            out.append(ev)
            if ev.type == until_type:
                return

    await asyncio.wait_for(go(), 5)
    return out


# --- oturum yaşam döngüsü -------------------------------------------


def test_create_list_get_update_delete(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        d = env.design()
        assert d.active_provider == "claude_cli" and d.active_model == "sonnet"
        assert d.active_family == "anthropic"
        assert (tmp_path / "drafts" / d.session_id).is_dir()
        a = env.ask()
        assert a.ask_tools is True and a.project_id == "demo"
        assert {s.session_id for s in env.svc.list_sessions()} == {d.session_id, a.session_id}
        assert [s.session_id for s in env.svc.list_sessions(drafts_only=True)] == [d.session_id]
        up = env.svc.update_session(d.session_id, title="T", status="archived")
        assert up.title == "T" and up.status == "archived"
        with pytest.raises(SessionError) as ei:
            env.svc.send_turn(d.session_id, "x")
        assert ei.value.status == 409 and ei.value.code == "session_archived"
        left = await env.svc.delete_session(d.session_id)
        assert left == [] and env.store.get_session(d.session_id) is None
        assert not (tmp_path / "drafts" / d.session_id).exists()
        with pytest.raises(SessionError) as ei2:
            env.svc.get_session(d.session_id)
        assert ei2.value.status == 404

    run(body, tmp_path)


def test_create_validation(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        cases: list[tuple[dict[str, Any], int, str]] = [
            ({"mode": "ask"}, 422, "project_required"),
            ({"mode": "ask", "project_id": "yok"}, 404, "project_not_found"),
            ({"mode": "design", "provider": "nope", "model": "x"}, 422, "unknown_provider"),
            ({"mode": "design", "provider": "claude_cli", "model": "x"}, 422, "unknown_model"),
            ({"mode": "design", "provider": "claude_cli"}, 422, "model_required"),
        ]
        for kw, status, code in cases:
            with pytest.raises(SessionError) as ei:
                env.svc.create_session(**kw)
            assert (ei.value.status, ei.value.code) == (status, code)
        s = env.svc.create_session("design", provider="antigravity_cli", model="pro")
        assert s.active_family == "google"

    run(body, tmp_path)


def test_unsupported_sandbox_provider_rejected(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.pool._adapters["claude_cli"].capabilities.supports_readonly_sandbox = False  # pyright: ignore[reportPrivateUsage]
        with pytest.raises(SessionError) as ei:
            env.svc.create_session("design")
        assert ei.value.code == "provider_unsupported"

    run(body, tmp_path)


def test_default_model_from_profile(tmp_path: Path) -> None:
    prof = {"design_default": Profile(primary=ModelRef(provider="antigravity_cli", model="flash"))}

    async def body(env: Env) -> None:
        s = env.design()
        assert (s.active_provider, s.active_model) == ("antigravity_cli", "flash")

    run(body, tmp_path, profiles=prof)


# --- tur akışı ------------------------------------------------------


def test_design_turn_success_persistent_events_and_call_row(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        started = env.svc.send_turn(s.session_id, "bir tasarım")
        assert started.assistant_idx == started.user_idx + 1
        await env.svc.wait_idle()
        turns = env.store.list_turns(s.session_id)
        assert [(t.role, t.status) for t in turns] == [
            ("user", "complete"),
            ("assistant", "complete"),
        ]
        assert turns[1].content == "yanıt-1" and turns[1].tokens_out == 5
        assert env.types(s.session_id) == ["session.turn_started", "session.turn_completed"]
        done = env.events(s.session_id)[-1][2]
        assert done["content"] == "yanıt-1" and done["turn_id"] == started.turn_id
        assert env.calls() == [("design", "claude_cli", "none")]
        # tüm oturum çağrıları yalnız text_only / read_only
        assert {r.mode for r in env.claude.calls + env.google.calls} <= {"text_only", "read_only"}
        assert env.claude.calls[0].mode == "text_only" and env.claude.calls[0].stream_text

    run(body, tmp_path)


def test_deltas_streamed_not_persisted_ring_overflow_and_replay(tmp_path: Path) -> None:
    chunks = tuple(c * 400 for c in "abcde")  # 2000 karakter; halka 1000 → son 2 parça

    async def body(env: Env) -> None:
        env.brain.gate = asyncio.Event()
        s = env.design()
        live = env.svc.subscribe(s.session_id)
        env.svc.send_turn(s.session_id, "akış")
        await _until(lambda: (env.svc.in_flight(s.session_id) or _Zero()).offset == 2000, "delta")
        # kalıcı olay yok, yalnız turn_started
        assert env.types(s.session_id) == ["session.turn_started"]
        snap = env.svc.snapshot(s.session_id)
        assert snap.in_flight is not None and snap.in_flight.text_so_far == "".join(chunks)
        assert snap.last_seq == 1
        # yeniden bağlanan istemci: kalıcı olaylar + halkadaki son deltalar
        re = env.svc.subscribe(s.session_id, since_seq=0)
        env.brain.gate.set()
        got = await _collect(re, "session.turn_completed")
        deltas = [e for e in got if e.type == "session.message_delta"]
        assert [d.payload["offset"] for d in deltas] == [1200, 1600]  # 3 parça > 1000 → 2 kalır
        assert all(d.seq is None for d in deltas)
        assert got[0].type == "session.turn_started"
        # canlı abone tüm deltaları aldı
        all_live = await _collect(live, "session.turn_completed")
        assert [e.payload["offset"] for e in all_live if e.type == "session.message_delta"] == [
            0,
            400,
            800,
            1200,
            1600,
        ]
        # sonraki yeniden bağlanma: tur bitti, halka temiz → delta yok
        late = env.svc.subscribe(s.session_id, since_seq=0)
        late.close()
        assert env.types(s.session_id) == ["session.turn_started", "session.turn_completed"]

    run(body, tmp_path, deltas=chunks, limits=SessionLimits(delta_ring_chars=1000))


class _Zero:
    offset = 0


def test_subscribe_since_seq_and_unknown(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        await env.turn(s.session_id)
        sub = env.svc.subscribe(s.session_id, since_seq=1)
        ev = await asyncio.wait_for(sub.__anext__(), 1)
        assert ev.seq == 2 and ev.type == "session.turn_completed"
        sub.close()
        with pytest.raises(StopAsyncIteration):
            await sub.__anext__()
        with pytest.raises(SessionError) as ei:
            env.svc.subscribe("0123456789ab")
        assert ei.value.status == 404

    run(body, tmp_path)


def test_subscription_overflow(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        sub = env.svc.subscribe(s.session_id)
        ev = SessionEvent(
            session_id=s.session_id, seq=None, type="session.message_delta", payload={}, ts=T0
        )
        for _ in range(5_001):
            sub.push(ev)
        with pytest.raises(SubscriptionOverflowError):
            await sub.__anext__()

    run(body, tmp_path)


def test_delta_from_foreign_thread(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.gate = asyncio.Event()
        s = env.design()
        env.svc.send_turn(s.session_id, "x")
        await _until(lambda: env.brain.chat_calls == 1, "çağrı")
        fl = env.svc._active[s.session_id]  # pyright: ignore[reportPrivateUsage]
        ev = NormalizedEvent(kind="message_delta", summary="dış", raw_meta={"offset": 0})
        t = threading.Thread(target=env.svc._on_adapter_event, args=(fl, ev))  # pyright: ignore[reportPrivateUsage]
        t.start()
        t.join()
        await _until(
            lambda: (env.svc.in_flight(s.session_id) or _Zero()).offset == 3, "iş parçacığı"
        )
        env.brain.gate.set()
        await env.svc.wait_idle()

    run(body, tmp_path)


def test_concurrent_turn_rejected(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.gate = asyncio.Event()
        s = env.design()
        env.svc.send_turn(s.session_id, "ilk")
        with pytest.raises(SessionError) as ei:
            env.svc.send_turn(s.session_id, "ikinci")
        assert (ei.value.status, ei.value.code) == (409, "turn_in_progress")
        with pytest.raises(SessionError) as ei2:
            await env.svc.change_model(s.session_id, "claude_cli", "opus")
        assert ei2.value.code == "turn_in_progress"
        env.brain.gate.set()
        await env.svc.wait_idle()
        env.svc.send_turn(s.session_id, "üçüncü")  # artık serbest
        await env.svc.wait_idle()
        assert env.store.count_turns(s.session_id, "user") == 2

    run(body, tmp_path)


def test_global_concurrency_limit(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.gate = asyncio.Event()
        a, b = env.design(), env.design()
        env.svc.send_turn(a.session_id, "x")
        with pytest.raises(SessionError) as ei:
            env.svc.send_turn(b.session_id, "y")
        assert (ei.value.status, ei.value.code) == (429, "too_many_turns")
        env.brain.gate.set()
        await env.svc.wait_idle()

    run(body, tmp_path, limits=SessionLimits(max_concurrent_turns=1))


def test_cancel_turn_marks_interrupted(tmp_path: Path) -> None:
    chunks = ("yarım ", "metin")

    async def body(env: Env) -> None:
        env.brain.gate = asyncio.Event()  # asla açılmaz
        s = env.design()
        sub = env.svc.subscribe(s.session_id)
        started = env.svc.send_turn(s.session_id, "iptal")
        await _until(lambda: (env.svc.in_flight(s.session_id) or _Zero()).offset == 11, "delta")
        await env.svc.cancel_turn(s.session_id)
        t = env.store.get_turn(started.turn_id)
        assert t is not None
        assert (t.status, t.error_kind, t.content) == ("interrupted", "cancelled", "yarım metin")
        assert env.svc.in_flight(s.session_id) is None
        ev = env.events(s.session_id)[-1]
        assert ev[1] == "session.turn_failed" and ev[2]["interrupted"] is True
        assert ev[2]["error_kind"] == "cancelled"
        got = await _collect(sub, "session.turn_failed")
        assert got[-1].payload["partial_text"] == "yarım metin"
        assert env.calls() == []  # çağrı sonuçlanmadı → satır yok
        with pytest.raises(SessionError) as ei:
            await env.svc.cancel_turn(s.session_id)
        assert (ei.value.status, ei.value.code) == (409, "no_turn_in_progress")
        env.brain.gate = None
        await env.turn(s.session_id, "tekrar")  # iptalden sonra yeni tur kabul edilir
        assert env.store.list_turns(s.session_id)[-1].status == "complete"

    run(body, tmp_path, deltas=chunks)


def test_cancel_before_task_starts(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        started = env.svc.send_turn(s.session_id, "hemen")
        await env.svc.cancel_turn(s.session_id)  # görev henüz hiç çalışmadı
        t = env.store.get_turn(started.turn_id)
        assert t is not None and t.status == "interrupted"

    run(body, tmp_path)


def test_limits(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        for text, status, code in (
            ("  ", 422, "empty_message"),
            ("x" * 101, 413, "message_too_large"),
        ):
            with pytest.raises(SessionError) as ei:
                env.svc.send_turn(s.session_id, text)
            assert (ei.value.status, ei.value.code) == (status, code)
        assert env.store.count_turns(s.session_id) == 0  # reddedilen mesaj yazılmadı
        await env.turn(s.session_id, "x" * 100)
        with pytest.raises(SessionError) as ei2:
            env.svc.send_turn(s.session_id, "bir daha")
        assert (ei2.value.status, ei2.value.code) == (409, "turn_limit_reached")

    run(body, tmp_path, limits=SessionLimits(max_user_turn_chars=100, max_turns_per_session=1))


def test_est_token_warning(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        await env.turn(s.session_id, "x" * 400)
        warns = [p for _, t, p in env.events(s.session_id) if t == "session.limit_warning"]
        assert [w["code"] for w in warns] == ["session_est_tokens"]

    run(body, tmp_path, limits=SessionLimits(max_session_est_tokens=50))


def test_startup_cleanup_and_shutdown(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        env.brain.gate = asyncio.Event()
        started = env.svc.send_turn(s.session_id, "kapanış")
        sub = env.svc.subscribe(s.session_id)
        await _until(lambda: env.brain.chat_calls == 1, "çağrı")
        await env.svc.shutdown()
        t = env.store.get_turn(started.turn_id)
        assert t is not None
        assert (t.status, t.error_kind) == ("interrupted", "daemon_shutdown")
        got = [e.type async for e in sub]  # abone kapandı, akış sona erdi
        assert got[-1] == "session.turn_failed"
        with pytest.raises(SessionError) as ei:
            env.svc.send_turn(s.session_id, "geç")
        assert ei.value.status == 503
        # açılış temizliği: kalmış streaming tur → interrupted/daemon_restart
        s2 = env.design()
        env.store.add_turn(
            _turn(s2.session_id, 0, "assistant", status="streaming")  # daemon çökmüş gibi
        )
        env2 = env.make(None)
        assert await env2.startup() == 1
        left = env.store.list_turns(s2.session_id)[0]
        assert (left.status, left.error_kind) == ("interrupted", "daemon_restart")

    run(body, tmp_path)


def _turn(sid: str, idx: int, role: str, *, status: str = "complete") -> Any:
    from aios_daemon.contracts.session import ChatTurn

    return ChatTurn.model_validate(
        {
            "turn_id": f"t{sid}{idx}",
            "session_id": sid,
            "idx": idx,
            "role": role,
            "content": "",
            "status": status,
            "created_at": T0,
        }
    )


# --- hata / kota / yedek yok ----------------------------------------


def test_quota_fails_turn_without_silent_fallback(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.chat_error = "quota_limit"
        s = env.design()
        started = env.svc.send_turn(s.session_id, "kota")
        await env.svc.wait_idle()
        t = env.store.get_turn(started.turn_id)
        assert t is not None and (t.status, t.error_kind) == ("failed", "quota_limit")
        ev = env.events(s.session_id)[-1]
        assert ev[1] == "session.turn_failed"
        assert ev[2]["error_kind"] == "quota_limit" and ev[2]["hints"] == ["change_model"]
        assert env.google.calls == []  # google'a SESSİZCE geçilmedi
        assert env.brain.chat_calls == 1  # otomatik yeniden deneme yok
        assert env.calls() == [("design", "claude_cli", "quota_limit")]
        # devre açıldı: yeni tur da başarısız olur ama yine google'a geçilmez
        await env.turn(s.session_id, "tekrar")
        assert env.store.list_turns(s.session_id)[-1].status == "failed"
        assert env.google.calls == []

    run(body, tmp_path)


def test_unexpected_exception_fails_turn(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        def boom(req: InvokeRequest) -> InvokeResult:
            raise RuntimeError("patladı")

        _set_script(env.claude, boom)
        s = env.design()
        started = env.svc.send_turn(s.session_id, "x")
        await env.svc.wait_idle()
        t = env.store.get_turn(started.turn_id)
        assert t is not None and t.error_kind == "internal_error" and t.status == "failed"
        assert env.svc.in_flight(s.session_id) is None

    run(body, tmp_path)


def test_over_budget_warning(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        await env.turn(s.session_id, "m" * 3000)  # sabit kısım 1000 karakter bütçeyi aşar
        warns = [p for _, t, p in env.events(s.session_id) if t == "session.limit_warning"]
        assert [w["code"] for w in warns] == ["prompt_over_budget"]
        assert warns[0]["limit"] == 1000
        assert env.store.list_turns(s.session_id)[-1].status == "complete"  # tur yine çalıştı

    run(body, tmp_path, limits=SessionLimits(design_prompt_chars=1000))


def test_call_row_skipped_when_provider_empty(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        env.svc._record_call(  # pyright: ignore[reportPrivateUsage]
            s.session_id,
            None,
            "design",
            InvokeResult(
                provider="",
                model="",
                raw_output="",
                exit_code=None,
                duration_ms=0,
                error_kind="unavailable",
            ),
        )
        assert env.calls() == []
        env.svc._record_call(s.session_id, None, "design", _text("claude_cli", "x"))  # pyright: ignore[reportPrivateUsage]
        assert env.calls() == [("design", "claude_cli", "none")]
        assert env.svc.usage(1).calls == 1

    run(body, tmp_path)


# --- ASK ------------------------------------------------------------


def test_ask_turn_history_references_and_modes(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.ask()
        await env.turn(s.session_id, "src/engine.py içindeki Engine ne yapar?")
        t1 = env.store.list_turns(s.session_id)[-1]
        assert t1.status == "complete" and "src/engine.py" in t1.referenced_files
        req = env.claude.calls[0]
        assert req.mode == "read_only" and req.workdir == env.repo and req.stream_text
        assert req.deny_read_globs  # gizli desen deny kuralları iletildi
        await env.turn(s.session_id, "peki ikinci soru?")
        assert (
            "src/engine.py içindeki Engine ne yapar?" in env.brain.prompts[-1]
        )  # geçmiş bağlama girdi
        assert env.calls() == [("ask", "claude_cli", "none")] * 2
        assert all(r.mode in ("read_only", "text_only") for r in env.claude.calls)
        # ask_tools=false → text_only + nötr dizin
        s2 = env.ask(ask_tools=False)
        await env.turn(s2.session_id, "araçsız")
        last = env.claude.calls[-1]
        assert last.mode == "text_only" and last.workdir == env.drafts.path_for(s2.session_id)

    run(body, tmp_path)


def test_ask_workspace_refusal_maps_to_own_code(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.ask()
        started = env.svc.send_turn(s.session_id, "soru")
        await env.svc.wait_idle()
        t = env.store.get_turn(started.turn_id)
        assert t is not None and (t.status, t.error_kind) == ("failed", "workspace_refusal")
        ev = env.events(s.session_id)[-1]
        assert ev[1] == "session.turn_failed" and ev[2]["error_kind"] == "workspace_refusal"
        assert "disable_ask_tools" in ev[2]["hints"]
        assert env.calls() == []  # provider=="" → session_calls satırı yok
        assert env.claude.calls == [] and env.google.calls == []

    run(body, tmp_path, claude_cls=RefusingAdapter)


def test_ask_project_missing_dir(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.ask()
        env.resolver.projects["demo"] = ProjectRef("demo", str(tmp_path / "yok"), (), "x")
        with pytest.raises(SessionError) as ei:
            env.svc.send_turn(s.session_id, "x")
        assert (ei.value.status, ei.value.code) == (409, "project_dir_missing")
        del env.resolver.projects["demo"]
        with pytest.raises(SessionError) as ei2:
            env.svc.send_turn(s.session_id, "x")
        assert ei2.value.status == 404

    run(body, tmp_path)


# --- DESIGN: sıkıştırma ---------------------------------------------


def test_compression_on_fourth_user_turn(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        for i in range(3):
            await env.turn(s.session_id, f"mesaj {i}")
        assert env.brain.compress_calls == 0 and env.store.get_ledger(s.session_id) is None
        await env.turn(s.session_id, "mesaj 3")
        assert env.brain.compress_calls == 1
        led = env.store.get_ledger(s.session_id)
        assert led is not None and led.revision == 1 and led.decided_items == ["SQLite kullan"]
        ev = [p for _, t, p in env.events(s.session_id) if t == "session.ledger_updated"]
        assert len(ev) == 1 and ev[0]["revision"] == 1 and ev[0]["reason"] == "llm"
        assert env.calls().count(("ledger_compress", "claude_cli", "none")) == 1
        assert env.store.list_ledger_revisions(s.session_id)[0][1] == "llm"
        assert (
            (tmp_path / "drafts" / s.session_id / "spec.md")
            .read_text(encoding="utf-8")
            .startswith("# Spec")
        )
        # sonraki tur defteri istemde taşır (kayan pencere değil defter + son turlar)
        await env.turn(s.session_id, "mesaj 4")
        assert "SQLite kullan" in env.brain.prompts[-1]
        assert env.brain.compress_calls == 1

    run(body, tmp_path)


def test_compression_on_family_change_before_switch(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        await env.turn(s.session_id, "tek tur")
        assert env.brain.compress_calls == 0
        # aynı aile: sıkıştırma yok
        same = await env.svc.change_model(s.session_id, "claude_cli", "opus")
        assert same.active_model == "opus" and env.brain.compress_calls == 0
        # aile değişti: önce sıkıştır, sonra model değişir
        new = await env.svc.change_model(s.session_id, "antigravity_cli", "pro")
        assert env.brain.compress_calls == 1
        assert new.active_provider == "antigravity_cli" and new.active_family == "google"
        assert env.store.get_ledger(s.session_id) is not None
        types = env.types(s.session_id)
        assert types.index("session.ledger_updated") < len(types) - 1
        mc = [p for _, t, p in env.events(s.session_id) if t == "session.model_changed"]
        assert mc[-1]["family_changed"] is True and mc[-1]["previous_provider"] == "claude_cli"
        # değişim sonrası tur yeni sağlayıcıyla (google brain: JSON döner ama tur tamamlanır)
        await env.turn(s.session_id, "google ile")
        assert len(env.google.calls) == 1 and env.google.calls[0].mode == "text_only"
        with pytest.raises(SessionError) as ei:
            await env.svc.change_model(s.session_id, "nope", "x")
        assert ei.value.code == "unknown_provider"

    run(body, tmp_path)


def test_ask_family_change_does_not_compress(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.ask()
        await env.svc.change_model(s.session_id, "antigravity_cli", "pro")
        assert env.brain.compress_calls == 0

    run(body, tmp_path)


def test_compression_failure_degrades_and_no_retry_without_new_user_turn(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.compress_error = "quota_limit"
        s = env.design()
        for i in range(4):
            await env.turn(s.session_id, f"m{i}")
        assert env.brain.compress_calls == 1
        assert env.store.get_ledger(s.session_id) is None  # eski (yok) defter korundu
        warns = [p for _, t, p in env.events(s.session_id) if t == "session.limit_warning"]
        assert [w["code"] for w in warns] == ["ledger_degraded"]
        assert ("ledger_compress", "claude_cli", "quota_limit") in env.calls()
        # yeni kullanıcı turu gelmeden (model değişimi dahil) yeniden deneme YOK
        await env.svc.change_model(s.session_id, "antigravity_cli", "pro")
        assert env.brain.compress_calls == 1
        await env.svc.change_model(s.session_id, "claude_cli", "sonnet")
        assert env.brain.compress_calls == 1
        # bir yeni kullanıcı turu → yeniden denenir (kota düzelmiş)
        env.brain.compress_error = "none"
        env.pool.reset("claude_cli")  # kota devresi açılmıştı (sağlayıcı düzeyi)
        await env.turn(s.session_id, "m4")
        assert env.brain.compress_calls == 2
        led = env.store.get_ledger(s.session_id)
        assert led is not None and led.revision == 1

    run(body, tmp_path)


def test_stale_ledger_falls_back_to_window(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        env.store.save_ledger(
            s.session_id,
            DecisionLedger(revision=1, updated_at=T0, decided_items=["ESKİ-KARAR"]),
            "manual",
        )
        env.svc._stale.add(s.session_id)  # pyright: ignore[reportPrivateUsage]
        await env.turn(s.session_id, "pencere")
        assert "ESKİ-KARAR" not in env.brain.prompts[-1]

    run(body, tmp_path, limits=SessionLimits(ledger_mode="llm"))


def test_ledger_revert_creates_new_revision(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        for i in range(4):
            await env.turn(s.session_id, f"m{i}")
        led1 = env.store.get_ledger(s.session_id)
        assert led1 is not None
        env.store.save_ledger(
            s.session_id, led1.model_copy(update={"revision": 2, "decided_items": ["B"]}), "manual"
        )
        new = env.svc.revert_ledger(s.session_id, 1)
        assert new.revision == 3 and new.decided_items == ["SQLite kullan"]
        with pytest.raises(SessionError) as ei:
            env.svc.revert_ledger(s.session_id, 99)
        assert ei.value.status == 404

    run(body, tmp_path)


# --- eleştiri -------------------------------------------------------


def _seed_ledger(env: Env, sid: str) -> None:
    env.store.save_ledger(
        sid,
        DecisionLedger(
            revision=1, updated_at=T0, decided_items=["SQLite kullan"], active_spec_markdown="s"
        ),
        "manual",
    )


def test_critique_card_event_call_row_and_apply_finding(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        card = await env.svc.critique(s.session_id)
        assert card.critic_model_family == "google" and len(card.findings) == 2
        assert env.store.get_critique(s.session_id, card.critique_id) is not None
        assert "session.critique_ready" in env.types(s.session_id)
        assert env.calls() == [("design_critique", "antigravity_cli", "none")]
        assert env.google.calls[0].mode == "text_only"
        assert env.store.list_turns(s.session_id)[-1].role == "critique"
        # bulgu kabulü: eklendi → revizyon + olay
        r1 = env.svc.apply_critique_finding(s.session_id, card.critique_id, 0)
        assert r1.added is True and r1.ledger.revision == 2
        assert "Tek nokta hatası" in r1.ledger.open_questions[-1]
        assert env.store.get_ledger(s.session_id) == r1.ledger
        assert env.store.list_ledger_revisions(s.session_id)[0][:2] == (2, "finding")
        # aynı bulgu tekrar: zaten var, defter/revizyon değişmedi
        r2 = env.svc.apply_critique_finding(s.session_id, card.critique_id, 0)
        assert r2.added is False and r2.ledger.revision == 2
        assert env.store.get_ledger(s.session_id) == r1.ledger
        r3 = env.svc.apply_critique_finding(s.session_id, card.critique_id, 1)
        assert r3.added is True and r3.ledger.decided_items[-1].startswith("[aday] ")
        for idx, code in ((5, "finding_index_out_of_range"),):
            with pytest.raises(SessionError) as ei:
                env.svc.apply_critique_finding(s.session_id, card.critique_id, idx)
            assert ei.value.code == code
        with pytest.raises(SessionError) as ei2:
            env.svc.apply_critique_finding(s.session_id, "yok", 0)
        assert ei2.value.status == 404

    run(body, tmp_path)


def test_critique_preconditions_and_failures(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        with pytest.raises(SessionError) as ei:
            await env.svc.critique(s.session_id)
        assert (ei.value.status, ei.value.code) == (422, "no_ledger")
        _seed_ledger(env, s.session_id)
        with pytest.raises(SessionError) as ei2:
            env.svc.start_critique(s.session_id)
        assert (ei2.value.status, ei2.value.code) == (409, "no_cross_family")  # tek aile
        assert env.calls() == []

    run(body, tmp_path, google=False)


def test_start_critique_background_and_failure_warning(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        env.svc.start_critique(s.session_id)
        await env.svc.wait_idle()
        assert "session.critique_ready" in env.types(s.session_id)
        # eleştirmen başarısız (şema hatası) → limit_warning(critique_failed), kart yok
        _set_script(env.google, _const("antigravity_cli", "JSON değil"))
        env.svc.start_critique(s.session_id)
        await env.svc.wait_idle()
        warns = [p for _, t, p in env.events(s.session_id) if t == "session.limit_warning"]
        assert warns[-1]["code"] == "critique_failed"
        assert len(env.store.list_critiques(s.session_id)) == 1

    run(body, tmp_path)


def test_critique_quota_error_has_error_kind(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        _set_script(env.google, _const("antigravity_cli", "", "quota_limit"))
        with pytest.raises(SessionError) as ei:
            await env.svc.critique(s.session_id)
        assert ei.value.code == "critique_failed" and ei.value.error_kind == "quota_limit"
        assert env.calls() == [("design_critique", "antigravity_cli", "quota_limit")]
        assert env.claude.calls == []  # aynı aileye sessiz düşüş yok

    run(body, tmp_path)


# --- Promote --------------------------------------------------------


class StubPromoter:
    def __init__(self) -> None:
        self.run_id: str | None = "run-42"
        self.error: PromoteError | None = None
        self.sessions: list[Session] = []

    async def prepare(self, session: Session, ledger: DecisionLedger, req: Any) -> Any:
        if self.error:
            raise self.error
        return {"ok": True}

    async def confirm(self, session: Session, req: PromoteConfirmRequest) -> PromoteResponse:
        self.sessions.append(session)
        if self.error:
            raise self.error
        return PromoteResponse(project_id="p1", spec_path=".aios/specs/a.md", run_id=self.run_id)


def test_promote_binds_run_id_and_maps_errors(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        stub = StubPromoter()
        svc = env.make(cast(Promoter, stub))
        s = env.design()
        req = PromotePrepareRequest(target_project_path="/x", spec_filename="a.md")
        stub.error = PromoteError(422, "empty_spec", "şartname yok")
        with pytest.raises(SessionError) as ei:
            await svc.promote_prepare(s.session_id, req)
        assert (ei.value.status, ei.value.code, ei.value.message) == (
            422,
            "empty_spec",
            "şartname yok",
        )
        stub.error = PromoteError(409, "already_promoted", "x")
        with pytest.raises(SessionError) as ei2:
            await svc.promote_confirm(s.session_id, PromoteConfirmRequest(plan_id="p"))
        assert ei2.value.code == "already_promoted"
        assert env.store.get_session(s.session_id).promoted_run_id is None  # type: ignore[union-attr]
        # start_build=false → run_id yok → bağlanmaz
        stub.error, stub.run_id = None, None
        await svc.promote_confirm(
            s.session_id, PromoteConfirmRequest(plan_id="p", start_build=False)
        )
        assert env.store.get_session(s.session_id).promoted_run_id is None  # type: ignore[union-attr]
        # proje kimliği run_id olmasa da yazılır (start_build=false)
        assert env.store.get_session(s.session_id).promoted_project_id == "p1"  # type: ignore[union-attr]
        stub.run_id = "run-42"
        resp = await svc.promote_confirm(s.session_id, PromoteConfirmRequest(plan_id="p"))
        assert resp.run_id == "run-42"
        got = env.svc.get_session(s.session_id)
        assert got.promoted_run_id == "run-42" and got.promoted_project_id == "p1"
        # promoter yapılandırılmamışsa 503
        with pytest.raises(SessionError) as ei3:
            await env.svc.promote_prepare(s.session_id, req)
        assert ei3.value.status == 503

    run(body, tmp_path)


def test_delete_session_cancels_inflight_and_closes_feed(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.gate = asyncio.Event()
        s = env.design()
        sub = env.svc.subscribe(s.session_id)
        env.svc.send_turn(s.session_id, "x")
        await _until(lambda: env.brain.chat_calls == 1, "çağrı")
        await env.svc.delete_session(s.session_id)
        assert env.store.get_session(s.session_id) is None
        first = [e async for e in sub]
        assert first[0].type == "session.turn_started"
        assert not (tmp_path / "drafts" / s.session_id).exists()
        assert env.svc.in_flight(s.session_id) is None

    run(body, tmp_path)


# --- S5-F: denetim düzeltmeleri ---------------------------------------------


def _design_with_three_turns(env: Env) -> Coroutine[Any, Any, str]:
    async def go() -> str:
        s = env.design()
        for i in range(3):
            await env.turn(s.session_id, f"m{i}")
        return s.session_id

    return go()


def test_background_task_exception_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def body(env: Env) -> None:
        import aios_daemon.session.service as mod

        async def boom(*a: Any, **k: Any) -> Any:
            raise RuntimeError("gizli-icerik")

        monkeypatch.setattr(mod, "compress_ledger", boom)
        sid = await _design_with_three_turns(env)
        with caplog.at_level("ERROR"):
            await env.turn(sid, "m3")  # 4. tur → sıkıştırma tetiklenir ve patlar
        msgs = [r.getMessage() for r in caplog.records if "background task" in r.getMessage()]
        assert len(msgs) == 1
        assert sid in msgs[0] and "RuntimeError" in msgs[0] and "gizli-icerik" not in msgs[0]
        assert env.svc.in_flight(sid) is None

    run(body, tmp_path)


def test_finalize_store_failure_does_not_lock_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        real = env.store.update_session
        calls = {"n": 0}

        def flaky(*a: Any, **k: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("sqlite patladı")
            return real(*a, **k)

        monkeypatch.setattr(env.store, "update_session", flaky)
        started = env.svc.send_turn(s.session_id, "x")
        await env.svc.wait_idle()
        assert env.svc.in_flight(s.session_id) is None
        t = env.store.get_turn(started.turn_id)
        assert t is not None and t.status == "failed" and t.error_kind == "internal_error"
        # oturum kilitli değil: yeni tur başlar, iptal 409 no_turn_in_progress
        with pytest.raises(SessionError) as ei:
            await env.svc.cancel_turn(s.session_id)
        assert ei.value.code == "no_turn_in_progress"
        await env.turn(s.session_id, "tekrar")
        assert env.store.list_turns(s.session_id)[-1].status == "complete"

    run(body, tmp_path)


def test_change_model_waits_for_background_compression(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        sid = await _design_with_three_turns(env)
        gate = asyncio.Event()
        orig = env.brain.__call__

        async def slow(req: InvokeRequest) -> InvokeResult:
            if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
                await gate.wait()
            return await orig(req)

        _set_script(env.claude, slow)
        env.svc.send_turn(sid, "m3")  # 4. tur → bitince arka plan sıkıştırma (kapıda bekler)
        await _until(lambda: sid in env.svc._compressing, "sıkıştırma")  # pyright: ignore
        assert env.svc.in_flight(sid) is None
        change = asyncio.ensure_future(env.svc.change_model(sid, "antigravity_cli", "pro"))
        await asyncio.sleep(0.05)
        assert not change.done()  # süren sıkıştırma bitmeden model değişmez
        assert env.store.get_session(sid).active_provider == "claude_cli"  # pyright: ignore
        gate.set()
        new = await change
        assert new.active_provider == "antigravity_cli"
        assert env.brain.compress_calls == 1  # yeniden sıkıştırma yok (defter güncel)
        types = env.types(sid)
        assert types.index("session.ledger_updated") < types.index("session.model_changed")

    run(body, tmp_path)


def test_change_model_caller_cancel_cancels_tracked_compression(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        sid = await _design_with_three_turns(env)
        gate = asyncio.Event()
        orig = env.brain.__call__

        async def slow(req: InvokeRequest) -> InvokeResult:
            if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
                await gate.wait()
            return await orig(req)

        _set_script(env.claude, slow)
        change = asyncio.ensure_future(env.svc.change_model(sid, "antigravity_cli", "pro"))
        await _until(lambda: sid in env.svc._compressing, "sıkıştırma")  # pyright: ignore
        change.cancel()
        with pytest.raises(asyncio.CancelledError):
            await change
        await env.svc.wait_idle()
        await asyncio.sleep(0.01)
        assert sid not in env.svc._compressing  # pyright: ignore
        assert sid not in env.svc._busy  # pyright: ignore
        assert not env.svc._sess_tasks.get(sid)  # pyright: ignore
        assert env.store.get_session(sid).active_provider == "claude_cli"  # pyright: ignore

    run(body, tmp_path)


def test_change_model_caller_cancel_waits_for_compression_task_end(tmp_path: Path) -> None:
    """İptal sonrası görev gerçekten bitmeden ``change_model`` dönmez (``_busy`` erken açılmaz)."""

    async def body(env: Env) -> None:
        sid = await _design_with_three_turns(env)
        gate = asyncio.Event()
        state = {"cleaned": False}
        orig = env.brain.__call__

        async def slow(req: InvokeRequest) -> InvokeResult:
            if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
                try:
                    await gate.wait()
                except asyncio.CancelledError:
                    await asyncio.sleep(0.05)  # iptal sonrası temizlik
                    state["cleaned"] = True
                    raise
            return await orig(req)

        _set_script(env.claude, slow)
        change = asyncio.ensure_future(env.svc.change_model(sid, "antigravity_cli", "pro"))
        await _until(lambda: sid in env.svc._compressing, "sıkıştırma")  # pyright: ignore
        change.cancel()
        with pytest.raises(asyncio.CancelledError):
            await change
        assert state["cleaned"] is True  # change_model dönmeden görev bitti
        assert sid not in env.svc._busy  # pyright: ignore

    run(body, tmp_path)


def test_change_model_unexpected_compress_error_is_wrapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def body(env: Env) -> None:
        import aios_daemon.session.service as mod

        sid = await _design_with_three_turns(env)

        async def boom(*a: Any, **k: Any) -> Any:
            raise RuntimeError("gizli-icerik")

        monkeypatch.setattr(mod, "compress_ledger", boom)
        with caplog.at_level("ERROR"), pytest.raises(SessionError) as ei:
            await env.svc.change_model(sid, "antigravity_cli", "pro")
        assert (ei.value.status, ei.value.code) == (500, "internal_error")
        assert "gizli-icerik" not in str(ei.value)
        assert all("gizli-icerik" not in r.getMessage() for r in caplog.records)
        assert env.store.get_session(sid).active_provider == "claude_cli"  # pyright: ignore

    run(body, tmp_path)


def test_change_model_after_failed_background_compression_does_not_retry(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.brain.compress_error = "quota_limit"
        sid = await _design_with_three_turns(env)
        await env.turn(sid, "m3")  # arka plan sıkıştırma başarısız
        assert env.brain.compress_calls == 1
        await env.svc.change_model(sid, "antigravity_cli", "pro")
        assert env.brain.compress_calls == 1  # tekrar engeli korunur

    run(body, tmp_path)


def test_delete_session_cancels_background_tasks_and_blocks_new_turn(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        gate = asyncio.Event()

        async def slow(req: InvokeRequest) -> InvokeResult:
            await gate.wait()
            return _text("antigravity_cli", json.dumps(CRITIQUE_JSON))

        _set_script(env.google, slow)
        env.svc.start_critique(s.session_id)
        await _until(lambda: len(env.google.calls) == 1, "eleştiri çağrısı")
        deleting = asyncio.ensure_future(env.svc.delete_session(s.session_id))
        await asyncio.sleep(0)
        # silme sürerken yeni tur / eleştiri / model değişimi reddedilir
        with pytest.raises(SessionError) as ei:
            env.svc.send_turn(s.session_id, "x")
        assert (ei.value.status, ei.value.code) == (409, "session_deleting")
        await deleting
        assert env.store.get_session(s.session_id) is None
        assert not (tmp_path / "drafts" / s.session_id).exists()
        assert not env.svc._bg  # pyright: ignore[reportPrivateUsage]
        assert env.store.list_critiques(s.session_id) == []

    run(body, tmp_path)


def test_critique_not_reentrant_per_session(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        gate = asyncio.Event()

        async def slow(req: InvokeRequest) -> InvokeResult:
            await gate.wait()
            return _text("antigravity_cli", json.dumps(CRITIQUE_JSON))

        _set_script(env.google, slow)
        env.svc.start_critique(s.session_id)
        for call in (
            lambda: env.svc.start_critique(s.session_id),
            lambda: env.svc.critique(s.session_id),
        ):
            with pytest.raises(SessionError) as ei:
                await asyncio.wait_for(_aw(call()), 1)
            assert (ei.value.status, ei.value.code) == (409, "critique_in_progress")
        gate.set()
        await env.svc.wait_idle()
        assert len(env.store.list_critiques(s.session_id)) == 1
        env.svc.start_critique(s.session_id)  # bitince yeniden serbest
        await env.svc.wait_idle()

    run(body, tmp_path)


async def _aw(x: Any) -> Any:
    if asyncio.iscoroutine(x):
        return await x
    return x


def test_closing_rejects_critique_and_change_model(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        await env.svc.shutdown()
        with pytest.raises(SessionError) as e1:
            env.svc.start_critique(s.session_id)
        with pytest.raises(SessionError) as e2:
            await env.svc.critique(s.session_id)
        with pytest.raises(SessionError) as e3:
            await env.svc.change_model(s.session_id, "antigravity_cli", "pro")
        for e in (e1, e2, e3):
            assert (e.value.status, e.value.code) == (503, "shutting_down")

    run(body, tmp_path)


async def _change_model_waiting(env: Env) -> tuple[str, "asyncio.Future[Any]", list[int]]:
    """Süren (kapıda bekleyen) arka plan sıkıştırması varken change_model başlatır."""
    sid = await _design_with_three_turns(env)
    gate = asyncio.Event()
    calls = [0]
    orig = env.brain.__call__

    async def slow(req: InvokeRequest) -> InvokeResult:
        if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
            calls[0] += 1
            await gate.wait()
        return await orig(req)

    _set_script(env.claude, slow)
    env.svc.send_turn(sid, "m3")
    await _until(lambda: sid in env.svc._compressing, "sıkıştırma")  # pyright: ignore
    change = asyncio.ensure_future(env.svc.change_model(sid, "antigravity_cli", "pro"))
    await asyncio.sleep(0.05)
    assert not change.done()
    return sid, change, calls


def test_change_model_waiting_then_shutdown_returns_503_without_second_call(
    tmp_path: Path,
) -> None:
    async def body(env: Env) -> None:
        sid, change, calls = await _change_model_waiting(env)
        await env.svc.shutdown()
        with pytest.raises(SessionError) as ei:
            await asyncio.wait_for(change, 5)
        assert (ei.value.status, ei.value.code) == (503, "shutting_down")
        assert calls[0] == 1  # ikinci LLM çağrısı yok
        assert env.store.get_session(sid).active_provider == "claude_cli"  # pyright: ignore
        assert not env.svc._bg  # pyright: ignore[reportPrivateUsage]

    run(body, tmp_path)


def test_change_model_waiting_then_delete_returns_409_without_second_call(
    tmp_path: Path,
) -> None:
    async def body(env: Env) -> None:
        sid, change, calls = await _change_model_waiting(env)
        await asyncio.wait_for(env.svc.delete_session(sid), 5)
        with pytest.raises(SessionError) as ei:
            await asyncio.wait_for(change, 5)
        assert ei.value.status in (404, 409)
        assert ei.value.code in ("session_deleting", "session_not_found")
        assert calls[0] == 1
        assert env.store.get_session(sid) is None
        assert not (tmp_path / "drafts" / sid).exists()
        assert not env.svc._bg  # pyright: ignore[reportPrivateUsage]
        assert not env.svc._compress_tasks  # pyright: ignore[reportPrivateUsage]

    run(body, tmp_path)


def test_start_critique_then_immediate_delete_clears_critiquing(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        s = env.design()
        _seed_ledger(env, s.session_id)
        env.svc.start_critique(s.session_id)
        await env.svc.delete_session(s.session_id)  # görev ilk adımdan önce iptal edilir
        assert not env.svc._critiquing  # pyright: ignore[reportPrivateUsage]
        assert not env.svc._bg  # pyright: ignore[reportPrivateUsage]

    run(body, tmp_path)


def test_compress_tasks_cleared_when_done(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        sid = await _design_with_three_turns(env)
        await env.turn(sid, "m3")
        assert env.brain.compress_calls == 1
        assert not env.svc._compress_tasks  # pyright: ignore[reportPrivateUsage]

    run(body, tmp_path)
