"""FastAPI uygulaması: lifespan (tek örnek kilidi → yapılandırma → havuz → depolar → reconcile →
token) + güvenlik. Günlükte token maskeleme: `api/logging_redact.py`.

Katman: api/ en üsttedir; core/ ve altı api'yi import etmez.
"""

import contextlib
import fcntl
import os
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from aios_daemon.api import projects, routes_lab, routes_runs, ws, ws_events
from aios_daemon.api.deps import DaemonState
from aios_daemon.api.errors import install_error_handlers
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.api.logging_redact import install_log_redaction, register_secret
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.api.security import (
    LocalGuardMiddleware,
    allowed_hosts,
    ensure_loopback,
    generate_token,
    remove_token,
    write_token,
)
from aios_daemon.config.env_resolver import resolve_login_env
from aios_daemon.config.loader import load_app_config, load_routing_policy, validate_cross
from aios_daemon.contracts.api import HealthResponse
from aios_daemon.contracts.config import AppConfig, DaemonSettings
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.drivers.registry import build_pool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore

PoolFactory = Callable[[AppConfig, Mapping[str, str]], ProviderPool]
EnvFactory = Callable[[], Awaitable[dict[str, str]]]

DEFAULT_CONFIG_PATH = Path("~/.aios/config.yaml")
DEFAULT_AIOS_HOME = Path("~/.aios")
LOCK_NAME = "daemon.lock"

# --- tek örnek kilidi ---------------------------------------------------------------------------


class DaemonAlreadyRunning(RuntimeError):
    """Aynı aios_home için başka bir daemon zaten çalışıyor."""


def acquire_instance_lock(aios_home: Path) -> int:
    """`<aios_home>/daemon.lock` üzerinde `flock(LOCK_EX|LOCK_NB)`; açık fd'yi döner.

    Alınamazsa `DaemonAlreadyRunning`. Kilit fd kapanınca (süreç ölse bile) çekirdekçe bırakılır;
    dosya silinmez (silmek iki örneğin farklı inode'ları kilitlemesine yol açar).
    """
    home = aios_home.expanduser()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        os.chmod(home, 0o700)  # umask'tan ve eski kurulumlardan bağımsız
    path = home / LOCK_NAME
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = ""
        with contextlib.suppress(OSError):
            holder = os.pread(fd, 32, 0).decode(errors="ignore").strip()
        os.close(fd)
        pid = f" (pid {holder})" if holder else ""
        raise DaemonAlreadyRunning(
            f"aios-daemon zaten çalışıyor{pid}: {path} kilitli. "
            "İkinci örnek açılmadı; koşulara ve token dosyasına dokunulmadı."
        ) from None
    except BaseException:
        os.close(fd)
        raise
    with contextlib.suppress(OSError):
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
    return fd


def release_instance_lock(fd: int) -> None:
    with contextlib.suppress(OSError):
        fcntl.flock(fd, fcntl.LOCK_UN)
    with contextlib.suppress(OSError):
        os.close(fd)


def _default_pool(app_cfg: AppConfig, env: Mapping[str, str]) -> ProviderPool:
    return build_pool(app_cfg, env=env)


def create_app(
    settings: DaemonSettings,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    pool_factory: PoolFactory | None = None,
    env_factory: EnvFactory | None = None,
    aios_home: Path | None = None,
    home: Path | None = None,
) -> FastAPI:
    """Daemon uygulaması. Loopback olmayan host ya da joker origin → `ValueError` (açılış reddi).

    Lifespan: tek örnek kilidi (`<aios_home>/daemon.lock`; alınamazsa `DaemonAlreadyRunning`,
    runs.db ve token'a dokunulmaz) → load_app_config → load_routing_policy → validate_cross
    (hata → açılış reddi) → login env → pool → RunStore/LabStore → yarım koşuları kes + proje
    başına worktree GC → token yaz.
    Kapanış: hub.shutdown (koşular durum değiştirmeden kesilir) → token sil → depoları kapat →
    kilidi bırak.
    `pool_factory`/`env_factory` testlerde MockAdapter havuzu ve sabit env için enjekte edilir.
    """
    ensure_loopback(settings.host)
    bad = [o for o in settings.allowed_origins if o in ("*", "null") or not o.strip()]
    if bad:
        raise ValueError(f"izinli origin listesinde joker/boş değer olamaz: {bad}")
    aios_home = (aios_home or Path(settings.aios_home)).expanduser()
    make_pool = pool_factory or _default_pool
    get_env = env_factory or resolve_login_env
    token = generate_token()
    token_path = Path(settings.token_path).expanduser()
    install_log_redaction()
    register_secret(token)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        # EN BAŞTA: ikinci örnek reconcile ile birincinin koşularını kesmesin, token'ı ezmesin.
        lock_fd = acquire_instance_lock(aios_home)
        try:
            async with _serve(app):
                yield
        finally:
            release_instance_lock(lock_fd)

    @asynccontextmanager
    async def _serve(app: FastAPI) -> AsyncGenerator[None]:
        app_cfg = load_app_config(config_path.expanduser())
        policy = load_routing_policy(Path(settings.routing_policy_path).expanduser())
        validate_cross(app_cfg, policy, raise_on_error=True)
        pool = make_pool(app_cfg, await get_env())
        run_store = RunStore(Path(settings.runs_db_path))
        lab_store = LabStore(Path(settings.lab_db_path))
        hub = OrchestratorHub(
            pool=pool,
            policy=policy,
            run_store=run_store,
            lab_store=lab_store,
            worktree_root=Path(settings.worktree_root),
        )
        try:
            registry = ProjectRegistry(
                run_store,
                forbidden_roots=[
                    DEFAULT_AIOS_HOME,
                    Path(settings.aios_home),
                    aios_home,
                    Path(settings.worktree_root),
                    Path(settings.runs_db_path),
                    Path(settings.lab_db_path),
                    token_path,
                    Path(settings.routing_policy_path),
                    config_path,
                ],
                home=home,
            )
            await hub.reconcile_all()
            write_token(token_path, token)
            app.state.aios = DaemonState(
                settings=settings,
                token=token,
                app_config=app_cfg,
                policy=policy,
                run_store=run_store,
                lab_store=lab_store,
                projects=registry,
                hub=hub,
            )
            yield
        finally:
            app.state.aios = None
            await hub.shutdown()
            remove_token(token_path, token)
            run_store.close()
            lab_store.close()

    app = FastAPI(title="aios-daemon", lifespan=lifespan, docs_url=None, redoc_url=None)
    install_error_handlers(app)
    # Starlette: son eklenen en dışta. CORS dışta → ön uçuşu cevaplar,
    # hata yanıtlarına da başlık ekler.
    app.add_middleware(
        LocalGuardMiddleware,
        token=token,
        hosts=allowed_hosts(settings.host, settings.port),
        origins=settings.allowed_origins,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    @app.get("/api/health")
    async def health() -> HealthResponse:  # pyright: ignore[reportUnusedFunction]
        return HealthResponse()

    app.include_router(projects.router)
    app.include_router(routes_runs.router)
    app.include_router(routes_lab.router)
    app.include_router(ws.router)
    app.include_router(ws_events.router)
    return app
