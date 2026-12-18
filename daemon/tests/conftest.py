"""Platform kapıları (ADR-014 D8).

Bu modüller POSIX'e bağlıdır (shebang'li sahte CLI betikleri, `sh -c`, POSIX kip bitleri, `killpg`);
Windows'ta toplanmaz. Windows karşılıkları `unit/test_windows_support.py` ve platformdan bağımsız
dallar `monkeypatch` ile sınanır. Liste yalnız Windows'ta etkilidir; macOS/Linux'ta hiçbir test
atlanmaz.
"""

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

POSIX_ONLY = (
    "unit/test_proc.py",  # sh -c / os.kill(pid, 0)
    "unit/test_claude_cli.py",  # shebang'li sahte ikili
    "unit/test_codex_cli.py",
    "unit/test_google_cli.py",
    "unit/test_antigravity_cli.py",
    "unit/test_osutil_fsperm_private.py",  # 0600/0700 kip bitleri
    "unit/test_env_resolver.py",  # sahte login kabuğu (#!/bin/sh)
    "unit/test_policy_manager.py",  # POSIX kipi + symlink
    "e2e/",  # sahte gemini betikleri, demo betiği
)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if sys.platform != "win32":
        return
    here = Path(__file__).parent
    skip = pytest.mark.skip(reason="POSIX'e bağlı test (ADR-014 D8)")
    for item in items:
        rel = Path(str(item.fspath)).resolve().relative_to(here.resolve()).as_posix()
        if rel.startswith(POSIX_ONLY):
            item.add_marker(skip)


@pytest.fixture
def monkeypatch() -> Iterator[pytest.MonkeyPatch]:
    """Windows'ta `Path.expanduser()` `HOME`'u değil `USERPROFILE`'ı okur. `HOME` ayarlayan testler
    gerçek kullanıcı dizinine (ve gerçek `~/.aios` kilidine) düşüyordu; `HOME` ile birlikte
    `USERPROFILE` da aynı değere çekilir (Unix'te davranış aynı). Kapsanan çağrılar: `setenv`,
    `delenv` ve `setitem(os.environ, "HOME", ...)`."""
    mp = pytest.MonkeyPatch()
    real_setenv = mp.setenv
    real_delenv = mp.delenv
    real_setitem = mp.setitem

    def setenv(name: str, value: str, prepend: str | None = None) -> None:
        real_setenv(name, value, prepend)
        if name == "HOME" and sys.platform == "win32":
            real_setenv("USERPROFILE", value)

    def delenv(name: str, raising: bool = True) -> None:
        real_delenv(name, raising)
        if name == "HOME" and sys.platform == "win32":
            real_delenv("USERPROFILE", False)

    def setitem(dic: Any, name: Any, value: Any) -> None:
        real_setitem(dic, name, value)
        if dic is os.environ and name == "HOME" and sys.platform == "win32":
            real_setitem(dic, "USERPROFILE", value)

    # MonkeyPatch final; alt sınıf olamaz
    setattr(mp, "setenv", setenv)  # noqa: B010
    setattr(mp, "delenv", delenv)  # noqa: B010
    setattr(mp, "setitem", setitem)  # noqa: B010
    try:
        yield mp
    finally:
        mp.undo()
