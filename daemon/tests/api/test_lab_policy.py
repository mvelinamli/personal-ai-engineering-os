"""Lab REST uçları (ADR-007 D11): istatistik, gölge, danışman, politika uygula/geri al/anahtar.

Politika dosyası gerçek YAML'dır (ruamel gidiş-dönüş); danışman raporları depoya doğrudan
yazılır (kural motoru `test_advisor`'da sınanır) — burada uçlar, hata eşlemesi ve etkinleşme.
"""

import hashlib
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from aios_daemon.contracts.lab import AdvisorReport, PolicyMutation
from tests.api.conftest import BASE_URL, Daemon, build_app, make_settings
from tests.api.test_runs import add_project
from tests.e2e.helpers import make_policy

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
LAB_PATHS = (
    "/api/lab/stats",
    "/api/lab/shadow",
    "/api/lab/shadow/status",
    "/api/lab/policy",
    "/api/lab/policy/revisions",
    "/api/lab/advisor/reports/x",
)


def mut(mid: str, path: str, old: str | None, new: str, group: str | None = None) -> PolicyMutation:
    return PolicyMutation(
        mutation_id=mid,
        group_id=group,
        rule_id="R1",
        yaml_path=path,
        old_value=old,
        new_value=new,
        supporting_metric="m",
        window="son 30 gün",
        based_on_policy_revision="e2e",
        expected_impact="e",
        risk="r",
        rollback_hint="h",
    )


REPORT = AdvisorReport(
    report_id="rep1",
    based_on_policy_revision="e2e",
    snapshot_hash="abc",
    executive_summary="s",
    mutations=[
        mut("m1", "routing_rules.by_category.docs", '"coder_light"', '"coder_standard"'),
        mut("m2", "verification.max_findings", "4", "3"),
        mut(
            "g1a",
            "profiles.lab_test_x",
            None,
            '{"primary": {"provider": "claude", "model": "m"}, "fallback": []}',
            group="g1",
        ),
        mut("g1b", "routing_rules.by_category.test", '"coder_standard"', '"lab_test_x"', "g1"),
        mut("stale", "verification.skip_max_changed_lines", "9999", "10"),
        mut("forbidden", "verification.max_attempts", "2", "3"),
    ],
)


@pytest.fixture
def lab(tmp_path: Path) -> Iterator[Daemon]:
    settings = make_settings(tmp_path)
    Path(settings.routing_policy_path).write_text(
        yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
            make_policy().model_dump(mode="json"), sort_keys=False
        ),
        encoding="utf-8",
    )
    app = build_app(tmp_path, settings)
    with TestClient(app, base_url=BASE_URL) as client:
        d = Daemon(client=client, app=app, tmp_path=tmp_path)
        d.state.lab_store.save_advisor_report(REPORT, NOW)
        yield d


def base(d: Daemon) -> dict[str, str]:
    doc = d.client.get("/api/lab/policy", headers=d.auth).json()
    return {"base_revision": doc["revision"], "base_sha256": doc["sha256"]}


def apply(d: Daemon, ids: list[str], group: str | None = None, **over: Any) -> Any:
    body: dict[str, Any] = {"report_id": "rep1", "mutation_ids": ids, **base(d)}
    if group is not None:
        body["group_id"] = group
    body.update(over)
    return d.client.post("/api/lab/policy/apply", json=body, headers=d.auth)


def test_all_lab_routes_need_token(lab: Daemon) -> None:
    for path in LAB_PATHS:
        assert lab.client.get(path).status_code == 401, path
    for path in ("/api/lab/advisor/analyze", "/api/lab/policy/apply", "/api/lab/shadow/toggle"):
        assert lab.client.post(path, json={}).status_code == 401, path


def test_openapi_documents_lab_endpoints(lab: Daemon) -> None:
    spec = lab.client.get("/openapi.json", headers=lab.auth)
    # docs/openapi yolu kapalı olabilir: şema doğrudan uygulamadan alınır.
    schema = lab.app.openapi() if spec.status_code != 200 else spec.json()
    paths = schema["paths"]
    for p in (
        "/api/lab/stats",
        "/api/lab/shadow",
        "/api/lab/shadow/status",
        "/api/lab/shadow/toggle",
        "/api/lab/advisor/analyze",
        "/api/lab/advisor/reports/{report_id}",
        "/api/lab/policy",
        "/api/lab/policy/revisions",
        "/api/lab/policy/apply",
        "/api/lab/policy/rollback/{revision}",
    ):
        assert p in paths, p
    assert {"409", "422", "404"} <= set(paths["/api/lab/policy/apply"]["post"]["responses"])


