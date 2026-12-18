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
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request

from aios_daemon.api.deps import get_state
from aios_daemon.api.errors import ApiException, mask_paths
from aios_daemon.config.loader import ConfigError, load_app_config
from aios_daemon.config.overlay import load_overlay, overlay_path_for
from aios_daemon.contracts.api import ProjectCreate
from aios_daemon.contracts.config import DaemonSettings, ProviderConfig
from aios_daemon.contracts.system import (
    BootstrapResult,
    DaemonMode,
    DoctorReport,
    ProjectInitRequest,
    ProjectInitResult,
    ProviderCheck,
    ProviderDetection,
    ProviderList,
    ProviderMutation,
    ProviderSource,
    ProviderUpsert,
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
from aios_daemon.system.providers import (
    Probe,
    ProviderConfigError,
    build_provider_config,
    check_provider,
    detect_default_providers,
    detect_providers,
    detected_binary_paths,
    expand_models,
    make_probe,
    overlay_digest,
    remove_overlay_provider,
    routing_snippet,
    save_overlay_provider,
    to_view,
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
    # True → bootstrap makinedeki codex/agy'yi bulup katmana yazar ve varsayılan doğrulayıcı
    # zincirini onlarla üretir (yalnız üretimde AppRuntime açar; testler gerçek makineye bakmaz).
    autoconnect: bool = False
    # Sağlayıcı bağlama (ADR-011): ``config.yaml`` yolu (katman yanında), probe fabrikası ve
    # "çalışan daemon katmanı yükledi mi" bilgisi. Kurulum modunda yeniden başlatma gerekmez.
    config_path: Path | None = None
    probe: Callable[[], Awaitable[Probe]] | None = None
    loaded_overlay_digest: str = ""  # açılışta yüklenen katmanın özeti (``overlay_digest``)
    restart_on_change: bool = True  # normal modda katman değişikliği yeniden başlatma ister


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


def default_probe(*, home: Path | None = None) -> Callable[[], Awaitable[Probe]]:
    async def make() -> Probe:
        return await make_probe(
            home=home or Path.home(),
            env=dict(os.environ),
            runner=SubprocessRunner(),
            http=HttpxProbe(),
            which=ShutilWhich(),
        )

    return make


def get_system(request: Request) -> SystemContext:
    ctx = getattr(request.app.state, "system", None)
    if ctx is None:
        raise ApiException(503, "unavailable", "system endpoints not ready")
    return cast(SystemContext, ctx)


@router.get("/api/system/doctor")
async def system_doctor(request: Request) -> DoctorReport:
    ctx = get_system(request)
    try:
        return await asyncio.wait_for(ctx.doctor(), DOCTOR_TIMEOUT_SEC)
    except TimeoutError:
        raise ApiException(504, "doctor_timeout", "diagnosis timed out") from None


@router.post("/api/system/bootstrap")
async def system_bootstrap(request: Request) -> BootstrapResult:
    ctx = get_system(request)
    found: list[str] = []
    if ctx.autoconnect:
        try:
            found = await asyncio.wait_for(
                detect_default_providers(await _probe(ctx)), PROVIDER_DETECT_TIMEOUT_SEC
            )
        except Exception:  # tespit kurulumu engellemez: yalnız Claude şablonu
            found = []
    result = await asyncio.to_thread(
        lambda: run_bootstrap(ctx.aios_root, running=ctx.settings, providers=found)
    )
    if result.blocked:
        hint = result.hints[0] if result.hints else "~/.aios is not safe"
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


# --- sağlayıcı bağlama (ADR-011 D4) --------------------------------------------------------------

PROVIDER_DETECT_TIMEOUT_SEC = 30.0
PROVIDER_CHECK_TIMEOUT_SEC = 30.0
_MAX_SCAN_URLS = 5


@dataclass
class _Merged:
    configs: dict[str, ProviderConfig]  # config.yaml + katman (config.yaml kazanır)
    sources: dict[str, ProviderSource]
    overlay_errors: list[str]
    overlay_path: Path


def _merged(ctx: SystemContext) -> _Merged:
    cfg_path = (ctx.config_path or ctx.aios_root / "config.yaml").expanduser()
    overlay_path = overlay_path_for(cfg_path)
    configs: dict[str, ProviderConfig] = {}
    sources: dict[str, ProviderSource] = {}
    if cfg_path.is_file():
        try:
            app = load_app_config(cfg_path, with_overlay=False)
        except ConfigError as exc:
            raise ApiException(
                409, "config_invalid", mask_paths(str(exc.errors[0] if exc.errors else exc))
            ) from None
        for name, cfg in app.providers.items():
            configs[name], sources[name] = cfg, "config"
    overlay = load_overlay(overlay_path)
    for name, cfg in overlay.providers.items():
        if name not in configs:
            configs[name], sources[name] = cfg, "overlay"
    return _Merged(configs, sources, overlay.errors, overlay_path)


async def _probe(ctx: SystemContext) -> Probe:
    return await (ctx.probe or default_probe(home=ctx.home))()


@router.get("/api/system/providers/detect")
async def providers_detect(
    request: Request, scan_url: Annotated[list[str] | None, Query()] = None
) -> ProviderDetection:
    ctx = get_system(request)
    merged = await asyncio.to_thread(_merged, ctx)
    probe = await _probe(ctx)
    scan = list(scan_url or [])[:_MAX_SCAN_URLS]
    try:
        return await asyncio.wait_for(
            detect_providers(probe, merged.configs, scan), PROVIDER_DETECT_TIMEOUT_SEC
        )
    except TimeoutError:
        raise ApiException(504, "detect_timeout", "provider detection timed out") from None


@router.get("/api/system/providers")
async def providers_list(request: Request) -> ProviderList:
    ctx = get_system(request)
    merged = await asyncio.to_thread(_merged, ctx)
    digest = await asyncio.to_thread(overlay_digest, merged.overlay_path)
    return ProviderList(
        providers=[
            to_view(
                n, merged.configs[n], merged.sources[n], removable=merged.sources[n] == "overlay"
            )
            for n in sorted(merged.configs)
        ],
        overlay_errors=merged.overlay_errors,
        restart_pending=ctx.restart_on_change and digest != ctx.loaded_overlay_digest,
    )


@router.post("/api/system/providers", status_code=201)
async def providers_upsert(body: ProviderUpsert, request: Request) -> ProviderMutation:
    ctx = get_system(request)
    merged = await asyncio.to_thread(_merged, ctx)
    if merged.sources.get(body.name) == "config":
        raise ApiException(
            409, "provider_in_config", "this name is defined in config.yaml; edit that file instead"
        )
    detected: set[str] = set()
    if body.binary and body.binary.startswith("/"):
        detected = await detected_binary_paths(await _probe(ctx))
    try:
        cfg = build_provider_config(expand_models(body), detected)
        previous = merged.configs.get(body.name)
        if body.kind == "local" and previous and previous.driver == cfg.driver:
            # Preserve advanced options. Explicit null resets a setting, omission keeps it.
            changes: dict[str, object] = {"base_url": cfg.base_url, "models": cfg.models}
            if "thinking" in body.model_fields_set:
                changes["thinking"] = cfg.thinking
            if "max_tokens" in body.model_fields_set:
                changes["max_tokens"] = cfg.max_tokens
            cfg = previous.model_copy(update=changes)
        await asyncio.to_thread(save_overlay_provider, merged.overlay_path, body.name, cfg)
    except ProviderConfigError as exc:
        raise ApiException(
            400 if exc.code == "invalid_binary" else 422, exc.code, str(exc)
        ) from None
    except OSError as exc:
        raise ApiException(500, "overlay_write_failed", mask_paths(str(exc))) from None
    return ProviderMutation(
        provider=to_view(body.name, cfg, "overlay", removable=True),
        restart_required=ctx.restart_on_change,
        routing_snippet=routing_snippet(body.name, cfg),
    )


@router.delete("/api/system/providers/{name}")
async def providers_delete(name: str, request: Request) -> ProviderMutation:
    ctx = get_system(request)
    merged = await asyncio.to_thread(_merged, ctx)
    source = merged.sources.get(name)
    if source is None:
        raise ApiException(404, "provider_not_found", f"unknown provider: {name}")
    if source == "config":
        raise ApiException(
            409, "provider_in_config", "defined in config.yaml; remove it from that file"
        )
    try:
        await asyncio.to_thread(remove_overlay_provider, merged.overlay_path, name)
    except OSError as exc:
        raise ApiException(500, "overlay_write_failed", mask_paths(str(exc))) from None
    return ProviderMutation(provider=None, restart_required=ctx.restart_on_change)


@router.post("/api/system/providers/{name}/check")
async def providers_check(name: str, request: Request) -> ProviderCheck:
    ctx = get_system(request)
    merged = await asyncio.to_thread(_merged, ctx)
    cfg = merged.configs.get(name)
    if cfg is None:
        raise ApiException(404, "provider_not_found", f"unknown provider: {name}")
    probe = await _probe(ctx)
    try:
        return await asyncio.wait_for(check_provider(probe, name, cfg), PROVIDER_CHECK_TIMEOUT_SEC)
    except TimeoutError:
        raise ApiException(504, "check_timeout", "connection check timed out") from None
