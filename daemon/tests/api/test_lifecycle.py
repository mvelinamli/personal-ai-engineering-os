"""Daemon yaşam döngüsü: tek örnek kilidi, yeniden başlatma sonrası koşular, hatalar, yarışlar."""

import asyncio
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import DaemonAlreadyRunning
from aios_daemon.api.deps import DaemonState
from aios_daemon.contracts.run import RunState
from aios_daemon.core import orchestrator as orchestrator_mod
from aios_daemon.lab.run_store import RunStore
from tests.api.conftest import BASE_URL, Daemon, build_app, git_repo
from tests.api.test_runs import add_project, make_daemon, make_pool_factory, post, start, wait_state
from tests.e2e.helpers import sh_git


def _auth(state: DaemonState) -> dict[str, str]:
    return {"Authorization": f"Bearer {state.token}"}


# --- 2: tek örnek kilidi ------------------------------------------------------------------------


def test_second_instance_refused_and_first_untouched(tmp_path: Path) -> None:
    repo = git_repo(tmp_path / "repo")
    first = build_app(tmp_path)
    token_file = tmp_path / ".aios" / "daemon.token"
    with TestClient(first, base_url=BASE_URL) as client:
        state: DaemonState = first.state.aios
        pid = client.post("/api/projects", json={"path": str(repo)}, headers=_auth(state)).json()[
            "id"
        ]
        assert client.portal is not None
        run_id = client.portal.call(state.hub.start_run, pid, "x")  # slow pool: TRIAGING'de
        alive = {RunState.INTAKE, RunState.TRIAGING}
        before = state.run_store.load_run(run_id)
        assert before is not None and before.state in alive
        assert token_file.read_text(encoding="utf-8").strip() == state.token

        second = build_app(tmp_path)
        with (
            pytest.raises(DaemonAlreadyRunning, match="already running"),
            TestClient(second, base_url=BASE_URL),
        ):
            pass

        # Birincinin koşusu kesilmedi, token'ı ezilmedi/silinmedi; daemon çalışmaya devam ediyor.
        after = state.run_store.load_run(run_id)
        assert after is not None and after.state in alive  # INTERRUPTED değil
        assert not any(
            e.event_type == "run.interrupted" for e in state.run_store.events_since(run_id, 0)
        )
        assert token_file.read_text(encoding="utf-8").strip() == state.token
        assert client.get(f"/api/runs/{run_id}/snapshot", headers=_auth(state)).status_code == 200

    # Kapanışta kilit bırakılır: yeni örnek açılabilir.
    third = build_app(tmp_path)
    with TestClient(third, base_url=BASE_URL):
        pass


# --- 3: yeniden başlatma sonrası ESCALATED koşu -------------------------------------------------


def _escalated_across_restart(tmp_path: Path) -> tuple[str, str, Path]:
    """Daemon 1: koşu AWAITING_MERGE_APPROVAL'da iken main ilerler → merge base_moved → ESCALATED.
    Daemon kapanır; koşu ESCALATED kalır (reconcile ESCALATED'a dokunmaz, worktree korunur)."""
    with make_daemon(tmp_path, make_pool_factory()) as d:
        pid, repo = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
        (repo / "other.txt").write_text("x\n", encoding="utf-8")
        sh_git(repo, "add", "-A")
        sh_git(repo, "commit", "-q", "-m", "ilerle")
        assert post(d, f"/api/runs/{run_id}/merge").status_code == 202
        wait_state(d, run_id, "ESCALATED")
    return pid, run_id, repo


