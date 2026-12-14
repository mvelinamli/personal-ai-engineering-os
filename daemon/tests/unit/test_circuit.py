"""Saf devre modeli (ADR-006 D5, D6, D7): geçişler, bekleme süreleri, yükleme kuralları."""

import ast
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.contracts.drivers import ErrorKind, InvokeResult
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.drivers import circuit
from aios_daemon.drivers.circuit import (
    MAX_COOLDOWN,
    cooldown_for,
    new_health,
    on_failure,
    on_load,
    on_success,
    reset,
    tick,
)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
CFG = ProviderConfig(driver="mock", models={"m": "x"})  # 60/120, cooldown_on_quota 900


def _res(kind: ErrorKind, **kw: Any) -> InvokeResult:
    return InvokeResult(
        provider="p", model="m", raw_output="", exit_code=1, duration_ms=1, error_kind=kind, **kw
    )


def _sec(h: ProviderHealth, now: datetime = NOW) -> float:
    assert h.cooldown_until is not None
    return (h.cooldown_until - now).total_seconds()


def _cycle(result: InvokeResult, times: int, cfg: ProviderConfig = CFG) -> list[float]:
    """closed → open → (süre dolar) half_open → deneme yine hata → open … bekleme dizisi."""
    h, now = new_health("p", NOW), NOW
    waits: list[float] = []
    for _ in range(times):
        h = on_failure(h, result, cfg, now, probe=True)
        assert h.state == "open"
        waits.append(_sec(h, now))
        now = h.cooldown_until or now
        h = tick(h, now)
        assert h.state == "half_open"
    return waits


# --- bekleme süreleri (D6) ------------------------------------------------------------------


def test_rate_backoff_sequence_capped() -> None:
    assert _cycle(_res("quota_limit", quota_scope="rate"), 4) == [60, 120, 120, 120]


def test_unknown_scope_backoff_k5_up_to_quota_cooldown() -> None:
    waits = _cycle(_res("quota_limit"), 7)
    assert waits == [60, 120, 240, 480, 900, 900, 900]


def test_window_uses_cooldown_on_quota() -> None:
    assert _cycle(_res("quota_limit", quota_scope="window"), 2) == [900, 900]


def test_resets_at_is_lower_bound_for_every_scope() -> None:
    far = NOW + timedelta(seconds=3600)  # tavanı (120 / 900) aşar → yine de uyulur
    for scope in ("rate", "window", None):
        r = _res("quota_limit", quota_scope=scope, quota_resets_at=far)
        assert _cycle(r, 1) == [3600], scope


def test_short_resets_at_backoff_wins() -> None:
    soon = NOW + timedelta(seconds=30)
    assert _cycle(_res("quota_limit", quota_resets_at=soon), 1) == [60]
    assert _cycle(_res("quota_limit", quota_scope="rate", quota_resets_at=soon), 1) == [60]
    assert _cycle(_res("quota_limit", quota_scope="window", quota_resets_at=soon), 1) == [900]


def test_resets_at_in_past_counts_as_zero() -> None:
    past = NOW - timedelta(hours=1)
    assert _cycle(_res("quota_limit", quota_scope="rate", quota_resets_at=past), 1) == [60]


def test_naive_resets_at_is_utc() -> None:
    naive = datetime(2026, 12, 14, 13, 0)  # tz'siz → UTC; NOW'dan 3600 s sonra
    h = new_health("p", NOW)
    cd = cooldown_for(h, _res("quota_limit", quota_scope="rate", quota_resets_at=naive), CFG, NOW)
    assert cd == timedelta(seconds=3600)
    aware = datetime(2026, 12, 14, 15, 0, tzinfo=timezone(timedelta(hours=3)))  # = 12:00 UTC
    cd2 = cooldown_for(h, _res("quota_limit", quota_scope="rate", quota_resets_at=aware), CFG, NOW)
    assert cd2 == timedelta(seconds=60)


def test_custom_backoff_config() -> None:
    cfg = ProviderConfig(
        driver="mock", models={"m": "x"}, rate_backoff_base_sec=10, rate_backoff_max_sec=35
    )
    assert _cycle(_res("quota_limit", quota_scope="rate"), 4, cfg) == [10, 20, 35, 35]


