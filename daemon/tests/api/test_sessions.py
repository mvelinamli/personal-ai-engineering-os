"""Oturum REST uçları (ADR-008 D11): CRUD, tur 202 akışı, defter, eleştiri, Promote, hata eşlemesi,
güvenlik ve yaşam döngüsü. Gerçek LLM yok (mock sürücüler)."""

import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.security import PUBLIC_PATHS
from aios_daemon.contracts.session import ChatTurn, Session
from aios_daemon.session.service import SessionError
from aios_daemon.session.store import SessionStore
from tests.api.conftest import (
    ALLOWED_ORIGIN,
    BASE_URL,
    Daemon,
    SessionDaemon,
    build_app,
    git_repo,
)
from tests.api.session_support import Brain, build_session_app, wait_until

# --- güvenlik: token yoksa 401 (hem yanlış token) -----------------------------------------

SID = "0123456789ab"


def _derive_endpoints() -> list[tuple[str, str]]:
    """Uygulamanın (`app`) tüm HTTP uçları (yol parametreleri örnek değerle doldurulur); yalnız
    `PUBLIC_PATHS` hariç: yeni eklenen uçlar token testine otomatik girer."""
    with tempfile.TemporaryDirectory() as tmp:
        app = build_app(Path(tmp))
    out: list[tuple[str, str]] = []
    # FastAPI'de `include_router` yönlendiricileri tembeldir (app.routes düzleşmez): OpenAPI
    # şeması aynı uç kümesini (path × method) verir.
    paths: dict[str, dict[str, Any]] = app.openapi()["paths"]
    for template, item in paths.items():
        if template in PUBLIC_PATHS:
            continue
        path = re.sub(r"\{[^}]+\}", lambda m: "c1" if "critique" in m.group(0) else SID, template)
        out.extend((method.upper(), path) for method in item)
    return sorted(out)


ENDPOINTS: list[tuple[str, str]] = _derive_endpoints()


def test_derived_endpoints_cover_session_routes() -> None:
    assert len(ENDPOINTS) >= 18
    assert ("POST", f"/api/sessions/{SID}/ledger/revert") in ENDPOINTS
    assert all(path != "/api/health" for _, path in ENDPOINTS)


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
def test_every_endpoint_requires_token(daemon: Daemon, method: str, path: str) -> None:
    for headers in ({}, {"Authorization": "Bearer yanlis"}):
        r = daemon.client.request(method, path, headers=headers, json={})
        assert r.status_code == 401, (method, path)
        assert r.json()["code"] == "unauthorized"


@pytest.mark.parametrize(("method", "path"), ENDPOINTS[:3])
def test_foreign_origin_rejected_with_token(daemon: Daemon, method: str, path: str) -> None:
    r = daemon.client.request(
        method, path, headers={**daemon.auth, "Origin": "http://evil.example"}, json={}
    )
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden_origin"


