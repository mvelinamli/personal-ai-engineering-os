"""ADR-010 P6a: `tree` / `file` uçları ve ProjectInfo zenginleştirmesi."""

import os
from pathlib import Path
from typing import Literal

import pytest

from aios_daemon.api import project_files
from tests.api.conftest import Daemon, git_repo, rmtree_force
from tests.e2e.helpers import sh_git


def _project(daemon: Daemon, repo: Path) -> str:
    r = daemon.client.post("/api/projects", json={"path": str(repo)}, headers=daemon.auth)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _tree(daemon: Daemon, pid: str, path: str | None = None):
    params = {} if path is None else {"path": path}
    return daemon.client.get(f"/api/projects/{pid}/tree", params=params, headers=daemon.auth)


def _file(daemon: Daemon, pid: str, path: str):
    return daemon.client.get(
        f"/api/projects/{pid}/file", params={"path": path}, headers=daemon.auth
    )


@pytest.fixture
def repo(daemon: Daemon) -> Path:
    r = git_repo(daemon.tmp_path / "repo")
    (r / "src").mkdir()
    (r / "src" / "b.py").write_text("print('b')\n", encoding="utf-8")
    (r / "Zeta").mkdir()
    (r / "Zeta" / "z.txt").write_text("z", encoding="utf-8")
    (r / "a.txt").write_text("hello", encoding="utf-8")
    (r / ".gitignore").write_text("ignored.log\nbuild/\n", encoding="utf-8")
    (r / "ignored.log").write_text("x", encoding="utf-8")
    (r / "build").mkdir()
    (r / "build" / "o").write_text("x", encoding="utf-8")
    for d in ("node_modules", ".venv", "__pycache__"):
        (r / d).mkdir()
    (r / ".aios" / "worktrees").mkdir()
    sh_git(r, "add", "-A")
    sh_git(r, "commit", "-q", "-m", "more")
    return r


