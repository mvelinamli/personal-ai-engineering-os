import subprocess
from pathlib import Path

import pytest

from aios_daemon.workspace.worktree import WorktreeManager

IDENT = ["-c", "user.name=test", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def sh_git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *IDENT, *args],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "src" / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (r / "src" / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    (r / "README.md").write_text("# demo\n", encoding="utf-8")
    (r / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    sh_git(r, "init", "-q", "-b", "main")
    sh_git(r, "add", "-A")
    sh_git(r, "commit", "-q", "-m", "init")
    return r


@pytest.fixture
def mgr(repo: Path, tmp_path: Path) -> WorktreeManager:
    return WorktreeManager(repo, tmp_path / "aios-worktrees", "demo")
