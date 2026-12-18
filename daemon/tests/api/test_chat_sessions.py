"""ADR-012 P1 (daemon): ``GET /api/models``, model doğrulaması (keşfedilen yerel modeller),
``chat`` modu (pencere/defter, proje okuma kipleri), sohbetten görev (``aios-task`` önerisi,
``POST /api/sessions/{id}/tasks``) ve eski ask/design uyumluluğu. Gerçek LLM/ağ yok."""

import json
from collections.abc import Generator, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.api.model_catalog import LocalModelListError
from aios_daemon.contracts.config import AppConfig, ModelRef, Profile
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from tests.api.conftest import BASE_URL, SessionDaemon, empty_env, git_repo, make_settings
from tests.api.session_support import LEDGER_JSON, Brain, session_policy_json, text_result

LOCAL_URL = "http://127.0.0.1:11434/v1"
TASK_REPLY = (
    "Şöyle yapalım.\n\n```aios-task\nGiriş formuna doğrulama ekle\n"
    "src/form.py içinde e-posta biçimini doğrula; test ekle.\n```\n"
)


@dataclass
class Recorder:
    """Sohbet çağrılarını kaydeder; ``replies`` sırayla döner (boşsa ``yanıt-N``)."""

    requests: list[InvokeRequest] = field(default_factory=lambda: [])
    replies: list[str] = field(default_factory=lambda: [])
    compress_calls: int = 0

    async def __call__(self, req: InvokeRequest) -> InvokeResult:
        if "Karar Defteri sıkıştırıcısı" in (req.system_prompt or ""):
            self.compress_calls += 1
            return text_result("x", json.dumps(LEDGER_JSON))
        self.requests.append(req)
        text = self.replies.pop(0) if self.replies else f"yanıt-{len(self.requests)}"
        return text_result("x", text)


