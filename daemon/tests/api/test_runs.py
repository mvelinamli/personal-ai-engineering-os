"""Koşu uçları: MockAdapter'lı havuzla başlat → karar → merge; hata yolları, diff, güvenlik."""

import asyncio
import sqlite3
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api import routes_runs
from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.contracts.config import AppConfig
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.core import orchestrator
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from tests.api.conftest import BASE_URL, Daemon, empty_env, git_repo, make_settings
from tests.e2e.helpers import (
    contract,
    sh_git,
    triage_result,
    verifier_step,
    worker_step,
)

NEW_FILE = "hello\n"


def make_pool_factory(
    *, fast: bool = True, worker_delay: float = 0.0, plan: dict[str, Any] | None = None
) -> Callable[[AppConfig, Mapping[str, str], PoolWiring], ProviderPool]:
    worker = worker_step({"T1": [{"hello.txt": NEW_FILE}]})
    plans = [plan] if plan else []

    async def claude_step(req: InvokeRequest) -> InvokeResult | dict[str, Any]:
        if req.mode == "read_only" and plans:  # planlayıcı salt okunur çağrılır
            return plans[0]
        return worker(req)  # type: ignore[return-value]

    def factory(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
        del env
        adapters: dict[str, ProviderAdapter] = {
            "local": MockAdapter(
                "local", "local", script=[triage_result(fast=fast)], can_edit=False
            ),
            "claude": MockAdapter("claude", "anthropic", script=[claude_step], delay=worker_delay),
            "codex": MockAdapter("codex", "openai", script=[verifier_step()], can_edit=False),
        }
        return ProviderPool(
            adapters, app_cfg.providers, now=wiring.now, persistence=wiring.persistence
        )

    return factory


@contextmanager
def make_daemon(
    tmp_path: Path, factory: Callable[[AppConfig, Mapping[str, str], PoolWiring], ProviderPool]
) -> Generator[Daemon]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    app = create_app(
        make_settings(tmp_path),
        config_path=tmp_path / ".aios" / "config.yaml",
        pool_factory=factory,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
    )
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(client=client, app=app, tmp_path=tmp_path)


@pytest.fixture
def fast_daemon(tmp_path: Path) -> Generator[Daemon]:
    with make_daemon(tmp_path, make_pool_factory()) as d:
        yield d


def add_project(d: Daemon) -> tuple[str, Path]:
    repo = git_repo(d.tmp_path / "repo")
    r = d.client.post("/api/projects", json={"path": str(repo)}, headers=d.auth)
    assert r.status_code == 201
    return r.json()["id"], repo


def start(d: Daemon, project_id: str, request: str = "hello.txt ekle") -> str:
    r = d.client.post(
        "/api/runs", json={"project_id": project_id, "request": request}, headers=d.auth
    )
    assert r.status_code == 201, r.text
    return r.json()["run_id"]


def wait_state(d: Daemon, run_id: str, *states: str, timeout: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    snap: dict[str, Any] = {}
    while time.monotonic() < deadline:
        snap = d.client.get(f"/api/runs/{run_id}/snapshot", headers=d.auth).json()
        if snap["state"] in states:
            return snap
        if snap["state"] in ("ABORTED", "COMPLETED", "ESCALATED"):
            break
        time.sleep(0.02)
    raise AssertionError(f"beklenen {states}, gelen {snap.get('state')}")


def post(d: Daemon, path: str, body: dict[str, Any] | None = None) -> Any:
    return d.client.post(path, json=body, headers=d.auth)


def test_fast_path_full_flow(fast_daemon: Daemon) -> None:
    d = fast_daemon
    pid, repo = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")

    r = post(d, f"/api/runs/{run_id}/merge")
    assert r.status_code == 202
    assert r.json() == {"run_id": run_id, "action": "approve_merge", "accepted": True}
    snap = wait_state(d, run_id, "COMPLETED")
    assert [t["state"] for t in snap["tasks"]] == ["APPROVED"]
    assert sh_git(repo, "show", "main:hello.txt") + "\n" == NEW_FILE

    listed = d.client.get("/api/runs", headers=d.auth).json()
    assert [(x["run_id"], x["project_id"], x["state"]) for x in listed] == [
        (run_id, pid, "COMPLETED")
    ]
    assert listed[0]["task_count"] == 1


def test_list_filters(fast_daemon: Daemon) -> None:
    d = fast_daemon
    pid, _ = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")

    def get(q: str) -> list[dict[str, Any]]:
        return d.client.get(f"/api/runs{q}", headers=d.auth).json()

    assert len(get(f"?project_id={pid}")) == 1
    assert get("?project_id=baska") == []
    assert len(get("?state=AWAITING_MERGE_APPROVAL")) == 1
    assert get("?state=COMPLETED") == []
    assert d.client.get("/api/runs?state=BOGUS", headers=d.auth).status_code == 422


def test_plan_path_approve_and_merge(tmp_path: Path) -> None:
    plan = {"summary": "tek görev", "tasks": [contract("T1", "hello.txt")]}
    cm = make_daemon(tmp_path, make_pool_factory(fast=False, plan=plan))
    d = cm.__enter__()
    try:
        pid, repo = add_project(d)
        run_id = start(d, pid)
        snap = wait_state(d, run_id, "AWAITING_PLAN_APPROVAL")
        assert [t["task_id"] for t in snap["plan"]["tasks"]] == ["T1"]
        assert post(d, f"/api/runs/{run_id}/plan/approve").status_code == 202
        wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
        assert post(d, f"/api/runs/{run_id}/merge").status_code == 202
        wait_state(d, run_id, "COMPLETED")
        assert sh_git(repo, "show", "main:hello.txt") + "\n" == NEW_FILE
    finally:
        cm.__exit__(None, None, None)


def test_plan_reject_aborts(tmp_path: Path) -> None:
    plan = {"summary": "p", "tasks": [contract("T1", "hello.txt")]}
    cm = make_daemon(tmp_path, make_pool_factory(fast=False, plan=plan))
    d = cm.__enter__()
    try:
        pid, _ = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "AWAITING_PLAN_APPROVAL")
        r = post(d, f"/api/runs/{run_id}/plan/reject")
        assert (r.status_code, r.json()["action"]) == (202, "reject_plan")
        wait_state(d, run_id, "ABORTED")
    finally:
        cm.__exit__(None, None, None)


def test_plan_revise_validates_feedback(tmp_path: Path) -> None:
    plan = {"summary": "p", "tasks": [contract("T1", "hello.txt")]}
    cm = make_daemon(tmp_path, make_pool_factory(fast=False, plan=plan))
    d = cm.__enter__()
    try:
        pid, _ = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "AWAITING_PLAN_APPROVAL")
        assert post(d, f"/api/runs/{run_id}/plan/revise", {"feedback": ""}).status_code == 422
        r = post(d, f"/api/runs/{run_id}/plan/revise", {"feedback": "daha küçük"})
        assert (r.status_code, r.json()["action"]) == (202, "revise_plan")
    finally:
        cm.__exit__(None, None, None)


