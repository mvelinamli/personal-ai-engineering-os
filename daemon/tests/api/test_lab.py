from datetime import UTC, datetime, timedelta

import pytest

from aios_daemon.contracts.telemetry import ExecutionTelemetry
from tests.api.conftest import Daemon

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _t(i: int, **kw: object) -> ExecutionTelemetry:
    base: dict[str, object] = {
        "event_id": f"e{i}",
        "run_id": "r1",
        "project_name": "demo",
        "project_lang": "python",
        "role": "worker",
        "task_category": "feature",
        "attempt": 1,
        "provider": "claude",
        "model_family": "claude",
        "model_name": "m1",
        "started_at": T0 + timedelta(days=i),
        "duration_ms": 100,
        "prompt_chars": 10,
        "tokens_in": 10,
        "tokens_out": 5,
        "process_exit_code": 0,
        "schema_valid": True,
    }
    base.update(kw)
    return ExecutionTelemetry.model_validate(base)


def _seed(d: Daemon) -> None:
    d.state.lab_store.record_many(
        [
            _t(0, duration_ms=100),
            _t(1, duration_ms=300, failure_tag="timeout"),
            _t(2, duration_ms=200, tokens_in=None),
            _t(3, role="verifier", verify_tier="full", provider="codex", model_name="m2"),
            _t(4, project_name="other", role="verifier", verify_tier="light"),
        ]
    )


def test_requires_token(daemon: Daemon) -> None:
    assert daemon.client.get("/api/lab/models").status_code == 401
    assert daemon.client.get("/api/lab/executions").status_code == 401


def test_models_aggregates(daemon: Daemon) -> None:
    _seed(daemon)
    r = daemon.client.get("/api/lab/models", headers=daemon.auth, params={"role": "worker"})
    assert r.status_code == 200
    (row,) = r.json()["models"]
    assert row["provider"] == "claude" and row["calls"] == 3
    assert abs(row["success_rate"] - 2 / 3) < 1e-9
    assert row["avg_duration_ms"] == 200 and row["median_duration_ms"] == 200
    assert row["tokens_in"] == 20 and row["tokens_out"] == 15
    assert row["verify_tiers"] == {"skip": 0, "light": 0, "full": 0}


def test_models_filters(daemon: Daemon) -> None:
    _seed(daemon)
    r = daemon.client.get("/api/lab/models", headers=daemon.auth, params={"project": "demo"})
    assert {(m["provider"], m["role"]) for m in r.json()["models"]} == {
        ("claude", "worker"),
        ("codex", "verifier"),
    }
    since = (T0 + timedelta(days=3)).isoformat()
    r = daemon.client.get("/api/lab/models", headers=daemon.auth, params={"since": since})
    models = r.json()["models"]
    assert sum(m["calls"] for m in models) == 2
    full = next(m for m in models if m["provider"] == "codex")
    assert full["verify_tiers"]["full"] == 1


def test_executions_paging_and_filters(daemon: Daemon) -> None:
    _seed(daemon)
    r = daemon.client.get(
        "/api/lab/executions", headers=daemon.auth, params={"limit": 2, "offset": 0}
    )
    body = r.json()
    assert body["total"] == 5 and body["limit"] == 2
    assert [i["event_id"] for i in body["items"]] == ["e4", "e3"]
    r = daemon.client.get(
        "/api/lab/executions", headers=daemon.auth, params={"limit": 2, "offset": 4}
    )
    assert [i["event_id"] for i in r.json()["items"]] == ["e0"]
    r = daemon.client.get("/api/lab/executions", headers=daemon.auth, params={"role": "verifier"})
    assert r.json()["total"] == 2
    r = daemon.client.get("/api/lab/executions", headers=daemon.auth, params={"project": "other"})
    assert [i["event_id"] for i in r.json()["items"]] == ["e4"]


def test_executions_limit_cap(daemon: Daemon) -> None:
    for limit in (501, 0):
        r = daemon.client.get("/api/lab/executions", headers=daemon.auth, params={"limit": limit})
        assert r.status_code == 422
    assert (
        daemon.client.get(
            "/api/lab/executions", headers=daemon.auth, params={"limit": 500}
        ).status_code
        == 200
    )


def test_lane_filter_default_primary_and_shadow(daemon: Daemon) -> None:
    daemon.state.lab_store.record_many(
        [
            _t(0),
            _t(1, lane="shadow", experiment_id="x1", model_name="shadow_m"),
        ]
    )
    models = daemon.client.get("/api/lab/models", headers=daemon.auth).json()["models"]
    assert [m["model_name"] for m in models] == ["m1"]  # varsayılan: primary
    models = daemon.client.get("/api/lab/models?lane=shadow", headers=daemon.auth).json()["models"]
    assert [m["model_name"] for m in models] == ["shadow_m"]
    items = daemon.client.get("/api/lab/executions", headers=daemon.auth).json()["items"]
    assert [i["event_id"] for i in items] == ["e0"]
    r = daemon.client.get("/api/lab/executions?lane=shadow", headers=daemon.auth).json()
    assert [i["event_id"] for i in r["items"]] == ["e1"] and r["total"] == 1


@pytest.mark.parametrize("path", ["/api/lab/executions", "/api/lab/shadow"])
def test_offset_upper_bound_is_422(daemon: Daemon, path: str) -> None:
    for off in (2**70, 2**31):
        r = daemon.client.get(path, headers=daemon.auth, params={"offset": off})
        assert r.status_code == 422, off
    r = daemon.client.get(path, headers=daemon.auth, params={"offset": 2**31 - 1})
    assert r.status_code == 200