# --- istatistik / gölge ---------------------------------------------------------------------------


def test_stats_snapshot_and_validation(lab: Daemon) -> None:
    r = lab.client.get("/api/lab/stats", headers=lab.auth, params={"days": 7})
    assert r.status_code == 200
    body = r.json()
    assert body["window_days"] == 7 and body["snapshot_hash"]
    again = lab.client.get("/api/lab/stats", headers=lab.auth, params={"days": 7}).json()
    assert again["snapshot_hash"] == body["snapshot_hash"]  # deterministik
    bad = lab.client.get("/api/lab/stats", headers=lab.auth, params={"days": 0})
    assert bad.status_code == 422 and bad.json()["code"] == "validation_error"


def test_shadow_list_and_status(lab: Daemon) -> None:
    page = lab.client.get("/api/lab/shadow", headers=lab.auth).json()
    assert page["items"] == [] and page["total"] == 0 and page["leaderboard"] == []
    st = lab.client.get("/api/lab/shadow/status", headers=lab.auth).json()
    assert st["enabled"] is False and st["max_per_day"] == 3
    assert st["today_count"] == 0 and st["queue_len"] == 0
    assert st["running"] is None and st["last_skip_reason"] is None
    assert (
        lab.client.get("/api/lab/shadow", headers=lab.auth, params={"limit": 0}).status_code == 422
    )


# --- danışman -------------------------------------------------------------------------------------


def test_analyze_is_idempotent_and_persisted(lab: Daemon) -> None:
    r1 = lab.client.post("/api/lab/advisor/analyze", json={"days": 30}, headers=lab.auth)
    assert r1.status_code == 200
    rep = r1.json()
    r2 = lab.client.post("/api/lab/advisor/analyze", json={"days": 30}, headers=lab.auth)
    assert r2.json()["report_id"] == rep["report_id"]
    got = lab.client.get(f"/api/lab/advisor/reports/{rep['report_id']}", headers=lab.auth)
    assert got.status_code == 200 and got.json() == rep
    assert rep["based_on_policy_revision"] == "e2e"
    forbidden = ("max_attempts", "require_cross_family", "block_on_severities", "lab_experiments")
    for m in rep["mutations"]:
        assert not any(f in m["yaml_path"] for f in forbidden)


def test_analyze_validation_and_unknown_report(lab: Daemon) -> None:
    r = lab.client.post("/api/lab/advisor/analyze", json={"days": 0}, headers=lab.auth)
    assert r.status_code == 422
    r = lab.client.get("/api/lab/advisor/reports/yok", headers=lab.auth)
    assert r.status_code == 404 and r.json()["code"] == "not_found"


# --- politika uygula ------------------------------------------------------------------------------