def test_unregistered_project(fast_daemon: Daemon) -> None:
    r = post(fast_daemon, "/api/runs", {"project_id": "yok", "request": "x"})
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_invalid_start_body(fast_daemon: Daemon) -> None:
    assert post(fast_daemon, "/api/runs", {"project_id": "p", "request": ""}).status_code == 422
    assert post(fast_daemon, "/api/runs", {"request": "x"}).status_code == 422


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/api/runs/yok/snapshot", None),
        ("post", "/api/runs/yok/merge", None),
        ("post", "/api/runs/yok/abort", None),
        ("post", "/api/runs/yok/plan/approve", None),
        ("post", "/api/runs/yok/plan/reject", None),
        ("post", "/api/runs/yok/plan/revise", {"feedback": "x"}),
        ("post", "/api/runs/yok/tasks/T1/resolve", {"action": "skip_task"}),
        ("get", "/api/runs/yok/tasks/T1/diff", None),
    ],
)
def test_unknown_run_404(
    fast_daemon: Daemon, method: str, path: str, body: dict[str, Any] | None
) -> None:
    r = fast_daemon.client.request(method, path, json=body, headers=fast_daemon.auth)
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_stale_and_duplicate_decisions_409(fast_daemon: Daemon) -> None:
    d = fast_daemon
    pid, _ = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
    # Bayat: bu durumda plan onayı beklenmiyor
    r = post(d, f"/api/runs/{run_id}/plan/approve")
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    # Görev kararı: ESCALATED görev yok
    r = post(d, f"/api/runs/{run_id}/tasks/T1/resolve", {"action": "skip_task"})
    assert r.status_code == 409
    # Yinelenen merge: ilki kabul; koşu bitince tekrar gelen karar 409
    assert post(d, f"/api/runs/{run_id}/merge").status_code == 202
    wait_state(d, run_id, "COMPLETED")
    assert post(d, f"/api/runs/{run_id}/merge").status_code == 409
    # Biten koşuya iptal: 409 (202 değil), durum değişmez.
    r = post(d, f"/api/runs/{run_id}/abort")
    assert (r.status_code, r.json()["code"]) == (409, "conflict")
    assert wait_state(d, run_id, "COMPLETED")["state"] == "COMPLETED"


