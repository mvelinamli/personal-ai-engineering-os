from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.deps import DaemonState
from aios_daemon.config.loader import ConfigError
from aios_daemon.contracts.run import RunState
from tests.api.conftest import BASE_URL, Daemon, build_app, git_repo, make_settings


def _add(daemon: Daemon, path: str | Path, name: str | None = None) -> tuple[int, dict[str, str]]:
    body: dict[str, str] = {"path": str(path)}
    if name is not None:
        body["name"] = name
    r = daemon.client.post("/api/projects", json=body, headers=daemon.auth)
    return r.status_code, r.json()


def test_add_list_get_delete(daemon: Daemon) -> None:
    repo = git_repo(daemon.tmp_path / "repo")
    status, body = _add(daemon, repo, "Demo")
    assert status == 201
    assert body["name"] == "Demo"
    assert body["path"] == str(repo.resolve())
    pid = body["id"]

    listed = daemon.client.get("/api/projects", headers=daemon.auth).json()
    assert [p["id"] for p in listed] == [pid]
    assert daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth).json()["id"] == pid

    r = daemon.client.delete(f"/api/projects/{pid}", headers=daemon.auth)
    assert r.status_code == 204
    assert daemon.client.get("/api/projects", headers=daemon.auth).json() == []
    r = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth)
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"
    assert daemon.client.delete(f"/api/projects/{pid}", headers=daemon.auth).status_code == 404
    assert repo.exists()  # kayıt silmek repoya dokunmaz


def test_default_name_is_dir_name(daemon: Daemon) -> None:
    status, body = _add(daemon, git_repo(daemon.tmp_path / "benim-repo"))
    assert status == 201
    assert body["name"] == "benim-repo"


def test_non_git_dir_rejected(daemon: Daemon) -> None:
    plain = daemon.tmp_path / "plain"
    plain.mkdir()
    status, body = _add(daemon, plain)
    assert status == 422
    assert body["code"] == "not_git_repo"


def test_git_subdir_rejected(daemon: Daemon) -> None:
    repo = git_repo(daemon.tmp_path / "repo")
    (repo / "sub").mkdir()
    status, body = _add(daemon, repo / "sub")
    assert status == 422
    assert body["code"] == "not_git_repo"


@pytest.mark.parametrize("raw", ["relative/path", "/yok/boyle/bir/yol"])
def test_relative_or_missing_rejected(daemon: Daemon, raw: str) -> None:
    status, body = _add(daemon, raw)
    assert status == 422
    assert body["code"] == "invalid_project"


def test_file_rejected(daemon: Daemon) -> None:
    f = daemon.tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    status, body = _add(daemon, f)
    assert (status, body["code"]) == (422, "invalid_project")


def test_root_rejected(daemon: Daemon) -> None:
    status, body = _add(daemon, daemon.tmp_path.anchor)  # POSIX "/", Windows "C:\\"
    assert (status, body["code"]) == (422, "forbidden_path")


def test_home_rejected_even_if_git_repo(daemon: Daemon) -> None:
    home = git_repo(daemon.tmp_path / "home")
    status, body = _add(daemon, home)
    assert (status, body["code"]) == (422, "forbidden_path")


def test_under_aios_home_rejected(daemon: Daemon) -> None:
    inside = git_repo(daemon.tmp_path / ".aios" / "proj")
    status, body = _add(daemon, inside)
    assert (status, body["code"]) == (422, "forbidden_path")


def test_under_worktree_root_rejected(daemon: Daemon) -> None:
    inside = git_repo(Path(daemon.state.settings.worktree_root) / "p" / "r" / "t")
    status, body = _add(daemon, inside)
    assert (status, body["code"]) == (422, "forbidden_path")


def test_dir_containing_aios_state_rejected(daemon: Daemon) -> None:
    # tmp_path, .aios'u (token, runs.db) kapsar: proje olarak eklenemez.
    git_repo(daemon.tmp_path, project_yaml=False)
    status, body = _add(daemon, daemon.tmp_path)
    assert (status, body["code"]) == (422, "forbidden_path")


def test_symlink_resolved_and_duplicate_rejected(daemon: Daemon) -> None:
    repo = git_repo(daemon.tmp_path / "real")
    link = daemon.tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    status, body = _add(daemon, link)
    assert status == 201
    assert body["path"] == str(repo.resolve())
    assert body["name"] == "real"
    status, body = _add(daemon, repo)
    assert (status, body["code"]) == (409, "project_exists")


