"""Kullanıcının login-shell ortamını yakalar (GUI'den başlayan daemon CLI'ları bulabilsin)."""

import asyncio
import os
from pathlib import Path

from aios_daemon.osutil import proc

START_MARK = "__AIOS_ENV_START__"
END_MARK = "__AIOS_ENV_END__"


def parse_env_output(text: str) -> dict[str, str]:
    """İşaretçiler arasındaki `env` çıktısını ayrıştırır. İşaretçi yoksa boş sözlük.

    Çok satırlı değerler desteklenir: ``KEY=`` biçiminde olmayan satır önceki değere eklenir.
    """
    start = text.find(START_MARK)
    if start == -1:
        return {}
    body = text[start + len(START_MARK) :]
    end = body.find(END_MARK)
    if end == -1:
        return {}
    env: dict[str, str] = {}
    key: str | None = None
    for line in body[:end].strip("\r\n").splitlines():
        name, sep, value = line.partition("=")
        if sep and name.isidentifier():
            key = name
            env[key] = value
        elif key is not None:
            env[key] += "\n" + line
    return env


async def resolve_login_env(shell: str | None = None, timeout: float = 5) -> dict[str, str]:
    """``$SHELL -l -i -c`` ile env alır; hata/zaman aşımında os.environ'a düşer."""
    if (
        proc.is_windows()
    ):  # login kabuğu yok (ADR-014 D4): süreç ortamı + kayıt defteri PATH'i yeter
        return dict(os.environ)
    sh = shell or os.environ.get("SHELL") or "/bin/zsh"
    script = f"echo {START_MARK}; env; echo {END_MARK}"
    try:
        res = await proc.run([sh, "-l", "-i", "-c", script], cwd=Path.home(), timeout=timeout)
    except (OSError, ValueError):
        return dict(os.environ)
    if not res.ok:
        return dict(os.environ)
    env = parse_env_output(res.stdout)
    return env if env else dict(os.environ)


def resolve_login_env_sync(shell: str | None = None, timeout: float = 5) -> dict[str, str]:
    return asyncio.run(resolve_login_env(shell, timeout))
