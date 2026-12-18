"""Faz 7.5 G — ASK/DESIGN oturumları uçtan uca (ADR-008 DoD 3–8, 11'in daemon tarafı).

Gerçek ``create_app`` + gerçek ``SessionService``/``SessionStore`` + gerçek ``ProviderPool``.
Gerçek LLM yok: ASK senaryosunda gerçek ``ClaudeCliAdapter`` + argv/stdin/cwd kaydeden sahte
``claude`` betiği; DESIGN senaryolarında ``MockAdapter`` (``tests/api/session_support``).
Her şey ``tmp_path`` altında; ``~/.aios`` değişmez (otomatik fikstür karşılaştırır).
"""

import json
import stat
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.contracts.config import AppConfig
from aios_daemon.contracts.session import ChatTurn
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.claude_cli import ClaudeCliAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.session.store import SessionStore
from tests.api.conftest import BASE_URL, PORT, SessionDaemon, empty_env, git_repo
from tests.api.conftest import make_settings as _make_settings
from tests.api.session_support import (
    CRITIQUE_JSON,
    Brain,
    build_session_app,
    session_policy_json,
    wait_until,
)
from tests.api.test_ws import recv_json
from tests.api.test_ws_sessions import read_until, url

FIXTURE_PARTIAL = Path(__file__).resolve().parents[1] / "fixtures" / "claude_stream_partial.jsonl"


# --- ~/.aios izolasyonu -----------------------------------------------------------------------


def _aios_listing() -> list[str]:
    root = Path.home() / ".aios"
    return sorted(p.name for p in root.iterdir()) if root.is_dir() else []


@pytest.fixture(autouse=True)
def _home_aios_untouched() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Test ``~/.aios``'a yeni dosya/dizin eklememeli ya da silmemeli (üst düzey adlar)."""
    before = _aios_listing()
    yield
    assert _aios_listing() == before


# --- yardımcılar ------------------------------------------------------------------------------


def _fake_claude(tmp: Path) -> tuple[Path, Path]:
    """argv/stdin/cwd'yi ``rec.json``'a yazan, kısmi akış fikstürünü basan sahte ``claude``."""
    rec = tmp / "fake-claude-rec.json"
    script = tmp / "claude"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "sys.stdout.reconfigure(encoding='utf-8', newline='\\n')\n"
        "if sys.argv[1:] == ['--version']:\n"
        "    print('2.1.346'); sys.exit(0)\n"
        "stdin = sys.stdin.buffer.read().decode('utf-8')\n"
        f"open({str(rec)!r}, 'w', encoding='utf-8').write(json.dumps("
        "{'argv': sys.argv[1:], 'stdin': stdin, 'cwd': os.getcwd()}))\n"
        f"sys.stdout.write(open({str(FIXTURE_PARTIAL)!r}, encoding='utf-8').read())\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, rec


def _ask_app(tmp_path: Path, binary: Path) -> Any:
    settings = _make_settings(tmp_path)
    Path(settings.routing_policy_path).write_text(session_policy_json(), encoding="utf-8")

    def pool_factory(
        app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring
    ) -> ProviderPool:
        del env
        adapters: dict[str, ProviderAdapter] = {
            "claude": ClaudeCliAdapter(
                "claude", binary=str(binary), models={"m": "claude-haiku-5-5"}
            ),
            "codex": MockAdapter("codex", "google"),
            "local": MockAdapter("local", "local"),
        }
        return ProviderPool(
            adapters, app_cfg.providers, now=wiring.now, persistence=wiring.persistence
        )

    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return create_app(
        settings,
        config_path=tmp_path / ".aios" / "config.yaml",
        pool_factory=pool_factory,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
    )


@pytest.fixture
def design4(tmp_path: Path) -> Iterator[SessionDaemon]:
    """Sıkıştırma her 4 kullanıcı turunda bir (ADR-008 K1; varsayılan)."""
    brain = Brain()
    app = build_session_app(tmp_path, brain, ledger_every_n_turns=4)
    with TestClient(app, base_url=BASE_URL) as client:
        yield SessionDaemon(client=client, app=app, tmp_path=tmp_path, brain=brain)


# --- ASK --------------------------------------------------------------------------------------