def test_apply_single_activates_for_new_runs_only(lab: Daemon) -> None:
    pid, _ = add_project(lab)
    hub = lab.state.hub
    orch = hub.orchestrator(pid)  # apply'dan ÖNCE kurulmuş orkestratör da yeni politikayı alır
    assert orch.policy.routing_rules.by_category["docs"] == "coder_light"
    old_policy = hub.policy
    r = apply(lab, ["m1"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"]["revision"] == "lab-v1"
    assert body["revision"]["source"] == "advisor" and body["revision"]["report_id"] == "rep1"
    raw = Path(lab.state.settings.routing_policy_path).read_bytes()  # CRLF çevirisi olmadan
    assert body["document"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert hub.policy.policy_revision == "lab-v1"
    assert hub.policy.routing_rules.by_category["docs"] == "coder_standard"
    assert orch.policy is hub.policy
    assert lab.state.policy is hub.policy
    # süren koşunun anlık görüntüsü eski politikayla kalır
    assert old_policy.routing_rules.by_category["docs"] == "coder_light"
    revs = lab.client.get("/api/lab/policy/revisions", headers=lab.auth).json()["items"]
    assert [x["revision"] for x in revs] == ["lab-v1"]
    # yedek 0600
    (backup,) = (lab.tmp_path / ".aios" / "policy_history").glob("routing_policy.e2e.*.yaml")
    if sys.platform != "win32":  # POSIX kip bitleri (ADR-014)
        assert backup.stat().st_mode & 0o777 == 0o600


def test_running_run_keeps_policy_snapshot(lab: Daemon) -> None:
    pid, _ = add_project(lab)
    r = lab.client.post("/api/runs", json={"project_id": pid, "request": "x"}, headers=lab.auth)
    run_id = r.json()["run_id"]
    orch = lab.state.hub.orchestrator_for_run(run_id)
    ctx = orch._runs[run_id]  # pyright: ignore[reportPrivateUsage]
    assert apply(lab, ["m1"]).status_code == 200
    assert ctx.policy.policy_revision == "e2e"  # süren koşu eski anlık görüntüyle
    assert orch.policy.policy_revision == "lab-v1"  # yeni koşular yeni politikayla


def test_apply_group_is_atomic(lab: Daemon) -> None:
    r = apply(lab, ["g1a", "g1b"], group="g1")
    assert r.status_code == 200, r.text
    pol = lab.state.hub.policy
    assert "lab_test_x" in pol.profiles
    assert pol.routing_rules.by_category["test"] == "lab_test_x"
    # eksik üye → 422 ve diske dokunulmaz
    sha = base(lab)["base_sha256"]
    r = apply(lab, ["g1a"], group="g1")
    assert r.status_code == 422 and r.json()["code"] == "config_invalid"
    assert base(lab)["base_sha256"] == sha


def test_apply_error_mapping(lab: Daemon) -> None:
    sha = base(lab)["base_sha256"]
    # 409: eski sha, eski revizyon, eski old_value
    assert apply(lab, ["m1"], base_sha256="0" * 64).status_code == 409
    assert apply(lab, ["m1"], base_revision="lab-v99").status_code == 409
    r = apply(lab, ["stale"])
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    # 404: bilinmeyen rapor
    r = apply(lab, ["m1"], report_id="yok")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    # 422: yasak yol, raporda olmayan kimlik, grup üyesi tek başına, biçim hatası
    r = apply(lab, ["forbidden"])
    assert r.status_code == 422 and r.json()["code"] == "config_invalid"
    assert apply(lab, ["ghost"]).status_code == 422
    assert apply(lab, ["g1a"]).status_code == 422
    r = apply(lab, ["m1", "m2"])  # grup yokken iki öneri: toplu uygulama yok (K5 a)
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert apply(lab, ["m1"], base_sha256="xyz").status_code == 422
    assert base(lab)["base_sha256"] == sha  # hiçbiri diske yazmadı
    assert lab.client.get("/api/lab/policy/revisions", headers=lab.auth).json()["items"] == []
    assert lab.state.hub.policy.policy_revision == "e2e"


def test_apply_after_manual_edit_conflicts(lab: Daemon) -> None:
    b = base(lab)
    path = Path(lab.state.settings.routing_policy_path)
    path.write_text(path.read_text(encoding="utf-8") + "\n# elle düzenleme\n", encoding="utf-8")
    r = apply(lab, ["m1"], **b)
    assert r.status_code == 409


# --- geri alma ------------------------------------------------------------------------------------


def test_rollback_requires_lock_and_writes_new_revision(lab: Daemon) -> None:
    assert apply(lab, ["m1"]).status_code == 200
    # gövde zorunlu
    r = lab.client.post("/api/lab/policy/rollback/e2e", json={}, headers=lab.auth)
    assert r.status_code == 422
    # eski kilit → 409
    r = lab.client.post(
        "/api/lab/policy/rollback/e2e",
        json={"base_revision": "e2e", "base_sha256": "0" * 64},
        headers=lab.auth,
    )
    assert r.status_code == 409
    # yedeği olmayan revizyon → 404
    r = lab.client.post("/api/lab/policy/rollback/lab-v77", json=base(lab), headers=lab.auth)
    assert r.status_code == 404
    r = lab.client.post("/api/lab/policy/rollback/e2e", json=base(lab), headers=lab.auth)
    assert r.status_code == 200, r.text
    rev = r.json()["revision"]
    assert rev["revision"] == "lab-v2" and rev["source"] == "rollback"
    assert lab.state.hub.policy.routing_rules.by_category["docs"] == "coder_light"
    revs = lab.client.get("/api/lab/policy/revisions", headers=lab.auth).json()["items"]
    assert [x["revision"] for x in revs] == ["lab-v2", "lab-v1"]  # geçmiş silinmez


# --- gölge anahtarı -------------------------------------------------------------------------------


def test_toggle_shadow(lab: Daemon) -> None:
    r = lab.client.post(
        "/api/lab/shadow/toggle",
        json={"enabled": True, "sample_rate": 0.5, "max_per_day": 2, **base(lab)},
        headers=lab.auth,
    )
    assert r.status_code == 200, r.text
    assert r.json()["revision"]["source"] == "manual_toggle"
    le = lab.state.hub.policy.lab_experiments
    assert le.shadow_enabled and le.shadow_sample_rate == 0.5 and le.shadow_max_per_day == 2
    st = lab.client.get("/api/lab/shadow/status", headers=lab.auth).json()
    assert st["enabled"] is True and st["max_per_day"] == 2
    # değişiklik yok → 422; eski kilit → 409; aralık dışı → 422
    same = {"enabled": True, "sample_rate": 0.5, "max_per_day": 2, **base(lab)}
    assert lab.client.post("/api/lab/shadow/toggle", json=same, headers=lab.auth).status_code == 422
    stale = {"enabled": False, "base_revision": "e2e", "base_sha256": "0" * 64}
    assert (
        lab.client.post("/api/lab/shadow/toggle", json=stale, headers=lab.auth).status_code == 409
    )
    bad = {"enabled": True, "sample_rate": 1.5, **base(lab)}
    assert lab.client.post("/api/lab/shadow/toggle", json=bad, headers=lab.auth).status_code == 422


def test_policy_document(lab: Daemon) -> None:
    doc = lab.client.get("/api/lab/policy", headers=lab.auth).json()
    assert doc["revision"] == "e2e" and "coder_light" in doc["text"]
    assert doc["sha256"] == hashlib.sha256(doc["text"].encode()).hexdigest()


# --- eşzamanlılık, maskeleme, canlı revizyon ----------------------------------------


def test_concurrent_apply_one_wins_other_409(lab: Daemon) -> None:
    from concurrent.futures import ThreadPoolExecutor

    b = base(lab)
    body = {"report_id": "rep1", "mutation_ids": ["m1"], **b}

    def go() -> int:
        return lab.client.post("/api/lab/policy/apply", json=body, headers=lab.auth).status_code

    with ThreadPoolExecutor(2) as ex:
        codes = sorted(f.result() for f in [ex.submit(go), ex.submit(go)])
    assert codes == [200, 409]


def test_broken_disk_policy_422_masks_path(lab: Daemon) -> None:
    path = Path(lab.state.settings.routing_policy_path)
    path.write_text("policy_revision: [unclosed\n", encoding="utf-8")
    for url in ("/api/lab/stats", "/api/lab/policy"):
        r = lab.client.get(url, headers=lab.auth)
        assert r.status_code == 422, (url, r.text)
        msg = r.json()["message"]
        assert str(path.parent) not in msg and str(path) not in msg, msg


def test_policy_live_revision_diverges_after_manual_edit(lab: Daemon) -> None:
    doc = lab.client.get("/api/lab/policy", headers=lab.auth).json()
    assert doc["live_revision"] == doc["revision"] == "e2e"
    path = Path(lab.state.settings.routing_policy_path)
    path.write_text(
        path.read_text(encoding="utf-8").replace("policy_revision: e2e", "policy_revision: manual"),
        encoding="utf-8",
    )
    doc = lab.client.get("/api/lab/policy", headers=lab.auth).json()
    assert doc["revision"] == "manual" and doc["live_revision"] == "e2e"
    r = lab.client.post(
        "/api/lab/shadow/toggle", json={"enabled": True, **base(lab)}, headers=lab.auth
    )
    assert r.status_code == 200, r.text
    assert r.json()["document"]["live_revision"] == r.json()["revision"]["revision"]


def test_openapi_policy_documents_422(lab: Daemon) -> None:
    spec = lab.client.get("/openapi.json", headers=lab.auth)
    if spec.status_code != 200:
        pytest.skip("openapi kapalı")
    paths = spec.json()["paths"]
    assert "422" in paths["/api/lab/policy"]["get"]["responses"]
