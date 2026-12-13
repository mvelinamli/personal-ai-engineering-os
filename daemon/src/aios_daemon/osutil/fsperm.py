"""Özel dosya izinleri: daemon durumu (runs.db, lab.db) yalnız sahibine açık olmalı.

SQLite `-wal`/`-shm` dosyalarını ana veritabanının kipiyle açar; yine de mevcut (eski kurulumdan
kalma) dosyalar da sıkılaştırılır. Alt katman: hiçbir iç modülü import etmez.
"""

import contextlib
import os
from pathlib import Path

_SQLITE_SUFFIXES = ("", "-wal", "-shm", "-journal")


def prepare_private_db(path: Path) -> None:
    """Üst dizini (yoksa) 0700 açar, veritabanı dosyasını (yoksa) 0600 oluşturur ve mevcut
    veritabanı + yan dosyalarını 0600 yapar. `sqlite3.connect`'ten ÖNCE çağrılır."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    restrict_sqlite_files(path)


def restrict_sqlite_files(path: Path) -> None:
    """Veritabanı ve var olan `-wal`/`-shm`/`-journal` dosyalarını 0600 yapar."""
    for suffix in _SQLITE_SUFFIXES:
        with contextlib.suppress(FileNotFoundError):
            os.chmod(f"{path}{suffix}", 0o600)
