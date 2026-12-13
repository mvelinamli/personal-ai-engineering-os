"""`python -m aios_daemon.api [--config ~/.aios/config.yaml]` — daemon'u loopback'te başlatır."""

import argparse
import sys
from pathlib import Path

import uvicorn

from aios_daemon.api.app import (
    DEFAULT_CONFIG_PATH,
    DaemonAlreadyRunning,
    acquire_instance_lock,
    create_app,
    release_instance_lock,
    uvicorn_log_config,
)
from aios_daemon.api.security import InsecureBindError, ensure_loopback
from aios_daemon.config.loader import ConfigError, load_app_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aios-daemon")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    args = parser.parse_args(argv)
    config_path: Path = args.config.expanduser()
    try:
        settings = load_app_config(config_path).daemon
        bind = ensure_loopback(settings.host)
        # Erken, okunur ret: asıl kilit lifespan'ın başında alınır (yarışta yine reddedilir).
        release_instance_lock(acquire_instance_lock(Path(settings.aios_home)))
        app = create_app(settings, config_path=config_path)
    except (ConfigError, InsecureBindError, DaemonAlreadyRunning, ValueError) as exc:
        print(f"aios-daemon açılamadı: {exc}", file=sys.stderr)
        return 2
    # access_log kapalı (gürültü); asıl koruma: uvicorn.error/access günlükçülerindeki
    # TokenRedactFilter WS el sıkışma satırındaki ?token= değerini maskeler.
    uvicorn.run(
        app,
        host=bind,
        port=settings.port,
        access_log=False,
        log_level="info",
        log_config=uvicorn_log_config(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