def test_resolve_body_rejects_non_task_action(fast_daemon: Daemon) -> None:
    r = post(fast_daemon, "/api/runs/x/tasks/T1/resolve", {"action": "approve_merge"})
    assert r.status_code == 422


def test_abort(tmp_path: Path) -> None:
    cm = make_daemon(tmp_path, make_pool_factory(worker_delay=30))
    d = cm.__enter__()
    try:
        pid, repo = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "FAST_PATH", "EXECUTING_TASKS")
        r = post(d, f"/api/runs/{run_id}/abort")
        assert (r.status_code, r.json()["action"]) == (202, "abort")
        wait_state(d, run_id, "ABORTED")
        assert sh_git(repo, "branch", "--list", "aios/*") == ""
    finally:
        cm.__exit__(None, None, None)


def _cleanup_warnings(tmp_path: Path, run_id: str) -> list[str]:
    db = sqlite3.connect(make_settings(tmp_path).runs_db_path)
    try:
        rows = db.execute(
            "SELECT payload_json FROM events WHERE run_id=? AND type='task.progress'", (run_id,)
        ).fetchall()
    finally:
        db.close()
    return [r[0] for r in rows if '"warning"' in r[0]]


@pytest.mark.parametrize("failure", ["raise", "timeout"])
def test_abort_cleanup_failure_still_aborts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    async def boom(*_a: Any, **_k: Any) -> None:
        if failure == "raise":
            raise RuntimeError("kaboom")
        await asyncio.sleep(60)

    monkeypatch.setattr(orchestrator, "_cleanup_worktrees", boom)
    monkeypatch.setattr(orchestrator, "CLEANUP_TIMEOUT_S", 0.2)
    with make_daemon(tmp_path, make_pool_factory(worker_delay=30)) as d:
        pid, _ = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "FAST_PATH", "EXECUTING_TASKS")
        r = post(d, f"/api/runs/{run_id}/abort")
        assert (r.status_code, r.json()["action"]) == (202, "abort")
        wait_state(d, run_id, "ABORTED")
        warnings = _cleanup_warnings(tmp_path, run_id)
        assert len(warnings) == 1
        assert ("kaboom" if failure == "raise" else "timed out") in warnings[0]


@pytest.mark.parametrize("failure", ["raise", "timeout"])
def test_merge_cleanup_failure_still_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    async def boom(*_a: Any, **_k: Any) -> None:
        if failure == "raise":
            raise OSError("disk gone")
        await asyncio.sleep(60)

    monkeypatch.setattr(orchestrator, "_cleanup_worktrees", boom)
    monkeypatch.setattr(orchestrator, "CLEANUP_TIMEOUT_S", 0.2)
    with make_daemon(tmp_path, make_pool_factory()) as d:
        pid, _ = add_project(d)
        run_id = start(d, pid)
        wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
        assert post(d, f"/api/runs/{run_id}/merge").status_code == 202
        assert wait_state(d, run_id, "COMPLETED")["state"] == "COMPLETED"
        warnings = _cleanup_warnings(tmp_path, run_id)
        assert len(warnings) == 1
        assert ("disk gone" if failure == "raise" else "timed out") in warnings[0]


def test_diff_endpoint(fast_daemon: Daemon) -> None:
    d = fast_daemon
    pid, _ = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
    r = d.client.get(f"/api/runs/{run_id}/tasks/T1/diff", headers=d.auth)
    assert r.status_code == 200
    body = r.json()
    assert "+hello" in body["diff"] and "hello.txt" in body["diff"]
    assert body["files"] == [{"path": "hello.txt", "added": 1, "deleted": 0}]
    assert body["truncated"] is False

    r = d.client.get(f"/api/runs/{run_id}/tasks/YOK/diff", headers=d.auth)
    assert r.status_code == 404


