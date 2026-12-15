"""İlk kurulum: ``~/.aios`` dizini + varsayılan config/yönlendirme dosyaları (ADR-009 D8).

``root`` sembolik bağ/başka sahibe ait/dizin değilse hiçbir şey yazılmaz (``hints``).
Var olan hiçbir dosyaya yazılmaz (``write_private_new``: ``os.link``/``O_EXCL``). Süreç içi
``threading.Lock`` aynı süreçteki çağrıları sıralar; süreçler arası koruma ``O_EXCL``/``link``'tir.
Eşzamanlı (zaman uyumsuz) çağıranlar ``asyncio.to_thread`` ile gelir. Saf değildir (dosya I/O).
"""

import os
import threading
from importlib import resources
from pathlib import Path

from aios_daemon.config.loader import ConfigError, load_app_config
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import BootstrapResult
from aios_daemon.osutil.fsperm import ensure_private_dir, write_private_new

# paket verisi → ~/.aios altındaki hedef ad
TEMPLATE_FILES: tuple[tuple[str, str], ...] = (
    ("config.yaml", "config.yaml"),
    ("routing_policy.yaml", "routing_policy.yaml"),
)
_LOCK = threading.Lock()


def default_home() -> Path:
    return Path("~/.aios").expanduser()


def read_template(name: str) -> bytes:
    """Paket içi şablonu okur (``aios_daemon/system/templates/``)."""
    return resources.files("aios_daemon.system").joinpath("templates", name).read_bytes()


def restart_required(running: DaemonSettings, loaded: DaemonSettings) -> bool:
    """Çalışan daemon'un dinleyici/kimlik ayarları yüklenen config'ten farklıysa True
    (host, port, token_path, aios_home; yollar ``~`` açılmış karşılaştırılır)."""
    return (
        running.host != loaded.host
        or running.port != loaded.port
        or Path(running.token_path).expanduser() != Path(loaded.token_path).expanduser()
        or Path(running.aios_home).expanduser() != Path(loaded.aios_home).expanduser()
    )


def bootstrap(
    home: Path | None = None, *, running: DaemonSettings | None = None
) -> BootstrapResult:
    """Eksik ``~/.aios`` yapısını üretir; var olana dokunmaz. Yazılan/atlanan dosyalar tam yoldur.

    ``running`` (kurulum modundaki ayarlar) verilirse yazılan/var olan config yüklenir ve
    ``restart_required`` hesaplanır; fark varsa ``mode="setup"`` döner (ADR-009 D8 yedeği).
    """
    root = (home if home is not None else default_home()).expanduser()
    result = BootstrapResult()
    with _LOCK:
        unsafe = _unsafe_root(root)
        if unsafe is not None:
            result.hints.append(unsafe)
            result.blocked = True
            return result
        for directory in (root, root / "worktrees"):
            warning = ensure_private_dir(directory)
            if warning is not None:
                result.hints.append(warning)
        if root.is_symlink() or not root.is_dir():
            return result
        for template, target_name in TEMPLATE_FILES:
            target = root / target_name
            try:
                if write_private_new(target, read_template(template)):
                    result.created_files.append(str(target))
                else:
                    result.skipped_files.append(str(target))
            except OSError as exc:
                result.hints.append(f"{target} could not be written: {exc.strerror or exc}")
    if running is not None:
        _check_restart(result, root, running)
    return result


def _unsafe_root(root: Path) -> str | None:
    """Güvenlik niteliğindeki durumlar (sembolik bağ, dizin değil, başka sahip, erişilemez):
    içine yazılmaz. ``exists``/``stat`` izin hatası ham istisna değil ipucu olur."""
    try:
        if root.is_symlink():
            return f"{root} is a symlink; nothing written inside"
        if not root.exists():
            return None
        if not root.is_dir():
            return f"{root} is not a directory; nothing written inside"
        if hasattr(os, "getuid") and root.stat().st_uid != os.getuid():
            return (
                f"{root} belongs to another user; nothing written inside "
                "(do not run aios as root or as a different user)"
            )
    except OSError as exc:
        return (
            f"{root} could not be checked ({exc.strerror or type(exc).__name__}); "
            "nothing written inside "
            "(check permissions; do not run aios as root or as a different user)"
        )
    return None


def _check_restart(result: BootstrapResult, root: Path, running: DaemonSettings) -> None:
    try:
        loaded = load_app_config(root / "config.yaml").daemon
    except ConfigError as exc:
        result.hints.append(f"config.yaml unreadable: {str(exc)[:200]}")
        return
    if restart_required(running, loaded):
        result.restart_required = True
        result.mode = "setup"
        result.hints.append("host/port/token_path/aios_home changed; restart the daemon")
