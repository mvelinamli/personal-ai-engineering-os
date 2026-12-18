"""Faz 7 G (ADR-007 DoD 2–3): sentetik lab.db → istatistik → danışman → uygula/geri al.

Gerçek REST uygulaması (lifespan, PolicyManager, hub), gerçek YAML dosyası ve gerçek SQLite;
adaptörler MockAdapter — danışman 0 token olduğundan hiçbirinin çağrılmaması beklenir.
"""

import hashlib
import json
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from aios_daemon.api.app import PoolWiring, create_app
from aios_daemon.contracts.config import AppConfig, ModelRef, Profile
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from tests.api.conftest import BASE_URL, Daemon, empty_env, make_settings
from tests.api.test_runs import add_project
from tests.e2e.helpers import make_policy
from tests.fixtures import lab_synthetic as syn

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
FORBIDDEN = ("max_attempts", "require_cross_family", "block_on_severities", "lab_experiments")
SONNET = ModelRef(provider="claude", model="claude-sonnet")
OPUS = ModelRef(provider="claude", model="claude-opus")


class Env:
    def __init__(self, d: Daemon, adapters: dict[str, MockAdapter]) -> None:
        self.d = d
        self.adapters = adapters

    def llm_calls(self) -> int:
        return sum(len(a.calls) for a in self.adapters.values())


def _seed(d: Daemon) -> None:
    store = d.state.lab_store
    for i in range(syn.N_RUNS):
        store.record_many(syn.telemetry(i))
        store.record_task_outcome(syn.outcome(i))
    for e in syn.experiments():
        store.record_shadow_experiment(e)
    for ev in syn.circuit_events():
        store.record_circuit_event(ev)


