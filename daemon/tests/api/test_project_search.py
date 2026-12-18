"""ADR-010 P6b: `GET /api/projects/{id}/search`."""

import contextlib
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.api import project_search
from tests.api.conftest import Daemon, git_repo, rmtree_force
from tests.e2e.helpers import sh_git


def _project(daemon: Daemon, repo: Path) -> str:
    r = daemon.client.post("/api/projects", json={"path": str(repo)}, headers=daemon.auth)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _search(daemon: Daemon, pid: str, q: str, **params: str | int):
    return daemon.client.get(
        f"/api/projects/{pid}/search", params={"q": q, **params}, headers=daemon.auth
    )


@pytest.fixture
def repo(daemon: Daemon) -> Path:
    r = git_repo(daemon.tmp_path / "repo")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text(
        "Hello World\nhello again\nnothing\n", encoding="utf-8", newline="\n"
    )
    (r / "src" / "b.py").write_text(
        "x = 'quote' --foo -e \"dq\" a.b (paren\n", encoding="utf-8", newline="\n"
    )
    (r / "top.txt").write_text("HELLO top\n", encoding="utf-8", newline="\n")
    (r / "caf.txt").write_text("ünï café needle\n", encoding="utf-8", newline="\n")
    (r / ".gitignore").write_text("secret.env\nbuild/\n", encoding="utf-8", newline="\n")
    (r / "secret.env").write_text("hello secret\n", encoding="utf-8", newline="\n")
    (r / "build").mkdir()
    (r / "build" / "o.txt").write_text("hello build\n", encoding="utf-8", newline="\n")
    (r / "node_modules").mkdir()
    (r / "node_modules" / "m.js").write_text("hello nm\n", encoding="utf-8", newline="\n")
    (r / "bin.dat").write_bytes(b"hello\x00\x01")
    sh_git(r, "add", "-A", "-f", "node_modules")
    sh_git(r, "add", "-A")
    sh_git(r, "commit", "-q", "-m", "s")
    (r / "untracked.txt").write_text("hello untracked\n", encoding="utf-8", newline="\n")
    return r


def _paths(body: dict[str, Any]) -> list[tuple[str, int]]:
    return [(m["path"], m["line"]) for m in body["matches"]]