def test_detached_escalated_run_abort_cleans_and_frees_project(tmp_path: Path) -> None:
    pid, run_id, repo = _escalated_across_restart(tmp_path)
    assert sh_git(repo, "branch", "--list", "aios/*") != ""
    with make_daemon(tmp_path, make_pool_factory()) as d:
        snap = d.client.get(f"/api/runs/{run_id}/snapshot", headers=d.auth)
        assert (snap.status_code, snap.json()["state"]) == (200, "ESCALATED")
        # Bu süreçte yürümüyor: karar 404 değil 409 run_not_resumable.
        for path, body in [
            (f"/api/runs/{run_id}/merge", None),
            (f"/api/runs/{run_id}/tasks/T1/resolve", {"action": "retry_escalated"}),
            (f"/api/runs/{run_id}/plan/approve", None),
        ]:
            r = post(d, path, body)
            assert (r.status_code, r.json()["code"]) == (409, "run_not_resumable"), path
        # ESCALATED koşu projeyi kilitler (worktree'leri sürüyor).
        r = d.client.delete(f"/api/projects/{pid}", headers=d.auth)
        assert (r.status_code, r.json()["code"]) == (409, "project_busy")

        r = post(d, f"/api/runs/{run_id}/abort")
        assert (r.status_code, r.json()["action"]) == (202, "abort")
        stored = d.state.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.ABORTED
        events = d.state.run_store.events_since(run_id, 0)
        assert events[-1].event_type == "run.state_changed"
        assert events[-1].payload["to"] == "ABORTED"
        assert all(t.state.value in ("APPROVED", "INTERRUPTED") for t in stored.tasks)
        # Worktree, dal ve checkpoint ref'leri temizlendi (force olmadan).
        assert sh_git(repo, "branch", "--list", "aios/*") == ""
        assert sh_git(repo, "for-each-ref", "refs/aios/") == ""
        assert sh_git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
        # Terminal koşuya tekrar iptal: 409; proje artık silinebilir.
        assert post(d, f"/api/runs/{run_id}/abort").status_code == 409
        assert d.client.delete(f"/api/projects/{pid}", headers=d.auth).status_code == 204


def test_detached_abort_keeps_dirty_worktree(tmp_path: Path) -> None:
    _, run_id, repo = _escalated_across_restart(tmp_path)
    with make_daemon(tmp_path, make_pool_factory()) as d:
        tasks = d.state.run_store.load_tasks(run_id)
        wt_path = Path(next(t.worktree_path for t in tasks if t.worktree_path))
        (wt_path / "kaydedilmemis.txt").write_text("iş\n", encoding="utf-8")
        assert post(d, f"/api/runs/{run_id}/abort").status_code == 202
        stored = d.state.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.ABORTED
        assert wt_path.is_dir()  # git reddetti, --force yok: kullanıcının işi korunur
        warn = [
            e
            for e in d.state.run_store.events_since(run_id, 0)
            if e.event_type == "task.progress" and "kept_worktrees" in e.payload
        ]
        assert warn and str(wt_path) in warn[-1].payload["kept_worktrees"]
        assert sh_git(repo, "for-each-ref", "refs/aios/ckpt/") != ""  # kurtarma için kalır


def test_detached_interrupted_run_not_resumable(tmp_path: Path) -> None:
    repo = git_repo(tmp_path / "repo")
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        state: DaemonState = app.state.aios
        pid = client.post("/api/projects", json={"path": str(repo)}, headers=_auth(state)).json()[
            "id"
        ]
        assert client.portal is not None
        run_id = client.portal.call(state.hub.start_run, pid, "x")
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        state = app.state.aios
        assert state.hub.snapshot(run_id).state is RunState.INTERRUPTED
        r = client.post(f"/api/runs/{run_id}/plan/approve", headers=_auth(state))
        assert (r.status_code, r.json()["code"]) == (409, "run_not_resumable")
        r = client.post(f"/api/runs/{run_id}/abort", headers=_auth(state))
        assert r.status_code == 202
        assert state.hub.snapshot(run_id).state is RunState.ABORTED


# --- 5: kayıtlı proje yokken yarım koşu ---------------------------------------------------------


def test_restart_without_projects_interrupts_half_runs(tmp_path: Path) -> None:
    repo = git_repo(tmp_path / "repo")
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        state: DaemonState = app.state.aios
        pid = client.post("/api/projects", json={"path": str(repo)}, headers=_auth(state)).json()[
            "id"
        ]
        assert client.portal is not None
        run_id = client.portal.call(state.hub.start_run, pid, "x")
    # Proje kaydı kapalıyken silinmiş: açılışta hiç kayıtlı proje yok.
    with RunStore(tmp_path / ".aios" / "runs.db") as store:
        assert store.delete_project(pid)
        assert store.list_projects() == []
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        state = app.state.aios
        stored = state.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.INTERRUPTED
        # Proje kaydı yok: iptal yine çalışır (temizlik atlanır, uyarı yazılır).
        assert client.post(f"/api/runs/{run_id}/abort", headers=_auth(state)).status_code == 202
        assert state.hub.snapshot(run_id).state is RunState.ABORTED
        last = state.run_store.events_since(run_id, 0)[-1]
        assert last.event_type == "task.progress" and "no project record" in last.payload["summary"]


# --- 9: start_run ile DELETE project yarışı -----------------------------------------------------


