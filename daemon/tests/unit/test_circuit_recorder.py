"""ADR-007 D7 (eksik 6): havuz devre olayları → lab.db circuit_events (core kancası)."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.core.orchestrator import CircuitEventRecorder
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter, mock_result
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.store import LabStore

T0 = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_transitions_tracked_and_non_circuit_events_ignored(tmp_path: Path) -> None:
    lab = LabStore(tmp_path / "lab.db")
    clock = iter([T0, T0 + timedelta(minutes=5), T0 + timedelta(minutes=6)])
    rec = CircuitEventRecorder(lab, now=lambda: next(clock))
    until = (T0 + timedelta(minutes=5)).isoformat()
    rec({"type": "pool.fallback", "provider": "claude"})
    rec(
        {
            "type": "quota.circuit_opened",
            "provider": "claude",
            "reason": "quota_limit",
            "state": "open",
            "quota_scope": "window",
            "cooldown_until": until,
        }
    )
    rec({"type": "pool.circuit_half_open", "provider": "claude", "reason": "quota_limit"})
    rec({"type": "pool.circuit_closed", "provider": "claude", "reason": "none"})
    got = [(e.from_state, e.to_state, e.reason) for e in lab.fetch_circuit_events()]
    assert got == [
        ("closed", "open", "quota_limit"),
        ("open", "half_open", "quota_limit"),
        ("half_open", "closed", "none"),
    ]
    first = lab.fetch_circuit_events()[0]
    assert first.quota_scope == "window" and first.cooldown_until == T0 + timedelta(minutes=5)
    assert first.at == T0
    lab.close()


def test_seeded_from_persisted_health_and_explicit_from_state(tmp_path: Path) -> None:
    lab = LabStore(tmp_path / "lab.db")
    seed = ProviderHealth(
        provider="codex",
        state="open",
        reason="unavailable",
        cooldown_until=T0 + timedelta(minutes=1),
        consecutive_failures=1,
        opened_at=T0,
        updated_at=T0,
    )
    rec = CircuitEventRecorder(lab, now=lambda: T0, initial=[seed])
    ev = rec.to_event({"type": "pool.circuit_opened", "provider": "codex", "reason": "auth_error"})
    assert ev is not None and (ev.from_state, ev.to_state) == ("open", "open")
    ev2 = rec.to_event(
        {"type": "pool.circuit_closed", "provider": "x", "reason": "none", "from_state": "open"}
    )
    assert ev2 is not None and ev2.from_state == "open"
    lab.close()


def test_write_errors_are_swallowed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    lab = LabStore(tmp_path / "lab.db")
    lab.close()  # kapalı depo: yazma hatası
    rec = CircuitEventRecorder(lab, now=lambda: T0)
    rec({"type": "pool.circuit_opened", "provider": "p", "reason": "unavailable"})
    rec({"type": "pool.circuit_opened", "provider": "p", "reason": "bilinmeyen-tür"})
    assert "could not write circuit_events" in caplog.text


def test_real_pool_events_feed_recorder(tmp_path: Path) -> None:
    """Havuzun gerçek olay yüküyle (P/D adımlarında küresel aboneliğe bağlanacak geri çağırma)."""
    lab = LabStore(tmp_path / "lab.db")
    rec = CircuitEventRecorder(lab, now=lambda: T0)
    ad = MockAdapter("a", "anthropic", script=[mock_result("a", error_kind="unavailable")])
    events: list[dict[str, Any]] = []

    def sink(ev: dict[str, Any]) -> None:
        events.append(ev)
        rec(ev)

    pool = ProviderPool(
        dict[str, ProviderAdapter]({"a": ad}),
        {"a": ProviderConfig(driver="mock", models={"m": "mm"})},
        now=lambda: T0,
        on_event=sink,
    )
    req = InvokeRequest(prompt="x", workdir=tmp_path, mode="text_only")
    asyncio.run(pool.invoke(Profile(primary=ModelRef(provider="a", model="m")), req))
    [ev] = lab.fetch_circuit_events()
    assert (ev.provider, ev.from_state, ev.to_state, ev.reason) == (
        "a",
        "closed",
        "open",
        "unavailable",
    )
    assert any(e["type"] == "pool.circuit_opened" for e in events)
    lab.close()


def test_pool_payload_from_state_and_updated_at_are_used(tmp_path: Path) -> None:
    """Havuz yükü `from_state` + `updated_at` taşır; kayıt anı havuzun geçiş anıdır (kendi
    saati değil). `open → open` (soğuma uzatma) bilinçli olarak kaydedilir."""
    lab = LabStore(tmp_path / "lab.db")
    t_pool = T0 + timedelta(hours=1)
    rec = CircuitEventRecorder(lab, now=lambda: T0)
    err = mock_result("a", error_kind="unavailable")
    ad = MockAdapter("a", "anthropic", script=[err, err])
    events: list[dict[str, Any]] = []

    def sink(ev: dict[str, Any]) -> None:
        events.append(ev)
        rec(ev)

    pool = ProviderPool(
        dict[str, ProviderAdapter]({"a": ad}),
        {"a": ProviderConfig(driver="mock", models={"m": "mm"})},
        now=lambda: t_pool,
        on_event=sink,
    )
    req = InvokeRequest(prompt="x", workdir=tmp_path, mode="text_only")
    asyncio.run(pool.invoke(Profile(primary=ModelRef(provider="a", model="m")), req))
    opened = [e for e in events if e["type"] == "pool.circuit_opened"]
    assert opened[0]["from_state"] == "closed"
    assert opened[0]["updated_at"] == t_pool.isoformat()
    assert opened[0]["lane"] == "primary"
    [ev] = lab.fetch_circuit_events()
    assert ev.at == t_pool and ev.from_state == "closed"
    # Açık devreye elle kayıt: open → open (izlenen durum) kaydedilir.
    rec({"type": "pool.circuit_opened", "provider": "a", "reason": "unavailable"})
    got = sorted((e.from_state, e.to_state) for e in lab.fetch_circuit_events())
    assert got == [("closed", "open"), ("open", "open")]
    lab.close()


def test_closed_without_history_defaults_to_open(tmp_path: Path) -> None:
    lab = LabStore(tmp_path / "lab.db")
    rec = CircuitEventRecorder(lab, now=lambda: T0)
    ev = rec.to_event({"type": "pool.circuit_closed", "provider": "z", "reason": "none"})
    assert ev is not None and (ev.from_state, ev.to_state) == ("open", "closed")
    assert ev.at == T0  # updated_at yok → enjekte edilen saat
    bad = rec.to_event(
        {"type": "pool.circuit_opened", "provider": "z", "updated_at": "dün", "reason": "none"}
    )
    assert bad is not None and bad.at == T0 and bad.from_state == "closed"
    lab.close()