def test_unavailable_fixed_60_ignores_resets_at() -> None:
    far = NOW + timedelta(hours=5)
    assert _cycle(_res("unavailable", quota_resets_at=far), 2) == [60, 60]


def test_cooldown_for_auth_none_and_non_opening_raises() -> None:
    h = new_health("p", NOW)
    assert cooldown_for(h, _res("auth_error"), CFG, NOW) is None
    with pytest.raises(ValueError):
        cooldown_for(h, _res("timeout"), CFG, NOW)


def test_cooldown_clipped_to_max() -> None:
    huge = NOW + timedelta(days=30)
    h = on_failure(
        new_health("p", NOW), _res("quota_limit", quota_resets_at=huge), CFG, NOW, probe=True
    )
    assert h.cooldown_until == NOW + MAX_COOLDOWN


# --- geçişler -------------------------------------------------------------------------------


def test_open_fields_and_counter() -> None:
    h = on_failure(
        new_health("p", NOW),
        _res("quota_limit", quota_scope="window", error_detail="x" * 900),
        CFG,
        NOW,
        probe=True,
    )
    assert h.state == "open" and h.reason == "quota_limit" and h.quota_scope == "window"
    assert h.consecutive_failures == 1 and h.opened_at == NOW and h.updated_at == NOW
    assert len(h.last_error) == 500  # evolve → doğrulayıcı kırptı


def test_auth_permanent_and_clears_previous_quota_scope() -> None:
    h = on_failure(
        new_health("p", NOW), _res("quota_limit", quota_scope="window"), CFG, NOW, probe=True
    )
    h = tick(h, NOW + timedelta(seconds=900))
    assert h.state == "half_open" and h.quota_scope == "window"
    later = NOW + timedelta(seconds=901)
    h2 = on_failure(h, _res("auth_error"), CFG, later, probe=True)
    assert h2.permanent and h2.quota_scope is None and h2.cooldown_until is None
    assert h2.consecutive_failures == 2
    assert tick(h2, later + timedelta(days=365)) is h2  # süresiz: tick geçirmez
    h3 = on_failure(h, _res("unavailable"), CFG, later, probe=True)
    assert h3.reason == "unavailable" and h3.quota_scope is None


@pytest.mark.parametrize("kind", ["timeout", "crash", "schema_error"])
def test_half_open_non_fallback_result_closes_and_resets(kind: ErrorKind) -> None:
    h = on_failure(
        new_health("p", NOW), _res("quota_limit", quota_scope="rate"), CFG, NOW, probe=True
    )
    h = tick(h, NOW + timedelta(seconds=60))
    t = NOW + timedelta(seconds=70)
    c = on_failure(h, _res(kind), CFG, t, probe=True)
    assert c.state == "closed" and c.consecutive_failures == 0
    assert c.cooldown_until is None and c.quota_scope is None and c.opened_at is None
    assert c.reason == "quota_limit" and c.updated_at == t  # reason UI için kalır


@pytest.mark.parametrize("kind", ["timeout", "crash", "schema_error"])
def test_non_fallback_result_does_not_open_or_change_closed(kind: ErrorKind) -> None:
    h = new_health("p", NOW)
    assert on_failure(h, _res(kind), CFG, NOW, probe=True) is h
    opened = on_failure(h, _res("unavailable"), CFG, NOW, probe=True)
    assert on_failure(opened, _res(kind), CFG, NOW, probe=True) is opened


def test_success_closes_half_open_only() -> None:
    h = new_health("p", NOW)
    assert on_success(h, NOW, probe=True) is h
    opened = on_failure(h, _res("unavailable"), CFG, NOW, probe=True)
    assert (
        on_success(opened, NOW, probe=True) is opened
    )  # eski çağrının başarısı açık devreyi kapatmaz
    half = tick(opened, NOW + timedelta(seconds=60))
    closed = on_success(half, NOW + timedelta(seconds=61), probe=True)
    assert closed.state == "closed" and closed.consecutive_failures == 0


