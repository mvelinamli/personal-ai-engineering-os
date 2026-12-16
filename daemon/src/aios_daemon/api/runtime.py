"""Kurulum modu ve süreç içi geçiş (ADR-009 D8): ``AppRuntime`` ASGI kabuğu.

``config.yaml`` yokken daemon çıkmaz: ``DaemonSettings()`` varsayılanlarıyla kısıtlı bir
uygulama açılır — yalnız ``GET /api/health`` (``mode: "setup"``) ve ``/api/system/*`` çalışır;
diğer tüm HTTP uçları ve WebSocket **503 ``setup_required``** döner (Host → Origin → token
koruması aynen geçerli).

``POST /api/system/bootstrap`` başarılı olunca ``AppRuntime.activate()`` aynı süreçte
``load_app_config`` → ``create_app`` ile tam uygulamayı kurar ve ``lifespan``'ını **tek bir
arka plan görevinde** başlatır/kapatır (giriş ve çıkış aynı görevde → iptal kapsamı/yarış yok);
istekler tam uygulamaya devredilir, ``mode`` ``normal`` olur. Token geçişte değişmez
(``create_app(token=…)``). host/port/token_path/aios_home değiştiyse geçiş YAPILMAZ
(``restart_required``); geçiş başarısızsa kurulum modunda kalınır ve sonraki istekler
**503 ``setup_failed``** + sırsız ayrıntı döner. Kapanışta (SIGTERM) tam uygulamanın
lifespan'ı (hub, havuz, depolar, token) düzgün kapatılır.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from aios_daemon.api import routes_system
from aios_daemon.api.app import (
    acquire_instance_lock,
    create_app,
    release_instance_lock,
)
from aios_daemon.api.errors import ApiException, install_error_handlers, mask_paths
from aios_daemon.api.logging_redact import install_log_redaction, register_secret
from aios_daemon.api.security import (
    LocalGuardMiddleware,
    allowed_hosts,
    ensure_loopback,
    generate_token,
    remove_token,
    write_token,
)
from aios_daemon.config.loader import ConfigError, load_app_config
from aios_daemon.contracts.api import ApiError, HealthResponse
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import BootstrapResult
from aios_daemon.osutil.fsperm import ensure_private_dir
from aios_daemon.system.bootstrap import restart_required
from aios_daemon.system.providers import Probe

log = logging.getLogger(__name__)

FullAppFactory = Callable[[DaemonSettings, str], FastAPI]
_DETAIL_MAX = 300
_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]


class SetupTransitionError(Exception):
    """Kurulum modundan tam uygulamaya geçilemedi (ayrıntı sırsız, kırpılmış)."""


def _detail(exc: BaseException) -> str:
    text = mask_paths(str(exc) or type(exc).__name__)
    return f"{type(exc).__name__}: {text}"[:_DETAIL_MAX]


class AppRuntime:
    """Tek ASGI girişi: kurulum uygulaması + (geçişten sonra) tam uygulama."""

    def __init__(
        self,
        *,
        settings: DaemonSettings,
        config_path: Path,
        aios_root: Path | None = None,
        full_app_factory: FullAppFactory | None = None,
        doctor_factory: routes_system.DoctorFactory | None = None,
        probe_factory: Callable[[], Awaitable[Probe]] | None = None,
        autoconnect: bool = False,
    ) -> None:
        ensure_loopback(settings.host)
        self.settings = settings
        self.config_path = config_path.expanduser()
        self.aios_root = (aios_root or self.config_path.parent).expanduser()
        self.token = generate_token()
        self.token_path = Path(settings.token_path).expanduser()
        self.failure: str | None = None  # son geçiş hatası (sırsız); 503 setup_failed gövdesi
        self.full: FastAPI | None = None
        self._factory: FullAppFactory = full_app_factory or self._default_factory
        self._lock = asyncio.Lock()
        self._host_task: asyncio.Task[None] | None = None
        self._stop: asyncio.Event | None = None
        install_log_redaction()
        register_secret(self.token)
        self._probe_factory = probe_factory
        self._autoconnect = autoconnect
        self.setup_app = self._build_setup_app(doctor_factory)

    # --- ASGI -----------------------------------------------------------------------------

    @property
    def mode(self) -> str:
        return "normal" if self.full is not None else "setup"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        target: Any = self.full if self.full is not None else self.setup_app
        await target(scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        await receive()  # lifespan.startup
        try:
            self._startup()
        except BaseException as exc:
            await send({"type": "lifespan.startup.failed", "message": _detail(exc)})
            return
        await send({"type": "lifespan.startup.complete"})
        await receive()  # lifespan.shutdown
        try:
            await self._shutdown()
        except BaseException as exc:
            await send({"type": "lifespan.shutdown.failed", "message": _detail(exc)})
            return
        await send({"type": "lifespan.shutdown.complete"})

    def _startup(self) -> None:
        # Token kurulum modunda da üretilir (UI bağlanabilsin); ~/.aios 0700.
        warning = ensure_private_dir(self.token_path.parent)
        if warning is not None:
            log.warning("kurulum modu: %s", warning)
        # Tek örnek: çalışan bir daemon varsa token'ını EZMEYİZ. Kilit yalnız sınanır ve hemen
        # bırakılır (tam uygulama geçişte kendi lifespan'ında alır); DaemonAlreadyRunning →
        # lifespan.startup.failed (uvicorn çıkışı; __main__ ayrıca erkenden 3 ile reddeder).
        release_instance_lock(acquire_instance_lock(Path(self.settings.aios_home).expanduser()))
        write_token(self.token_path, self.token)

    async def _shutdown(self) -> None:
        try:
            await self._stop_full()
        finally:
            remove_token(self.token_path, self.token)  # tam uygulama sildiyse sessizce no-op

    # --- kurulum uygulaması ---------------------------------------------------------------

    def _build_setup_app(self, doctor_factory: routes_system.DoctorFactory | None) -> FastAPI:
        app = FastAPI(title="aios-daemon (setup)", docs_url=None, redoc_url=None)
        install_error_handlers(app)
        app.add_middleware(
            LocalGuardMiddleware,
            token=self.token,
            hosts=allowed_hosts(self.settings.host, self.settings.port),
            origins=self.settings.allowed_origins,
        )
        # Sıra tam uygulamayla (app.py) birebir aynı: Starlette'te SON eklenen EN DIŞTADIR.
        # CORS dışta olmalı: ön uçuş (OPTIONS) Authorization taşımaz; LocalGuard'a girmeden
        # CORS'ta cevaplanır, guard/503 hata yanıtlarına da CORS başlıkları eklenir.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(self.settings.allowed_origins),
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
            allow_credentials=False,
        )

        @app.get("/api/health")
        async def health() -> HealthResponse:  # pyright: ignore[reportUnusedFunction]
            return HealthResponse(mode="setup")

        app.state.system = routes_system.SystemContext(
            settings=self.settings,
            aios_root=self.aios_root,
            doctor=doctor_factory or routes_system.default_doctor(self.settings, lambda: "setup"),
            mode=lambda: "setup",
            after_bootstrap=self._after_bootstrap,
            autoconnect=self._autoconnect,
            config_path=self.config_path,
            probe=self._probe_factory or routes_system.default_probe(),
            restart_on_change=False,  # kurulum modu: katman geçişte (activate) okunur
        )
        app.include_router(routes_system.router)

        def refusal() -> ApiException:
            if self.failure is not None:
                return ApiException(
                    503, "setup_failed", f"could not leave setup mode: {self.failure}"
                )
            return ApiException(
                503, "setup_required", "setup required: call POST /api/system/bootstrap"
            )

        @app.api_route("/{full_path:path}", methods=_ALL_METHODS)
        async def closed(request: Request, full_path: str) -> None:  # pyright: ignore[reportUnusedFunction]
            del request, full_path
            raise refusal()

        @app.websocket("/{full_path:path}")
        async def closed_ws(ws: WebSocket, full_path: str) -> None:  # pyright: ignore[reportUnusedFunction]
            del full_path
            exc = refusal()
            body = ApiError(code=exc.code, message=exc.message).model_dump()
            try:
                await ws.send_denial_response(JSONResponse(body, status_code=503))
            except RuntimeError:  # sunucu denial uzantısını desteklemiyor → kapatma
                await ws.close(code=1013, reason=exc.code)

        return app

    # --- geçiş ----------------------------------------------------------------------------

    def _default_factory(self, settings: DaemonSettings, token: str) -> FastAPI:
        return create_app(
            settings, config_path=self.config_path, token=token, probe_factory=self._probe_factory
        )

    async def _after_bootstrap(self, result: BootstrapResult) -> BootstrapResult:
        """Bootstrap sonrası: süreç içi geçişi dener; sonucu (mod/ipuçları) günceller."""
        if result.restart_required:
            result.mode = "setup"
            return result
        try:
            await asyncio.shield(asyncio.ensure_future(self.activate()))
        except SetupTransitionError as exc:
            result.mode = "setup"
            result.hints.append(f"could not leave setup mode: {exc}")
            return result
        result.mode = "normal"
        return result

    async def activate(self) -> None:
        """Tam uygulamayı kurar ve lifespan'ını başlatır. Zaten etkinse no-op.

        Başarısızlıkta ``SetupTransitionError`` (ayrıntı ``self.failure``'a da yazılır); kurulum
        modunda kalınır ve yeniden denenebilir.
        """
        async with self._lock:
            if self.full is not None:
                return
            try:
                await self._activate_locked()
            except SetupTransitionError as exc:
                self.failure = str(exc)
                raise
            except Exception as exc:
                self.failure = _detail(exc)
                log.exception("transition from setup mode to full app failed")
                raise SetupTransitionError(self.failure) from exc
            self.failure = None

    async def _activate_locked(self) -> None:
        try:
            loaded = load_app_config(self.config_path).daemon
        except ConfigError as exc:
            raise SetupTransitionError(_detail(exc)) from exc
        if restart_required(self.settings, loaded):
            raise SetupTransitionError("host/port/token_path/aios_home changed; restart the daemon")
        app = self._factory(loaded, self.token)
        loop = asyncio.get_running_loop()
        started: asyncio.Future[None] = loop.create_future()
        stop = asyncio.Event()
        task = asyncio.create_task(self._host(app, started, stop), name="aios-full-app")
        try:
            await started
        except BaseException:
            stop.set()
            with contextlib.suppress(BaseException):
                await task
            raise
        self.full, self._host_task, self._stop = app, task, stop

    @staticmethod
    async def _host(app: FastAPI, started: "asyncio.Future[None]", stop: asyncio.Event) -> None:
        """Tam uygulamanın lifespan'ını başlatır, durdurulana dek açık tutar, kapatır."""
        try:
            async with app.router.lifespan_context(app):
                if not started.done():
                    started.set_result(None)
                await stop.wait()
        except BaseException as exc:
            if not started.done():
                started.set_exception(
                    exc if isinstance(exc, Exception) else RuntimeError(repr(exc))
                )
                return
            log.exception("error during full app shutdown")
            if not isinstance(exc, Exception):
                raise

    async def _stop_full(self) -> None:
        async with self._lock:
            task, stop = self._host_task, self._stop
            self._host_task = self._stop = None
            if task is None or stop is None:
                return
            stop.set()
            await task