def _policy_text(*, docs_to_opus: bool) -> str:
    pol = make_policy()
    pol.profiles["coder_standard"] = Profile(primary=SONNET)
    pol.profiles["coder_opus"] = Profile(primary=OPUS)
    rules = pol.routing_rules.by_category
    if docs_to_opus:
        rules["docs"] = "coder_opus"  # R1 hedef profili yönlendirmede: tek öneri (grupsuz)
    return yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
        pol.model_dump(mode="json"), sort_keys=False
    )


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    adapters: dict[str, MockAdapter] = {}

    def factory(app_cfg: AppConfig, e: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
        del e
        for name in app_cfg.providers:
            adapters[name] = MockAdapter(name, delay=30)
        return ProviderPool(
            dict[str, ProviderAdapter](adapters),
            app_cfg.providers,
            now=wiring.now,
            persistence=wiring.persistence,
        )

    settings = make_settings(tmp_path)
    cfg_path = tmp_path / ".aios" / "config.yaml"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["providers"]["claude"]["models"] = {
        "m": "mock",
        "claude-sonnet": "mock-sonnet",
        "claude-opus": "mock-opus",
    }
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    Path(settings.routing_policy_path).write_text(_policy_text(docs_to_opus=True), encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    app = create_app(
        settings,
        config_path=tmp_path / ".aios" / "config.yaml",
        pool_factory=factory,
        env_factory=empty_env,
        aios_home=tmp_path / ".aios",
        home=home,
        now=lambda: NOW,
    )
    with TestClient(app, base_url=BASE_URL) as client:
        d = Daemon(client=client, app=app, tmp_path=tmp_path)
        _seed(d)
        yield Env(d, adapters)


def _lock(d: Daemon) -> dict[str, str]:
    doc = d.client.get("/api/lab/policy", headers=d.auth).json()
    return {"base_revision": doc["revision"], "base_sha256": doc["sha256"]}


def _analyze(d: Daemon) -> dict[str, Any]:
    r = d.client.post("/api/lab/advisor/analyze", json={"days": 30}, headers=d.auth)
    assert r.status_code == 200, r.text
    return r.json()


def _apply(d: Daemon, report: dict[str, Any], ids: list[str], **over: Any) -> Any:
    body: dict[str, Any] = {"report_id": report["report_id"], "mutation_ids": ids, **_lock(d)}
    body.update(over)
    return d.client.post("/api/lab/policy/apply", json=body, headers=d.auth)


def _feature_route(d: Daemon) -> str:
    return d.state.hub.policy.routing_rules.by_category["feature"]


# --- DoD 2: istatistik -----------------------------------------------------------------------


def test_stats_from_synthetic_db_expected_rates_and_insufficient(env: Env) -> None:
    d = env.d
    snap = d.client.get("/api/lab/stats", headers=d.auth, params={"days": 30}).json()
    again = d.client.get("/api/lab/stats", headers=d.auth, params={"days": 30}).json()
    assert snap["snapshot_hash"] == again["snapshot_hash"]  # deterministik
    feature = next(s for s in snap["shadow"] if s["task_category"] == "feature")
    assert feature["n"] == 20 and feature["insufficient_data"] is False
    assert feature["candidate_fpy"]["k"] == 17 and feature["primary_fpy"]["k"] == 10
    assert feature["parity"]["k"] == 19
    bugfix = next(s for s in snap["shadow"] if s["task_category"] == "bugfix")
    assert bugfix["n"] == 6 and bugfix["insufficient_data"] is True  # n<10
    assert bugfix["candidate_fpy"]["insufficient_data"] is True
    assert env.llm_calls() == 0


# --- DoD 3: danışman + politika --------------------------------------------------------------


def test_analyze_idempotent_zero_tokens_no_forbidden_and_min_samples(env: Env) -> None:
    d = env.d
    rep = _analyze(d)
    assert _analyze(d)["report_id"] == rep["report_id"]  # report_id idempotensi
    assert rep["mutations"], "en az bir geçerli PolicyMutation (R1)"
    assert all(m["rule_id"] in ("R1", "R1b", "R2", "R3") for m in rep["mutations"])
    for m in rep["mutations"]:
        assert not any(f in m["yaml_path"] for f in FORBIDDEN)
        assert m["based_on_policy_revision"] == "e2e"
    # n<20 dilimden (bugfix, n=6) öneri üretilmez
    assert not any(m["yaml_path"].endswith("by_category.bugfix") for m in rep["mutations"])
    assert env.llm_calls() == 0  # 0 token: hiçbir adaptör çağrılmadı
    got = d.client.get(f"/api/lab/advisor/reports/{rep['report_id']}", headers=d.auth)
    assert got.json() == rep


def test_apply_single_new_revision_backup_runs_db_and_live_snapshot(env: Env) -> None:
    d = env.d
    rep = _analyze(d)
    single = [m for m in rep["mutations"] if m["group_id"] is None]
    assert len(single) == 1 and single[0]["yaml_path"] == "routing_rules.by_category.feature"
    assert single[0]["new_value"] == '"coder_opus"'
    assert env.llm_calls() == 0  # analiz 0 token; aşağıdaki koşular yalnız triyaj çağırır
    pid, _ = add_project(d)
    r = d.client.post("/api/runs", json={"project_id": pid, "request": "x"}, headers=d.auth)
    old_run = r.json()["run_id"]
    old_orch = d.state.hub.orchestrator_for_run(old_run)
    old_ctx = old_orch._runs[old_run]  # pyright: ignore[reportPrivateUsage]
    before_sha = _lock(d)["base_sha256"]
    res = _apply(d, rep, [single[0]["mutation_id"]])
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["revision"]["revision"] == "lab-v1" and body["revision"]["source"] == "advisor"
    # dosya yeni revizyon
    path = Path(d.state.settings.routing_policy_path)
    assert body["document"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert body["document"]["sha256"] != before_sha
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["policy_revision"] == "lab-v1"
    assert _feature_route(d) == "coder_opus"
    # yedek 0600
    (backup,) = (d.tmp_path / ".aios" / "policy_history").glob("routing_policy.e2e.*.yaml")
    assert backup.stat().st_mode & 0o777 == 0o600
    # runs.db policy_revisions
    revs = d.state.run_store.list_policy_revisions()
    assert revs[0].revision == "lab-v1"
    # süren koşu eskisini korur, yeni koşu yenisini alır
    assert old_ctx.policy.policy_revision == "e2e"
    assert old_ctx.policy.routing_rules.by_category["feature"] == "coder_standard"
    r2 = d.client.post("/api/runs", json={"project_id": pid, "request": "y"}, headers=d.auth)
    new_run = r2.json()["run_id"]
    new_orch = d.state.hub.orchestrator_for_run(new_run)
    new_ctx = new_orch._runs[new_run]  # pyright: ignore[reportPrivateUsage]
    assert new_ctx.policy.policy_revision == "lab-v1"
    assert new_ctx.policy.routing_rules.by_category["feature"] == "coder_opus"
    assert old_ctx.policy.policy_revision == "e2e"
    # geri al: önceki içerik yeni revizyon olarak
    rb = d.client.post("/api/lab/policy/rollback/e2e", json=_lock(d), headers=d.auth)
    assert rb.status_code == 200, rb.text
    assert rb.json()["revision"]["revision"] == "lab-v2"
    assert rb.json()["revision"]["source"] == "rollback"
    assert _feature_route(d) == "coder_standard"
    assert d.state.hub.policy.policy_revision == "lab-v2"
    listed = d.client.get("/api/lab/policy/revisions", headers=d.auth).json()["items"]
    assert [x["revision"] for x in listed] == ["lab-v2", "lab-v1"]


def test_group_applies_in_one_request_and_optimistic_lock(tmp_path: Path, env: Env) -> None:
    d = env.d
    Path(d.state.settings.routing_policy_path).write_text(
        _policy_text(docs_to_opus=False), encoding="utf-8"
    )
    rep = _analyze(d)
    group = [m for m in rep["mutations"] if m["group_id"] is not None]
    gid = group[0]["group_id"]
    assert len(group) == 2 and {m["group_id"] for m in group} == {gid}
    ids = [m["mutation_id"] for m in group]
    # üyelerden yalnız biri → reddedilir (grup bölünmez)
    assert _apply(d, rep, ids[:1], group_id=gid).status_code == 422
    stale = _lock(d)
    # eski kilit → 409 (elle düzenleme sonrası)
    path = Path(d.state.settings.routing_policy_path)
    path.write_text(path.read_text(encoding="utf-8") + "\n# elle\n", encoding="utf-8")
    r = d.client.post(
        "/api/lab/policy/apply",
        json={"report_id": rep["report_id"], "mutation_ids": ids, "group_id": gid, **stale},
        headers=d.auth,
    )
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    ok = _apply(d, rep, ids, group_id=gid)
    assert ok.status_code == 200, ok.text
    pol = d.state.hub.policy
    new_profile = pol.routing_rules.by_category["feature"]
    assert new_profile.startswith("lab_") and pol.profiles[new_profile].primary == OPUS
    assert env.llm_calls() == 0