def test_diff_truncated(fast_daemon: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    d = fast_daemon
    pid, _ = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
    monkeypatch.setattr(routes_runs, "MAX_DIFF_BYTES", 20)
    body = d.client.get(f"/api/runs/{run_id}/tasks/T1/diff", headers=d.auth).json()
    assert body["truncated"] is True
    assert len(body["diff"].encode()) <= 20


def test_diff_without_worktree_404(fast_daemon: Daemon) -> None:
    d = fast_daemon
    pid, _ = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
    post(d, f"/api/runs/{run_id}/merge")
    wait_state(d, run_id, "COMPLETED")
    r = d.client.get(f"/api/runs/{run_id}/tasks/T1/diff", headers=d.auth)
    deadline = time.monotonic() + 10  # temizlik COMPLETED'dan hemen sonra tamamlanır
    while r.status_code != 404 and time.monotonic() < deadline:
        time.sleep(0.02)
        r = d.client.get(f"/api/runs/{run_id}/tasks/T1/diff", headers=d.auth)
    assert r.status_code == 404
    assert r.json()["code"] == "worktree_not_found"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/runs"),
        ("get", "/api/runs"),
        ("get", "/api/runs/x/snapshot"),
        ("post", "/api/runs/x/merge"),
        ("post", "/api/runs/x/abort"),
        ("get", "/api/runs/x/tasks/T1/diff"),
    ],
)
def test_requires_token(fast_daemon: Daemon, method: str, path: str) -> None:
    r = fast_daemon.client.request(method, path, json={})
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"
    bad = fast_daemon.client.request(
        method, path, json={}, headers={"Authorization": "Bearer yanlis"}
    )
    assert bad.status_code == 401


# --- base dal / birleştirme bayrağı -------------------------------------------------------------


def test_start_run_missing_base_branch_422(fast_daemon: Daemon) -> None:
    d = fast_daemon
    pid, repo = add_project(d)
    sh_git(repo, "branch", "-m", "main", "trunk")
    r = post(d, "/api/runs", {"project_id": pid, "request": "x"})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "base_branch_not_found"
    assert "main" in r.json()["message"]
    assert d.client.get("/api/runs", headers=d.auth).json() == []


def test_failed_merge_releases_merging_flag(fast_daemon: Daemon) -> None:
    """Regresyon (B1): merge GitError ile biterse 'birleştirme sürüyor' bayrağı kalmaz;
    ardından iptal 202 → ABORTED ve proje silinebilir."""
    d = fast_daemon
    pid, repo = add_project(d)
    run_id = start(d, pid)
    wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
    sh_git(repo, "branch", "-m", "main", "trunk")  # merge_into_base: refs/heads/main yok

    assert post(d, f"/api/runs/{run_id}/merge").status_code == 202
    snap = wait_state(d, run_id, "ESCALATED")
    assert snap["escalation_reason"] == "infra"

    r = post(d, f"/api/runs/{run_id}/merge")
    assert (r.status_code, r.json()["code"]) == (409, "run_not_resumable")
    r = post(d, f"/api/runs/{run_id}/abort")
    assert r.status_code == 202, r.text
    wait_state(d, run_id, "ABORTED")
    assert d.client.delete(f"/api/projects/{pid}", headers=d.auth).status_code == 204


# --- açılışta birleşme uzlaştırması (B4) --------------------------------------------------------


def _restart_until_merge_pending(tmp_path: Path) -> tuple[str, Path, str]:
    """Koşuyu AWAITING_MERGE_APPROVAL'a getirir, daemon'u kapatır; (run_id, repo, merge_head)."""
    with make_daemon(tmp_path, make_pool_factory()) as d:
        pid, repo = add_project(d)
        run_id = start(d, pid)
        snap = wait_state(d, run_id, "AWAITING_MERGE_APPROVAL")
        head = snap["merge_head"]
        assert head and head != snap["base_commit"]
    return run_id, repo, head


def test_reconcile_completes_run_merged_after_grace(tmp_path: Path) -> None:
    run_id, repo, head = _restart_until_merge_pending(tmp_path)
    # Kapanış beklemesi dolduktan SONRA biten birleştirme: base dal ilerledi, koşu kaydedilmedi.
    sh_git(repo, "update-ref", "refs/heads/main", head)
    with make_daemon(tmp_path, make_pool_factory()) as d:
        snap = d.client.get(f"/api/runs/{run_id}/snapshot", headers=d.auth).json()
        assert snap["state"] == "COMPLETED"
        events = d.state.run_store.events_since(run_id, 0)
        types = [e.event_type for e in events]
        assert types[-2:] == ["run.state_changed", "run.completed"]
        assert events[-1].payload == {"head": head, "reconciled": True}
        assert sh_git(repo, "worktree", "list").count("\n") == 0  # yalnız ana worktree
        assert sh_git(repo, "for-each-ref", f"refs/aios/ckpt/{run_id}/") == ""


def test_reconcile_unmerged_run_interrupted(tmp_path: Path) -> None:
    run_id, _, _ = _restart_until_merge_pending(tmp_path)
    with make_daemon(tmp_path, make_pool_factory()) as d:
        snap = d.client.get(f"/api/runs/{run_id}/snapshot", headers=d.auth).json()
        assert snap["state"] == "INTERRUPTED"
