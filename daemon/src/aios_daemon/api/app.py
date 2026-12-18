"""FastAPI uygulaması: lifespan (tek örnek kilidi → yapılandırma → depolar → havuz + devre durumu
yükleme → reconcile → token) + güvenlik. Günlükte token maskeleme: `api/logging_redact.py`.

Katman: api/ en üsttedir; core/ ve altı api'yi import etmez.
"""

import asyncio
import contextlib
import inspect
import logging
import os
import secrets
import tempfile
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from aios_daemon.api import (
    project_files,
    project_search,
    projects,
    routes_benchmarks,
    routes_fs,
    routes_lab,
    routes_models,
    routes_providers,
    routes_runs,
    routes_sessions,
    routes_system,
    ws,
    ws_events,
    ws_sessions,
)
from aios_daemon.api.binary_cache import BinaryCache
from aios_daemon.api.circuit_writer import QueuedCircuitRecorder
from aios_daemon.api.deps import DaemonState
from aios_daemon.api.errors import install_error_handlers
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.api.logging_redact import install_log_redaction, register_secret
from aios_daemon.api.model_catalog import (
    HttpLocalModelLister,
    LocalModelLister,
    ModelCatalogService,
)
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.api.security import (
    LocalGuardMiddleware,
    allowed_hosts,
    ensure_loopback,
    generate_token,
    remove_token,
    write_token,
)
from aios_daemon.api.session_wiring import (
    HubPolicy,
    HubRunActivity,
    HubRunStarter,
    RegistryLookup,
    RegistryRegistrar,
    RegistryResolver,
    WallClock,
)
from aios_daemon.config.env_resolver import resolve_login_env
from aios_daemon.config.loader import load_app_config, load_routing_policy, validate_cross
from aios_daemon.config.overlay import overlay_path_for
from aios_daemon.context.ast_indexer import default_cache_dir
from aios_daemon.contracts.api import HealthResponse
from aios_daemon.contracts.config import AppConfig, DaemonSettings, RoutingPolicy
from aios_daemon.contracts.lab import PolicyRevision
from aios_daemon.core.orchestrator import CircuitEventRecorder
from aios_daemon.core.shadow_runner import ShadowRunner
from aios_daemon.drivers.circuit import HealthPersistence
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.drivers.registry import HealthCheck, build_health_checks, build_pool
from aios_daemon.lab.policy_manager import PolicyManager
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.osutil import filelock
from aios_daemon.osutil.fsperm import chmod_private, fchmod_private
from aios_daemon.session.drafts import DraftStore
from aios_daemon.session.promoter import Promoter
from aios_daemon.session.service import SessionService
from aios_daemon.session.store import SessionStore
from aios_daemon.system.providers import Probe, overlay_digest

NowFn = Callable[[], datetime]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PoolWiring:
    """Havuz fabrikasına açılışta verilen bağlamalar (ADR-006 D5, D7).

    ``now``: UTC duvar saati (REST ``server_time`` ile aynı kaynak); ``persistence``: devre
    durumunun yazıldığı depo (``RunStore``). Fabrika bunları ``ProviderPool``'a geçirmelidir;
    geçirmeyen (test) fabrikası yalnız kalıcılıksız havuz kurar.
    """

    now: NowFn | None = None
    persistence: HealthPersistence | None = None


PoolFactory = Callable[[AppConfig, Mapping[str, str], PoolWiring], ProviderPool]
EnvFactory = Callable[[], Awaitable[dict[str, str]]]
HealthChecksFactory = Callable[[AppConfig, Mapping[str, str]], Mapping[str, HealthCheck]]

DEFAULT_CONFIG_PATH = Path("~/.aios/config.yaml")
DEFAULT_AIOS_HOME = Path("~/.aios")
LOCK_NAME = "daemon.lock"
SALT_NAME = "lab_salt"  # gölge örnekleme tuzu (ADR-007 D5); kurulum başına sabit, 0600
POLICY_HISTORY_DIR = "policy_history"  # politika yedekleri (ADR-007 D10.4)
CIRCUIT_EVENT_RETENTION = timedelta(days=180)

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
        chmod_private(home, 0o700)  # umask'tan ve eski kurulumlardan bağımsız
    path = home / LOCK_NAME
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        locked = filelock.try_lock(fd)
    except BaseException:
        os.close(fd)
        raise
    if not locked:
        holder = ""
        with contextlib.suppress(OSError):
            holder = filelock.read_at_start(fd).decode(errors="ignore").strip()
        os.close(fd)
        pid = f" (pid {holder})" if holder else ""
        raise DaemonAlreadyRunning(
            f"aios-daemon is already running{pid}: {path} is locked. "
            "Second instance not started; runs and the token file were left untouched."
        ) from None
    with contextlib.suppress(OSError):
        filelock.write_at_start(fd, f"{os.getpid()}\n".encode())
    return fd


