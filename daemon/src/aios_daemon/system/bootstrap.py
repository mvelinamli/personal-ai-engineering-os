"""İlk kurulum: ``~/.aios`` dizini + varsayılan config/yönlendirme dosyaları (ADR-009 D8).

Var olan hiçbir dosyaya yazılmaz (``write_private_new``: ``os.link``/``O_EXCL``). Süreç içi
``threading.Lock`` aynı süreçteki çağrıları sıralar; süreçler arası koruma ``O_EXCL``/``link``'tir.
Eşzamanlı (zaman uyumsuz) çağıranlar ``asyncio.to_thread`` ile gelir. Saf değildir (dosya I/O).
"""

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
        for directory in (root, root / "worktrees"):
            warning = ensure_private_dir(directory)
            if warning is not None:
                result.hints.append(warning)
        for template, target_name in TEMPLATE_FILES:
            target = root / target_name
            if write_private_new(target, read_template(template)):
                result.created_files.append(str(target))
            else:
                result.skipped_files.append(str(target))
    if running is not None:
        try:
            loaded = load_app_config(root / "config.yaml").daemon
        except ConfigError as exc:
            result.hints.append(f"config.yaml okunamadı: {str(exc)[:200]}")
        else:
            if restart_required(running, loaded):
                result.restart_required = True
                result.mode = "setup"
                result.hints.append(
                    "host/port/token_path/aios_home değişti; daemon'u yeniden başlatın"
                )
    return result
