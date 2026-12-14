"""ProviderPool: sağlayıcı başına eşzamanlılık sınırı, kalıcı devre kesici ve yedek zinciri.

Devre geçişleri saf ``drivers/circuit.py``'dedir (ADR-006 D5, D6); havuz bellekte sağlayıcı
başına bir ``ProviderHealth`` tutar (süreç içinde tek doğruluk kaynağı), duvar saatini YALNIZ
enjekte edilen ``now`` çağrılabilirinden okur ve geçişleri isteğe bağlı ``HealthPersistence``
deposuna yazar (D7). ``half_open``'da yalnız **tek** deneme çağrısına izin verilir.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import (
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    ModelFamily,
)
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.drivers import circuit
from aios_daemon.drivers.base import EventCallback, ProviderAdapter
from aios_daemon.drivers.circuit import HealthPersistence

PoolEvent = dict[str, Any]
PoolEventCallback = Callable[[PoolEvent], None]
NowFn = Callable[[], datetime]

log = logging.getLogger(__name__)

UNAVAILABLE_COOLDOWN_SEC = circuit.UNAVAILABLE_COOLDOWN.total_seconds()
_FALLBACK_KINDS: frozenset[ErrorKind] = frozenset({"quota_limit", "auth_error", "unavailable"})
HALF_OPEN_BUSY = "devre yarı açık (deneme sürüyor)"


def _wall_now() -> datetime:
    return datetime.now(UTC)


def _from_monotonic(clock: Callable[[], float]) -> NowFn:
    """Geçiş uyumu: eski ``clock`` (saniye, monotonik) → duvar saati ``now``.

    Kuruluş anında duvar saatine bağlanır, sonra ``clock`` farkı kadar ilerler. Yalnız
    ``registry.build_pool(clock=…)`` D adımında ``now=…``'a geçene dek vardır.
    """
    anchor = datetime.now(UTC) - timedelta(seconds=clock())
    return lambda: anchor + timedelta(seconds=clock())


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
        clock: Callable[[], float] | None = None,  # KULLANIMDAN KALKIYOR: yerine `now`
    ) -> None:
        self._adapters = adapters
        self._configs = provider_configs
        if now is None:
            now = _from_monotonic(clock) if clock is not None else _wall_now
        self._now_fn = now
        self._on_event = on_event
        self._persistence = persistence
        self._sems = {
            name: asyncio.Semaphore(cfg.max_concurrency) for name, cfg in provider_configs.items()
        }
        self._active: dict[str, int] = dict.fromkeys(provider_configs, 0)
        # Yalnız kaydı olan (geçiş yaşamış ya da yüklenmiş) sağlayıcılar; yoksa temiz closed.
        self._health: dict[str, ProviderHealth] = {}
        self._probing: set[str] = set()  # half_open'da deneme çağrısı süren sağlayıcılar
        self._dirty: set[str] = set()  # depoya yazılmayı bekleyen geçişler
        self._persist_lock = asyncio.Lock()
        # Sağlayıcı başına son bildirilen yazma hatası metni: aynı hata her invoke'ta yeniden
        # olay/uyarı üretmesin; başarılı yazma kaydı siler (bir sonraki hata yine bildirilir).
        self._persist_errors: dict[str, str] = {}

    # --- saat ve olaylar ----------------------------------------------------------------------

    def _now(self) -> datetime:
        t = self._now_fn()
        return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)

    def _emit(self, event: PoolEvent, extra: PoolEventCallback | None) -> None:
        if self._on_event is not None:
            self._on_event(event)
        if extra is not None:
            extra(event)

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
        self._emit(self._event_payload(etype, new), extra)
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
        }

    def _refresh(self, provider: str, extra: PoolEventCallback | None = None) -> ProviderHealth:
        """Tembel ``tick``: süresi dolan açık devre ``half_open``'a geçer."""
        now = self._now()
        old = self._get(provider, now)
        return self._set(provider, old, circuit.tick(old, now), extra)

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

    def model_id(self, ref: ModelRef) -> str | None:
        """Takma adın somut model kimliği (InvokeResult.model ile eşleştirmek için)."""
        cfg = self._configs.get(ref.provider)
        return cfg.models.get(ref.model) if cfg is not None else None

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
            log.warning("sağlayıcı sağlığı yazılamadı (%s): %s", provider, exc)
            self._emit(
                {"type": "pool.health_persist_failed", "provider": provider, "detail": detail},
                extra,
            )
        else:
            self._persist_errors.pop(provider, None)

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

    def _circuit_skip(self, provider: str, extra: PoolEventCallback | None) -> str | None:
        h = self._refresh(provider, extra)
        if h.state == "open":
            return f"devre açık ({h.reason})"
        if h.state == "half_open" and provider in self._probing:
            return HALF_OPEN_BUSY
        return None

    def _skip_reason(
        self,
        ref: ModelRef,
        require_edit: bool,
        exclude_families: set[ModelFamily] | frozenset[ModelFamily],
        extra: PoolEventCallback | None,
    ) -> str | None:
        adapter = self._adapters.get(ref.provider)
        cfg = self._configs.get(ref.provider)
        if adapter is None or cfg is None:
            return "sağlayıcı tanımlı değil"
        if ref.model not in cfg.models:
            return f"bilinmeyen model takma adı '{ref.model}'"
        if (busy := self._circuit_skip(ref.provider, extra)) is not None:
            return busy
        if require_edit and not adapter.capabilities.can_edit_files:
            return "dosya düzenleyemiyor"
        if adapter.capabilities.model_family in exclude_families:
            return f"aile dışlandı ({adapter.capabilities.model_family})"
        return None

    def _record(
        self,
        provider: str,
        result: InvokeResult,
        extra: PoolEventCallback | None,
        *,
        probe: bool,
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
        self._set(provider, old, new, extra)

    async def invoke(
        self,
        profile: Profile,
        req: InvokeRequest,
        *,
        require_edit: bool = False,
        exclude_families: set[ModelFamily] | frozenset[ModelFamily] = frozenset(),
        on_event: PoolEventCallback | None = None,
        on_adapter_event: EventCallback | None = None,
    ) -> InvokeResult:
        # workspace_write dosya düzenleyebilen aday ister; yetenek reddi devre AÇMAZ.
        require_edit = require_edit or req.mode == "workspace_write"
        skipped: list[str] = []
        last: InvokeResult | None = None
        for ref in profile.chain():
            reason = self._skip_reason(ref, require_edit, exclude_families, on_event)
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
                )
                continue
            cfg = self._configs[ref.provider]
            adapter = self._adapters[ref.provider]
            refusal = adapter.workspace_refusal(req.workdir)
            if refusal is not None:
                # Ön-uç yalıtım reddi (ADR-006 D4): aday çağrılmaz; devre ve half_open deneme
                # hakkı değişmez (sağlayıcı sağlığı hakkında bilgi değildir).
                skipped.append(f"{ref.provider}/{ref.model}: {refusal}")
                self._emit(
                    {
                        "type": "pool.fallback",
                        "provider": ref.provider,
                        "model": ref.model,
                        "reason": "workspace_refusal",
                        "detail": refusal,
                    },
                    on_event,
                )
                continue
            call = req.model_copy(update={"model": cfg.models[ref.model]})
            async with self._sems[ref.provider]:
                # Semafor beklerken başka çağrı devreyi açmış ya da denemeyi almış olabilir.
                reason = self._circuit_skip(ref.provider, on_event)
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
            self._record(ref.provider, result, on_event, probe=probe)
            await self.flush(on_event)
            if result.error_kind not in _FALLBACK_KINDS:
                return result
            self._emit(
                {
                    "type": "pool.fallback",
                    "provider": ref.provider,
                    "model": ref.model,
                    "reason": result.error_kind,
                },
                on_event,
            )
            last = result
        await self.flush(on_event)  # atlama sırasındaki tembel geçişler (open → half_open)
        if last is not None:
            return last
        detail = "uygun aday yok: " + ("; ".join(skipped) if skipped else "zincir boş")
        return InvokeResult(
            provider="",
            model=req.model,
            raw_output="",
            exit_code=None,
            duration_ms=0,
            error_kind="unavailable",
            error_detail=detail,
        )