def test_fixed_string_case_insensitive_default(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _search(daemon, pid, "hello").json()
    assert body["engine"] == "git" and body["truncated"] is False
    assert _paths(body) == [
        ("src/a.py", 1),
        ("src/a.py", 2),
        ("top.txt", 1),
        ("untracked.txt", 1),
    ]
    m = body["matches"][0]
    assert m["column"] == 1 and m["text"] == "Hello World"


def test_case_sensitive(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _search(daemon, pid, "hello", case="true").json()
    assert _paths(body) == [("src/a.py", 2), ("untracked.txt", 1)]


def test_regex_and_fixed_metachar(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    assert _paths(_search(daemon, pid, "^hel+o", regex="true", case="true").json()) == [
        ("src/a.py", 2),
        ("untracked.txt", 1),
    ]
    # Sabit dizede '.' ve '(' düz karakterdir.
    assert _paths(_search(daemon, pid, "a.b (paren").json()) == [("src/b.py", 1)]
    assert _search(daemon, pid, "a.b (", regex="false").status_code == 200
    r = _search(daemon, pid, "(unclosed", regex="true")
    assert (r.status_code, r.json()["code"]) == (400, "invalid_query")


@pytest.mark.parametrize("q", ["--foo", "-e", "'quote'", '-e "dq"', "--no-index", "-f /etc/passwd"])
def test_special_characters_are_not_options(daemon: Daemon, repo: Path, q: str) -> None:
    pid = _project(daemon, repo)
    r = _search(daemon, pid, q)
    assert r.status_code == 200, r.text
    expected = [("src/b.py", 1)] if q in ("--foo", "-e", "'quote'", '-e "dq"') else []
    assert _paths(r.json()) == expected


def test_column_is_character_based(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    m = _search(daemon, pid, "needle").json()["matches"][0]
    assert m["path"] == "caf.txt" and m["column"] == 10


def test_path_scope(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _search(daemon, pid, "hello", path="src").json()
    assert body["path"] == "src" and _paths(body) == [("src/a.py", 1), ("src/a.py", 2)]
    r = _search(daemon, pid, "x", path="nope")
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    r = _search(daemon, pid, "x", path="top.txt")
    assert (r.status_code, r.json()["code"]) == (400, "not_a_directory")


def test_hidden_ignored_binary_not_searched(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    paths = {p for p, _ in _paths(_search(daemon, pid, "hello", limit=1000).json())}
    assert not paths & {"secret.env", "build/o.txt", "node_modules/m.js", "bin.dat"}
    for p in ("node_modules", "build", ".git", ".aios/worktrees"):
        r = _search(daemon, pid, "hello", path=p)
        assert r.status_code in (400, 403), p
    assert _search(daemon, pid, "ref", path=".git").json()["code"] == "invalid_path"


def test_truncation_by_limit(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    body = _search(daemon, pid, "hello", limit=2).json()
    assert body["truncated"] is True and len(body["matches"]) == 2
    assert _search(daemon, pid, "hello", limit=4).json()["truncated"] is False


def test_line_text_capped(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    (repo / "long.txt").write_text("needle" + "x" * 1000 + "\n", encoding="utf-8")
    m = _search(daemon, pid, "needle", path="").json()["matches"]
    assert max(len(x["text"]) for x in m) == project_search.MAX_LINE_CHARS


@pytest.mark.parametrize(
    "params",
    [{"q": ""}, {"q": "x" * 501}, {"q": "x", "limit": 0}, {"q": "x", "limit": 1001}, {}],
)
def test_invalid_input_422(daemon: Daemon, repo: Path, params: dict[str, str | int]) -> None:
    pid = _project(daemon, repo)
    r = daemon.client.get(f"/api/projects/{pid}/search", params=params, headers=daemon.auth)
    assert r.status_code == 422


def test_invalid_query_and_paths(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    for q in ("a\nb", "a\x00b"):
        r = _search(daemon, pid, q)
        assert (r.status_code, r.json()["code"]) == (400, "invalid_query"), repr(q)
    for p in ("../x", "/etc", "a\\b"):
        r = _search(daemon, pid, "x", path=p)
        assert (r.status_code, r.json()["code"]) == (400, "invalid_path"), p
    assert _search(daemon, "unknown", "x").status_code == 404


def test_symlinked_scope_rejected(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    os.symlink(repo / "src", repo / "lnk")
    r = _search(daemon, pid, "hello", path="lnk")
    assert (r.status_code, r.json()["code"]) == (400, "symlink_rejected")


def test_requires_token(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    assert daemon.client.get(f"/api/projects/{pid}/search?q=x").status_code == 401


def test_non_git_fallback(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    rmtree_force(repo / ".git")
    (repo / "big.txt").write_text("hello " + "y" * (1024 * 1024 + 10), encoding="utf-8")
    with contextlib.suppress(OSError):  # Windows'ta ayrıcalık gerekir; yoksa yalnız simge atlanır
        os.symlink(repo / "top.txt", repo / "lnk.txt")
    body = _search(daemon, pid, "hello", limit=1000).json()
    assert body["engine"] == "walk"
    paths = {p for p, _ in _paths(body)}
    # .gitignore uygulanamaz (repo yok) ama sabit gizlemeler, ikili, büyük dosya, symlink atlanır.
    assert paths == {"src/a.py", "top.txt", "untracked.txt", "secret.env", "build/o.txt"}
    r = _search(daemon, pid, "^hel+o", regex="true")
    assert (r.status_code, r.json()["code"]) == (400, "regex_unsupported")
    r = _search(daemon, pid, "(a+)+$", regex="true")  # ReDoS kalıbı asla çalıştırılmaz
    assert (r.status_code, r.json()["code"]) == (400, "regex_unsupported")
    assert _paths(_search(daemon, pid, "hello", path="src", case="true").json()) == [
        ("src/a.py", 2)
    ]
    body = _search(daemon, pid, "hello", limit=1).json()
    assert body["truncated"] is True and len(body["matches"]) == 1


def test_timeout_returns_partial_truncated(
    daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = _project(daemon, repo)
    rmtree_force(repo / ".git")
    monkeypatch.setattr(project_search, "SEARCH_TIMEOUT", -1.0)
    body = _search(daemon, pid, "hello").json()
    assert body["truncated"] is True and body["matches"] == []


def test_non_git_fixed_string_column(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    rmtree_force(repo / ".git")
    body = _search(daemon, pid, "NEEDLE").json()
    assert body["engine"] == "walk"
    assert [(m["path"], m["column"]) for m in body["matches"]] == [("caf.txt", 10)]


def test_git_timeout_kills_and_truncates(
    daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = _project(daemon, repo)
    real_run = project_search.run
    seen: list[Any] = []

    async def slow(args: Any, *a: Any, **kw: Any):
        seen.append(args)
        kw["timeout"] = 0.0
        return await real_run(args, *a, **kw)

    monkeypatch.setattr(project_search, "run", slow)
    body = _search(daemon, pid, "hello").json()
    assert body["engine"] == "git" and body["truncated"] is True
    assert seen


def test_oversized_line_is_truncated_not_500(
    daemon: Daemon, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = _project(daemon, repo)
    monkeypatch.setattr("aios_daemon.osutil.proc._STREAM_LIMIT", 4096)
    (repo / "wide.txt").write_text("hello " + "z" * 20000 + "\n", encoding="utf-8")
    r = _search(daemon, pid, "hello")
    assert r.status_code == 200
    assert r.json()["truncated"] is True


def test_trailing_cr_preserved(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    (repo / "crlf.txt").write_bytes(b"zzcr line\r\n")
    m = _search(daemon, pid, "zzcr").json()["matches"]
    assert [x["text"] for x in m] == ["zzcr line\r"]


@pytest.mark.parametrize("p", [":(top)", ":!src", ":(glob)**", "*", "[a]src", "s?c"])
def test_pathspec_magic_in_path_is_literal(daemon: Daemon, repo: Path, p: str) -> None:
    pid = _project(daemon, repo)
    r = _search(daemon, pid, "hello", path=p)
    assert r.status_code in (400, 404), (p, r.text)
    assert "matches" not in r.json()


def test_pathspec_magic_named_dir_is_literal(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    (repo / "[a]").mkdir()
    (repo / "[a]" / "x.txt").write_text("hello bracket\n", encoding="utf-8")
    (repo / "a").mkdir()
    (repo / "a" / "y.txt").write_text("hello plain\n", encoding="utf-8")
    body = _search(daemon, pid, "hello", path="[a]").json()
    assert _paths(body) == [("[a]/x.txt", 1)]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows dosya adında ':' kullanılamaz")
def test_filename_with_colon(daemon: Daemon, repo: Path) -> None:
    pid = _project(daemon, repo)
    (repo / "we:ird.txt").write_text("colon needle\n", encoding="utf-8")
    body = _search(daemon, pid, "colon needle").json()
    assert [(m["path"], m["line"], m["text"]) for m in body["matches"]] == [
        ("we:ird.txt", 1, "colon needle")
    ]
