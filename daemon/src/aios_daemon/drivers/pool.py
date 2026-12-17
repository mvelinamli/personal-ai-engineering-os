"""ProviderPool: sağlayıcı başına eşzamanlılık sınırı, kalıcı devre kesici ve yedek zinciri.

Devre geçişleri saf ``drivers/circuit.py``'dedir (ADR-006 D5, D6); havuz bellekte sağlayıcı
başına bir ``ProviderHealth`` tutar (süreç içinde tek doğruluk kaynağı), duvar saatini YALNIZ
enjekte edilen ``now`` çağrılabilirinden okur ve geçişleri isteğe bağlı ``HealthPersistence``
deposuna yazar (D7). ``half_open``'da yalnız **tek** deneme çağrısına izin verilir.

Kanallar (ADR-007 D3.4): ``invoke(..., lane="primary")`` (varsayılan) bugünkü davranıştır.
``lane="shadow"`` gölge deney çağrısıdır: sağlayıcı yuvası ``PrioritySemaphore`` üzerinden düşük
öncelikle alınır (bekleyen birincil varken alınamaz, en çok ``max_concurrency - 1`` yuva), yedek
zinciri kullanılmaz (yalnız zincirin ilk adayı), ve devre ``closed`` değilse (``open`` ya da
``half_open`` — gölge deneme hakkını tüketmez) çağrı yapılmadan atlanır. Gölge çağrısının sonucu
devreye birincil ile aynı şekilde işlenir (kota paylaşılan aboneliktir).

Olay yükü (``task.progress`` köprüsü ve ``subscribe`` aboneleri; OSEvent türü değildir — yalnız
``quota.circuit_opened`` bir OSEvent türüdür ve yükü serbest sözlüktür): bir ``invoke`` sırasında
yayınlanan her olay ``"lane": "primary" | "shadow"`` taşır; çağrı dışı olaylarda (``reset``,
durum sorgusundaki tembel ``tick``, ``flush`` hatası) ``lane`` alanı yoktur. Gölgede yedek zinciri
olmadığından başarısız sonuç ya da yalıtım reddi ``pool.fallback`` değil ``pool.shadow_no_fallback``
olayı üretir (aynı ``reason``). Devre olayları (``pool.circuit_*``, ``quota.circuit_opened``)
ayrıca ``from_state`` (önceki durum) ve ``updated_at`` (geçiş anı, ISO-8601) taşır.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import (
    PROMPT_TOO_LARGE_PREFIX,
    AdapterCapabilities,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    ModelFamily,
)
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.contracts.telemetry import Lane
from aios_daemon.drivers import circuit
from aios_daemon.drivers.base import EventCallback, ProviderAdapter
from aios_daemon.drivers.circuit import HealthPersistence
from aios_daemon.drivers.priority import PRIMARY, SHADOW, Priority, PrioritySemaphore

PoolEvent = dict[str, Any]
PoolEventCallback = Callable[[PoolEvent], None]
NowFn = Callable[[], datetime]

log = logging.getLogger(__name__)

UNAVAILABLE_COOLDOWN_SEC = circuit.UNAVAILABLE_COOLDOWN.total_seconds()
_FALLBACK_KINDS: frozenset[ErrorKind] = frozenset({"quota_limit", "auth_error", "unavailable"})


def _is_prompt_too_large(result: InvokeResult) -> bool:
    return result.error_kind == "crash" and result.error_detail.startswith(PROMPT_TOO_LARGE_PREFIX)


HALF_OPEN_BUSY = "circuit half-open (probe in progress)"
SHADOW_NO_SLOT = "no shadow slot (max_concurrency=1)"
SHADOW_CIRCUIT_PRESSURE = "shadow: circuit pressure"
SHADOW_NO_FALLBACK_EVENT = "pool.shadow_no_fallback"

_LANE_PRIORITY: dict[Lane, Priority] = {"primary": PRIMARY, "shadow": SHADOW}


def _wall_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    open: bool  # state == "open" (half_open deneme çağrısı kabul eder → False)
    permanent: bool
    cooldown_remaining_sec: float
    active: int
    reason: str
    state: str = "closed"
    probe_in_flight: bool = False


class ProviderPool:
    def __init__(
        self,
        adapters: dict[str, ProviderAdapter],
        provider_configs: dict[str, ProviderConfig],
        *,
        now: NowFn | None = None,
        on_event: PoolEventCallback | None = None,
        persistence: HealthPersistence | None = None,
    ) -> None:
        self._adapters = adapters
        self._configs = provider_configs
        self._now_fn = now or _wall_now
        self._on_event = on_event
        self._persistence = persistence
        self._sems = {
            name: PrioritySemaphore(cfg.max_concurrency) for name, cfg in provider_configs.items()
        }
        # Küresel olay aboneleri (ADR-007 D7: ``circuit_events`` beslemesi); ``subscribe``.
        self._subscribers: list[PoolEventCallback] = []
        self._active: dict[str, int] = dict.fromkeys(provider_configs, 0)
        # Yalnız kaydı olan (geçiş yaşamış ya da yüklenmiş) sağlayıcılar; yoksa temiz closed.
        self._health: dict[str, ProviderHealth] = {}
        self._probing: set[str] = set()  # half_open'da deneme çağrısı süren sağlayıcılar
        self._dirty: set[str] = set()  # depoya yazılmayı bekleyen geçişler
        self._persist_lock = asyncio.Lock()
        # Sağlayıcı başına son bildirilen yazma hatası metni: aynı hata her invoke'ta yeniden
        # olay/uyarı üretmesin; başarılı yazma kaydı siler (bir sonraki hata yine bildirilir).
        self._persist_errors: dict[str, str] = {}
        # ADR-012 D2: yerel sunucuda keşfedilen, yapılandırmada takma adı olmayan model kimlikleri
        # (takma ad = kimlik). Yalnız ``openai_compatible_http`` sürücülerine eklenebilir; bellekte.
        self._runtime_models: dict[str, dict[str, str]] = {}

    # --- saat ve olaylar ----------------------------------------------------------------------

    def _now(self) -> datetime:
        t = self._now_fn()
        return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)

    def _emit(
        self, event: PoolEvent, extra: PoolEventCallback | None, lane: Lane | None = None
    ) -> None:
        if lane is not None:
            event = {**event, "lane": lane}
        if self._on_event is not None:
            self._on_event(event)
        for sub in tuple(self._subscribers):
            try:
                sub(event)
            except Exception:  # abone hatası havuzu/koşuyu etkilemez
                log.exception("pool event subscriber raised an error (%s)", event.get("type"))
        if extra is not None:
            extra(event)

    def subscribe(self, callback: PoolEventCallback) -> Callable[[], None]:
        """Küresel olay aboneliği (ADR-007 P): her havuz olayı (``pool.*``, ``quota.*``) —
        hangi koşudan/kanaldan gelirse gelsin — aboneye de iletilir. Abone hatası yutulur ve
        günlüğe yazılır. Dönen çağrılabilir aboneliği kaldırır (tekrar çağrılması zararsız).

        **Abone senkron ve hızlı olmalıdır:** olay döngüsünde, devre geçişinin ortasında doğrudan
        çağrılır (``await`` edilmez; coroutine döndürmesi işe yaramaz). Uzun iş (ör. disk yazımı
        yoğunsa) aboneliğin kendi kuyruğuna/iş parçacığına aktarılmalıdır."""
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._subscribers.remove(callback)

        return unsubscribe

    # --- devre durumu -------------------------------------------------------------------------

    def _get(self, provider: str, now: datetime) -> ProviderHealth:
        h = self._health.get(provider)
        return h if h is not None else circuit.new_health(provider, now)

    def _set(
        self,
        provider: str,
        old: ProviderHealth,
        new: ProviderHealth,
        extra: PoolEventCallback | None,
        lane: Lane | None = None,
    ) -> ProviderHealth:
        """Geçişi uygular: bellek, kirli işareti ve olay (D8). ``new is old`` ⇒ hiçbir şey."""
        if new is old:
            return old
        self._health[provider] = new
        self._dirty.add(provider)
        if new.state == "open":
            etype = "quota.circuit_opened" if new.reason == "quota_limit" else "pool.circuit_opened"
        elif new.state == old.state:
            return new
        elif new.state == "half_open":
            etype = "pool.circuit_half_open"
        else:
            etype = "pool.circuit_closed"
        payload = self._event_payload(etype, new)
        payload["from_state"] = old.state
        self._emit(payload, extra, lane)
        return new

    def _event_payload(self, etype: str, h: ProviderHealth) -> PoolEvent:
        cooldown_sec: float | None = None
        if h.cooldown_until is not None:
            cooldown_sec = max(0.0, (h.cooldown_until - h.updated_at).total_seconds())
        return {
            "type": etype,
            "provider": h.provider,
            "reason": h.reason,
            "detail": h.last_error,
            "state": h.state,
            "quota_scope": h.quota_scope,
            "cooldown_until": h.cooldown_until.isoformat() if h.cooldown_until else None,
            "cooldown_sec": cooldown_sec,
            "consecutive_failures": h.consecutive_failures,
            "permanent": h.permanent,
            "updated_at": h.updated_at.isoformat(),
        }

    def _refresh(
        self,
        provider: str,
        extra: PoolEventCallback | None = None,
        lane: Lane | None = None,
    ) -> ProviderHealth:
        """Tembel ``tick``: süresi dolan açık devre ``half_open``'a geçer."""
        now = self._now()
        old = self._get(provider, now)
        return self._set(provider, old, circuit.tick(old, now), extra, lane)

    def health(self, provider: str) -> ProviderHealth | None:
        """Güncel (tick uygulanmış) durum; hiç kaydı yoksa ``None`` (REST: ``updated_at=None``)."""
        h = self._refresh(provider)
        return h if provider in self._health else None

    def health_all(self) -> dict[str, ProviderHealth | None]:
        """Yapılandırmadaki tüm sağlayıcılar için ``health``."""
        return {name: self.health(name) for name in self._configs}

    def probe_in_flight(self, provider: str) -> bool:
        return provider in self._probing

    def is_open(self, provider: str) -> bool:
        """Devre ``open`` mu (çağrı kabul etmez). ``half_open`` deneme kabul ettiği için False."""
        return self._refresh(provider).state == "open"

    def family_of(self, provider: str) -> ModelFamily | None:
        """Sağlayıcının model ailesi; tanımlı değilse None (telemetri / çapraz aile için)."""
        adapter = self._adapters.get(provider)
        return adapter.capabilities.model_family if adapter is not None else None

    def supports_readonly_sandbox(self, provider: str) -> bool:
        """Sürücü ``read_only``/``text_only`` kipini destekler mi (ADR-008 D5 doğrulaması)."""
        adapter = self._adapters.get(provider)
        return adapter is not None and adapter.capabilities.supports_readonly_sandbox

    def capabilities(self, provider: str) -> AdapterCapabilities | None:
        """Sağlayıcı bağdaştırıcısının yetenekleri; tanımlı değilse None (model kataloğu)."""
        adapter = self._adapters.get(provider)
        return adapter.capabilities if adapter is not None else None

    def auth_headers(self, provider: str) -> dict[str, str]:
        """Sağlayıcı bağdaştırıcısının kimlik başlıkları (yoksa boş; ADR-012 P1-F F5)."""
        adapter = self._adapters.get(provider)
        return adapter.auth_headers() if adapter is not None else {}

    def allow_runtime_model(self, provider: str, model_id: str) -> bool:
        """Yerel (``openai_compatible_http``) sağlayıcıya keşfedilen modeli takma adı = kimlik
        olarak ekler (ADR-012 D2; yapılandırmaya yazılmaz, K4). Diğer sürücülerde False."""
        cfg = self._configs.get(provider)
        if cfg is None or cfg.driver != "openai_compatible_http" or not model_id:
            return False
        if model_id not in cfg.models:
            self._runtime_models.setdefault(provider, {})[model_id] = model_id
        return True

    def _resolve_alias(self, provider: str, alias: str) -> str | None:
        cfg = self._configs.get(provider)
        if cfg is None:
            return None
        found = cfg.models.get(alias)
        if found is not None:
            return found
        return self._runtime_models.get(provider, {}).get(alias)

    def model_id(self, ref: ModelRef) -> str | None:
        """Takma adın somut model kimliği (InvokeResult.model ile eşleştirmek için)."""
        return self._resolve_alias(ref.provider, ref.model)

    def reset(self, provider: str) -> ProviderHealth:
        """Devreyi elle kapatır (auth düzeltildikten sonra); depoya ``await flush()`` yazar."""
        now = self._now()
        old = self._get(provider, now)
        return self._set(provider, old, circuit.reset(old, now), None)

    def load_health(self, rows: Iterable[ProviderHealth]) -> None:
        """Açılışta depodaki satırları yükler (D7, K3): ``circuit.on_load`` kuralları.

        Yapılandırmada olmayan sağlayıcının satırı yok sayılır (silinmez). Yükleme dönüşümü
        (ör. ``open`` → ``half_open``) kirli işaretlenir; depoya ``await flush()`` ile yazılır.
        Olay yayınlanmaz (koşu yok).
        """
        now = self._now()
        for row in rows:
            if row.provider not in self._configs:
                continue
            loaded = circuit.on_load(row, now)
            self._health[row.provider] = loaded
            if loaded is not row:
                self._dirty.add(row.provider)

    # --- kalıcılık ----------------------------------------------------------------------------

    async def flush(self, extra: PoolEventCallback | None = None) -> None:
        """Kirli sağlayıcıların **o anki** bellek durumunu depoya yazar (D7).

        Tek ``asyncio.Lock`` altında sırayla yazılır ve değer yazma anında okunur: yarış olsa
        bile son yazılan, son durumdur. Bunun için kilit, iptal gelse bile süren iş parçacığı
        yazması bitene dek tutulur (eski yazma yeninin üstüne düşemez). İptal ya da yazma
        hatasında yazılamayan sağlayıcılar kirli kalır; bir sonraki ``flush`` yeniden dener (bu
        çağrı içinde yeniden deneme yok). Hata koşuyu düşürmez: günlüğe yazılır ve
        ``pool.health_persist_failed`` olayı yayınlanır — sağlayıcı başına yalnız ilk hatada ya da
        hata metni değişince; başarılı yazma bu kaydı sıfırlar.
        """
        if not self._dirty:
            return
        async with self._persist_lock:
            store = self._persistence
            if store is None:
                self._dirty.clear()
                return
            pending = sorted(self._dirty)
            self._dirty.difference_update(pending)
            unwritten = list(pending)  # yazıldığı kesinleşmeyenler (iptalde kirliye döner)
            try:
                for provider in pending:
                    h = self._health.get(provider)
                    if h is not None:
                        await self._save_one(store, provider, h, extra)
                    unwritten.remove(provider)
            finally:
                self._dirty.update(unwritten)

    async def _save_one(
        self,
        store: HealthPersistence,
        provider: str,
        h: ProviderHealth,
        extra: PoolEventCallback | None,
    ) -> None:
        """Tek yazma. İptal yazmayı yarıda bırakmaz: iş parçacığı bitene dek beklenir (kilit
        tutulur), sonra iptal yeniden yükseltilir. Hata ⇒ sağlayıcı kirli kalır, olay yayınlanır."""
        write = asyncio.ensure_future(asyncio.to_thread(store.save_provider_health, h))
        try:
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                while not write.done():
                    with contextlib.suppress(asyncio.CancelledError):
                        await asyncio.wait({write})  # yazmanın hatasını yükseltmez
                if not write.cancelled():
                    write.exception()  # alındı say (sağlayıcı zaten kirliye döner)
                raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # en iyi çaba: koşuyu düşürmez
            self._dirty.add(provider)
            detail = f"{type(exc).__name__}: {exc}"
            if self._persist_errors.get(provider) == detail:
                return  # aynı hata zaten bildirildi (her invoke'ta tekrar olay/uyarı yok)
            self._persist_errors[provider] = detail
            log.warning("could not persist provider health (%s): %s", provider, exc)
            self._emit(
                {"type": "pool.health_persist_failed", "provider": provider, "detail": detail},
                extra,
            )
        else:
            self._persist_errors.pop(provider, None)

    # --- gölge kanalı ---------------------------------------------------------------------------

    def shadow_block_reason(self, provider: str) -> str | None:
        """Gölge çağrısı bu sağlayıcıda şu an yapılamazsa nedeni, yapılabilirse ``None``
        (ADR-007 D3.4/D3.5 havuz tarafı): tanımsız sağlayıcı, ``max_concurrency=1`` (gölge yuvası
        yok) ya da devre ``closed`` değil (``open``/``half_open``). Son 6 saatte ``quota_limit``
        kuralı ``circuit_events`` geçmişine dayanır; havuzun değil gölge çalıştırıcının işidir.
        Yan etkisi yalnız tembel ``tick`` (open → half_open) geçişidir."""
        sem = self._sems.get(provider)
        if sem is None or provider not in self._adapters:
            return "provider not defined"
        if not sem.admits(SHADOW):
            return SHADOW_NO_SLOT
        h = self._refresh(provider)
        if h.state != "closed":
            return f"{SHADOW_CIRCUIT_PRESSURE} ({h.state}, {h.reason})"
        return None

    def slot_usage(self, provider: str) -> tuple[int, int]:
        """``(birincil, gölge)`` tutulan yuva sayıları (gözlem/test)."""
        sem = self._sems[provider]
        return sem.in_use(PRIMARY), sem.in_use(SHADOW)

    # --- durum özeti --------------------------------------------------------------------------

    def status(self) -> dict[str, ProviderStatus]:
        out: dict[str, ProviderStatus] = {}
        now = self._now()
        for name in self._configs:
            h = self._refresh(name)
            is_open = h.state == "open"
            remaining = 0.0
            if is_open and h.cooldown_until is not None:
                remaining = max(0.0, (h.cooldown_until - now).total_seconds())
            out[name] = ProviderStatus(
                provider=name,
                open=is_open,
                permanent=h.permanent,
                cooldown_remaining_sec=remaining,
                active=self._active.get(name, 0),
                # half_open'da da devreyi açan neden korunur (UI rozeti); closed'da boş.
                reason=h.reason if h.state != "closed" else "",
                state=h.state,
                probe_in_flight=name in self._probing,
            )
        return out

    # --- çağrı --------------------------------------------------------------------------------

    def _circuit_skip(
        self, provider: str, extra: PoolEventCallback | None, lane: Lane = "primary"
    ) -> str | None:
        h = self._refresh(provider, extra, lane)
        if h.state == "open":
            return f"circuit open ({h.reason})"
        if lane == "shadow" and h.state != "closed":
            # Gölge half_open deneme hakkını tüketmez (D3.5: devre baskısında gölge yok).
            return f"{SHADOW_CIRCUIT_PRESSURE} ({h.state}, {h.reason})"
        if h.state == "half_open" and provider in self._probing:
            return HALF_OPEN_BUSY
        return None

    def _skip_reason(
        self,
        ref: ModelRef,
        require_edit: bool,
        exclude_families: set[ModelFamily] | frozenset[ModelFamily],
        extra: PoolEventCallback | None,
        lane: Lane = "primary",
    ) -> str | None:
        adapter = self._adapters.get(ref.provider)
        cfg = self._configs.get(ref.provider)
        if adapter is None or cfg is None:
            return "provider not defined"
        if self._resolve_alias(ref.provider, ref.model) is None:
            return f"unknown model alias '{ref.model}'"
        if lane == "shadow" and not self._sems[ref.provider].admits(SHADOW):
            return SHADOW_NO_SLOT
        if (busy := self._circuit_skip(ref.provider, extra, lane)) is not None:
            return busy
        if require_edit and not adapter.capabilities.can_edit_files:
            return "cannot edit files"
        if adapter.capabilities.model_family in exclude_families:
            return f"family excluded ({adapter.capabilities.model_family})"
        return None

    def _record(
        self,
        provider: str,
        result: InvokeResult,
        extra: PoolEventCallback | None,
        *,
        probe: bool,
        lane: Lane | None = None,
    ) -> None:
        """Çağrı sonucunu devreye işler. ``probe``: çağrı ``half_open``'da tek deneme olarak mı
        başladı; değilse ``half_open``'daki sonucu ``open``'daki eski çağrı kuralıyla işlenir."""
        now = self._now()
        old = self._get(provider, now)
        if result.ok:
            new = circuit.on_success(old, now, probe=probe)
        else:
            new = circuit.on_failure(
                old,
                result,
                self._configs[provider],
                now,
                probe=probe,
                # Bu çağrının kendi denemesi ``_record``'dan önce bırakılır; dolu ise başka çağrı.
                probe_in_flight=provider in self._probing,
            )
        self._set(provider, old, new, extra, lane)

    async def invoke(
        self,
        profile: Profile,
        req: InvokeRequest,
        *,
        require_edit: bool = False,
        exclude_families: set[ModelFamily] | frozenset[ModelFamily] = frozenset(),
        on_event: PoolEventCallback | None = None,
        on_adapter_event: EventCallback | None = None,
        lane: Lane = "primary",
    ) -> InvokeResult:
        """``lane="shadow"``: düşük öncelikli yuva, yedek zinciri yok, devre ``closed`` değilse
        atlanır (modül belgesi). ``lane="primary"`` bugünkü davranıştır."""
        # workspace_write dosya düzenleyebilen aday ister; yetenek reddi devre AÇMAZ.
        require_edit = require_edit or req.mode == "workspace_write"
        priority = _LANE_PRIORITY[lane]
        skipped: list[str] = []
        last: InvokeResult | None = None
        chain = profile.chain()
        fallback_type = "pool.fallback"
        if lane == "shadow":
            chain = chain[:1]  # D6: gölgede yedek zinciri kullanılmaz
            fallback_type = SHADOW_NO_FALLBACK_EVENT
        for ref in chain:
            reason = self._skip_reason(ref, require_edit, exclude_families, on_event, lane)
            if reason is not None:
                skipped.append(f"{ref.provider}/{ref.model}: {reason}")
                self._emit(
                    {
                        "type": "pool.skipped",
                        "provider": ref.provider,
                        "model": ref.model,
                        "reason": reason,
                    },
                    on_event,
                    lane,
                )
                continue
            adapter = self._adapters[ref.provider]
            refusal = adapter.workspace_refusal(req.workdir)
            if refusal is not None:
                # Ön-uç yalıtım reddi (ADR-006 D4): aday çağrılmaz; devre ve half_open deneme
                # hakkı değişmez (sağlayıcı sağlığı hakkında bilgi değildir).
                skipped.append(f"{ref.provider}/{ref.model}: {refusal}")
                self._emit(
                    {
                        "type": fallback_type,
                        "provider": ref.provider,
                        "model": ref.model,
                        "reason": "workspace_refusal",
                        "detail": refusal,
                    },
                    on_event,
                    lane,
                )
                continue
            call = req.model_copy(update={"model": self._resolve_alias(ref.provider, ref.model)})
            async with self._sems[ref.provider].slot(priority):
                # Semafor beklerken başka çağrı devreyi açmış ya da denemeyi almış olabilir.
                reason = self._circuit_skip(ref.provider, on_event, lane)
                if reason is not None:
                    skipped.append(f"{ref.provider}/{ref.model}: {reason}")
                    self._emit(
                        {
                            "type": "pool.skipped",
                            "provider": ref.provider,
                            "model": ref.model,
                            "reason": reason,
                        },
                        on_event,
                        lane,
                    )
                    continue
                # half_open: bu çağrı tek deneme olur (kontrol ile işaret arasında await yok).
                probe = self._get(ref.provider, self._now()).state == "half_open"
                if probe:
                    self._probing.add(ref.provider)
                self._active[ref.provider] += 1
                try:
                    result = await adapter.invoke(call, on_adapter_event)
                finally:
                    self._active[ref.provider] -= 1
                    if probe:
                        # İptalde de bırakılır; durum half_open kalır (sonraki çağrı dener).
                        self._probing.discard(ref.provider)
            if _is_prompt_too_large(result):
                # Çağrı yapılmadı: sağlık bilgisi değildir (devre değişmez, half_open denemesi
                # devreyi kapatmaz); yalnız sonraki adaya geçilir.
                self._emit(
                    {
                        "type": fallback_type,
                        "provider": ref.provider,
                        "model": ref.model,
                        "reason": "prompt_too_large",
                        "detail": result.error_detail,
                    },
                    on_event,
                    lane,
                )
                last = result
                continue
            self._record(ref.provider, result, on_event, probe=probe, lane=lane)
            await self.flush(on_event)
            if result.error_kind not in _FALLBACK_KINDS:
                return result
            self._emit(
                {
                    "type": fallback_type,
                    "provider": ref.provider,
                    "model": ref.model,
                    "reason": result.error_kind,
                },
                on_event,
                lane,
            )
            last = result
        await self.flush(on_event)  # atlama sırasındaki tembel geçişler (open → half_open)
        if last is not None:
            return last
        detail = "no eligible candidate: " + ("; ".join(skipped) if skipped else "chain is empty")
        return InvokeResult(
            provider="",
            model=req.model,
            raw_output="",
            exit_code=None,
            duration_ms=0,
            error_kind="unavailable",
            error_detail=detail,
        )
