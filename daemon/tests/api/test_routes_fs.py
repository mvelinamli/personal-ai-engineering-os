"""`GET /api/fs/dirs`: klasör seçici için salt okunur, ev dizinine kilitli klasör listesi."""

import os
import sys
from pathlib import Path

import pytest

from aios_daemon.api import routes_fs
from tests.api.conftest import Daemon, git_repo


def _dirs(daemon: Daemon, path: str | None = None, **extra: str):
    params: dict[str, str] = dict(extra)
    if path is not None:
        params["path"] = path
    return daemon.client.get("/api/fs/dirs", params=params, headers=daemon.auth)


@pytest.fixture
def home(daemon: Daemon) -> Path:
    h = daemon.tmp_path / "home"
    (h / "beta").mkdir()
    (h / "Alpha").mkdir()
    (h / ".hidden").mkdir()
    (h / "file.txt").write_text("secret", encoding="utf-8")
    git_repo(h / "repo")
    return h.resolve()


def test_requires_auth(daemon: Daemon) -> None:
    assert daemon.client.get("/api/fs/dirs").status_code == 401


def test_default_is_home_dirs_only_sorted_hidden_excluded(daemon: Daemon, home: Path) -> None:
    r = _dirs(daemon)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["path"] == str(home) and body["parent"] is None and body["home"] == str(home)
    assert [e["name"] for e in body["entries"]] == ["Alpha", "beta", "repo"]
    repo = next(e for e in body["entries"] if e["name"] == "repo")
    assert repo["is_git_repo"] is True and repo["is_registered"] is False
    assert "file.txt" not in r.text
    assert [c["name"] for c in body["breadcrumbs"]] == ["~"]


def test_show_hidden(daemon: Daemon, home: Path) -> None:
    names = [e["name"] for e in _dirs(daemon, show_hidden="true").json()["entries"]]
    assert ".hidden" in names


def test_child_has_parent_and_breadcrumbs(daemon: Daemon, home: Path) -> None:
    (home / "beta" / "inner").mkdir()
    body = _dirs(daemon, str(home / "beta")).json()
    assert body["parent"] == str(home)
    assert [c["name"] for c in body["breadcrumbs"]] == ["~", "beta"]
    assert [e["name"] for e in body["entries"]] == ["inner"]


def test_registered_flag(daemon: Daemon, home: Path) -> None:
    r = daemon.client.post("/api/projects", json={"path": str(home / "repo")}, headers=daemon.auth)
    assert r.status_code == 201, r.text
    entries = _dirs(daemon).json()["entries"]
    assert next(e for e in entries if e["name"] == "repo")["is_registered"] is True
    assert _dirs(daemon, str(home / "repo")).json()["is_registered"] is True


@pytest.mark.parametrize("bad", ["relative/dir", "~", "../x", "a\x00b"])
def test_rejects_non_absolute(daemon: Daemon, home: Path, bad: str) -> None:
    r = _dirs(daemon, bad)
    assert r.status_code == 400 and r.json()["code"] == "invalid_path"


def test_outside_home_refused(daemon: Daemon, home: Path) -> None:
    outsides = (str(home.parent), Path(home.anchor).as_posix() if sys.platform == "win32" else "/")
    for outside in (*outsides, *(() if sys.platform == "win32" else ("/etc",))):
        r = _dirs(daemon, outside)
        assert r.status_code == 403 and r.json()["code"] == "path_outside_home", outside


def test_traversal_refused(daemon: Daemon, home: Path) -> None:
    r = _dirs(daemon, f"{home}/beta/../../")
    assert r.status_code == 403 and r.json()["code"] == "path_outside_home"


def test_symlink_escape(daemon: Daemon, home: Path) -> None:
    outside = daemon.tmp_path / "outside"
    outside.mkdir()
    (home / "escape").symlink_to(outside, target_is_directory=True)
    (home / "inside").symlink_to(home / "beta", target_is_directory=True)
    body = _dirs(daemon).json()
    names = [e["name"] for e in body["entries"]]
    assert "escape" not in names
    inside = next(e for e in body["entries"] if e["name"] == "inside")
    assert inside["path"] == str(home / "beta")  # gerçek yola çözülür
    r = _dirs(daemon, str(home / "escape"))
    assert r.status_code == 403 and r.json()["code"] == "path_outside_home"


def test_not_found_and_not_dir(daemon: Daemon, home: Path) -> None:
    assert _dirs(daemon, str(home / "nope")).status_code == 404
    r = _dirs(daemon, str(home / "file.txt"))
    assert r.status_code == 400 and r.json()["code"] == "not_a_directory"


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri aşar")
def test_permission_denied(daemon: Daemon, home: Path) -> None:
    locked = home / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        r = _dirs(daemon, str(locked))
        assert r.status_code == 403 and r.json()["code"] == "dir_unreadable"
    finally:
        locked.chmod(0o755)


def test_forbidden_root(daemon: Daemon, home: Path) -> None:
    secret = home / "secret"
    (secret / "sub").mkdir(parents=True)
    daemon.state.projects.forbidden = (secret.resolve(),)
    r = _dirs(daemon, str(secret))
    assert r.status_code == 403 and r.json()["code"] == "forbidden_path"
    assert _dirs(daemon, str(secret / "sub")).status_code == 403
    assert "secret" not in [e["name"] for e in _dirs(daemon).json()["entries"]]


def test_entry_cap(daemon: Daemon, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes_fs, "MAX_FS_ENTRIES", 2)
    body = _dirs(daemon).json()
    assert len(body["entries"]) == 2 and body["truncated"] is True
