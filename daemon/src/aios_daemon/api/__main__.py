"""`python -m aios_daemon.api [--config ~/.aios/config.yaml]` — daemon'u loopback'te başlatır.

`config.yaml` YOKSA daemon çıkmaz: kurulum modunda (`DaemonSettings()` varsayılanları) açılır
(ADR-009 D8; `api/runtime.py`). Var ama bozuk config → eskisi gibi çıkış 2.

Çıkış kodları (ADR-003 §5): 0 normal kapanış; 2 yapılandırma / bağlama / açılış hatası;
3 aynı `aios_home` için daemon zaten çalışıyor (masaüstü kabuğu bu durumda health'i yeniden
dener ve mevcut daemon'a `external` olarak bağlanır).
"""

import argparse
import sys
from pathlib import Path
from typing import Any

import uvicorn

from aios_daemon.api.app import (
    DEFAULT_CONFIG_PATH,
    DaemonAlreadyRunning,
    acquire_instance_lock,
    create_app,
    release_instance_lock,
)
from aios_daemon.api.logging_redact import uvicorn_log_config
from aios_daemon.api.runtime import AppRuntime
from aios_daemon.api.security import InsecureBindError, ensure_loopback
from aios_daemon.config.loader import ConfigError, load_app_config
from aios_daemon.contracts.config import DaemonSettings

EXIT_STARTUP_ERROR = 2
EXIT_ALREADY_RUNNING = 3
# uvicorn.run açılış hatasında (ör. lifespan istisnası) `sys.exit(3)` çağırır.
_UVICORN_STARTUP_FAILURE = 3


def _already_running(aios_home: Path) -> DaemonAlreadyRunning | None:
    try:
        release_instance_lock(acquire_instance_lock(aios_home))
    except DaemonAlreadyRunning as exc:
        return exc
    except OSError:
        return None
    return None


def _report_already_running(exc: DaemonAlreadyRunning) -> int:
    # Tek satır: kilit yolu + (varsa) sahibin pid'i. Token ya da token yolu içermez.
    print(str(exc), file=sys.stderr)
    return EXIT_ALREADY_RUNNING


def _run_uvicorn(app: Any, bind: str, port: int) -> None:
    # access_log kapalı (gürültü); asıl koruma: uvicorn.error/access günlükçülerindeki ve
    # işleyicilerdeki TokenRedactFilter WS el sıkışma satırındaki ?token= değerini maskeler.
    uvicorn.run(
        app,
        host=bind,
        port=port,
        access_log=False,
        log_level="info",
        log_config=uvicorn_log_config(),
    )


def _setup_mode(config_path: Path) -> int:
    """config.yaml yok: kısıtlı kurulum modu (süreç içi geçiş `AppRuntime`'da). Kilit TUTULMAZ
    (yalnız sınanır: çalışan daemon varsa çıkış 3); tam uygulama geçişte kendi lifespan'ında
    alır (başarısızlık → 503 setup_failed)."""
    try:
        settings = DaemonSettings()
        bind = ensure_loopback(settings.host)
        # Erken, okunur ret: çalışan daemon'un token'ı ezilmesin (runtime._startup de sınar).
        if (running := _already_running(Path(settings.aios_home).expanduser())) is not None:
            return _report_already_running(running)
        runtime = AppRuntime(settings=settings, config_path=config_path, autoconnect=True)
    except (InsecureBindError, ValueError) as exc:
        print(f"aios-daemon failed to start: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    print(
        f"aios-daemon: {config_path} missing; starting in setup mode "
        "(POST /api/system/bootstrap or `aios bootstrap`)",
        file=sys.stderr,
    )
    try:
        _run_uvicorn(runtime, bind, settings.port)
    except SystemExit as exc:
        if exc.code != _UVICORN_STARTUP_FAILURE:
            raise
        return EXIT_STARTUP_ERROR
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aios-daemon")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    args = parser.parse_args(argv)
    config_path: Path = args.config.expanduser()
    if not config_path.exists() and not config_path.is_symlink():
        return _setup_mode(config_path)
    try:
        settings = load_app_config(config_path).daemon
        bind = ensure_loopback(settings.host)
        aios_home = Path(settings.aios_home).expanduser()
        # Erken, okunur ret: asıl kilit lifespan'ın başında alınır (yarışta yine reddedilir).
        release_instance_lock(acquire_instance_lock(aios_home))
        app = create_app(settings, config_path=config_path)
    except DaemonAlreadyRunning as exc:
        return _report_already_running(exc)
    except (ConfigError, InsecureBindError, ValueError) as exc:
        print(f"aios-daemon failed to start: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    try:
        _run_uvicorn(app, bind, settings.port)
    except SystemExit as exc:
        if exc.code != _UVICORN_STARTUP_FAILURE:
            raise
        # Yarış: erken kontrolü geçtik ama lifespan kilidi alamadı → 3. Diğer açılış hataları
        # (yapılandırma, port meşgul…) 3 ile karışmasın → 2. Kilit hâlâ tutuluyorsa sebep odur.
        if (running := _already_running(aios_home)) is not None:
            return _report_already_running(running)
        return EXIT_STARTUP_ERROR
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
