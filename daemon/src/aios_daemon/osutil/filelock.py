"""Süreçler arası dışlayıcı dosya kilidi (ADR-014 D5): Unix `flock`, Windows `msvcrt.locking`.

Kilit açık fd'ye bağlıdır; fd kapanınca (süreç ölse bile) işletim sistemi bırakır. Yalnız stdlib;
iç modül import etmez.

Windows'ta kilitlenen bayt dosyanın başında DEĞİL `LOCK_OFFSET` konumundadır: kilitli bölge diğer
süreçlerce okunamaz; sahibin pid'i (dosya başı) kilitliyken de okunabilsin diye kilit uzakta
tutulur.
"""

import os
import sys
from typing import Any

LOCK_OFFSET = 0x4000_0000  # EOF ötesi kilit Windows'ta geçerlidir


def _is_windows() -> bool:
    return sys.platform == "win32"


def _msvcrt() -> Any:
    import msvcrt

    return msvcrt


def try_lock(fd: int) -> bool:
    """Dışlayıcı kilidi bloklamadan almaya çalışır. True = alındı, False = başkası tutuyor."""
    if _is_windows():
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt = _msvcrt()
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
        return True
    if sys.platform != "win32":  # pyright'ın daralttığı Unix dalı
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def unlock(fd: int) -> None:
    """Kilidi bırakır; hata atmaz kuralı çağırana aittir (OSError yükselebilir)."""
    if _is_windows():
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt = _msvcrt()
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
        return
    if sys.platform != "win32":
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def read_at_start(fd: int, n: int = 32) -> bytes:
    """Dosya başından `n` bayt okur (`os.pread` Windows'ta yoktur)."""
    os.lseek(fd, 0, os.SEEK_SET)
    return os.read(fd, n)


def write_at_start(fd: int, data: bytes) -> None:
    """Dosyayı boşaltıp `data`'yı başa yazar (`os.pwrite` Windows'ta yoktur)."""
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, data)