def test_delete_waits_for_starting_run(daemon: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = git_repo(daemon.tmp_path / "repo")
    pid = daemon.client.post("/api/projects", json={"path": str(repo)}, headers=daemon.auth).json()[
        "id"
    ]
    hub = daemon.state.hub
    orch = hub.orchestrator(pid)
    real = orch.wt.resolve_commit

    async def slow(ref: str) -> str:
        await asyncio.sleep(0.3)  # start_run burada askıda: koşu henüz projeye eşlenmedi
        return await real(ref)

    monkeypatch.setattr(orch.wt, "resolve_commit", slow)
    portal = daemon.client.portal
    assert portal is not None
    fut = portal.start_task_soon(hub.start_run, pid, "x")
    time.sleep(0.05)
    r = daemon.client.delete(f"/api/projects/{pid}", headers=daemon.auth)
    run_id = fut.result(timeout=10)
    # Silme, başlatmanın bitmesini bekledi ve etkin koşuyu gördü.
    assert (r.status_code, r.json()["code"]) == (409, "project_busy")
    assert daemon.state.run_store.project_of_run(run_id) == pid


# --- 4: alan dışı istisnalar 500 ----------------------------------------------------------------


@pytest.mark.parametrize("exc", [KeyError("iç"), ValueError("iç")])
def test_bare_errors_are_500_and_logged(
    daemon: Daemon,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exc: Exception,
) -> None:
    def boom(run_id: str) -> Any:
        raise exc

    monkeypatch.setattr(daemon.state.hub, "snapshot", boom)
    client = TestClient(daemon.app, base_url=BASE_URL, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="aios_daemon.api.errors"):
        r = client.get("/api/runs/x/snapshot", headers=daemon.auth)
    assert (r.status_code, r.json()["code"]) == (500, "internal_error")
    assert "iç" not in r.json()["message"]  # ayrıntı istemciye sızmaz
    assert any(rec.exc_info for rec in caplog.records if rec.name == "aios_daemon.api.errors")


# --- 6: merge sürerken ikinci merge -------------------------------------------------------------


def test_second_merge_while_merging_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = orchestrator_mod.merge_into_base
    started = threading.Event()

    async def slow(*args: Any, **kwargs: Any) -> Any:
        started.set()
        await asyncio.sleep(0.5)
        return await real(*args, **kwargs)

    monkeypatch.setattr(orchestrator_mod, "merge_into_base", slow)
    with make_daemon(tmp_path, make_pool_factory()) as d:
        pid, _ = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
        assert post(d, f"/api/runs/{run_id}/merge").status_code == 202
        assert started.wait(5)  # karar kuyruktan alındı, merge yürüyor
        r = post(d, f"/api/runs/{run_id}/merge")
        assert (r.status_code, r.json()["code"]) == (409, "conflict")
        assert post(d, f"/api/runs/{run_id}/abort").status_code == 409
        wait_state(d, run_id, "COMPLETED")


# --- dosya izinleri / aios_home -----------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 0600/0700 kip bitleri (ADR-014)")
def test_state_files_private(tmp_path: Path) -> None:
    import os
    import stat

    aios = tmp_path / ".aios"
    aios.mkdir(mode=0o755)
    os.chmod(aios, 0o755)  # eski kurulum: gevşek dizin
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL):
        assert stat.S_IMODE(aios.stat().st_mode) == 0o700
        for name in ("runs.db", "lab.db"):
            files = [aios / f"{name}{sfx}" for sfx in ("", "-wal", "-shm")]
            assert all(f.exists() for f in files), name
            for f in files:
                assert stat.S_IMODE(f.stat().st_mode) == 0o600, f


def test_main_lock_uses_configured_aios_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from aios_daemon.api import __main__ as main_mod
    from aios_daemon.api.app import acquire_instance_lock, release_instance_lock
    from tests.api.conftest import make_settings

    make_settings(tmp_path)  # config.yaml + routing_policy.yaml
    home = tmp_path / "ozel-home"
    cfg_path = tmp_path / ".aios" / "config.yaml"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["daemon"] = {"aios_home": str(home)}
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    def no_run(*args: object, **kwargs: object) -> None:
        del args, kwargs

    monkeypatch.setattr(main_mod.uvicorn, "run", no_run)

    fd = acquire_instance_lock(home)  # yapılandırılan aios_home kilitli → ikinci örnek reddi
    try:
        assert main_mod.main(["--config", str(cfg_path)]) == 3  # ADR-003 §5: zaten çalışıyor
        assert str(home / "daemon.lock") in capsys.readouterr().err
    finally:
        release_instance_lock(fd)
    assert main_mod.main(["--config", str(cfg_path)]) == 0