def test_patch_allowed_by_cors_preflight(sdaemon: SessionDaemon) -> None:
    r = sdaemon.client.options(
        f"/api/sessions/{SID}",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert r.status_code == 200
    assert "PATCH" in r.headers["access-control-allow-methods"]


# --- CRUD ---------------------------------------------------------------------------------


def test_create_list_get_update_delete(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    d = sdaemon.mk(title="Taslak")
    Session.model_validate(d)
    assert d["mode"] == "design" and d["project_id"] is None
    assert d["active_provider"] == "claude" and d["active_family"] == "anthropic"
    assert (sdaemon.tmp_path / ".aios" / "drafts" / d["session_id"]).is_dir()

    assert c.get("/api/sessions", headers=h).json()[0]["session_id"] == d["session_id"]
    assert c.get("/api/sessions?mode=ask", headers=h).json() == []
    assert len(c.get("/api/sessions?drafts_only=true", headers=h).json()) == 1
    assert c.get(f"/api/sessions/{d['session_id']}", headers=h).json()["title"] == "Taslak"

    r = c.patch(f"/api/sessions/{d['session_id']}", json={"title": "Yeni"}, headers=h)
    assert r.status_code == 200 and r.json()["title"] == "Yeni"
    r = c.patch(f"/api/sessions/{d['session_id']}", json={"status": "archived"}, headers=h)
    assert r.json()["status"] == "archived"
    assert c.get("/api/sessions?status=active", headers=h).json() == []
    r = c.post(f"/api/sessions/{d['session_id']}/turns", json={"content": "x"}, headers=h)
    assert (r.status_code, r.json()["code"]) == (409, "session_archived")

    assert c.delete(f"/api/sessions/{d['session_id']}", headers=h).status_code == 204
    assert not (sdaemon.tmp_path / ".aios" / "drafts" / d["session_id"]).exists()
    r = c.get(f"/api/sessions/{d['session_id']}", headers=h)
    assert (r.status_code, r.json()["code"]) == (404, "session_not_found")


def test_create_validation_errors(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    cases: list[tuple[dict[str, Any], int, str]] = [
        ({"mode": "ask"}, 422, "project_required"),
        ({"mode": "ask", "project_id": "yok"}, 404, "project_not_found"),
        ({"mode": "design", "provider": "nope", "model": "m"}, 422, "unknown_provider"),
        ({"mode": "design", "provider": "claude", "model": "x"}, 422, "unknown_model"),
        ({"mode": "design", "provider": "claude"}, 422, "model_required"),
        ({"mode": "bogus"}, 422, "validation_error"),
    ]
    for body, status, code in cases:
        r = c.post("/api/sessions", json=body, headers=h)
        assert (r.status_code, r.json()["code"]) == (status, code), body


def test_session_error_mapping_includes_error_kind_only_when_set(
    sdaemon: SessionDaemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = sdaemon.state.sessions
    cases = [
        (409, "critique_in_progress", ""),
        (409, "session_deleting", ""),
        (503, "shutting_down", ""),
        (502, "critique_failed", "quota_limit"),
    ]
    for status, code, kind in cases:

        def boom(_sid: str, *, _s: int = status, _c: str = code, _k: str = kind) -> Session:
            raise SessionError(_s, _c, "ileti /Users/x/gizli/dosya.txt", error_kind=_k)

        monkeypatch.setattr(svc, "get_session", boom)
        r = sdaemon.client.get(f"/api/sessions/{SID}", headers=sdaemon.auth)
        assert r.status_code == status
        body = r.json()
        assert body["code"] == code
        assert ("error_kind" in body) == bool(kind)
        assert "/Users/x/gizli" not in body["message"]  # yol maskelenir


# --- tur 202 akışı ------------------------------------------------------------------------


def test_send_turn_202_then_snapshot_and_paging(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    s = sdaemon.mk()
    sid = s["session_id"]
    acc = sdaemon.say(sid, "ilk")
    assert set(acc) == {"turn_id", "user_turn_id", "user_idx", "assistant_idx"}
    snap = sdaemon.settle(sid)
    turns = [ChatTurn.model_validate(t) for t in snap["turns"]]
    assert [t.role for t in turns[:2]] == ["user", "assistant"]
    assert turns[1].turn_id == acc["turn_id"] and turns[1].status == "complete"
    assert turns[1].content == "yanıt-1"
    assert snap["in_flight"] is None and snap["last_seq"] >= 2
    assert snap["ledger"]["decided_items"] == ["SQLite kullan"]  # her turdan sonra sıkıştırma

    sdaemon.say(sid, "ikinci")
    sdaemon.settle(sid)
    page = c.get(f"/api/sessions/{sid}/turns?limit=2", headers=h).json()
    assert len(page) == 2
    older = c.get(f"/api/sessions/{sid}/turns?before_idx={page[0]['idx']}&limit=50", headers=h)
    assert all(t["idx"] < page[0]["idx"] for t in older.json())


def test_turn_validation_errors(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    for content, status, code in [
        ("", 422, "validation_error"),
        ("   ", 422, "empty_message"),
        ("x" * 9000, 413, "message_too_large"),
    ]:
        r = c.post(f"/api/sessions/{sid}/turns", json={"content": content}, headers=h)
        assert (r.status_code, r.json()["code"]) == (status, code)
    r = c.post(f"/api/sessions/{SID}/turns", json={"content": "x"}, headers=h)
    assert (r.status_code, r.json()["code"]) == (404, "session_not_found")


def test_second_turn_409_cancel_and_model_conflict(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    sdaemon.brain.hold.clear()
    try:
        acc = sdaemon.say(sid)
        wait_until(lambda: sdaemon.snap(sid)["in_flight"] is not None, what="in_flight")
        assert sdaemon.snap(sid)["in_flight"]["turn_id"] == acc["turn_id"]
        r = c.post(f"/api/sessions/{sid}/turns", json={"content": "x"}, headers=h)
        assert (r.status_code, r.json()["code"]) == (409, "turn_in_progress")
        r = c.patch(
            f"/api/sessions/{sid}/model", json={"provider": "codex", "model": "m"}, headers=h
        )
        assert (r.status_code, r.json()["code"]) == (409, "turn_in_progress")
        r = c.post(f"/api/sessions/{sid}/turns/cancel", headers=h)
        assert r.status_code == 200 and r.json()["session_id"] == sid
    finally:
        sdaemon.brain.hold.set()
    snap = sdaemon.settle(sid)
    assert snap["in_flight"] is None
    assistant = next(t for t in snap["turns"] if t["role"] == "assistant")
    assert assistant["status"] == "interrupted" and assistant["error_kind"] == "cancelled"
    r = c.post(f"/api/sessions/{sid}/turns/cancel", headers=h)
    assert (r.status_code, r.json()["code"]) == (409, "no_turn_in_progress")


def test_change_model(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    r = c.patch(f"/api/sessions/{sid}/model", json={"provider": "codex", "model": "m"}, headers=h)
    assert r.status_code == 200
    assert r.json()["active_provider"] == "codex" and r.json()["active_family"] == "google"
    r = c.patch(f"/api/sessions/{sid}/model", json={"provider": "codex", "model": "zz"}, headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "unknown_model")


def test_usage_route_not_shadowed_by_session_id(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    sdaemon.say(sid)
    sdaemon.settle(sid)
    r = c.get("/api/sessions/usage?days=1", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["calls"] >= 1 and set(body["by_kind"]) >= {"design"}
    assert c.get("/api/sessions/usage?days=0", headers=h).status_code == 422


# --- Karar Defteri + eleştiri -------------------------------------------------------------


def test_ledger_revisions_revert(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    assert c.get(f"/api/sessions/{sid}/ledger", headers=h).json() is None
    sdaemon.say(sid)
    sdaemon.settle(sid)
    ledger = c.get(f"/api/sessions/{sid}/ledger", headers=h).json()
    assert ledger["revision"] >= 1
    revs = c.get(f"/api/sessions/{sid}/ledger/revisions", headers=h).json()
    assert revs[0]["revision"] == ledger["revision"] and revs[0]["reason"] == "llm"
    r = c.post(
        f"/api/sessions/{sid}/ledger/revert", json={"revision": revs[-1]["revision"]}, headers=h
    )
    assert r.status_code == 200 and r.json()["revision"] == ledger["revision"] + 1
    assert c.get(f"/api/sessions/{sid}/ledger/revisions", headers=h).json()[0]["reason"] == "manual"
    r = c.post(f"/api/sessions/{sid}/ledger/revert", json={"revision": 99}, headers=h)
    assert (r.status_code, r.json()["code"]) == (404, "revision_not_found")


def test_critique_202_ready_and_apply_finding(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    r = c.post(f"/api/sessions/{sid}/critique", headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "no_ledger")
    sdaemon.say(sid)
    sdaemon.settle(sid)
    r = c.post(f"/api/sessions/{sid}/critique", headers=h)
    assert r.status_code == 202 and r.json() == {"session_id": sid, "status": "started"}
    snap = sdaemon.settle(sid)
    card = snap["critiques"][0]
    assert card["critic_model_family"] == "google" and len(card["findings"]) == 2
    base = f"/api/sessions/{sid}/critiques/{card['critique_id']}/apply"
    r = c.post(base, json={"finding_index": 0}, headers=h)
    assert r.status_code == 200 and r.json()["added"] is True
    rev = r.json()["ledger"]["revision"]
    r = c.post(base, json={"finding_index": 0}, headers=h)
    assert r.json()["added"] is False and r.json()["ledger"]["revision"] == rev
    r = c.post(base, json={"finding_index": 9}, headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "finding_index_out_of_range")
    r = c.post(f"/api/sessions/{sid}/critiques/yok/apply", json={"finding_index": 0}, headers=h)
    assert (r.status_code, r.json()["code"]) == (404, "critique_not_found")


def test_critique_409_without_cross_family(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    sid = sdaemon.mk()["session_id"]
    sdaemon.say(sid)
    sdaemon.settle(sid)
    # eleştirmen zinciri yalnız codex (google); oturum google'a geçerse çapraz aile kalmaz
    r = c.patch(f"/api/sessions/{sid}/model", json={"provider": "codex", "model": "m"}, headers=h)
    assert r.status_code == 200
    r = c.post(f"/api/sessions/{sid}/critique", headers=h)
    assert (r.status_code, r.json()["code"]) == (409, "no_cross_family")


# --- ASK (proje kaydı + çözücü adaptörü) --------------------------------------------------


def test_ask_session_uses_registered_project(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    repo = git_repo(sdaemon.tmp_path / "repo")
    pid = c.post("/api/projects", json={"path": str(repo)}, headers=h).json()["id"]
    s = sdaemon.mk("ask", project_id=pid)
    assert s["project_id"] == pid and s["mode"] == "ask"
    sdaemon.say(s["session_id"], "README ne anlatıyor?")
    snap = sdaemon.settle(s["session_id"])
    assert snap["turns"][-1]["status"] == "complete"
    assert len(c.get(f"/api/sessions?project_id={pid}", headers=h).json()) == 1
    # ask oturumu promote edilemez
    r = c.post(
        f"/api/sessions/{s['session_id']}/promote/prepare",
        json={"target_project_path": str(sdaemon.tmp_path / "x"), "spec_filename": "a.md"},
        headers=h,
    )
    assert (r.status_code, r.json()["code"]) == (422, "not_design_session")


# --- Promote ------------------------------------------------------------------------------


class FakeStarter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def start(self, project_id: str, request: str) -> str:
        self.calls.append((project_id, request))
        return "run123456789"


class FakeRegistrar:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def register(self, path: str, name: str) -> str:
        self.calls.append((path, name))
        return "proj12345678"


def _fake_ports(d: SessionDaemon) -> tuple[FakeStarter, FakeRegistrar]:
    starter, registrar = FakeStarter(), FakeRegistrar()
    promoter = d.state.sessions._promoter  # pyright: ignore[reportPrivateUsage]
    assert promoter is not None
    promoter.run_starter = starter
    promoter.registrar = registrar
    return starter, registrar


def _design_with_ledger(d: SessionDaemon) -> str:
    sid = d.mk()["session_id"]
    d.say(sid)
    d.settle(sid)
    return sid


def test_promote_prepare_confirm_with_fake_ports(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    starter, registrar = _fake_ports(sdaemon)
    sid = _design_with_ledger(sdaemon)
    target = sdaemon.tmp_path / "yeni-proje"
    body = {
        "target_project_path": str(target),
        "spec_filename": "tasarim.md",
        "init_git_if_missing": True,
        "register_project": True,
    }
    r = c.post(f"/api/sessions/{sid}/promote/prepare", json=body, headers=h)
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["will_init_git"] is True and plan["spec_truncated"] is False
    assert not target.exists()  # prepare hiçbir şey yazmaz

    r = c.post(
        f"/api/sessions/{sid}/promote/confirm",
        json={"plan_id": plan["plan_id"], "start_build": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    resp = r.json()
    assert resp["run_id"] == "run123456789" and resp["project_id"] == "proj12345678"
    assert resp["created_repo"] is True
    assert (target / ".aios" / "specs" / "tasarim.md").is_file()
    assert (target / ".git").exists() and (target / ".aios" / "project.yaml").is_file()
    assert starter.calls and "SQLite ile başla" in starter.calls[0][1]
    assert registrar.calls and registrar.calls[0][0].endswith("yeni-proje")
    assert c.get(f"/api/sessions/{sid}", headers=h).json()["promoted_run_id"] == "run123456789"

    # aynı oturumdan ikinci promote (force yok) → 409
    r = c.post(
        f"/api/sessions/{sid}/promote/prepare", json=body | {"spec_filename": "b.md"}, headers=h
    )
    plan2 = r.json()
    r = c.post(
        f"/api/sessions/{sid}/promote/confirm", json={"plan_id": plan2["plan_id"]}, headers=h
    )
    assert (r.status_code, r.json()["code"]) == (409, "already_promoted")


def test_promote_error_codes(sdaemon: SessionDaemon) -> None:
    c, h = sdaemon.client, sdaemon.auth
    _fake_ports(sdaemon)
    empty = sdaemon.mk()["session_id"]
    ok_body = {"target_project_path": str(sdaemon.tmp_path / "p"), "spec_filename": "a.md"}
    r = c.post(f"/api/sessions/{empty}/promote/prepare", json=ok_body, headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "empty_spec")
    sid = _design_with_ledger(sdaemon)
    forbidden = {**ok_body, "target_project_path": str(sdaemon.tmp_path / ".aios" / "x")}
    r = c.post(f"/api/sessions/{sid}/promote/prepare", json=forbidden, headers=h)
    assert (r.status_code, r.json()["code"]) == (422, "forbidden_path")
    r = c.post(
        f"/api/sessions/{sid}/promote/prepare",
        json={**ok_body, "target_project_path": "goreli/yol"},
        headers=h,
    )
    assert (r.status_code, r.json()["code"]) == (422, "invalid_path")
    r = c.post(
        f"/api/sessions/{sid}/promote/prepare",
        json={**ok_body, "spec_filename": "../x.md"},
        headers=h,
    )
    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    dirty = sdaemon.tmp_path / "dolu"
    dirty.mkdir()
    (dirty / "a.txt").write_text("x", encoding="utf-8")
    r = c.post(
        f"/api/sessions/{sid}/promote/prepare",
        json={**ok_body, "target_project_path": str(dirty), "init_git_if_missing": True},
        headers=h,
    )
    assert r.status_code in (200, 409)  # dolu + git yok: reddedilir (prepare ya da confirm)
    r = c.post(f"/api/sessions/{sid}/promote/confirm", json={"plan_id": "yok"}, headers=h)
    assert (r.status_code, r.json()["code"]) == (404, "plan_not_found")


def test_promote_real_registrar_registers_project(sdaemon: SessionDaemon) -> None:
    """Gerçek ``RegistryRegistrar`` + ``RegistryLookup`` (yalnız RunStarter sahte)."""
    c, h = sdaemon.client, sdaemon.auth
    starter = FakeStarter()
    promoter = sdaemon.state.sessions._promoter  # pyright: ignore[reportPrivateUsage]
    assert promoter is not None
    promoter.run_starter = starter
    sid = _design_with_ledger(sdaemon)
    target = sdaemon.tmp_path / "kayitli"
    body = {
        "target_project_path": str(target),
        "spec_filename": "t.md",
        "init_git_if_missing": True,
        "register_project": True,
    }
    plan = c.post(f"/api/sessions/{sid}/promote/prepare", json=body, headers=h).json()
    r = c.post(
        f"/api/sessions/{sid}/promote/confirm",
        json={"plan_id": plan["plan_id"], "start_build": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    pid = r.json()["project_id"]
    projects = c.get("/api/projects", headers=h).json()
    assert [p["id"] for p in projects] == [pid] and projects[0]["path"].endswith("kayitli")
    assert starter.calls[0][0] == pid
    # kayıtlı proje artık ASK için çözülebilir
    ask = sdaemon.mk("ask", project_id=pid)
    assert ask["project_id"] == pid


# --- yaşam döngüsü ------------------------------------------------------------------------


def test_stores_live_under_settings_paths_with_private_mode(sdaemon: SessionDaemon) -> None:
    db = sdaemon.tmp_path / ".aios" / "sessions.db"
    assert db.is_file()
    if sys.platform != "win32":  # POSIX kip bitleri (ADR-014)
        assert stat.S_IMODE(db.stat().st_mode) == 0o600
    sid = sdaemon.mk()["session_id"]
    draft = sdaemon.tmp_path / ".aios" / "drafts" / sid
    assert draft.is_dir()
    if sys.platform != "win32":
        assert stat.S_IMODE(draft.stat().st_mode) == 0o700


def test_startup_interrupts_stale_streaming_turns(tmp_path: Path) -> None:
    brain = Brain()
    app = build_session_app(tmp_path, brain)
    with TestClient(app, base_url=BASE_URL) as client:
        token = app.state.aios.token
        sid = client.post(
            "/api/sessions",
            json={"mode": "design", "provider": "claude", "model": "m"},
            headers={"Authorization": f"Bearer {token}"},
        ).json()["session_id"]
    # daemon kapalıyken diskte 'streaming' kalıntısı (çökme benzetimi)
    store = SessionStore(tmp_path / ".aios" / "sessions.db")
    now = store.get_session(sid).created_at  # type: ignore[union-attr]
    store.add_turn(
        ChatTurn(
            turn_id="t1",
            session_id=sid,
            idx=0,
            role="assistant",
            content="yarım",
            status="streaming",
            created_at=now,
        )
    )
    store.close()
    app2 = build_session_app(tmp_path, brain)
    with TestClient(app2, base_url=BASE_URL) as client:
        token = app2.state.aios.token
        snap = client.get(
            f"/api/sessions/{sid}/snapshot", headers={"Authorization": f"Bearer {token}"}
        ).json()
        assert snap["turns"][0]["status"] == "interrupted"


def test_shutdown_interrupts_in_flight_turn(tmp_path: Path) -> None:
    brain = Brain()
    brain.hold.clear()
    app = build_session_app(tmp_path, brain)
    with TestClient(app, base_url=BASE_URL) as client:
        h = {"Authorization": f"Bearer {app.state.aios.token}"}
        sid = client.post(
            "/api/sessions",
            json={"mode": "design", "provider": "claude", "model": "m"},
            headers=h,
        ).json()["session_id"]
        assert (
            client.post(f"/api/sessions/{sid}/turns", json={"content": "x"}, headers=h).status_code
            == 202
        )
        wait_until(
            lambda: (
                client.get(f"/api/sessions/{sid}/snapshot", headers=h).json()["in_flight"]
                is not None
            )
        )
    brain.hold.set()
    store = SessionStore(tmp_path / ".aios" / "sessions.db")
    try:
        turns = store.list_turns(sid)
        assert [t.status for t in turns if t.role == "assistant"] == ["interrupted"]
    finally:
        store.close()


# --- büyük tamsayılar: 500 yerine 422 -------------------------------------------------------

HUGE = 2**70


@pytest.mark.parametrize(
    ("method", "path", "kw"),
    [
        ("GET", "/api/sessions?limit={h}", {}),
        ("GET", "/api/sessions/usage?days={h}", {}),
        ("GET", "/api/sessions/{sid}/snapshot?turn_limit={h}", {}),
        ("GET", "/api/sessions/{sid}/turns?before_idx={h}", {}),
        ("GET", "/api/sessions/{sid}/turns?limit={h}", {}),
        ("POST", "/api/sessions/{sid}/ledger/revert", {"json": {"revision": HUGE}}),
        ("POST", "/api/sessions/{sid}/critiques/c1/apply", {"json": {"finding_index": HUGE}}),
    ],
)
def test_huge_integers_rejected_with_422(
    sdaemon: SessionDaemon, method: str, path: str, kw: dict[str, Any]
) -> None:
    sid = sdaemon.mk()["session_id"]
    r = sdaemon.client.request(method, path.format(sid=sid, h=HUGE), headers=sdaemon.auth, **kw)
    assert r.status_code == 422, r.text
