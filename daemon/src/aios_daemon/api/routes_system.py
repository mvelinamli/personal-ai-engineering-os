"""Sistem uçları (ADR-009 D9): ``GET /api/system/doctor``, ``POST /api/system/bootstrap``,
``POST /api/projects/init``.

Hepsi token/Origin/Host korumalıdır (``PUBLIC_PATHS``'e girmez). ``/api/system/*`` kurulum
modunda da açıktır; ``/api/projects/init`` yalnız normal modda (kayıt için ``ProjectRegistry``
gerekir). Bloklayan işler (``bootstrap``, ``init_project``) ``asyncio.to_thread`` ile çalışır.
Hata gövdeleri ``ApiError`` (yollar dosya adına maskelenir).
"""

import asyncio
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from fastapi import APIRouter, Request

from aios_daemon.api.deps import get_state
from aios_daemon.api.errors import ApiException, mask_paths
from aios_daemon.contracts.api import ProjectCreate
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import (
    BootstrapResult,
    DaemonMode,
    DoctorReport,
    ProjectInitRequest,
    ProjectInitResult,
    SystemHealth,
)
from aios_daemon.system.bootstrap import bootstrap as run_bootstrap
from aios_daemon.system.doctor import run_doctor
from aios_daemon.system.initializer import InitError, init_project
from aios_daemon.system.ports import (
    HttpProbe,
    HttpResponse,
    HttpxProbe,
    ShutilWhich,
    SubprocessRunner,
)

DOCTOR_TIMEOUT_SEC = 20.0
DoctorFactory = Callable[[], Awaitable[DoctorReport]]
# Bootstrap sonrası kancası (kurulum modu: süreç içi tam uygulamaya geçiş, ADR-009 D8).
AfterBootstrap = Callable[[BootstrapResult], Awaitable[BootstrapResult]]

# InitError.code → HTTP durumu (ApiError.code aynen geçer).
INIT_STATUS: dict[str, int] = {
    "invalid_project": 400,
    "not_git_repo": 400,
    "forbidden_path": 403,
    "unsafe_target": 403,
    "init_failed": 500,
}

router = APIRouter(tags=["system"])  # kurulum modunda da açık
init_router = APIRouter(tags=["system"])  # yalnız normal mod (kayıt defteri gerekir)


@dataclass
class SystemContext:
    """Uçların ihtiyaç duyduğu, ``app.state.system``'e konan bağlamalar (kurulum modunda da var)."""

    settings: DaemonSettings  # çalışan daemon ayarları (restart_required karşılaştırması)
    aios_root: Path  # bootstrap'in yazdığı ~/.aios
    doctor: DoctorFactory
    mode: Callable[[], DaemonMode]
    home: Path | None = None  # init için ev dizini (yalnız test; None → ``~``)
    after_bootstrap: AfterBootstrap | None = None


class SelfAwareProbe:
    """Daemon kendi ``/api/health``'ini yoklarken ağa çıkmaz: bu sürecin yanıtını üretir.

    (Aynı olay döngüsünde kendine HTTP isteği zaten kilitlenmez — ``httpx`` asenkrondur — ama
    kendi mod bilgisini bilmek, ağsız/yarışsız ve kurulum modunda doğru ``warn`` verir.)
    """

    def __init__(self, inner: HttpProbe, settings: DaemonSettings, mode: Callable[[], DaemonMode]):
        self._inner = inner
        self._mode = mode
        port = settings.port
        self._own = {
            f"http://{host}:{port}/api/health" for host in ("127.0.0.1", "localhost", "[::1]")
        }

    async def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        if url in self._own:
            return HttpResponse(200, SystemHealth(mode=self._mode()).model_dump_json())
        return await self._inner.get(url, timeout=timeout, headers=headers)


def default_doctor(
    settings: DaemonSettings, mode: Callable[[], DaemonMode], *, home: Path | None = None
) -> DoctorFactory:
    async def run() -> DoctorReport:
        return await run_doctor(
            home=home or Path.home(),
            env=dict(os.environ),
            runner=SubprocessRunner(),
            http=SelfAwareProbe(HttpxProbe(), settings, mode),
            which=ShutilWhich(),
        )

    return run


def get_system(request: Request) -> SystemContext:
    ctx = getattr(request.app.state, "system", None)
    if ctx is None:
        raise ApiException(503, "unavailable", "sistem uçları hazır değil")
    return cast(SystemContext, ctx)


@router.get("/api/system/doctor")
async def system_doctor(request: Request) -> DoctorReport:
    ctx = get_system(request)
    try:
        return await asyncio.wait_for(ctx.doctor(), DOCTOR_TIMEOUT_SEC)
    except TimeoutError:
        raise ApiException(504, "doctor_timeout", "teşhis zaman aşımına uğradı") from None


@router.post("/api/system/bootstrap")
async def system_bootstrap(request: Request) -> BootstrapResult:
    ctx = get_system(request)
    result = await asyncio.to_thread(run_bootstrap, ctx.aios_root, running=ctx.settings)
    if result.blocked:
        hint = result.hints[0] if result.hints else "~/.aios güvenli değil"
        raise ApiException(409, "unsafe_home", mask_paths(hint))
    if ctx.after_bootstrap is not None:
        result = await ctx.after_bootstrap(result)
    return result


@init_router.post("/api/projects/init")
async def projects_init(body: ProjectInitRequest, request: Request) -> ProjectInitResult:
    ctx = get_system(request)
    state = get_state(request)  # normal mod dışında 503
    # Kayıt reddedilecek yola dosya YAZILMASIN: doğrulama (tek resolve) init'ten ÖNCE.
    # git deposu şartı yalnız init_git_if_missing=False iken önceden aranır (aksi hâlde init
    # git'i kendisi kurar); yol/yasak denetimi her durumda.
    try:
        path = state.projects.validate_location(body.project_path)
        # init_git_if_missing=True: yalnız git İÇİNDE OLMAYAN dizinde git init yapılır; mevcut bir
        # deponun alt dizini (kök değil) dosya yazılmadan reddedilir (initializer `not_git_repo`).
        if not body.init_git_if_missing:
            await state.projects.require_git_root(path)
    except ApiException as exc:  # init'in belgelenmiş durum kodlarıyla (400/403) tutarlı kal
        raise ApiException(
            INIT_STATUS.get(exc.code, exc.status), exc.code, mask_paths(exc.message)
        ) from None
    body = body.model_copy(update={"project_path": str(path)})
    try:
        result = await asyncio.to_thread(init_project, body, home=ctx.home, aios_home=ctx.aios_root)
    except InitError as exc:
        raise ApiException(
            INIT_STATUS.get(exc.code, 500), exc.code, mask_paths(exc.message)
        ) from None
    try:
        await state.projects.add(ProjectCreate(path=str(path), name=result.project_name))
        result.registered = True
    except ApiException as exc:
        if exc.code == "project_exists":
            result.registered = True  # zaten kayıtlı: hata değil
        else:
            result.hints.append(f"proje kaydedilemedi ({exc.code}): {mask_paths(exc.message)}")
    return result