def test_stale_failure_while_open() -> None:
    opened = on_failure(
        new_health("p", NOW), _res("quota_limit", quota_scope="rate"), CFG, NOW, probe=True
    )
    t = NOW + timedelta(seconds=1)
    # sıfırlama anı yok ya da daha erken: değişiklik yok, sayaç artmaz
    assert on_failure(opened, _res("quota_limit", quota_scope="rate"), CFG, t, probe=True) is opened
    assert on_failure(opened, _res("unavailable"), CFG, t, probe=True) is opened
    soon = NOW + timedelta(seconds=30)
    assert (
        on_failure(opened, _res("quota_limit", quota_resets_at=soon), CFG, t, probe=True) is opened
    )
    # daha geç quota_resets_at: süre uzar, sayaç artmaz
    far = NOW + timedelta(seconds=500)
    ext = on_failure(opened, _res("quota_limit", quota_resets_at=far), CFG, t, probe=True)
    assert ext.cooldown_until == far and ext.consecutive_failures == 1 and ext.quota_scope is None
    # auth bilgisi kaybolmaz: süresiz açığa yükselir
    auth = on_failure(opened, _res("auth_error"), CFG, t, probe=True)
    assert auth.permanent and auth.consecutive_failures == 1 and auth.quota_scope is None
    assert on_failure(auth, _res("quota_limit"), CFG, t, probe=True) is auth


def test_tick_boundary() -> None:
    opened = on_failure(new_health("p", NOW), _res("unavailable"), CFG, NOW, probe=True)
    assert tick(opened, NOW + timedelta(seconds=59)) is opened
    half = tick(opened, NOW + timedelta(seconds=60))
    assert half.state == "half_open" and half.consecutive_failures == 1


def test_reset_closes_everything() -> None:
    auth = on_failure(new_health("p", NOW), _res("auth_error"), CFG, NOW, probe=True)
    r = reset(auth, NOW)
    assert r.state == "closed" and r.consecutive_failures == 0 and r.opened_at is None
    assert reset(r, NOW) is r


def test_transitions_go_through_validation() -> None:
    """evolve tüm doğrulayıcıları çalıştırır (model_copy değil): tutarsız durum reddedilir."""
    h = new_health("p", NOW)
    with pytest.raises(ValidationError):
        h.evolve(state="open", reason="timeout", cooldown_until=NOW)
    with pytest.raises(ValidationError):
        h.evolve(stat="open")
    plus3 = NOW.astimezone(timezone(timedelta(hours=3)))
    opened = on_failure(h, _res("unavailable"), CFG, plus3, probe=True)
    assert opened.updated_at.utcoffset() == timedelta(0)


def test_module_never_uses_model_copy() -> None:
    tree = ast.parse(Path(circuit.__file__).read_text(encoding="utf-8"))
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "model_copy" not in attrs and "evolve" in attrs


# --- yükleme (D7, K3) -----------------------------------------------------------------------


def test_on_load_rules() -> None:
    expired = ProviderHealth(
        provider="p",
        state="open",
        reason="unavailable",
        consecutive_failures=1,
        cooldown_until=NOW - timedelta(seconds=1),
        updated_at=NOW - timedelta(minutes=2),
    )
    loaded = on_load(expired, NOW)
    assert loaded.state == "half_open" and loaded.updated_at == NOW

    future = expired.evolve(cooldown_until=NOW + timedelta(seconds=30))
    assert on_load(future, NOW) is future

    jumped = expired.evolve(cooldown_until=NOW + timedelta(days=40))
    clipped = on_load(jumped, NOW)
    assert clipped.state == "open" and clipped.cooldown_until == NOW + MAX_COOLDOWN
    assert on_load(jumped, NOW, max_cooldown=timedelta(hours=1)).cooldown_until == NOW + timedelta(
        hours=1
    )

    auth = ProviderHealth(provider="p", state="open", reason="auth_error", updated_at=NOW)
    k3 = on_load(auth, NOW)
    assert k3.state == "half_open" and k3.reason == "auth_error"
    again = on_failure(k3, _res("auth_error"), CFG, NOW, probe=True)
    assert again.permanent

    half = ProviderHealth(provider="p", state="half_open", reason="unavailable", updated_at=NOW)
    assert on_load(half, NOW) is half
    closed = new_health("p", NOW)
    assert on_load(closed, NOW) is closed


# --- half_open'da deneme olmayan eski çağrı (düzeltme turu) ---------------------------------


def _half_open() -> ProviderHealth:
    opened = on_failure(
        new_health("p", NOW), _res("quota_limit", quota_scope="window"), CFG, NOW, probe=True
    )
    half = tick(opened, NOW + timedelta(seconds=900))
    assert half.state == "half_open" and half.consecutive_failures == 1
    return half