def test_ask_end_to_end_read_only_with_deny_rules(tmp_path: Path) -> None:
    binary, rec = _fake_claude(tmp_path)
    repo = git_repo(tmp_path / "repo")
    (repo / ".env").write_text("SECRET_TOKEN=ÇOK_GİZLİ_DEĞER\n", encoding="utf-8")
    # AST ile ayrıştırılabilir gizli dosya (deseni `secrets*`): süzgeç olmasa dilime girerdi
    (repo / "secrets.py").write_text(
        "def gizli_anahtar_fonksiyonu():\n    return 'ÇOK_GİZLİ_DEĞER_PY'\n", encoding="utf-8"
    )
    (repo / "app.py").write_text("def merhaba():\n    return 1\n", encoding="utf-8")
    from tests.e2e.helpers import sh_git

    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "app")
    app = _ask_app(tmp_path, binary)
    wt_before = sh_git(repo, "worktree", "list", "--porcelain")
    with TestClient(app, base_url=BASE_URL) as client:
        token = app.state.aios.token
        h = {"Authorization": f"Bearer {token}"}
        pid = client.post("/api/projects", json={"path": str(repo)}, headers=h).json()["id"]
        r = client.post(
            "/api/sessions",
            json={"mode": "ask", "project_id": pid, "provider": "claude", "model": "m"},
            headers=h,
        )
        assert r.status_code == 201, r.text
        sid = r.json()["session_id"]
        with client.websocket_connect(
            f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}?token={token}"
        ) as sock:
            assert recv_json(sock)["type"] == "hello"
            r = client.post(
                f"/api/sessions/{sid}/turns", json={"content": "merhaba() ne yapar?"}, headers=h
            )
            assert r.status_code == 202, r.text
            turn_id = r.json()["turn_id"]
            msgs = read_until(sock, "session.turn_completed")
        types = [m["type"] for m in msgs]
        assert types[0] == "session.turn_started"
        deltas = [m for m in msgs if m["type"] == "session.message_delta"]
        assert deltas and all(m["seq"] is None for m in deltas)  # delta'lar geçici
        assert "".join(m["payload"]["text"] for m in deltas) == "Hello there, friend!"
        assert msgs[-1]["payload"]["turn_id"] == turn_id

        wait_until(
            lambda: (
                client.get(f"/api/sessions/{sid}/snapshot", headers=h).json()["in_flight"] is None
            ),
            what="tur bitişi",
        )
        snap = client.get(f"/api/sessions/{sid}/snapshot", headers=h).json()
        assert [t["role"] for t in snap["turns"]] == ["user", "assistant"]
        assert snap["turns"][-1]["status"] == "complete"
        assert snap["turns"][-1]["content"] == "Hello there, friend!"

    call = json.loads(rec.read_text(encoding="utf-8"))
    argv: list[str] = call["argv"]
    # read_only kipi: yalnız okuma araçları, dontAsk; yazma aracı yok
    assert argv[argv.index("--tools") + 1] == "Read,Grep,Glob"
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "Edit" not in " ".join(argv) and "acceptEdits" not in argv
    # deny_read_globs sürücüye --disallowedTools olarak ulaştı (gizli desenler)
    assert "--disallowedTools" in argv
    denied = argv[argv.index("--disallowedTools") + 1 :]
    assert denied and all(d.startswith("Read(") for d in denied)
    assert any(".env" in d for d in denied)
    assert "--include-partial-messages" in argv  # canlı akış
    # çalışma dizini = proje kökü (nötr dizin değil); gizli dosya içeriği isteme sızmadı
    assert Path(call["cwd"]).resolve() == repo.resolve()
    assert "ÇOK_GİZLİ_DEĞER" not in call["stdin"]
    assert (
        "ÇOK_GİZLİ_DEĞER_PY" not in call["stdin"]
        and "gizli_anahtar_fonksiyonu" not in call["stdin"]
    )
    # pozitif kontrol: normal kaynak dosya dilime girdi (negatif kontrol bu sayede anlamlı)
    assert "app.py — 1 sembol: merhaba" in call["stdin"]
    assert "secrets.py" not in call["stdin"]  # süzgeç olmasa dosya haritasında sembolüyle görünürdü
    assert "merhaba() ne yapar?" in call["stdin"]
    # ASK worktree açmaz, depoyu değiştirmez
    assert sh_git(repo, "worktree", "list", "--porcelain") == wt_before
    assert sh_git(repo, "status", "--porcelain") == ""


# --- DESIGN -----------------------------------------------------------------------------------


