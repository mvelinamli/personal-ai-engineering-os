"""Windows komut satırı ayrıştırıcısı (saf, yalnız stdlib; her OS'ta test edilebilir).

Microsoft C çalışma zamanı (msvcrt, 2008+) kuralları:
- Tırnaksız alanda boşluk/sekme belirteci ayırır; tırnak içinde ayırmaz.
- `\\` yalnızca hemen ardından `"` geliyorsa özeldir: 2n ters bölü + `"` → n ters bölü ve tırnak
  kipi değişir; 2n+1 ters bölü + `"` → n ters bölü ve düz `"`. Aksi hâlde ters bölüler olduğu gibi.
- Tırnak içinde `""` → düz `"` (tırnak kipinde kalınır).
- İlk belirteç (program adı) CommandLineToArgvW özel kuralı: `"` ile başlıyorsa bir sonraki `"`'e
  kadar alınır, aksi hâlde ilk boşluğa kadar; ters bölüler her zaman düz.
`subprocess.list2cmdline` çıktısıyla gidiş-dönüş uyumludur (program adı kaçışsız kısıtı hariç).
"""

from __future__ import annotations

_WS = " \t"


def split_windows_cmdline(cmd: str) -> list[str]:
    """`cmd`'yi Windows kurallarıyla argv'ye ayırır."""
    n = len(cmd)
    i = 0
    while i < n and cmd[i] in _WS:
        i += 1
    if i >= n:
        return []
    argv: list[str] = []
    # Program adı: özel kural.
    if cmd[i] == '"':
        j = cmd.find('"', i + 1)
        if j == -1:
            argv.append(cmd[i + 1 :])
            return argv
        argv.append(cmd[i + 1 : j])
        i = j + 1
    else:
        j = i
        while j < n and cmd[j] not in _WS:
            j += 1
        argv.append(cmd[i:j])
        i = j
    while True:
        while i < n and cmd[i] in _WS:
            i += 1
        if i >= n:
            return argv
        buf: list[str] = []
        in_q = False
        while i < n and (in_q or cmd[i] not in _WS):
            c = cmd[i]
            if c == "\\":
                k = i
                while k < n and cmd[k] == "\\":
                    k += 1
                count = k - i
                if k < n and cmd[k] == '"':
                    buf.append("\\" * (count // 2))
                    if count % 2:
                        buf.append('"')
                        i = k + 1
                    else:
                        i = k  # tırnak bir sonraki turda işlenir
                else:
                    buf.append("\\" * count)
                    i = k
            elif c == '"':
                if in_q and i + 1 < n and cmd[i + 1] == '"':
                    buf.append('"')
                    i += 2
                else:
                    in_q = not in_q
                    i += 1
            else:
                buf.append(c)
                i += 1
        argv.append("".join(buf))


def join_command(args: list[str], *, windows: bool | None = None) -> str:
    """argv'yi `GateSpec.command` dizgesine çevirir; ayrıştırıcıyla (`gate_runner._argv`) uyumlu.

    POSIX'te `shlex.join`, Windows'ta `subprocess.list2cmdline` (tek tırnak Windows'ta tırnak
    değildir; ADR-014)."""
    import shlex
    import subprocess
    import sys

    if windows is None:
        windows = sys.platform == "win32"
    return subprocess.list2cmdline(args) if windows else shlex.join(args)


def quote_arg(arg: str, *, windows: bool | None = None) -> str:
    """Tek argümanı platforma uygun tırnaklar (bkz. `join_command`)."""
    return join_command([arg], windows=windows)