@pytest.mark.parametrize("kind", ["timeout", "crash", "schema_error", "unavailable"])
def test_half_open_stale_non_probe_result_changes_nothing(kind: ErrorKind) -> None:
    half = _half_open()
    t = NOW + timedelta(seconds=901)
    assert on_failure(half, _res(kind), CFG, t, probe=False) is half
    assert on_failure(half, _res("quota_limit"), CFG, t, probe=False) is half  # sıfırlama anı yok
    assert on_success(half, t, probe=False) is half


def test_half_open_stale_auth_escalates_and_late_quota_reopens_without_counter() -> None:
    half = _half_open()
    t = NOW + timedelta(seconds=901)
    auth = on_failure(half, _res("auth_error"), CFG, t, probe=False)
    assert auth.permanent and auth.consecutive_failures == 1
    past = t - timedelta(seconds=1)
    assert on_failure(half, _res("quota_limit", quota_resets_at=past), CFG, t, probe=False) is half
    later = t + timedelta(seconds=300)
    ext = on_failure(half, _res("quota_limit", quota_resets_at=later), CFG, t, probe=False)
    assert ext.state == "open" and ext.cooldown_until == later
    assert ext.consecutive_failures == 1 and ext.opened_at == half.opened_at


def test_half_open_probe_result_still_decides() -> None:
    half = _half_open()
    t = NOW + timedelta(seconds=901)
    assert on_success(half, t, probe=True).state == "closed"
    assert on_failure(half, _res("timeout"), CFG, t, probe=True).state == "closed"
    again = on_failure(half, _res("unavailable"), CFG, t, probe=True)
    assert again.state == "open" and again.consecutive_failures == 2


def test_non_utc_aware_now_is_handled() -> None:
    plus3 = timezone(timedelta(hours=3))
    opened = on_failure(
        new_health("p", NOW), _res("unavailable"), CFG, NOW.astimezone(plus3), probe=True
    )
    assert opened.cooldown_until == NOW + timedelta(seconds=60)
    assert opened.cooldown_until is not None and opened.cooldown_until.utcoffset() == timedelta(0)
    assert tick(opened, (NOW + timedelta(seconds=59)).astimezone(plus3)) is opened
    half = tick(opened, (NOW + timedelta(seconds=60)).astimezone(plus3))
    assert half.state == "half_open" and half.updated_at.utcoffset() == timedelta(0)


# --- deneme sürerken eski auth sonucu (cila turu) -------------------------------------------


def test_half_open_stale_auth_during_probe_only_records_error() -> None:
    half = _half_open()
    t = NOW + timedelta(seconds=901)
    stale = _res("auth_error", error_detail="eski oturum")
    rec = on_failure(half, stale, CFG, t, probe=False, probe_in_flight=True)
    assert rec.state == "half_open" and not rec.permanent
    assert rec.last_error == "eski oturum" and rec.reason == half.reason
    assert rec.consecutive_failures == half.consecutive_failures
    assert on_failure(rec, stale, CFG, t, probe=False, probe_in_flight=True) is rec  # aynı metin
    # ardından gelen başarılı deneme devreyi kapatır (eskiden yok sayılırdı)
    assert on_success(rec, t, probe=True).state == "closed"
    # deneme de auth dönerse devre süresiz açılır
    assert on_failure(rec, _res("auth_error"), CFG, t, probe=True).permanent


def test_open_stale_auth_still_escalates_regardless_of_probe_flag() -> None:
    opened = on_failure(new_health("p", NOW), _res("unavailable"), CFG, NOW, probe=False)
    t = NOW + timedelta(seconds=1)
    auth = on_failure(opened, _res("auth_error"), CFG, t, probe=False, probe_in_flight=True)
    assert auth.permanent  # deneme yokken (open) yükseltme aynen kalır
    half = _half_open()
    no_probe = on_failure(half, _res("auth_error"), CFG, t, probe=False, probe_in_flight=False)
    assert no_probe.permanent


def test_probe_parameter_is_required_keyword() -> None:
    import inspect

    for fn in (on_failure, on_success):
        param = inspect.signature(fn).parameters["probe"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is inspect.Parameter.empty
