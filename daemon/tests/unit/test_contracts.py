import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from aios_daemon.contracts.blackboard import (
    GateResult,
    TaskContract,
    VerifierVerdict,
    WorkerReport,
)
from aios_daemon.contracts.control import DiffStats, FileChange, FixPacket, LoopDecision
from aios_daemon.contracts.drivers import InvokeResult
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.health import (
    LAST_ERROR_MAX_CHARS,
    ProviderHealth,
    ProviderHealthList,
    ProviderHealthView,
)
from aios_daemon.contracts.telemetry import ExecutionTelemetry


@pytest.mark.parametrize(
    "model",
    [
        TaskContract,
        WorkerReport,
        GateResult,
        VerifierVerdict,
        FixPacket,
        LoopDecision,
        OSEvent,
        ExecutionTelemetry,
        ProviderHealth,
        ProviderHealthList,
    ],
)
def test_models_emit_json_schema(model: type) -> None:
    schema = model.model_json_schema()  # type: ignore[attr-defined]
    assert schema["type"] == "object"
    json.dumps(schema)  # CLI'lara --json-schema / --output-schema olarak verilebilir


def test_worker_summary_is_capped() -> None:
    with pytest.raises(ValidationError):
        WorkerReport(
            task_id="W1",
            attempt=1,
            status="completed",
            summary="x" * 801,
            modified_files=[],
            decisions_made=[],
        )


def test_verdict_confidence_bounds() -> None:
    with pytest.raises(ValidationError):
        VerifierVerdict(
            task_id="W1", attempt=1, verdict="approve", confidence=1.5, criteria_met=[], summary=""
        )


def test_diffstats_helpers() -> None:
    d = DiffStats(
        files=[
            FileChange(path="a.py", added=3, deleted=2),
            FileChange(path="b.md", added=1, deleted=0),
        ],
        diff_hash="h",
    )
    assert d.changed_lines == 6
    assert d.paths == ["a.py", "b.md"]


# --- ADR-006 B0 ---------------------------------------------------------------------------------


def test_invoke_result_quota_scope_defaults_to_none() -> None:
    r = InvokeResult(provider="p", model="m", raw_output="", exit_code=1, duration_ms=1)
    assert r.quota_scope is None
    q = r.model_copy(update={"error_kind": "quota_limit", "quota_scope": "rate"})
    assert InvokeResult.model_validate(q.model_dump()).quota_scope == "rate"
    with pytest.raises(ValidationError):
        InvokeResult.model_validate({**r.model_dump(), "quota_scope": "daily"})


def test_provider_health_defaults_and_permanent() -> None:
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    h = ProviderHealth(provider="google_cli", updated_at=now)
    assert (h.state, h.reason, h.consecutive_failures, h.permanent) == ("closed", "none", 0, False)
    auth = h.evolve(state="open", reason="auth_error")
    assert auth.permanent
    timed = auth.evolve(cooldown_until=now + timedelta(minutes=5))
    assert not timed.permanent


def test_provider_health_is_frozen_and_evolve_revalidates() -> None:
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    h = ProviderHealth(provider="p", updated_at=now)
    with pytest.raises(ValidationError):
        h.state = "open"  # type: ignore[misc]
    # evolve tüm doğrulayıcıları yeniden çalıştırır (model_copy atlardı).
    assert len(h.evolve(last_error="x" * 900).last_error) == LAST_ERROR_MAX_CHARS
    with pytest.raises(ValidationError):
        h.evolve(updated_at=datetime(2026, 12, 14, 10, 0))
    plus3 = timezone(timedelta(hours=3))
    moved = h.evolve(updated_at=datetime(2026, 12, 14, 13, 0, tzinfo=plus3))
    assert moved.updated_at == now and moved.updated_at.utcoffset() == timedelta(0)
    assert h.updated_at == now  # özgün değişmedi


def test_provider_health_evolve_rejects_unknown_keys() -> None:
    # extra="forbid": yazım hatası (stat=) sessizce yutulmaz; tam sütunlu satır yine yüklenir.
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    h = ProviderHealth(provider="p", updated_at=now)
    with pytest.raises(ValidationError, match="stat"):
        h.evolve(stat="open")
    with pytest.raises(ValidationError):
        ProviderHealth.model_validate({"provider": "p", "updated_at": now, "extra_col": 1})
    assert ProviderHealth.model_validate(h.model_dump()) == h


