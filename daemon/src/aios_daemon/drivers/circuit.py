"""Saf devre kesici modeli (ADR-006 D5, D6, D7).

I/O, saat, rastgelelik ve asyncio YOK: yalnız ``contracts/`` ve standart kitaplıktan ``datetime``,
``typing``, ``dataclasses``, ``math`` (``tests/unit/test_import_rules.py`` zorlar). Saat okunmaz;
her fonksiyon ``now`` (tz'li duvar saati anı) parametresi alır. Geçişler yalnız
``ProviderHealth.evolve`` ile yapılır (doğrulayıcılar yeniden çalışır; ``model_copy`` yok).

Durum makinesi::

    closed ──(quota/auth/unavailable)──► open ──(now ≥ cooldown_until)──► half_open
      ▲                                   ▲                                   │
      └──────────(deneme başarılı ya da yedek-dışı sonuç)─────────────────────┤
                                          └───(deneme yine quota/auth/unavailable)┘
    open(auth, cooldown_until=None) ──(elle sıfırlama)──► closed

Deneme olmayan (devre açılmadan önce başlamış) eski çağrının sonucu ``open`` ve ``half_open``'da
aynı kuralla işlenir (``_stale_result``): devreyi kapatamaz, sayacı artıramaz. Tek istisna: deneme
sürerken (``half_open`` + ``probe_in_flight``) eski ``auth_error`` yükseltme yapmaz, yalnız
``last_error``'a yazılır — karar denemenindir (ADR-006 D5).

Bir fonksiyon durumu değiştirmiyorsa girdiyi **aynı nesne** olarak döner (havuz ``is`` ile
değişikliği anlar, gereksiz kalıcılaştırma ve olay olmaz).
"""

from datetime import UTC, datetime, timedelta
from typing import Protocol

from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.contracts.drivers import InvokeResult
from aios_daemon.contracts.health import CIRCUIT_OPENING_KINDS, ProviderHealth

# Saat sıçraması kırpması (D5): hiçbir bekleme şu andan bu kadar ileriye taşınmaz.
MAX_COOLDOWN = timedelta(days=7)
UNAVAILABLE_COOLDOWN = timedelta(seconds=60)  # D6: sabit, quota_resets_at okunmaz
_MAX_EXPONENT = 62  # 2^(n−1) taşmasın (tavan zaten min ile uygulanır)


class HealthPersistence(Protocol):
    """Kalıcılık arayüzü (D7). ``lab/run_store.RunStore`` bunu yapısal olarak sağlar.

    ``drivers/`` ``lab/``'ı import edemez; havuz yalnız bu protokolü bilir.
    """

    def load_provider_health(self) -> list[ProviderHealth]: ...

    def save_provider_health(self, h: ProviderHealth) -> None: ...


def new_health(provider: str, now: datetime) -> ProviderHealth:
    """Hiç kaydı olmayan sağlayıcının başlangıç durumu (closed)."""
    return ProviderHealth(provider=provider, updated_at=now)