def test_design_full_flow_to_promote_and_build(design4: SessionDaemon) -> None:
    d = design4
    c, h = d.client, d.auth
    # repo olmadan oturum
    s = d.mk("design")
    sid = s["session_id"]
    assert s["project_id"] is None and s["mode"] == "design"

    # 3 tur: sıkıştırma yok; 4. tur: sıkıştırma + defter
    for i in range(1, 4):
        d.say(sid, f"mesaj-{i}")
        d.settle(sid)
        assert c.get(f"/api/sessions/{sid}/ledger", headers=h).json() is None
    d.say(sid, "mesaj-4")
    snap = d.settle(sid)
    ledger = c.get(f"/api/sessions/{sid}/ledger", headers=h).json()
    assert ledger is not None and ledger["revision"] >= 1
    assert "SQLite kullan" in ledger["decided_items"]
    assert snap["ledger"]["revision"] == ledger["revision"]
    revs = c.get(f"/api/sessions/{sid}/ledger/revisions", headers=h).json()
    assert revs[0]["revision"] == ledger["revision"] and revs[0]["reason"] == "llm"

    # 5. tur: bulut istemi defter + son 3 tur; en eski tur ham olarak yok
    d.say(sid, "mesaj-5")
    d.settle(sid)
    last_prompt = d.brain.prompts[-1]
    assert "SQLite kullan" in last_prompt and "mesaj-5" in last_prompt
    assert "mesaj-1" not in last_prompt

    # model ailesi değişimi (anthropic -> google): önce sıkıştırma, sonra değişim
    revs_before = len(c.get(f"/api/sessions/{sid}/ledger/revisions", headers=h).json())
    r = c.patch(f"/api/sessions/{sid}/model", json={"provider": "codex", "model": "m"}, headers=h)
    assert r.status_code == 200 and r.json()["active_family"] == "google"
    revs_after = len(c.get(f"/api/sessions/{sid}/ledger/revisions", headers=h).json())
    # aile değişimi sıkıştırması gerçekten koştu: yeni revizyon eklendi, sonuncusu 'llm' kaynaklı
    revs_list = c.get(f"/api/sessions/{sid}/ledger/revisions", headers=h).json()
    assert revs_after > revs_before
    assert any(rv["reason"] == "llm" for rv in revs_list)

    # tek aile (eleştirmen de google): çapraz eleştiri yok
    r = c.post(f"/api/sessions/{sid}/critique", headers=h)
    assert (r.status_code, r.json()["code"]) == (409, "no_cross_family")

    # claude'a dön: eleştirmen codex (google) -> çapraz aile tamam
    r = c.patch(f"/api/sessions/{sid}/model", json={"provider": "claude", "model": "m"}, headers=h)
    assert r.status_code == 200 and r.json()["active_family"] == "anthropic"
    r = c.post(f"/api/sessions/{sid}/critique", headers=h)
    assert r.status_code == 202, r.text
    snap = d.settle(sid)
    card = snap["critiques"][0]
    assert card["critic_model_family"] == "google"
    assert len(card["findings"]) == len(CRITIQUE_JSON["findings"])
    rev_pre = c.get(f"/api/sessions/{sid}/ledger", headers=h).json()["revision"]
    r = c.post(
        f"/api/sessions/{sid}/critiques/{card['critique_id']}/apply",
        json={"finding_index": 0},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["added"] is True
    assert r.json()["ledger"]["revision"] == rev_pre + 1

    # promote: boş tmp dizini -> git init + kayıt + gerçek RunStarter (OrchestratorHub)
    target = d.tmp_path / "yeni-proje"
    target.mkdir()
    body = {
        "target_project_path": str(target),
        "spec_filename": "tasarim.md",
        "init_git_if_missing": True,
        "register_project": True,
    }
    r = c.post(f"/api/sessions/{sid}/promote/prepare", json=body, headers=h)
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["will_init_git"] is True
    assert not (target / ".git").exists() and not (target / ".aios").exists()  # prepare yazmaz
    r = c.post(
        f"/api/sessions/{sid}/promote/confirm",
        json={"plan_id": plan["plan_id"], "start_build": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    resp = r.json()
    run_id, project_id = resp["run_id"], resp["project_id"]
    assert run_id and project_id and resp["created_repo"] is True
    assert (target / ".git").exists()
    assert (target / ".aios" / "project.yaml").is_file()
    assert "SQLite" in (target / ".aios" / "specs" / "tasarim.md").read_text(encoding="utf-8")
    assert c.get(f"/api/sessions/{sid}", headers=h).json()["promoted_run_id"] == run_id
    assert [p["id"] for p in c.get("/api/projects", headers=h).json()] == [project_id]
    runs = c.get("/api/runs", headers=h).json()
    assert run_id in {r["run_id"] for r in runs}
    # ikinci promote 409
    plan2 = c.post(
        f"/api/sessions/{sid}/promote/prepare", json=body | {"spec_filename": "b.md"}, headers=h
    ).json()
    r = c.post(
        f"/api/sessions/{sid}/promote/confirm", json={"plan_id": plan2["plan_id"]}, headers=h
    )
    assert (r.status_code, r.json()["code"]) == (409, "already_promoted")


# --- WS yeniden bağlanma ------------------------------------------------------------------------


def test_ws_reconnect_no_gaps_no_duplicates(design4: SessionDaemon) -> None:
    d = design4
    sid = d.mk("design")["session_id"]
    d.say(sid, "bir")
    d.settle(sid)
    last = d.snap(sid)["last_seq"]
    with d.client.websocket_connect(url(d, sid, 0)) as sock:
        seqs = [recv_json(sock)["seq"] for _ in range(last)]
    assert seqs == list(range(1, last + 1))
    mid = seqs[len(seqs) // 2]
    with d.client.websocket_connect(url(d, sid, mid)) as sock:
        got = [recv_json(sock)["seq"] for _ in range(last - mid)]
    assert got == list(range(mid + 1, last + 1))


# --- restart ----------------------------------------------------------------------------------


def test_restart_marks_streaming_turn_interrupted_daemon_restart(tmp_path: Path) -> None:
    brain = Brain()
    app = build_session_app(tmp_path, brain)
    with TestClient(app, base_url=BASE_URL) as client:
        h = {"Authorization": f"Bearer {app.state.aios.token}"}
        sid = client.post(
            "/api/sessions", json={"mode": "design", "provider": "claude", "model": "m"}, headers=h
        ).json()["session_id"]
    # daemon kapalı; diskte çökme benzetimi: 'streaming' tur kalıntısı
    store = SessionStore(tmp_path / ".aios" / "sessions.db")
    created = store.get_session(sid).created_at  # type: ignore[union-attr]
    store.add_turn(
        ChatTurn(
            turn_id="t-yarim",
            session_id=sid,
            idx=0,
            role="assistant",
            content="yarım",
            status="streaming",
            created_at=created,
        )
    )
    store.close()
    app2 = build_session_app(tmp_path, brain)
    with TestClient(app2, base_url=BASE_URL) as client:
        h = {"Authorization": f"Bearer {app2.state.aios.token}"}
        snap = client.get(f"/api/sessions/{sid}/snapshot", headers=h).json()
        turn = snap["turns"][0]
        assert turn["status"] == "interrupted"
        assert turn["error_kind"] == "daemon_restart"
        assert snap["in_flight"] is None
        # oturum kullanılabilir kalır
        r = client.post(f"/api/sessions/{sid}/turns", json={"content": "devam"}, headers=h)
        assert r.status_code == 202


# --- güvenlik ---------------------------------------------------------------------------------


def test_rest_and_ws_rejected_without_token(tmp_path: Path) -> None:
    brain = Brain()
    app = build_session_app(tmp_path, brain)
    with TestClient(app, base_url=BASE_URL) as client:
        h = {"Authorization": f"Bearer {app.state.aios.token}"}
        sid = client.post(
            "/api/sessions", json={"mode": "design", "provider": "claude", "model": "m"}, headers=h
        ).json()["session_id"]
        for method, path in [
            ("GET", "/api/sessions"),
            ("POST", "/api/sessions"),
            ("GET", f"/api/sessions/{sid}"),
            ("GET", f"/api/sessions/{sid}/snapshot"),
            ("POST", f"/api/sessions/{sid}/turns"),
            ("PATCH", f"/api/sessions/{sid}/model"),
            ("POST", f"/api/sessions/{sid}/critique"),
            ("POST", f"/api/sessions/{sid}/promote/prepare"),
            ("POST", f"/api/sessions/{sid}/promote/confirm"),
            ("DELETE", f"/api/sessions/{sid}"),
        ]:
            r = client.request(method, path, json={})
            assert r.status_code in (401, 403), (method, path, r.status_code)
            r = client.request(method, path, json={}, headers={"Authorization": "Bearer yanlis"})
            assert r.status_code in (401, 403), (method, path, r.status_code)
        for q in ("", "?token=yanlis"):
            with (
                pytest.raises(WebSocketDisconnect) as ei,
                client.websocket_connect(f"ws://127.0.0.1:{PORT}/ws/sessions/{sid}{q}"),
            ):
                pass
            assert ei.value.code == 1008
        # oturum tokensiz istekle silinmedi
        assert client.get(f"/api/sessions/{sid}", headers=h).status_code == 200