class FakeLister:
    def __init__(self) -> None:
        self.ids = ["qwen2.5-coder:7b", "llama3:8b"]
        self.fail = False

    async def list_models(
        self, base_url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> list[str]:
        assert base_url == LOCAL_URL
        if self.fail:
            raise LocalModelListError("unreachable (ConnectError)")
        return list(self.ids)


class FakeStarter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = False

    async def start(self, project_id: str, request: str) -> str:
        if self.fail:
            raise RuntimeError("proje kilitli")
        self.calls.append((project_id, request))
        return f"run-{len(self.calls)}"


@dataclass
class ChatDaemon(SessionDaemon):
    rec: Recorder = field(default_factory=Recorder)
    lister: FakeLister = field(default_factory=FakeLister)
    starter: FakeStarter = field(default_factory=FakeStarter)

    def chat(self, **body: object) -> dict[str, Any]:
        r = self.client.post("/api/sessions", json=body, headers=self.auth)
        assert r.status_code == 201, r.text
        return r.json()  # type: ignore[no-any-return]

    def project(self) -> str:
        repo = git_repo(self.tmp_path / "repo")
        (repo / "app.py").write_text("def giris():\n    return 1\n", encoding="utf-8")
        (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
        r = self.client.post("/api/projects", json={"path": str(repo)}, headers=self.auth)
        assert r.status_code == 201, r.text
        return r.json()["id"]  # type: ignore[no-any-return]

    def events(self, sid: str) -> list[dict[str, Any]]:
        return [
            {"type": t, "payload": p}
            for _, t, p, _ in self.state.sessions.store.events_after(sid, 0, 1000)
        ]

    def task(self, sid: str, **body: object) -> Any:
        return self.client.post(f"/api/sessions/{sid}/tasks", json=body, headers=self.auth)


def _build(tmp_path: Path, rec: Recorder, lister: FakeLister, **limits: object) -> Any:
    settings = make_settings(tmp_path)
    cfg_path = tmp_path / ".aios" / "config.yaml"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["providers"]["ollama"] = {
        "driver": "openai_compatible_http",
        "base_url": LOCAL_URL,
        "models": {"coder": "qwen2.5-coder:7b"},
    }
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    policy = json.loads(session_policy_json(**limits))
    policy["profiles"]["chat_default"] = Profile(
        primary=ModelRef(provider="claude", model="m")
    ).model_dump(mode="json")
    Path(settings.routing_policy_path).write_text(json.dumps(policy), encoding="utf-8")

    def pool_factory(
        app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring
    ) -> ProviderPool:
        del env
        adapters: dict[str, ProviderAdapter] = {
            "claude": MockAdapter("claude", "anthropic", script=[rec], deltas=("a", "b")),
            "codex": MockAdapter("codex", "openai", script=[rec]),
            "local": MockAdapter("local", "local", script=[rec]),
            "ollama": MockAdapter("ollama", "local", script=[rec], json_schema=False),
        }
        return ProviderPool(
            adapters, app_cfg.providers, now=wiring.now, persistence=wiring.persistence
        )

    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return create_app(
        settings,
        config_path=cfg_path,
        pool_factory=pool_factory,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
        model_lister=lister,
    )


def _daemon(tmp_path: Path, **limits: object) -> Generator[ChatDaemon]:
    rec, lister = Recorder(), FakeLister()
    app = _build(tmp_path, rec, lister, **limits)
    with TestClient(app, base_url=BASE_URL) as client:
        d = ChatDaemon(
            client=client, app=app, tmp_path=tmp_path, brain=Brain(), rec=rec, lister=lister
        )
        d.state.sessions._run_starter = d.starter  # pyright: ignore[reportPrivateUsage]
        yield d


@pytest.fixture
def cd(tmp_path: Path) -> Iterator[ChatDaemon]:
    # ADR-012 yolu (kart + elle başlatma): otomatik başlatma kapalı. Otomatik yol: ``cda``.
    yield from _daemon(tmp_path, auto_start_tasks=False)


@pytest.fixture
def cda(tmp_path: Path) -> Iterator[ChatDaemon]:
    """Varsayılan ayarlar: ``auto_start_tasks=true`` (ADR-013)."""
    yield from _daemon(tmp_path)


# --- D1: model kataloğu ------------------------------------------------------------------


def test_models_endpoint_groups_and_discovers_local(cd: ChatDaemon) -> None:
    r = cd.client.get("/api/models", headers=cd.auth)
    assert r.status_code == 200, r.text
    groups = {g["provider"]: g for g in r.json()["providers"]}
    assert list(groups) == ["claude", "codex", "local", "ollama"]
    assert groups["claude"]["kind"] == "subscription"
    assert groups["claude"]["capabilities"] == {
        "read_project": True,
        "stream": True,
        "json_schema": True,
    }
    claude_m = groups["claude"]["models"][0]
    assert claude_m == {
        "alias": "m",
        "model_id": "mock",
        "label": "m (mock)",
        "source": "config",
        "default": True,  # chat_default profili
    }
    oll = groups["ollama"]
    assert (oll["kind"], oll["family"], oll["health"], oll["error"]) == (
        "local",
        "local",
        "ok",
        None,
    )
    assert oll["capabilities"]["read_project"] is False
    assert [(m["alias"], m["source"]) for m in oll["models"]] == [
        ("coder", "config"),
        ("llama3:8b", "discovered"),
    ]


def test_models_endpoint_offline_local_and_token_required(cd: ChatDaemon) -> None:
    assert cd.client.get("/api/models").status_code == 401
    cd.lister.fail = True
    cd.state.models._cache.clear()  # pyright: ignore[reportPrivateUsage]
    oll = cd.client.get("/api/models", headers=cd.auth).json()["providers"][3]
    assert oll["health"] == "offline" and "ConnectError" in oll["error"]
    assert [m["alias"] for m in oll["models"]] == ["coder"]


# --- D2: model doğrulaması ---------------------------------------------------------------


def test_discovered_local_model_selectable_only_after_catalog(cd: ChatDaemon) -> None:
    c, h = cd.client, cd.auth
    r = c.post("/api/sessions", json={"provider": "ollama", "model": "llama3:8b"}, headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "unknown_model")
    c.get("/api/models", headers=h)
    s = cd.chat(provider="ollama", model="llama3:8b")
    assert s["active_model"] == "llama3:8b" and s["active_family"] == "local"
    cd.say(s["session_id"], "selam")
    snap = cd.settle(s["session_id"])
    assert snap["turns"][-1]["status"] == "complete"
    assert cd.rec.requests[-1].model == "llama3:8b"
    # CLI sağlayıcısında keşif yok: rastgele kimlik reddedilir
    r = c.post("/api/sessions", json={"provider": "claude", "model": "llama3:8b"}, headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "unknown_model")


def test_change_model_to_discovered_and_back_mid_chat(cd: ChatDaemon) -> None:
    c, h = cd.client, cd.auth
    sid = cd.chat()["session_id"]
    cd.say(sid, "bir")
    cd.settle(sid)
    c.get("/api/models", headers=h)
    r = c.patch(
        f"/api/sessions/{sid}/model", json={"provider": "ollama", "model": "llama3:8b"}, headers=h
    )
    assert r.status_code == 200 and r.json()["active_family"] == "local"
    cd.say(sid, "iki")
    snap = cd.settle(sid)
    assert [t["status"] for t in snap["turns"]] == ["complete"] * 4  # geçmiş korunur
    assert "bir" in cd.rec.requests[-1].prompt  # yeni model önceki konuşmayı görür
    ev = [e for e in cd.events(sid) if e["type"] == "session.model_changed"]
    assert ev[0]["payload"]["family_changed"] is True


def test_default_model_is_chat_default_profile(cd: ChatDaemon) -> None:
    s = cd.chat()
    assert s["mode"] == "chat"
    assert (s["active_provider"], s["active_model"]) == ("claude", "m")
    assert s["task_run_ids"] == []


# --- D3: chat modu -----------------------------------------------------------------------


def test_chat_without_project_text_only_in_drafts(cd: ChatDaemon) -> None:
    s = cd.chat()
    sid = s["session_id"]
    assert s["project_id"] is None
    assert (cd.tmp_path / ".aios" / "drafts" / sid).is_dir()
    cd.say(sid, "merhaba")
    snap = cd.settle(sid)
    assert snap["turns"][-1]["content"] == "yanıt-1"
    req = cd.rec.requests[-1]
    assert req.mode == "text_only" and req.workdir == cd.tmp_path / ".aios" / "drafts" / sid
    assert "erişimin yok" in req.system_prompt and "aios-task" not in req.system_prompt
    usage = cd.client.get("/api/sessions/usage", headers=cd.auth).json()
    assert usage["by_kind"].get("chat") == 1


def test_chat_with_project_reads_repo_read_only(cd: ChatDaemon) -> None:
    pid = cd.project()
    s = cd.chat(project_id=pid)
    cd.say(s["session_id"], "giris fonksiyonu ne döndürür? app.py")
    snap = cd.settle(s["session_id"])
    assert snap["turns"][-1]["status"] == "complete"
    req = cd.rec.requests[-1]
    repo = cd.tmp_path / "repo"
    assert req.mode == "read_only" and Path(req.workdir).resolve() == repo.resolve()
    assert any(".env" in g for g in req.deny_read_globs)
    assert "AIOS-REPO-BEGIN" in req.prompt and "def giris" in req.prompt
    assert "SECRET" not in req.prompt
    assert "okuma araçların var" in req.system_prompt and "aios-task" in req.system_prompt
    assert "app.py" in snap["turns"][-1]["referenced_files"]


def test_chat_with_project_tools_off_is_text_only_without_repo(cd: ChatDaemon) -> None:
    pid = cd.project()
    s = cd.chat(project_id=pid, ask_tools=False)
    cd.say(s["session_id"], "app.py ne yapar?")
    cd.settle(s["session_id"])
    req = cd.rec.requests[-1]
    assert req.mode == "text_only" and "AIOS-REPO" not in req.prompt
    assert req.deny_read_globs == ()


def test_chat_with_project_on_local_model_gets_slice_only(cd: ChatDaemon) -> None:
    pid = cd.project()
    s = cd.chat(project_id=pid, provider="ollama", model="coder")
    cd.say(s["session_id"], "app.py içindeki giris ne yapar?")
    cd.settle(s["session_id"])
    req = cd.rec.requests[-1]
    assert req.mode == "text_only"
    assert Path(req.workdir).resolve() != (cd.tmp_path / "repo").resolve()
    assert "AIOS-REPO-BEGIN" in req.prompt and "dosya araçların yok" in req.system_prompt


def test_chat_never_uses_workspace_write(cd: ChatDaemon) -> None:
    pid = cd.project()
    for body in ({}, {"project_id": pid}, {"project_id": pid, "ask_tools": False}):
        sid = cd.chat(**body)["session_id"]
        cd.say(sid, "dosyayı değiştir")
        cd.settle(sid)
    assert {r.mode for r in cd.rec.requests} <= {"text_only", "read_only"}


def test_chat_window_and_ledger_compression(tmp_path: Path) -> None:
    gen = _daemon(tmp_path, chat_window_turns=2)
    d = next(gen)
    try:
        sid = d.chat()["session_id"]
        for i in range(3):
            d.say(sid, f"soru {i}")
            d.settle(sid)
        # 2 tur pencerede: henüz sıkıştırma yok; 3. tur pencereyi aşar → sıkıştırma
        assert d.rec.compress_calls == 1
        assert d.state.sessions.get_ledger(sid) is not None
        d.say(sid, "soru 3")
        d.settle(sid)
        last = d.rec.requests[-1].prompt
        assert "SQLite kullan" in last  # defter özeti
        assert "soru 2" in last and "soru 1" in last and "soru 0" not in last  # pencere = 2
    finally:
        gen.close()


# --- D4: sohbetten görev -----------------------------------------------------------------


def test_task_proposed_then_started_once(cd: ChatDaemon) -> None:
    pid = cd.project()
    sid = cd.chat(project_id=pid)["session_id"]
    cd.rec.replies.append(TASK_REPLY)
    cd.say(sid, "giriş formuna doğrulama ekle")
    snap = cd.settle(sid)
    assert "```aios-task" in snap["turns"][-1]["content"]  # blok metinde kalır
    props = [e for e in cd.events(sid) if e["type"] == "session.task_proposed"]
    assert len(props) == 1
    p = props[0]["payload"]
    assert set(p) == {"proposal_id", "turn_id", "title", "request"}
    assert p["turn_id"] == snap["turns"][-1]["turn_id"]
    assert p["title"] == "Giriş formuna doğrulama ekle"
    assert snap["tasks"][0]["proposal_id"] == p["proposal_id"]
    assert snap["tasks"][0]["run_id"] is None and snap["tasks"][0]["source"] == "model"
    assert cd.starter.calls == []  # onaysız koşu yok

    r = cd.task(sid, proposal_id=p["proposal_id"])
    assert r.status_code == 201, r.text
    assert r.json() == {
        "run_id": "run-1",
        "proposal_id": p["proposal_id"],
        "title": "Giriş formuna doğrulama ekle",
    }
    assert cd.starter.calls == [(pid, p["request"])]
    started = [e for e in cd.events(sid) if e["type"] == "session.task_started"]
    assert started[0]["payload"] == {
        "proposal_id": p["proposal_id"],
        "turn_id": p["turn_id"],
        "source": "model",
        "run_id": "run-1",
        "project_id": pid,
        "title": "Giriş formuna doğrulama ekle",
    }
    s = cd.client.get(f"/api/sessions/{sid}", headers=cd.auth).json()
    assert s["task_run_ids"] == ["run-1"]
    r = cd.task(sid, proposal_id=p["proposal_id"])
    assert (r.status_code, r.json()["code"]) == (409, "task_already_started")
    tasks = cd.client.get(f"/api/sessions/{sid}/tasks", headers=cd.auth).json()
    assert tasks[0]["run_id"] == "run-1" and tasks[0]["started_at"] is not None


def test_manual_task_from_user_turn_includes_spec(cd: ChatDaemon) -> None:
    pid = cd.project()
    sid = cd.chat(project_id=pid)["session_id"]
    cd.say(sid, "# README'yi güncelle\nkurulum bölümü ekle")
    snap = cd.settle(sid)
    user_turn = snap["turns"][0]["turn_id"]
    asst_turn = snap["turns"][1]["turn_id"]
    r = cd.task(sid, turn_id=asst_turn)
    assert (r.status_code, r.json()["code"]) == (422, "not_user_turn")
    from aios_daemon.contracts.session import DecisionLedger

    led = DecisionLedger.model_validate(
        {**LEDGER_JSON, "revision": 1, "updated_at": "2026-12-17T00:00:00Z"}
    )
    cd.state.sessions.store.save_ledger(sid, led, "llm")
    r = cd.task(sid, turn_id=user_turn)
    assert r.status_code == 201, r.text
    assert r.json()["title"] == "README'yi güncelle"
    req = cd.starter.calls[-1][1]
    assert req.startswith("# README'yi güncelle") and "SQLite ile başla" in req
    r = cd.task(sid, turn_id=user_turn)
    assert (r.status_code, r.json()["code"]) == (409, "task_already_started")
    r = cd.task(sid, request="  serbest görev  ")
    assert r.status_code == 201 and cd.starter.calls[-1][1] == "serbest görev"
    started = [e["payload"] for e in cd.events(sid) if e["type"] == "session.task_started"]
    assert [p["source"] for p in started] == ["manual", "manual"]
    assert started[0]["turn_id"] == user_turn and started[1]["turn_id"] is None
    s = cd.client.get(f"/api/sessions/{sid}", headers=cd.auth).json()
    assert s["task_run_ids"] == ["run-1", "run-2"]


def test_task_errors(cd: ChatDaemon) -> None:
    sid_free = cd.chat()["session_id"]
    r = cd.task(sid_free, request="x")
    assert (r.status_code, r.json()["code"]) == (409, "project_required")
    pid = cd.project()
    sid = cd.chat(project_id=pid)["session_id"]
    cases: list[tuple[dict[str, Any], int, str]] = [
        ({}, 422, "invalid_task_request"),
        ({"proposal_id": "a", "request": "b"}, 422, "invalid_task_request"),
        ({"proposal_id": "yok"}, 404, "proposal_not_found"),
        ({"turn_id": "yok"}, 404, "turn_not_found"),
        ({"request": "   "}, 422, "empty_task"),
        ({"request": "x" * 20_001}, 413, "task_too_large"),  # N1: tek davranış
    ]
    for body, status, code in cases:
        r = cd.task(sid, **body)
        assert (r.status_code, r.json()["code"]) == (status, code), body
    r = cd.task("0123456789ab", request="x")
    assert (r.status_code, r.json()["code"]) == (404, "session_not_found")
    cd.starter.fail = True
    r = cd.task(sid, request="x")
    assert (r.status_code, r.json()["code"]) == (502, "build_start_failed")
    assert "proje kilitli" not in r.json()["message"]
    cd.state.sessions._run_starter = None  # pyright: ignore[reportPrivateUsage]
    r = cd.task(sid, request="x")
    assert (r.status_code, r.json()["code"]) == (503, "tasks_unavailable")
    assert cd.state.sessions.store.list_tasks(sid) == []  # başarısız başlatma kayıt bırakmaz


def test_no_proposal_without_project_or_valid_block(cd: ChatDaemon) -> None:
    sid = cd.chat()["session_id"]
    cd.rec.replies.append(TASK_REPLY)
    cd.say(sid, "değiştir")
    cd.settle(sid)
    pid = cd.project()
    sid2 = cd.chat(project_id=pid)["session_id"]
    cd.rec.replies.append("```aios-task\nBaşlık\nkapanmadı")
    cd.say(sid2, "değiştir")
    cd.settle(sid2)
    for s in (sid, sid2):
        assert not [e for e in cd.events(s) if e["type"].startswith("session.task_")]


def test_real_hub_run_starter_and_discovery_are_wired(tmp_path: Path) -> None:
    from aios_daemon.api.session_wiring import HubRunStarter

    app = _build(tmp_path, Recorder(), FakeLister())
    with TestClient(app, base_url=BASE_URL):
        svc = app.state.aios.sessions
        assert isinstance(svc._run_starter, HubRunStarter)  # pyright: ignore[reportPrivateUsage]
        assert svc._discovery is app.state.aios.models  # pyright: ignore[reportPrivateUsage]


# --- R9: eski oturumlar ------------------------------------------------------------------


def test_legacy_ask_and_design_sessions_still_work(cd: ChatDaemon) -> None:
    pid = cd.project()
    a = cd.chat(mode="ask", project_id=pid, provider="claude", model="m")
    d = cd.chat(mode="design", provider="claude", model="m")
    for s in (a, d):
        cd.say(s["session_id"], "README ne anlatıyor?")
        snap = cd.settle(s["session_id"])
        assert snap["turns"][-1]["status"] == "complete"
        assert snap["tasks"] == []
    modes = {s["mode"] for s in cd.client.get("/api/sessions", headers=cd.auth).json()}
    assert modes == {"ask", "design"}
    chat = cd.chat()
    assert [
        s["session_id"] for s in cd.client.get("/api/sessions?mode=chat", headers=cd.auth).json()
    ] == [chat["session_id"]]
    r = cd.task(a["session_id"], request="x")
    assert r.status_code == 201  # ask oturumu da projeye bağlı: elle görev başlatılabilir


# --- P1-F (FixPacket) --------------------------------------------------------------------


def test_nested_code_fence_in_three_backtick_task_block_is_kept_whole(cd: ChatDaemon) -> None:
    """F1: ``aios-task`` içindeki ```python bloğu görevi kesmez."""
    pid = cd.project()
    sid = cd.chat(project_id=pid)["session_id"]
    cd.rec.replies.append(
        "Tamam.\n\n```aios-task\nBaşlık\nAmaç: f ekle\n```python\ndef f(): pass\n```\n"
        "Kabul ölçütleri: test geçer\n```\n"
    )
    cd.say(sid, "f ekle")
    cd.settle(sid)
    props = [e["payload"] for e in cd.events(sid) if e["type"] == "session.task_proposed"]
    assert len(props) == 1 and props[0]["request"].endswith("Kabul ölçütleri: test geçer")
    assert "````aios-task" in cd.rec.requests[-1].system_prompt  # protokol 4'lü çit ister


def test_delete_while_task_starting_is_409_then_succeeds(cd: ChatDaemon) -> None:
    """F2: başlatma sürerken silme 409 ``task_starting``; başlatma bitince silme başarılı."""
    import threading

    pid = cd.project()
    sid = cd.chat(project_id=pid)["session_id"]
    entered, release = threading.Event(), threading.Event()

    class SlowStarter:
        async def start(self, project_id: str, request: str) -> str:
            import asyncio

            entered.set()
            while not release.is_set():
                await asyncio.sleep(0.01)
            return "run-slow"

    cd.state.sessions._run_starter = SlowStarter()  # pyright: ignore[reportPrivateUsage]
    result: dict[str, Any] = {}

    def _start() -> None:
        r = cd.task(sid, request="uzun görev")
        result["status"] = r.status_code

    t = threading.Thread(target=_start)
    t.start()
    try:
        assert entered.wait(5)
        r = cd.client.delete(f"/api/sessions/{sid}", headers=cd.auth)
        assert (r.status_code, r.json()["code"]) == (409, "task_starting")
    finally:
        release.set()
        t.join(5)
    assert result["status"] == 201
    r = cd.client.delete(f"/api/sessions/{sid}", headers=cd.auth)
    assert r.status_code == 204, r.text


def test_removed_config_alias_is_not_sent_as_raw_model_id(cd: ChatDaemon) -> None:
    """F3: yapılandırmadan kaldırılan takma ad (``coder``) yeniden başlatmadan sonra ham kimlik
    olarak kaydedilmez; tur ``failed`` olur. Keşfedilmiş kimlik ise yeniden kaydedilir."""
    c, h = cd.client, cd.auth
    s = cd.chat(provider="ollama", model="coder")
    assert s["model_source"] == "config"
    c.get("/api/models", headers=h)
    d = cd.chat(provider="ollama", model="llama3:8b")
    assert d["model_source"] == "discovered"
    svc = cd.state.sessions
    pool = svc.pool
    # "yeniden başlatma": çalışma zamanı kayıtları ve keşif belleği boş; takma ad config'den gitti
    del svc._providers["ollama"].models["coder"]  # pyright: ignore[reportPrivateUsage]
    pool._runtime_models.clear()  # pyright: ignore[reportPrivateUsage]
    cd.state.models._seen.clear()  # pyright: ignore[reportPrivateUsage]
    before = len(cd.rec.requests)
    cd.say(s["session_id"], "selam")
    snap = cd.settle(s["session_id"])
    assert snap["turns"][-1]["status"] == "failed"
    assert len(cd.rec.requests) == before  # hiçbir modele gönderilmedi
    assert "coder" not in pool._runtime_models.get("ollama", {})  # pyright: ignore[reportPrivateUsage]
    cd.say(d["session_id"], "selam")
    snap = cd.settle(d["session_id"])
    assert snap["turns"][-1]["status"] == "complete"
    assert cd.rec.requests[-1].model == "llama3:8b"
    # model değişimi kaynağı günceller
    r = c.patch(
        f"/api/sessions/{d['session_id']}/model",
        json={"provider": "claude", "model": "m"},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["model_source"] == "config"


def test_window_overflow_without_ledger_warns_context_truncated(tmp_path: Path) -> None:
    """F4: defterin kapsamadığı tur pencereden düşerse ``limit_warning(context_truncated)``."""
    gen = _daemon(tmp_path, chat_window_turns=2, ledger_mode="window")
    d = next(gen)
    try:
        sid = d.chat()["session_id"]
        for i in range(3):
            d.say(sid, f"soru {i}")
            d.settle(sid)
        warns = [
            e["payload"]
            for e in d.events(sid)
            if e["type"] == "session.limit_warning" and e["payload"]["code"] == "context_truncated"
        ]
        assert warns == []  # pencere henüz taşmadı
        d.say(sid, "soru 3")
        d.settle(sid)
        warns = [
            e["payload"]
            for e in d.events(sid)
            if e["type"] == "session.limit_warning" and e["payload"]["code"] == "context_truncated"
        ]
        assert len(warns) == 1 and warns[0]["dropped_turns"] == 1
        assert "soru 0" not in d.rec.requests[-1].prompt
    finally:
        gen.close()


def test_ledger_covered_window_drop_does_not_warn(tmp_path: Path) -> None:
    """F4: defter düşen turu kapsıyorsa uyarı yok (normal sıkıştırma yolu)."""
    gen = _daemon(tmp_path, chat_window_turns=2)
    d = next(gen)
    try:
        sid = d.chat()["session_id"]
        for i in range(4):
            d.say(sid, f"soru {i}")
            d.settle(sid)
        assert d.rec.compress_calls >= 1
        assert not [
            e
            for e in d.events(sid)
            if e["type"] == "session.limit_warning" and e["payload"]["code"] == "context_truncated"
        ]
    finally:
        gen.close()


# --- ADR-013: otomatik görev başlatma -----------------------------------------------------


def test_auto_start_task_on_proposal(cda: ChatDaemon) -> None:
    pid = cda.project()
    sid = cda.chat(project_id=pid)["session_id"]
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "giriş formuna doğrulama ekle")
    snap = cda.settle(sid)
    ev = cda.events(sid)
    types = [e["type"] for e in ev if e["type"].startswith("session.task_")]
    assert types == ["session.task_proposed", "session.task_started"]
    prop = ev[[e["type"] for e in ev].index("session.task_proposed")]["payload"]
    assert len(cda.starter.calls) == 1 and cda.starter.calls == [(pid, prop["request"])]
    assert snap["tasks"][0]["run_id"] == "run-1" and snap["tasks"][0]["source"] == "model"
    assert snap["session"]["task_run_ids"] == ["run-1"]
    # ikinci kez başlamaz (409), yeni olay yok
    r = cda.task(sid, proposal_id=prop["proposal_id"])
    assert (r.status_code, r.json()["code"]) == (409, "task_already_started")
    assert len(cda.starter.calls) == 1


def test_auto_start_failure_emits_persistent_event(cda: ChatDaemon) -> None:
    pid = cda.project()
    sid = cda.chat(project_id=pid)["session_id"]
    cda.starter.fail = True
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "giriş formuna doğrulama ekle")
    snap = cda.settle(sid)
    ev = cda.events(sid)
    failed = [e["payload"] for e in ev if e["type"] == "session.task_start_failed"]
    assert len(failed) == 1
    assert set(failed[0]) == {"proposal_id", "turn_id", "code"}
    assert failed[0]["code"] == "build_start_failed"
    assert "proje kilitli" not in str(failed[0])
    assert not [e for e in ev if e["type"] == "session.task_started"]
    assert snap["tasks"][0]["run_id"] is None
    # elle yeniden deneme mümkün
    cda.starter.fail = False
    r = cda.task(sid, proposal_id=failed[0]["proposal_id"])
    assert r.status_code == 201


def test_auto_start_never_tried_without_project_or_block(cda: ChatDaemon) -> None:
    free = cda.chat()["session_id"]
    cda.rec.replies.append(TASK_REPLY)
    cda.say(free, "giriş formuna doğrulama ekle")
    cda.settle(free)
    assert not [e for e in cda.events(free) if e["type"].startswith("session.task_")]
    pid = cda.project()
    sid = cda.chat(project_id=pid)["session_id"]
    cda.say(sid, "bu kod ne yapıyor?")  # blok yok
    cda.settle(sid)
    assert not [e for e in cda.events(sid) if e["type"].startswith("session.task_")]
    assert cda.starter.calls == []


def test_auto_start_off_keeps_proposal_only(cd: ChatDaemon) -> None:
    pid = cd.project()
    sid = cd.chat(project_id=pid)["session_id"]
    cd.rec.replies.append(TASK_REPLY)
    cd.say(sid, "ekle")
    cd.settle(sid)
    assert [e["type"] for e in cd.events(sid) if e["type"].startswith("session.task_")] == [
        "session.task_proposed"
    ]
    assert cd.starter.calls == []


def test_task_protocol_demands_explicit_change_request(cda: ChatDaemon) -> None:
    pid = cda.project()
    sid = cda.chat(project_id=pid)["session_id"]
    cda.say(sid, "merhaba")
    cda.settle(sid)
    prompt = cda.rec.requests[-1].system_prompt
    assert "HEMEN başlar" in prompt and "AÇIKÇA" in prompt
    assert "Soru, açıklama, inceleme" in prompt and "EKLEME" in prompt


# --- ADR-013 D6: otomatik başlatma güvenlik sınırları -------------------------------------


class FakeActivity:
    def __init__(self) -> None:
        self.active: set[str] = set()

    def is_active(self, run_id: str) -> bool:
        return run_id in self.active


def _task_events(d: ChatDaemon, sid: str) -> list[str]:
    return [e["type"] for e in d.events(sid) if e["type"].startswith("session.task_")]


def test_auto_start_cap_per_session_falls_back_to_manual(tmp_path: Path) -> None:
    gen = _daemon(tmp_path, max_auto_tasks_per_session=1)
    d = next(gen)
    try:
        sid = d.chat(project_id=d.project())["session_id"]
        d.rec.replies.append(TASK_REPLY)
        d.say(sid, "ekle")
        d.settle(sid)
        d.rec.replies.append(TASK_REPLY)
        d.say(sid, "ekle")
        snap = d.settle(sid)
        assert len(d.starter.calls) == 1
        skipped = [e["payload"] for e in d.events(sid) if e["type"] == "session.task_auto_skipped"]
        assert len(skipped) == 1 and skipped[0]["reason"] == "auto_limit"
        assert set(skipped[0]) == {"proposal_id", "turn_id", "reason"}
        # kalıcı: anlık görüntüde nedeni görünür; elle başlatılabilir
        assert (
            snap["tasks"][1]["skip_reason"] == "auto_limit" and snap["tasks"][1]["run_id"] is None
        )
        r = d.task(sid, proposal_id=snap["tasks"][1]["proposal_id"])
        assert r.status_code == 201
        assert d.settle(sid)["tasks"][1]["skip_reason"] is None
    finally:
        gen.close()


def test_auto_start_skipped_while_session_task_running(cda: ChatDaemon) -> None:
    activity = FakeActivity()
    cda.state.sessions._run_activity = activity  # pyright: ignore[reportPrivateUsage]
    sid = cda.chat(project_id=cda.project())["session_id"]
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "ekle")
    cda.settle(sid)
    activity.active.add("run-1")
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "bir de şunu ekle")
    snap = cda.settle(sid)
    assert len(cda.starter.calls) == 1
    assert snap["tasks"][1]["skip_reason"] == "task_running"
    assert _task_events(cda, sid)[-1] == "session.task_auto_skipped"
    # koşu bitince sonraki öneri yine otomatik başlar
    activity.active.clear()
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "bir de şunu ekle")
    cda.settle(sid)
    assert len(cda.starter.calls) == 2