def release_instance_lock(fd: int) -> None:
    """Kilidi bırakır; pid yalnız canlı sahibi göstersin diye bırakmadan ÖNCE (kilit hâlâ bizdeyken)
    dosya boşaltılır. Çökmede kalan eski pid kilidi tutmaz: kilit çekirdekçe düşer, sonraki
    `acquire_instance_lock` üzerine yazar; ret yolu pid'i yalnız kilit gerçekten tutuluyken okur."""
    with contextlib.suppress(OSError):
        os.ftruncate(fd, 0)
    with contextlib.suppress(OSError):
        filelock.unlock(fd)
    with contextlib.suppress(OSError):
        os.close(fd)


def load_or_create_salt(path: Path) -> str:
    """Kurulum tuzu: dosya varsa okunur; yoksa `secrets` ile üretilip 0600 geçici dosyaya yazılır,
    fsync edilir ve `os.link` ile ATOMİK olarak hedefe bağlanır (hedef ya yok ya tam dolu; iki
    süreç yarışsa kazananın değeri okunur). Önceki sürümlerden kalan BOŞ dosya geçici dosyanın
    `os.replace`'iyle güvenle yeniden üretilir. Hedef sembolik bağsa reddedilir (`ValueError`)."""
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError(f"{path.name}: salt file must not be a symlink")
    salt = secrets.token_hex(32)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        try:
            fchmod_private(tmp_fd, 0o600)
            f = os.fdopen(tmp_fd, "w", encoding="utf-8")  # fd'nin sahipliği f'ye geçer
        except BaseException:
            os.close(tmp_fd)  # fdopen öncesi hata: tanıtıcı sızmasın
            raise
        with f:
            f.write(salt + "\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
            return salt
        except FileExistsError:
            pass
        existing = _read_salt_nofollow(path)
        if existing:
            return existing
        os.replace(tmp, path)  # boş/yarım kalmış eski dosya: dolu olanla atomik değiştir
        return salt
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _read_salt_nofollow(path: Path) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise ValueError(f"{path.name}: salt file unreadable (may be a symlink)") from exc
    with os.fdopen(fd, "r", encoding="utf-8") as f:
        return f.read().strip()


def _on_applied(
    hub: OrchestratorHub, loop: asyncio.AbstractEventLoop
) -> Callable[[RoutingPolicy, PolicyRevision], None]:
    """Onaylanan politikayı etkinleştirir (K6): yeni koşular alır, süren koşular anlık
    görüntüsünü korur. `PolicyManager` bunu `asyncio.to_thread` iş parçacığından çağırır; hub
    durumu (orkestratör sözlüğü) yalnız olay döngüsünde değişir, bu yüzden uygulama olay
    döngüsüne taşınır (`call_soon_threadsafe`). Geri çağırma, `to_thread` sonucundan ÖNCE
    kuyruğa girdiği için route yanıtı dönmeden etkinleşir. Hata sessiz kalmaz: ERROR günlüğü;
    `GET /policy` `live_revision` alanı disk-canlı ayrışmasını gösterir."""

    def apply_on_loop(policy: RoutingPolicy) -> None:
        try:
            hub.set_policy(policy)
        except Exception:
            log.exception(
                "policy written to file but could not be applied live (revision %s); "
                "restart or re-apply",
                policy.policy_revision,
            )

    def apply(policy: RoutingPolicy, revision: PolicyRevision) -> None:
        del revision
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            apply_on_loop(policy)
            return
        loop.call_soon_threadsafe(apply_on_loop, policy)  # kapalı döngü → RuntimeError (yukarı)

    return apply


def _default_pool(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
    return build_pool(app_cfg, env=env, now=wiring.now, persistence=wiring.persistence)


def _default_health_checks(app_cfg: AppConfig, env: Mapping[str, str]) -> dict[str, HealthCheck]:
    return build_health_checks(app_cfg, env=env)


def _wall_now() -> datetime:
    return datetime.now(UTC)


ShutdownStep = tuple[str, Callable[[], object]]


def _noop() -> None:
    return None


async def run_shutdown_steps(steps: Sequence[ShutdownStep]) -> None:
    """Kapanış adımlarını sırayla ve BİRBİRİNDEN BAĞIMSIZ çalıştırır.

    Bir adımın hatası (iptal dahil) sonrakileri atlatmaz: ``hub.shutdown`` patlasa da token
    silinir, havuz son geçişleri yazar, ``binary_found`` turu iptal edilir ve iki depo kapanır.
    Hatalar günlüğe yazılır; tüm adımlardan sonra ilk hata yükselir, diğerleri ona not olur.
    Adım senkron ya da ``Awaitable`` dönen bir çağrılabilir olabilir.
    """
    first: BaseException | None = None
    for name, step in steps:
        try:
            res = step()
            if inspect.isawaitable(res):
                await res
        except BaseException as exc:
            log.error("shutdown step failed (%s): %s: %s", name, type(exc).__name__, exc)
            if first is None:
                first = exc
            else:
                first.add_note(f"shutdown step also failed ({name}): {type(exc).__name__}: {exc}")
    if first is not None:
        raise first


def create_app(
    settings: DaemonSettings,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    pool_factory: PoolFactory | None = None,
    env_factory: EnvFactory | None = None,
    health_checks_factory: HealthChecksFactory | None = None,
    now: NowFn | None = None,
    aios_home: Path | None = None,
    home: Path | None = None,
    token: str | None = None,
    doctor_factory: routes_system.DoctorFactory | None = None,
    probe_factory: Callable[[], Awaitable[Probe]] | None = None,
    model_lister: LocalModelLister | None = None,
) -> FastAPI:
    """Daemon uygulaması. Loopback olmayan host ya da joker origin → `ValueError` (açılış reddi).

    Lifespan: tek örnek kilidi (`<aios_home>/daemon.lock`; alınamazsa `DaemonAlreadyRunning`,
    runs.db ve token'a dokunulmaz) → load_app_config → load_routing_policy → validate_cross
    (hata → açılış reddi) → login env → RunStore/LabStore → pool (`persistence=RunStore`) →
    `pool.load_health(store.load_provider_health())` → `await pool.flush()` (yükleme dönüşümleri,
    ör. open → half_open, ADR-006 D7) → `binary_found` ilk turu arka planda → yarım koşuları kes +
    proje başına worktree GC → token yaz.
    Oturumlar (ADR-008): `SessionStore` + `SessionService` hub/kayıttan sonra kurulur
    (`startup()`: yarım turlar interrupted); kapanışta `sessions.shutdown` ilk adımdır.
    Kapanış (her adım ayrı denenir, ilk hata en sonda yükselir): hub.shutdown (koşular durum
    değiştirmeden kesilir) → `pool.flush()` (son geçişler) →
    `binary_found` turu iptal → token sil → depoları kapat → kilidi bırak.
    `token`: verilirse (kurulum modundan süreç içi geçiş, ADR-009 D8) yeni üretilmez; UI'ın
    okuduğu token geçişte değişmez. `doctor_factory`: `GET /api/system/doctor` (testte sahte).
    `pool_factory`/`env_factory`/`health_checks_factory`/`now` testlerde MockAdapter havuzu, sabit
    env, sahte `--version` denetimi ve sahte duvar saati için enjekte edilir. `model_lister`:
    yerel (`local_http`) sunucuların `/models` listesi (ADR-012 D1; testte sahte, ağ yok).
    """
    ensure_loopback(settings.host)
    bad = [o for o in settings.allowed_origins if o in ("*", "null") or not o.strip()]
    if bad:
        raise ValueError(f"allowed origin list must not contain wildcard/empty values: {bad}")
    aios_home = (aios_home or Path(settings.aios_home)).expanduser()
    make_pool = pool_factory or _default_pool
    get_env = env_factory or resolve_login_env
    make_checks = health_checks_factory or _default_health_checks
    now_fn: NowFn = now or _wall_now
    token = token or generate_token()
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
        env = await get_env()
        run_store = RunStore(Path(settings.runs_db_path))
        try:
            lab_store = LabStore(Path(settings.lab_db_path))
        except BaseException:
            run_store.close()
            raise
        try:
            # Havuz depodan SONRA kurulur: devre durumu runs.db'den yüklenir (ADR-006 D7).
            pool = make_pool(app_cfg, env, PoolWiring(now=now_fn, persistence=run_store))
            pool.load_health(run_store.load_provider_health())
            await pool.flush()
            binaries = BinaryCache(make_checks(app_cfg, env))
        except BaseException:
            run_store.close()
            lab_store.close()
            raise
        unsubscribe_circuit: Callable[[], None] = lambda: None  # noqa: E731
        circuit_writer: QueuedCircuitRecorder | None = None
        try:
            # Devre geçmişi (lab.db circuit_events; "son 6 saatte quota" kuralı bunu okur, D3.5):
            # havuz küresel olay aboneliği → CircuitEventRecorder; durum runs.db'den tohumlanır.
            # Yazım olay döngüsünü bloklamaz: tek arka plan iş parçacığı kuyruğu boşaltır.
            lab_store.prune_circuit_events(now_fn() - CIRCUIT_EVENT_RETENTION)
            circuit_writer = QueuedCircuitRecorder(
                CircuitEventRecorder(
                    lab_store, now=now_fn, initial=run_store.load_provider_health()
                ),
                lab_store,
            )
            unsubscribe_circuit = pool.subscribe(circuit_writer)
            salt = load_or_create_salt(aios_home / SALT_NAME)
            # `policy=` canlı politikadır: onaylı değişiklikten sonra (hub.set_policy) güncel kalır.
            shadow = ShadowRunner(pool, lab_store, policy=lambda: hub.policy, salt=salt)
            hub = OrchestratorHub(
                pool=pool,
                policy=policy,
                run_store=run_store,
                lab_store=lab_store,
                worktree_root=Path(settings.worktree_root),
                context_cache_dir=default_cache_dir(str(aios_home)),
                shadow=shadow,
            )
            policy_manager = PolicyManager(
                policy_path=Path(settings.routing_policy_path).expanduser(),
                history_dir=aios_home / POLICY_HISTORY_DIR,
                run_store=run_store,
                app_config=app_cfg,
                load_report=lab_store.load_advisor_report,
                on_applied=_on_applied(hub, asyncio.get_running_loop()),
                now=now_fn,
            )
        except BaseException:
            # Her temizlik adımı bağımsızdır: biri patlasa da diğerleri koşar, depolar kapanır
            # ve sonda ORİJİNAL başlangıç hatası yeniden fırlatılır (maskelenmez).
            try:
                unsubscribe_circuit()
            except Exception:
                log.exception("startup cleanup: could not remove circuit subscription")
            if circuit_writer is not None:
                try:
                    await circuit_writer.aclose()
                except Exception:
                    log.exception("startup cleanup: could not close circuit writer")
            try:
                run_store.close()
            except Exception:
                log.exception("startup cleanup: could not close run_store")
            try:
                lab_store.close()
            except Exception:
                log.exception("startup cleanup: could not close lab_store")
            raise
        session_store: SessionStore | None = None
        sessions: SessionService | None = None
        try:
            binaries.start()
            forbidden_roots = [
                DEFAULT_AIOS_HOME,
                Path(settings.aios_home),
                aios_home,
                Path(settings.worktree_root),
                Path(settings.runs_db_path),
                Path(settings.lab_db_path),
                token_path,
                Path(settings.routing_policy_path),
                config_path,
                Path(settings.drafts_dir),
                Path(settings.sessions_db_path),
            ]
            registry = ProjectRegistry(run_store, forbidden_roots=forbidden_roots, home=home)
            # Oturumlar (ADR-008): portların gerçekleri burada bağlanır (session/ ile core/ kardeş).
            session_store = SessionStore(Path(settings.sessions_db_path))
            clock = WallClock(now_fn)
            # Model kataloğu (ADR-012 D1): oturum doğrulaması keşfedilen yerel modelleri bundan
            # öğrenir (``ModelDiscovery`` portu); varsayılan model oturum servisinden gelir.
            models = ModelCatalogService(
                providers=app_cfg.providers,
                pool=pool,
                lister=model_lister or HttpLocalModelLister(),
                now=now_fn,
                default_model=lambda: sessions.default_chat_model() if sessions else ("", ""),
            )
            sessions = SessionService(
                session_store,
                pool,
                policy=HubPolicy(hub),
                resolver=RegistryResolver(registry),
                clock=clock,
                drafts=DraftStore(Path(settings.drafts_dir)),
                providers=app_cfg.providers,
                promoter=Promoter(
                    # Promote hedefi ~/.aios (taslak dizini ve oturum DB'si dahil) olamaz (D12/1).
                    forbidden_roots=forbidden_roots,
                    home=(home or Path.home()).expanduser(),
                    run_starter=HubRunStarter(hub),
                    registrar=RegistryRegistrar(registry),
                    clock=clock,
                    lookup=RegistryLookup(registry),
                ),
                context_cache_dir=default_cache_dir(str(aios_home)),
                run_starter=HubRunStarter(hub),  # ADR-012 D4: sohbetten görev
                run_activity=HubRunActivity(hub),  # ADR-013 D6
                discovery=models,
            )
            await sessions.startup()  # yarım kalan 'streaming' turlar → interrupted (D15)
            await hub.reconcile_all()
            shadow.start()  # boşta kuyruk; yeni koşular gelince önalım (ADR-007 D3)
            write_token(token_path, token)
            app.state.aios = DaemonState(
                settings=settings,
                token=token,
                app_config=app_cfg,
                run_store=run_store,
                lab_store=lab_store,
                projects=registry,
                hub=hub,
                binaries=binaries,
                now=now_fn,
                policy_manager=policy_manager,
                sessions=sessions,
                models=models,
            )
            yield
        finally:
            app.state.aios = None
            # Her adım ayrı denenir (``run_shutdown_steps``): biri patlasa da token silinir,
            # son devre geçişleri yazılır ve depolar kapanır; ilk hata en sonda yükselir.
            await run_shutdown_steps(
                [
                    # oturum turları ÖNCE iptal (alt süreç grupları, abonelikler), hub'dan önce
                    ("sessions.shutdown", sessions.shutdown if sessions else _noop),
                    # gölge ÖNCE: çalışan deney iptal + temizlik (ağaç/ref), hub kapanmadan
                    ("shadow.aclose", shadow.aclose),
                    ("hub.shutdown", hub.shutdown),
                    # kesilen çağrıların son devre geçişleri (en iyi çaba); depo kapanmadan önce
                    ("pool.flush", pool.flush),
                    ("circuit_recorder.unsubscribe", unsubscribe_circuit),
                    ("circuit_recorder.drain", circuit_writer.aclose),
                    ("binaries.aclose", binaries.aclose),
                    ("remove_token", lambda: remove_token(token_path, token)),
                    ("run_store.close", run_store.close),
                    ("lab_store.close", lab_store.close),
                    ("session_store.close", session_store.close if session_store else _noop),
                ]
            )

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
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    @app.get("/api/health")
    async def health() -> HealthResponse:  # pyright: ignore[reportUnusedFunction]
        return HealthResponse(mode="normal")

    app.state.system = routes_system.SystemContext(
        settings=settings,
        aios_root=aios_home,
        doctor=doctor_factory
        or routes_system.default_doctor(settings, lambda: "normal", home=home),
        mode=lambda: "normal",
        home=home,
        config_path=config_path.expanduser(),
        probe=probe_factory or routes_system.default_probe(home=home),
        loaded_overlay_digest=overlay_digest(overlay_path_for(config_path)),
    )
    app.include_router(routes_system.router)
    app.include_router(routes_system.init_router)
    app.include_router(projects.router)
    app.include_router(routes_fs.router)
    app.include_router(project_files.router)
    app.include_router(project_search.router)
    app.include_router(routes_runs.router)
    app.include_router(routes_lab.router)
    app.include_router(routes_benchmarks.router)
    app.include_router(routes_providers.router)
    app.include_router(ws.router)
    app.include_router(ws_events.router)
    app.include_router(routes_sessions.router)
    app.include_router(routes_models.router)
    app.include_router(ws_sessions.router)
    return app