_LATER = datetime(2026, 12, 15, tzinfo=UTC)


@pytest.mark.parametrize(
    "bad",
    [
        {"state": "closed", "cooldown_until": _LATER},
        {"state": "open", "reason": "timeout", "cooldown_until": _LATER},
        {"state": "open", "reason": "quota_limit"},  # süresiz yalnız auth
        {"reason": "unavailable", "quota_scope": "rate"},
    ],
)
def test_provider_health_state_consistency(bad: dict[str, object]) -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    with pytest.raises(ValidationError):
        ProviderHealth.model_validate({"provider": "p", "updated_at": now, **bad})


def test_provider_health_requires_aware_datetimes_and_normalizes_to_utc() -> None:
    with pytest.raises(ValidationError):
        ProviderHealth(provider="p", updated_at=datetime(2026, 12, 14, 10, 0))
    plus3 = timezone(timedelta(hours=3))
    h = ProviderHealth(
        provider="p",
        state="open",
        reason="quota_limit",
        quota_scope="window",
        cooldown_until=datetime(2026, 12, 14, 13, 0, tzinfo=plus3),
        updated_at=datetime(2026, 12, 14, 13, 0, tzinfo=plus3),
    )
    assert h.cooldown_until == datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    assert h.cooldown_until is not None and h.cooldown_until.utcoffset() == timedelta(0)
    # JSON gidiş-dönüşü (runs.db ISO-8601 metni) aynı anı verir.
    again = ProviderHealth.model_validate_json(h.model_dump_json())
    assert again == h


def test_provider_health_caps_last_error_and_rejects_bad_values() -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    h = ProviderHealth(provider="p", last_error="x" * 2000, updated_at=now)
    assert len(h.last_error) == LAST_ERROR_MAX_CHARS
    for bad in ({"state": "broken"}, {"consecutive_failures": -1}, {"provider": ""}):
        with pytest.raises(ValidationError):
            ProviderHealth.model_validate({"provider": "p", "updated_at": now, **bad})


def test_provider_health_list_shape() -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    view = ProviderHealthView(
        provider="google_cli",
        driver="google_gemini_cli",
        model_family="google",
        state="open",
        reason="quota_limit",
        quota_scope="window",
        cooldown_until=now + timedelta(seconds=90),
        cooldown_remaining_sec=90,
        permanent=False,
        active=False,
        binary_found=True,
        last_error="",
        updated_at=now,
    )
    body = ProviderHealthList(server_time=now, providers=[view])
    assert ProviderHealthList.model_validate_json(body.model_dump_json()) == body
    with pytest.raises(ValidationError):
        ProviderHealthView.model_validate({**view.model_dump(), "cooldown_remaining_sec": -1})


def test_provider_health_view_and_list_datetimes_are_aware_utc() -> None:
    plus3 = timezone(timedelta(hours=3))
    local = datetime(2026, 12, 14, 13, 0, tzinfo=plus3)
    utc = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    base = {
        "provider": "p",
        "driver": "mock",
        "model_family": "anthropic",
        "state": "open",
        "reason": "quota_limit",
        "quota_scope": "window",
        "cooldown_until": local,
        "cooldown_remaining_sec": 0,
        "permanent": False,
        "active": False,
        "binary_found": None,
        "last_error": "",
        "updated_at": local,
    }
    view = ProviderHealthView.model_validate(base)
    assert view.cooldown_until is not None and view.cooldown_until == utc
    assert view.cooldown_until.utcoffset() == timedelta(0)
    assert view.updated_at is not None and view.updated_at.utcoffset() == timedelta(0)
    body = ProviderHealthList(server_time=local, providers=[view])
    assert body.server_time == utc and body.server_time.utcoffset() == timedelta(0)
    naive = datetime(2026, 12, 14, 10, 0)
    for field in ("cooldown_until", "updated_at"):
        with pytest.raises(ValidationError):
            ProviderHealthView.model_validate({**base, field: naive})
    with pytest.raises(ValidationError):
        ProviderHealthList(server_time=naive, providers=[])