def _as_utc(value: datetime) -> datetime:
    """tz'siz an UTC sayılır (bugünkü havuz yorumu; yerel saat varsayılmaz)."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _until_reset_sec(result: InvokeResult, now: datetime) -> float:
    """R = quota_resets_at − now (saniye); yoksa ya da geçmişteyse 0."""
    if result.quota_resets_at is None:
        return 0.0
    return max(0.0, (_as_utc(result.quota_resets_at) - now).total_seconds())


def _backoff_sec(base: int, n: int, cap: int) -> float:
    return float(min(base * 2 ** min(max(n - 1, 0), _MAX_EXPONENT), cap))


def _cooldown(result: InvokeResult, cfg: ProviderConfig, now: datetime, n: int) -> timedelta | None:
    kind = result.error_kind
    if kind == "auth_error":
        return None
    if kind == "unavailable":
        return UNAVAILABLE_COOLDOWN
    if kind != "quota_limit":
        raise ValueError(f"no cooldown for an error kind that does not open the circuit: {kind}")
    r = _until_reset_sec(result, now)
    base = cfg.rate_backoff_base_sec
    if result.quota_scope == "rate":
        sec = max(_backoff_sec(base, n, cfg.rate_backoff_max_sec), r)
    elif result.quota_scope == "window":
        sec = max(float(cfg.cooldown_on_quota_sec), r)
    else:  # tür belirsiz (K5 b)
        sec = max(_backoff_sec(base, n, cfg.cooldown_on_quota_sec), r)
    return timedelta(seconds=sec)


def cooldown_for(
    h: ProviderHealth, result: InvokeResult, cfg: ProviderConfig, now: datetime
) -> timedelta | None:
    """Bu hatayla açılacak devrenin bekleme süresi (D6); ``None`` ⇒ süresiz (auth_error).

    ``n = h.consecutive_failures + 1`` (sayaç açılışla birlikte artar). Tavanlar yalnız geri
    çekilme terimine uygulanır; ``R`` tavanı aşsa da ona uyulur. Tek üst sınır ``MAX_COOLDOWN``
    kırpmasıdır (``on_failure`` uygular). Devre açmayan türlerde ``ValueError``.
    """
    return _cooldown(result, cfg, now, h.consecutive_failures + 1)


def _clip(until: datetime, now: datetime, max_cooldown: timedelta) -> datetime:
    return min(until, now + max_cooldown)


def _close(h: ProviderHealth, now: datetime) -> ProviderHealth:
    """closed'a her geçiş (m5): sayaç 0, süre/tür/açılış anı temizlenir; reason ve last_error
    UI için kalır."""
    return h.evolve(
        state="closed",
        consecutive_failures=0,
        cooldown_until=None,
        quota_scope=None,
        opened_at=None,
        updated_at=now,
    )


def _open_fields(result: InvokeResult, until: datetime | None, now: datetime) -> dict[str, object]:
    kind = result.error_kind
    return {
        "state": "open",
        "reason": kind,
        # auth/unavailable dallarında önceki quota açılışından kalan tür AÇIKÇA temizlenir;
        # aksi halde tutarlılık doğrulayıcısı (quota_scope ⇒ reason == quota_limit) reddeder.
        "quota_scope": result.quota_scope if kind == "quota_limit" else None,
        "cooldown_until": until,
        "last_error": result.error_detail,
        "updated_at": now,
    }


def _stale_result(
    h: ProviderHealth,
    result: InvokeResult,
    now: datetime,
    max_cooldown: timedelta,
    *,
    probe_in_flight: bool,
) -> ProviderHealth:
    """Deneme OLMAYAN eski çağrının sonucu, devre ``open`` ya da ``half_open`` iken.

    Bu çağrı devre açılmadan önce başlamıştır; sonucu devrenin bildiğinden eskidir. Başarı ve
    yedek dışı türler (timeout/crash/schema_error) değişiklik yapmaz (``half_open``'ı yalnız
    deneme kapatır); sayaç hiç artmaz. ``auth_error`` süresiz ``open``'a yükseltir (bilgi
    kaybolmaz); kota hatası yalnız ``quota_resets_at`` hem şimdiden hem mevcut bitişten sonraysa
    devreyi o ana dek açık tutar/uzatır; diğer her şey (``unavailable``, sıfırlama anı olmayan
    kota) yok sayılır.

    İstisna (``probe_in_flight``): ``half_open``'da deneme sürerken eski ``auth_error`` devreyi
    süresiz açmaz — açsaydı ardından gelen BAŞARILI deneme yok sayılır, devre elle sıfırlanana dek
    kilitli kalırdı. Yalnız ``last_error`` güncellenir; kararı deneme verir (deneme de auth_error
    dönerse devre zaten süresiz açılır).
    """
    if result.error_kind not in CIRCUIT_OPENING_KINDS or h.permanent:
        return h
    if result.error_kind == "auth_error":
        if h.state == "half_open" and probe_in_flight:
            if h.last_error == result.error_detail:
                return h
            return h.evolve(last_error=result.error_detail, updated_at=now)
        return h.evolve(**_open_fields(result, None, now))
    if result.error_kind != "quota_limit" or result.quota_resets_at is None:
        return h
    until = _clip(_as_utc(result.quota_resets_at), now, max_cooldown)
    if until <= now or (h.cooldown_until is not None and until <= h.cooldown_until):
        return h
    return h.evolve(**_open_fields(result, until, now))


def _is_stale(h: ProviderHealth, probe: bool) -> bool:
    return h.state == "open" or (h.state == "half_open" and not probe)


def on_failure(
    h: ProviderHealth,
    result: InvokeResult,
    cfg: ProviderConfig,
    now: datetime,
    *,
    probe: bool,
    probe_in_flight: bool = False,
    max_cooldown: timedelta = MAX_COOLDOWN,
) -> ProviderHealth:
    """Başarısız çağrının sonucu.

    ``probe``: çağrı ``half_open``'da başlamış tek deneme mi (zorunlu, varsayılansız: yanlışlıkla
    eski çağrının deneme sayılması devreyi kapatabilirdi). ``closed``/``open``'da anlamsızdır.
    ``probe_in_flight``: bu (deneme olmayan) sonuç işlenirken başka bir deneme sürüyor mu
    (havuzun ``_probing`` kümesi); yalnız ``half_open``'daki eski ``auth_error`` için anlamlıdır.

    - Yedek türleri (quota/auth/unavailable), ``closed`` ya da ``half_open`` + deneme →
      ``open`` (n+1).
    - Devre ``open`` ya da ``half_open`` + deneme DEĞİL (açılmadan önce başlamış eski çağrı):
      ``_stale_result`` kuralı — sayaç artmaz; ``auth_error`` süresiz açığa yükseltir; kota
      hatası yalnız daha geç ``quota_resets_at`` ile uzatır; diğer her şey değişiklik yapmaz.
    - Yedek dışı türler (timeout/crash/schema_error/none): ``half_open`` + deneme → ``closed``
      (sağlayıcı yanıt verdi, sorun kotada değil); ``closed`` değişmez.
    """
    if _is_stale(h, probe):
        return _stale_result(h, result, now, max_cooldown, probe_in_flight=probe_in_flight)
    if result.error_kind not in CIRCUIT_OPENING_KINDS:
        return _close(h, now) if h.state == "half_open" else h
    cd = cooldown_for(h, result, cfg, now)
    until = _clip(now + cd, now, max_cooldown) if cd is not None else None
    return h.evolve(
        **_open_fields(result, until, now),
        consecutive_failures=h.consecutive_failures + 1,
        opened_at=now,
    )


def on_success(h: ProviderHealth, now: datetime, *, probe: bool) -> ProviderHealth:
    """Başarılı çağrı: ``half_open`` + deneme → ``closed`` (sayaç 0). ``closed`` değişmez;
    ``open`` ve deneme olmayan ``half_open`` (açılmadan önce başlamış eski çağrının başarısı) da
    değişmez — kota bilgisi daha yenidir, devreyi yalnız deneme kapatır."""
    return _close(h, now) if h.state == "half_open" and probe else h


def reset(h: ProviderHealth, now: datetime) -> ProviderHealth:
    """Elle sıfırlama (``POST /api/providers/{p}/reset``): her durumdan ``closed``."""
    if _close(h, h.updated_at) == h:
        return h  # zaten temiz closed
    return _close(h, now)


def tick(h: ProviderHealth, now: datetime) -> ProviderHealth:
    """Süresi dolan açık devre ``half_open``'a geçer (tembel; ``is_open`` sorgusunda)."""
    if h.state == "open" and h.cooldown_until is not None and now >= h.cooldown_until:
        return h.evolve(state="half_open", updated_at=now)
    return h


def on_load(
    h: ProviderHealth, now: datetime, *, max_cooldown: timedelta = MAX_COOLDOWN
) -> ProviderHealth:
    """Yeniden başlatmada runs.db satırının yorumu (D7, K3).

    ``open`` + ``auth_error`` (süresiz) → ``half_open`` (ilk ihtiyaçta tek deneme; yine hata →
    süresiz ``open``); ``open`` + süresi geçmiş → ``half_open``; ``open`` + gelecekte → ``open``
    (``now + max_cooldown``'a kırpılır, saat sıçraması); ``half_open``/``closed`` değişmez.
    """
    if h.state != "open":
        return h
    if h.reason == "auth_error" or h.cooldown_until is None or now >= h.cooldown_until:
        return h.evolve(state="half_open", updated_at=now)
    clipped = _clip(h.cooldown_until, now, max_cooldown)
    if clipped == h.cooldown_until:
        return h
    return h.evolve(cooldown_until=clipped, updated_at=now)
