"""İlk kurulum: ``~/.aios`` dizini + varsayılan config/yönlendirme dosyaları (ADR-009 D8).

``root`` sembolik bağ/başka sahibe ait/dizin değilse hiçbir şey yazılmaz (``hints``).
Var olan hiçbir dosyaya yazılmaz (``write_private_new``: ``os.link``/``O_EXCL``). Süreç içi
``threading.Lock`` aynı süreçteki çağrıları sıralar; süreçler arası koruma ``O_EXCL``/``link``'tir.
Eşzamanlı (zaman uyumsuz) çağıranlar ``asyncio.to_thread`` ile gelir. Saf değildir (dosya I/O).
"""

import os
import sys
import threading
from collections.abc import Collection
from importlib import resources
from pathlib import Path

from aios_daemon.config.loader import ConfigError, load_app_config
from aios_daemon.config.overlay import overlay_path_for
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import BootstrapResult, ProviderUpsert
from aios_daemon.osutil.fsperm import ensure_private_dir, write_private_new
from aios_daemon.system.providers import (
    CLI_SPECS,
    build_provider_config,
    save_overlay_provider,
)
from aios_daemon.system.routing_defaults import render_routing_policy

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
    home: Path | None = None,
    *,
    running: DaemonSettings | None = None,
    providers: Collection[str] = (),
) -> BootstrapResult:
    """Eksik ``~/.aios`` yapısını üretir; var olana dokunmaz. Yazılan/atlanan dosyalar tam yoldur.

    ``providers`` (``codex_cli``/``antigravity_cli``; tespit sonucu): yalnız TAZE kurulumda
    (config.yaml ve routing_policy.yaml ikisi de bu çağrıda yazılıyorsa) ``providers.local.yaml``
    katmanına eklenir ve varsayılan doğrulayıcı/mimar zinciri bunlarla üretilir; böylece politika
    her zaman aynı kurulumun yapılandırmasıyla doğrulanır. Mevcut dosyalar için yok sayılır.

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
        fresh = not any((root / name).exists() for _, name in TEMPLATE_FILES)
        wanted = sorted(set(providers) & _CONNECTABLE) if fresh else []
        connected: list[str] = []
        all_ok = True
        routing_target: Path | None = None
        routing_template = ""
        for template, target_name in TEMPLATE_FILES:
            target = root / target_name
            data = read_template(template)
            if template == "routing_policy.yaml" and wanted:
                routing_template = data.decode("utf-8")
                data = render_routing_policy(routing_template, wanted).encode("utf-8")
            try:
                if write_private_new(target, data):
                    result.created_files.append(str(target))
                    if template == "routing_policy.yaml" and wanted:
                        routing_target = target
                else:
                    result.skipped_files.append(str(target))
            except OSError as exc:
                all_ok = False
                result.hints.append(f"{target} could not be written: {exc.strerror or exc}")
        # Katman, şablon dosyaları BAŞARIYLA yazıldıktan sonra yazılır; böylece yarım kurulum
        # (config/routing yok) providers.local.yaml bırakmaz.
        if wanted and all_ok and routing_target is not None:
            connected = _connect(root, wanted, result)
            if connected != wanted:  # kısmi başarısızlık: politika yalnız bağlananlarla yeniden
                try:
                    routing_target.write_bytes(
                        render_routing_policy(routing_template, connected).encode("utf-8")
                    )
                except OSError as exc:
                    result.hints.append(f"{routing_target} could not be updated: {exc}")
    if connected:
        result.hints.append(
            "connected " + ", ".join(connected) + " (providers.local.yaml); default verifiers: "
            "codex, then antigravity, then claude"
        )
    if running is not None:
        _check_restart(result, root, running)
    return result


_CONNECTABLE = frozenset({"codex_cli", "antigravity_cli"})


def _connect(root: Path, names: list[str], result: BootstrapResult) -> list[str]:
    """Tespit edilen sağlayıcıları katmana yazar; yalnız yazılabilenler döner."""
    done: list[str] = []
    for name in names:
        spec = next(s for s in CLI_SPECS if s.default_name == name)
        try:
            cfg = build_provider_config(ProviderUpsert(name=name, kind="cli", driver=spec.driver))
            save_overlay_provider(overlay_path_for(root / "config.yaml"), name, cfg)
        except Exception as exc:  # katman yazımı kurulumu düşürmez
            result.hints.append(f"{name} could not be connected: {str(exc)[:120]}")
            continue
        done.append(name)
    return done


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
        if sys.platform != "win32" and root.stat().st_uid != os.getuid():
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