def test_tree_root_order_and_hidden(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _tree(daemon, pid).json()
    assert body["path"] == "" and body["truncated"] is False
    names = [(e["kind"], e["name"]) for e in body["entries"]]
    assert names == [
        ("dir", ".aios"),
        ("dir", "src"),
        ("dir", "Zeta"),
        ("file", ".gitignore"),
        ("file", "a.txt"),
        ("file", "README.md"),
    ]
    a = next(e for e in body["entries"] if e["name"] == "a.txt")
    assert a["size"] == 5 and a["path"] == "a.txt"
    assert next(e for e in body["entries"] if e["name"] == "src")["size"] is None


def test_tree_subdir_and_aios_worktrees_hidden(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _tree(daemon, pid, "src").json()
    assert [e["path"] for e in body["entries"]] == ["src/b.py"]
    aios = _tree(daemon, pid, ".aios").json()
    assert [e["name"] for e in aios["entries"]] == ["project.yaml"]


def test_tree_non_git_dir_still_lists(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    # .git kaldırılırsa süzme atlanır ama sabit gizlemeler sürer.

    rmtree_force(repo / ".git")
    names = [e["name"] for e in _tree(daemon, pid).json()["entries"]]
    assert "ignored.log" in names and "node_modules" not in names


def test_tree_truncation(daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = _project(daemon, repo)
    monkeypatch.setattr(project_files, "MAX_TREE_ENTRIES", 2)
    body = _tree(daemon, pid).json()
    assert body["truncated"] is True and len(body["entries"]) == 2


def test_tree_errors(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    r = _tree(daemon, pid, "nope")
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    r = _tree(daemon, pid, "a.txt")
    assert (r.status_code, r.json()["code"]) == (400, "not_a_directory")
    r = _tree(daemon, "unknown")
    assert (r.status_code, r.json()["code"]) == (404, "not_found")


def test_file_text(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _file(daemon, pid, "a.txt").json()
    assert body == {
        "path": "a.txt",
        "size": 5,
        "binary": False,
        "content": "hello",
        "truncated": False,
    }
    (repo / "bad.txt").write_bytes(b"ok \xff end")
    assert "�" in _file(daemon, pid, "bad.txt").json()["content"]


def test_file_binary(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    (repo / "x.bin").write_bytes(b"\x00\x01\x02abc")
    body = _file(daemon, pid, "x.bin").json()
    assert body["binary"] is True and body["content"] is None and body["size"] == 6


def test_file_too_large_truncated(
    daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = _project(daemon, repo)
    monkeypatch.setattr(project_files, "MAX_FILE_BYTES", 4)
    body = _file(daemon, pid, "a.txt").json()
    assert body["truncated"] is True and body["content"] == "hell" and body["size"] == 5


def test_file_errors(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    r = _file(daemon, pid, "missing.txt")
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    r = _file(daemon, pid, "src")
    assert (r.status_code, r.json()["code"]) == (400, "not_a_file")
    r = _file(daemon, "unknown", "a.txt")
    assert r.status_code == 404
    r = daemon.client.get(f"/api/projects/{pid}/file", headers=daemon.auth)
    assert r.status_code == 422


@pytest.mark.parametrize(
    "bad",
    [
        "../x",
        "src/../../x",
        "/etc/passwd",
        "~/x",
        ".git/config",
        "src/.GIT/config",
        ".git",
        "a\x00b",
        "src\\..\\x",
    ],
)
def test_path_rejected(daemon: Daemon, repo: Path, bad: str) -> None:
    pid = _project(daemon, repo)
    for r in (_file(daemon, pid, bad), _tree(daemon, pid, bad)):
        assert r.status_code == 400, (bad, r.text)
        assert r.json()["code"] == "invalid_path"


def test_url_encoded_traversal_raw(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    for raw in ("%2e%2e%2fsecret", "..%2f..%2fetc%2fpasswd", "%2Fetc%2Fpasswd", "%00"):
        r = daemon.client.get(f"/api/projects/{pid}/file?path={raw}", headers=daemon.auth)
        assert r.status_code == 400, (raw, r.text)
        assert r.json()["code"] == "invalid_path"


def test_symlinks_rejected(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    secret = daemon.tmp_path / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")
    outside = daemon.tmp_path / "outside"
    outside.mkdir()
    (outside / "f").write_text("f", encoding="utf-8")
    os.symlink(secret, repo / "link.txt")
    os.symlink(outside, repo / "linkdir")
    os.symlink(repo / "a.txt", repo / "inner.txt")  # kök içine işaret etse de reddedilir
    for p in ("link.txt", "linkdir/f", "inner.txt"):
        r = _file(daemon, pid, p)
        assert (r.status_code, r.json()["code"]) == (400, "symlink_rejected"), p
    r = _tree(daemon, pid, "linkdir")
    assert (r.status_code, r.json()["code"]) == (400, "symlink_rejected")
    names = {e["name"] for e in _tree(daemon, pid).json()["entries"]}
    assert not names & {"link.txt", "linkdir", "inner.txt"}


def test_requires_token(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    assert daemon.client.get(f"/api/projects/{pid}/tree").status_code == 401
    assert daemon.client.get(f"/api/projects/{pid}/file?path=a.txt").status_code == 401


# --- ProjectInfo zenginleştirme -------------------------------------------------------------


def test_project_info_clean_and_dirty(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    info = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth).json()
    assert info["branch"] == "main" and info["clean"] is True
    assert info["gates"] == []  # pyproject/package.json yok
    (repo / "new.txt").write_text("x", encoding="utf-8")
    listed = daemon.client.get("/api/projects", headers=daemon.auth).json()
    assert listed[0]["clean"] is False and listed[0]["branch"] == "main"


def test_project_info_gates_detected(daemon: Daemon, repo: Path) -> None:
    (repo / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
    pid = _project(daemon, repo)
    gates = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth).json()["gates"]
    assert {g["command"] for g in gates} >= {"cargo test"}


def test_project_info_non_git_and_missing_dir(daemon: Daemon, repo: Path) -> None:

    pid = _project(daemon, repo)
    rmtree_force(repo / ".git")
    info = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth).json()
    # Üst dizin de git değil → status başarısız: None; asla 500.
    assert info["branch"] is None and info["clean"] is None
    rmtree_force(repo)
    r = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth)
    assert r.status_code == 200
    body = r.json()
    assert body["branch"] is None and body["clean"] is None and body["gates"] is None


def test_project_info_detection_failure_is_none(
    daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.api import projects as projects_mod

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(projects_mod, "detect_project", boom)
    pid = _project(daemon, repo)
    r = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth)
    assert r.status_code == 200 and r.json()["gates"] is None and r.json()["clean"] is True


# --- P6b sertleştirme --------------------------------------------------------------------------


def test_file_hidden_and_ignored_rejected(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    (repo / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
    (repo / "src" / "__pycache__").mkdir()
    (repo / "src" / "__pycache__" / "m.pyc").write_text("x", encoding="utf-8")
    (repo / ".aios" / "worktrees" / "w.txt").write_text("x", encoding="utf-8")
    for p in (
        "node_modules/pkg.js",
        "Node_Modules/pkg.js",
        "src/__pycache__/m.pyc",
        ".aios/worktrees/w.txt",
        "ignored.log",  # .gitignore
        "build/o",  # yok sayılan dizinin içi
    ):
        r = _file(daemon, pid, p)
        assert (r.status_code, r.json()["code"]) == (403, "path_hidden"), p
    for p in ("node_modules", ".venv", "build", ".aios/worktrees"):
        r = _tree(daemon, pid, p)
        assert (r.status_code, r.json()["code"]) == (403, "path_hidden"), p
    assert _file(daemon, pid, "a.txt").status_code == 200


def test_tree_prefilter_cap(daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = _project(daemon, repo)
    big = repo / "many"
    big.mkdir()
    for i in range(10):
        (big / f"f{i:02}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(project_files, "MAX_TREE_ENTRIES", 2)
    monkeypatch.setattr(project_files, "TREE_PREFILTER_FACTOR", 2)  # yalnız ilk 4 aday stat
    calls: list[str] = []
    real = os.lstat

    def spy(p: object, *a: object, **k: object) -> os.stat_result:
        calls.append(str(p))
        return real(p, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(project_files.os, "lstat", spy)
    body = _tree(daemon, pid, "many").json()
    assert body["truncated"] is True and len(body["entries"]) == 2
    assert [e["name"] for e in body["entries"]] == ["f00.txt", "f01.txt"]
    assert (
        len([c for c in calls if os.path.basename(c).startswith("f")]) == 4
    )  # Windows: mutlak yol


def test_dirfd_walk_rejects_symlink_races(daemon: Daemon, repo: Path) -> None:
    root = repo
    os.symlink(repo / "src", repo / "lnk")
    cases: list[tuple[Literal["dir", "file"], tuple[str, ...]]] = [
        ("dir", ("lnk",)),
        ("file", ("lnk", "b.py")),
        ("file", ("a.txt", "x")),
    ]
    for kind, parts in cases:
        with pytest.raises(project_files.ApiException) as ei:
            project_files.close_ref(project_files.open_path(root, parts, kind))
        assert ei.value.code in ("symlink_rejected", "not_found")
    fd = project_files.open_path(root, ("src", "b.py"), "file")
    os.close(fd)


def test_project_status_uses_no_optional_locks(
    daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.api import projects as projects_mod

    seen: list[tuple[str, ...]] = []
    real = projects_mod.git

    async def spy(cwd: Path, *args: str, **kw: object):  # type: ignore[no-untyped-def]
        seen.append(args)
        return await real(cwd, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(projects_mod, "git", spy)
    pid = _project(daemon, repo)
    (repo / "dirty.txt").write_text("x", encoding="utf-8")
    index = repo / ".git" / "index"
    before = index.stat().st_mtime_ns
    info = daemon.client.get(f"/api/projects/{pid}", headers=daemon.auth).json()
    assert info["clean"] is False
    assert any(a[:2] == ("--no-optional-locks", "status") for a in seen)
    assert index.stat().st_mtime_ns == before


# --- hızlı açma: GET /api/projects/{id}/files -----------------------------------------------


def _files(daemon: Daemon, pid: str, **params: str | int):
    return daemon.client.get(f"/api/projects/{pid}/files", params=params, headers=daemon.auth)


def test_files_list_respects_hidden_and_gitignore(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _files(daemon, pid).json()
    assert "src/b.py" in body["paths"] and "a.txt" in body["paths"]
    assert "ignored.log" not in body["paths"]
    assert not any(p.startswith(("build/", ".git/", "node_modules/")) for p in body["paths"])
    assert body["truncated"] is False


def test_files_query_ranks_basename_match_first(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    assert _files(daemon, pid, query="b.py").json()["paths"][0] == "src/b.py"
    assert "src/b.py" in _files(daemon, pid, query="sbp").json()["paths"]  # harf sırası
    assert _files(daemon, pid, query="zzzzqq").json()["paths"] == []


def test_files_limit_truncates_and_skips_symlinks(daemon: Daemon, repo: Path) -> None:
    (repo / "link.txt").symlink_to(repo / "a.txt")
    pid = _project(daemon, repo)
    assert "link.txt" not in _files(daemon, pid).json()["paths"]
    body = _files(daemon, pid, limit=1).json()
    assert len(body["paths"]) == 1 and body["truncated"] is True
    assert _files(daemon, pid, limit=0).status_code == 422


def test_files_non_git_project_walks(daemon: Daemon, repo: Path) -> None:

    pid = _project(daemon, repo)
    rmtree_force(repo / ".git")
    body = _files(daemon, pid).json()
    assert "src/b.py" in body["paths"]
    assert not any(p.startswith("node_modules/") for p in body["paths"])


def test_files_unknown_project_404(daemon: Daemon) -> None:
    assert _files(daemon, "nope").status_code == 404
