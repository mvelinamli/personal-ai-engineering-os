"""Özel dosya izinleri: daemon durumu (runs.db, lab.db) yalnız sahibine açık olmalı.

SQLite `-wal`/`-shm` dosyalarını ana veritabanının kipiyle açar; yine de mevcut (eski kurulumdan
kalma) dosyalar da sıkılaştırılır. Alt katman: hiçbir iç modülü import etmez.

Windows (ADR-014 D6): POSIX kipleri yoktur; `chmod` yalnız salt-okunur bayrağını etkiler. Gizlilik
kullanıcı profilinin (`%USERPROFILE%\\.aios`) miras ACL'ine bırakılır; kip işlemleri atlanır
(`chmod_private`), sahip denetimi (`getuid`) zaten `hasattr` ile korunur.
"""

import contextlib
import errno
import os
import sys
import uuid
from pathlib import Path

from aios_daemon.osutil.proc import is_windows

_SQLITE_SUFFIXES = ("", "-wal", "-shm", "-journal")
# Sabit bağ kurulamayan dosya sistemlerinde O_EXCL yedeğine düşülen hatalar.
_LINK_FALLBACK_ERRNOS = frozenset(
    {errno.EPERM, errno.ENOTSUP, errno.EXDEV, errno.ENOSYS, errno.EACCES}
)


def chmod_private(path: str | Path, mode: int) -> None:
    """`os.chmod`; Windows'ta hiçbir şey yapmaz (kip anlamsız, 0o444 salt-okunur bırakırdı)."""
    if not is_windows():
        os.chmod(path, mode)


def fchmod_private(fd: int, mode: int) -> None:
    """`os.fchmod`; Windows'ta (yok / anlamsız) hiçbir şey yapmaz."""
    if not is_windows() and sys.platform != "win32":
        os.fchmod(fd, mode)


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
            chmod_private(f"{path}{suffix}", 0o600)


def ensure_private_dir(path: Path) -> str | None:
    """`path`'i (yoksa üst dizinleriyle) 0700 açar. Varsa ve gerçek bir dizinse grup/diğer biti açık
    modu 0700'e sıkılaştırır. Sorun varsa uyarı metni döner (None = sorunsuz): sembolik bağ ya da
    dizin olmayan hedef izlenmez/değiştirilmez; sahibi başkasıysa ya da `chmod` başarısızsa
    uyarılır."""
    if path.is_symlink():
        return f"{path} is a symlink; permissions not tightened"
    if not path.exists():
        try:
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            chmod_private(path, 0o700)  # umask / mkdir(parents) üst dizin modları
        except OSError as exc:
            return f"{path} could not be created: {exc.strerror or exc}"
        return None
    if not path.is_dir():
        return f"{path} is not a directory"
    st = path.stat()
    if sys.platform != "win32" and st.st_uid != os.getuid():
        return f"{path} belongs to another user; permissions not changed"
    if not is_windows() and st.st_mode & 0o077:
        try:
            os.chmod(path, 0o700)
        except OSError as exc:
            return f"{path} could not be tightened to 0700: {exc.strerror or exc}"
    return None


def _create_excl(path: Path, data: bytes, mode: int) -> bool:
    try:
        fd = os.open(
            path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode
        )
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise
    chmod_private(path, mode)
    return True


def write_private_new(path: Path, data: bytes, mode: int = 0o600) -> bool:
    """Dosyayı yalnız yoksa yaratır (yarışsız). True = bu çağrı yazdı, False = zaten vardı.

    Önce tam içeriği geçici dosyaya yazar, `os.link(tmp, path)` ile atomik yayımlar (hedef hiçbir
    zaman yarım içerikle görünmez; `EEXIST` → False). Dosya sistemi sabit bağı desteklemiyorsa
    (EPERM/ENOTSUP/EXDEV…) doğrudan `O_CREAT|O_EXCL` yoluna düşer. Geçici dosya her durumda silinir.
    """
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    tmp_made = False
    try:
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            tmp_made = True
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            chmod_private(tmp, mode)
            os.link(tmp, path)
        except FileExistsError:
            return False
        except OSError as exc:
            if exc.errno not in _LINK_FALLBACK_ERRNOS:
                raise
            return _create_excl(path, data, mode)
        return True
    finally:
        if tmp_made:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def write_private_atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Dosyayı atomik olarak (yeniden) yazar: aynı dizinde ``O_EXCL`` geçici dosya → ``fsync`` →
    ``os.replace``. Hedef hiçbir zaman yarım içerikle görünmez; var olan dosyanın yerine geçer.

    Hedef sembolik bağsa reddedilir (``OSError``): ``os.replace`` bağı değil hedef adı değiştirir
    ama kullanıcının bilmediği bir yönlendirmeyi sessizce bozmamak için hiç yazılmaz.
    """
    if path.is_symlink():
        raise OSError(f"{path} is a symlink; not written")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        chmod_private(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