def test_auto_start_skipped_for_archived_session(cda: ChatDaemon) -> None:
    sid = cda.chat(project_id=cda.project())["session_id"]
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "ekle")
    cda.settle(sid)
    svc = cda.state.sessions
    prop = svc.store.list_tasks(sid)[0]
    svc.store.update_session(sid, prop.created_at, status="archived")
    assert svc._auto_skip_reason(sid) == "session_not_active"  # pyright: ignore[reportPrivateUsage]


def test_auto_start_never_in_ask_or_design(cda: ChatDaemon) -> None:
    pid = cda.project()
    for mode in ("ask", "design"):
        body: dict[str, object] = {"mode": mode, "provider": "claude", "model": "m"}
        if mode == "ask":
            body["project_id"] = pid
        sid = cda.chat(**body)["session_id"]
        cda.rec.replies.append(TASK_REPLY)
        cda.say(sid, "ekle")
        cda.settle(sid)
        assert not [e for e in cda.events(sid) if e["type"].startswith("session.task_")]
    assert cda.starter.calls == []


def test_replay_and_resubscribe_never_restart_task(cda: ChatDaemon) -> None:
    sid = cda.chat(project_id=cda.project())["session_id"]
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "ekle")
    cda.settle(sid)
    for _ in range(3):
        cda.snap(sid)
        sub = cda.state.sessions.subscribe(sid, 0)
        sub.close()
    cda.settle(sid)
    assert len(cda.starter.calls) == 1


def test_start_error_is_persisted_in_snapshot(cda: ChatDaemon) -> None:
    sid = cda.chat(project_id=cda.project())["session_id"]
    cda.starter.fail = True
    cda.rec.replies.append(TASK_REPLY)
    cda.say(sid, "ekle")
    snap = cda.settle(sid)
    assert snap["tasks"][0]["start_error"] == "build_start_failed"
    cda.starter.fail = False
    assert cda.task(sid, proposal_id=snap["tasks"][0]["proposal_id"]).status_code == 201
    assert cda.settle(sid)["tasks"][0]["start_error"] is None
