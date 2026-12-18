import asyncio
import os
from pathlib import Path

from aios_daemon.config.env_resolver import (
    END_MARK,
    START_MARK,
    parse_env_output,
    resolve_login_env,
)


def test_parse_ignores_noise_and_handles_multiline() -> None:
    body = "PATH=/a:/b\nFOO=bar=baz\nML=line1\nline2\nEMPTY=\n"
    text = f"motd noise\n{START_MARK}\n{body}{END_MARK}\ntrailer\n"
    env = parse_env_output(text)
    assert env == {"PATH": "/a:/b", "FOO": "bar=baz", "ML": "line1\nline2", "EMPTY": ""}


def test_parse_missing_markers() -> None:
    assert parse_env_output("PATH=/x") == {}
    assert parse_env_output(f"{START_MARK}\nA=1\n") == {}


def test_resolve_with_fake_shell(tmp_path: Path) -> None:
    sh = tmp_path / "fakesh"
    sh.write_text(
        f"#!/bin/sh\necho {START_MARK}\necho PATH=/fake/bin\necho {END_MARK}\n", encoding="utf-8"
    )
    sh.chmod(0o755)
    env = asyncio.run(resolve_login_env(str(sh), timeout=5))
    assert env == {"PATH": "/fake/bin"}


def test_resolve_falls_back_on_missing_shell_and_failure(tmp_path: Path) -> None:
    assert asyncio.run(resolve_login_env("/nonexistent/sh")) == dict(os.environ)
    bad = tmp_path / "badsh"
    bad.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    bad.chmod(0o755)
    assert asyncio.run(resolve_login_env(str(bad))) == dict(os.environ)


def test_resolve_falls_back_on_timeout(tmp_path: Path) -> None:
    slow = tmp_path / "slowsh"
    slow.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    slow.chmod(0o755)
    assert asyncio.run(resolve_login_env(str(slow), timeout=0.3)) == dict(os.environ)