def test_symlink_into_aios_rejected(daemon: Daemon) -> None:
    inside = git_repo(daemon.tmp_path / ".aios" / "gizli")
    link = daemon.tmp_path / "masum"
    link.symlink_to(inside, target_is_directory=True)
    status, body = _add(daemon, link)
    assert (status, body["code"]) == (422, "forbidden_path")


def test_validation_error_body(daemon: Daemon) -> None:
    r = daemon.client.post("/api/projects", json={}, headers=daemon.auth)
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"


# --- koşu başlatma yalnız kayıtlı projeyle (servis katmanı; uç dalga 1'de) -----------------------


def test_start_run_unknown_project_rejected(daemon: Daemon) -> None:
    hub = daemon.state.hub
    portal = daemon.client.portal
    assert portal is not None
    with pytest.raises(KeyError):
        portal.call(hub.start_run, "kayitsiz", "bir şey yap")
    assert daemon.state.run_store.list_runs() == []


def test_start_run_registered_project_maps_run(daemon: Daemon) -> None:
    repo = git_repo(daemon.tmp_path / "repo")
    _, body = _add(daemon, repo)
    pid = body["id"]
    hub = daemon.state.hub
    portal = daemon.client.portal
    assert portal is not None
    run_id = portal.call(hub.start_run, pid, "README'yi güncelle")
    store = daemon.state.run_store
    assert store.project_of_run(run_id) == pid
    assert hub.orchestrator_for_run(run_id).wt.repo == repo.resolve()
    assert hub.snapshot(run_id).request == "README'yi güncelle"
    with pytest.raises(KeyError):
        hub.snapshot("yok")
    # Etkin koşusu olan proje silinemez.
    r = daemon.client.delete(f"/api/projects/{pid}", headers=daemon.auth)
    assert (r.status_code, r.json()["code"]) == (409, "project_busy")


def test_start_run_without_project_yaml_is_config_error(daemon: Daemon) -> None:
    repo = git_repo(daemon.tmp_path / "bare", project_yaml=False)
    _, body = _add(daemon, repo)
    portal = daemon.client.portal
    assert portal is not None
    with pytest.raises(ConfigError):
        portal.call(daemon.state.hub.start_run, body["id"], "x")


def test_restart_interrupts_half_runs(tmp_path: Path) -> None:
    # Aynı ayarlarla ikinci açılış: yarım koşu INTERRUPTED olur (reconcile_on_startup).
    repo = git_repo(tmp_path / "repo")
    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        state: DaemonState = app.state.aios
        r = client.post(
            "/api/projects",
            json={"path": str(repo)},
            headers={"Authorization": f"Bearer {state.token}"},
        )
        pid = r.json()["id"]
        assert client.portal is not None
        run_id = client.portal.call(state.hub.start_run, pid, "x")

    app = build_app(tmp_path)
    with TestClient(app, base_url=BASE_URL):
        state = app.state.aios
        assert state.hub.snapshot(run_id).state is RunState.INTERRUPTED
        # INTERRUPTED koşu projeyi kilitlemez.
        assert state.projects.active_runs(pid) == []


def test_nul_in_path_rejected_422(daemon: Daemon) -> None:
    status, body = _add(daemon, "/tmp/a\x00b")
    assert status == 422
    assert body["code"] == "invalid_project"


def test_drafts_dir_and_sessions_db_cannot_be_registered_as_projects(tmp_path: Path) -> None:
    """drafts_dir / sessions_db_path (aios_home dışında olsa bile) ProjectRegistry'de yasaktır."""
    drafts = git_repo(tmp_path / "elsewhere" / "drafts")
    sess = git_repo(tmp_path / "elsewhere" / "sessions-db-dir")
    settings = make_settings(
        tmp_path, drafts_dir=str(drafts), sessions_db_path=str(sess / "sessions.db")
    )
    app = build_app(tmp_path, settings)
    with TestClient(app, base_url=BASE_URL) as client:
        d = Daemon(client=client, app=app, tmp_path=tmp_path)
        for path in (drafts, sess):  # sess: sessions_db_path üstünde (üst dizin de yasak)
            status, body = _add(d, path)
            assert (status, body["code"]) == (422, "forbidden_path"), path
