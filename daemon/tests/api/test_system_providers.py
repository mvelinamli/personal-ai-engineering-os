"""``/api/system/providers*`` (ADR-011 D4): normal + kurulum modu, koruma, katman yazımı."""

import json
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aios_daemon.api.app import create_app
from aios_daemon.api.runtime import AppRuntime
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import DoctorReport
from aios_daemon.system.ports import HttpResponse
from aios_daemon.system.providers import Probe, make_probe
from tests.api.conftest import (
    ALLOWED_ORIGIN,
    BASE_URL,
    Daemon,
    empty_env,
    make_settings,
    slow_mock_pool,
)
from tests.unit.test_system_providers import OLLAMA, Http, Runner


def probe_factory():  # type: ignore[no-untyped-def]
    http = Http({"http://127.0.0.1:11434/v1/models": OLLAMA})

    async def make() -> Probe:
        def which(name: str, path: str | None = None) -> str | None:
            return f"/fake/{name}" if name in ("agy", "claude") else None

        async def login_env() -> dict[str, str]:
            return {"PATH": "/x"}

        return await make_probe(
            home=Path("/"),
            env={"PATH": "/usr/bin"},
            runner=Runner(),
            http=http,
            which=which,
            login_env_resolver=login_env,
        )

    return make


async def fake_doctor() -> DoctorReport:
    return DoctorReport(overall_status="ready", checks=[])


@pytest.fixture
def full(tmp_path: Path) -> Iterator[Daemon]:
    s = make_settings(tmp_path)
    (tmp_path / "home").mkdir(exist_ok=True)
    app = create_app(
        s,
        config_path=tmp_path / ".aios" / "config.yaml",
        pool_factory=slow_mock_pool,
        env_factory=empty_env,
        health_checks_factory=lambda cfg, env: {},
        aios_home=tmp_path / ".aios",
        home=tmp_path / "home",
        doctor_factory=fake_doctor,
        probe_factory=probe_factory(),
    )
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(client=client, app=app, tmp_path=tmp_path)


def H(d: Daemon) -> dict[str, str]:
    return {**d.auth, "Origin": ALLOWED_ORIGIN}


LM = {
    "name": "local_lm",
    "kind": "local",
    "base_url": "http://127.0.0.1:1234/v1",
    "model_ids": ["llama-3"],
}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/system/providers"),
        ("get", "/api/system/providers/detect"),
        ("post", "/api/system/providers"),
        ("delete", "/api/system/providers/x"),
        ("post", "/api/system/providers/x/check"),
    ],
)
def test_guarded(full: Daemon, method: str, path: str) -> None:
    c = full.client
    assert c.request(method.upper(), path).status_code == 401
    evil = {**full.auth, "Origin": "http://evil.example"}
    assert c.request(method.upper(), path, headers=evil).status_code == 403


def test_detect(full: Daemon) -> None:
    r = full.client.get(
        "/api/system/providers/detect",
        headers=H(full),
        params={"scan_url": "http://127.0.0.1:5000/v1"},
    )
    assert r.status_code == 200
    body = r.json()
    ids = {c["id"]: c for c in body["clis"]}
    assert ids["agy"]["installed"] and ids["agy"]["auth"] == "signed_in"
    assert not ids["codex"]["installed"]
    assert {s["id"]: s for s in body["local_servers"]}["ollama"]["models"] == ["qwen2.5-coder:7b"]
    assert any(s["id"].startswith("custom") for s in body["local_servers"])


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_list_upsert_check_delete_cycle(full: Daemon) -> None:
    aios = full.tmp_path / ".aios"
    cfg_before = (aios / "config.yaml").read_text(encoding="utf-8")
    r = full.client.get("/api/system/providers", headers=H(full))
    names = {p["name"]: p for p in r.json()["providers"]}
    assert set(names) == {"claude", "codex", "local"}
    assert all(p["source"] == "config" and not p["removable"] for p in names.values())
    assert r.json()["restart_pending"] is False

    r = full.client.post("/api/system/providers", json=LM, headers=H(full))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["restart_required"] is True  # normal mod: çalışan havuz değişmez
    assert out["provider"]["source"] == "overlay" and out["provider"]["models"] == {
        "llama_3": "llama-3"
    }
    assert out["routing_snippet"].startswith("#")
    overlay = aios / "providers.local.yaml"
    assert stat.S_IMODE(overlay.stat().st_mode) == 0o600
    assert (aios / "config.yaml").read_text(
        encoding="utf-8"
    ) == cfg_before  # config.yaml dokunulmaz

    r = full.client.get("/api/system/providers", headers=H(full))
    assert r.json()["restart_pending"] is True
    lm = next(p for p in r.json()["providers"] if p["name"] == "local_lm")
    assert lm["removable"] is True

    r = full.client.post("/api/system/providers/local_lm/check", headers=H(full))
    assert r.status_code == 200 and r.json()["status"] == "fail"  # 1234 sahte rotada yok

    r = full.client.delete("/api/system/providers/local_lm", headers=H(full))
    assert r.status_code == 200 and r.json()["restart_required"] is True
    assert "local_lm" not in {
        p["name"]
        for p in full.client.get("/api/system/providers", headers=H(full)).json()["providers"]
    }
    assert (
        full.client.get("/api/system/providers", headers=H(full)).json()["restart_pending"] is False
    )


def test_config_yaml_entries_are_read_only(full: Daemon) -> None:
    r = full.client.delete("/api/system/providers/claude", headers=H(full))
    assert r.status_code == 409 and r.json()["code"] == "provider_in_config"
    body = {"name": "claude", "kind": "cli", "driver": "claude_code_cli"}
    r = full.client.post("/api/system/providers", json=body, headers=H(full))
    assert r.status_code == 409 and r.json()["code"] == "provider_in_config"
    assert full.client.delete("/api/system/providers/zzz", headers=H(full)).status_code == 404
    assert full.client.post("/api/system/providers/zzz/check", headers=H(full)).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"name": "bad name", "kind": "cli", "driver": "claude_code_cli"},
        {
            "name": "x",
            "kind": "local",
            "base_url": "http://192.168.1.5:1234/v1",
            "model_ids": ["m"],
        },
        {"name": "x", "kind": "cli", "driver": "mock"},
        {"name": "x", "kind": "cli", "driver": "claude_code_cli", "extra": 1},
    ],
)
def test_validation_errors_write_nothing(full: Daemon, body: dict[str, Any]) -> None:
    r = full.client.post("/api/system/providers", json=body, headers=H(full))
    assert r.status_code == 422
    assert not (full.tmp_path / ".aios" / "providers.local.yaml").exists()


def test_binary_path_rejected_unless_detected(full: Daemon) -> None:
    base = {"name": "c2", "kind": "cli", "driver": "claude_code_cli"}
    r = full.client.post(
        "/api/system/providers", json={**base, "binary": "/tmp/evil"}, headers=H(full)
    )
    assert r.status_code == 400 and r.json()["code"] == "invalid_binary"
    assert not (full.tmp_path / ".aios" / "providers.local.yaml").exists()
    r = full.client.post(
        "/api/system/providers", json={**base, "binary": "/fake/claude"}, headers=H(full)
    )
    assert r.status_code == 201, r.text  # algılamanın döndürdüğü yol


def test_detect_ignores_userinfo_scan_urls(full: Daemon) -> None:
    r = full.client.get(
        "/api/system/providers/detect",
        headers=H(full),
        params={"scan_url": ["http://u:p@127.0.0.1:5000/v1", "http://evil.com\\@127.0.0.1/v1"]},
    )
    assert r.status_code == 200
    assert not any(s["id"].startswith("custom") for s in r.json()["local_servers"])


def test_check_agy_provider(full: Daemon) -> None:
    body = {"name": "agy1", "kind": "cli", "driver": "google_antigravity_cli"}
    assert full.client.post("/api/system/providers", json=body, headers=H(full)).status_code == 201
    r = full.client.post("/api/system/providers/agy1/check", headers=H(full))
    assert r.status_code == 200
    # varsayılan örnek model kimlikleri sahte `agy models` çıktısıyla örtüşür
    assert r.json()["status"] in ("ok", "warn")


# --- kurulum modu ---------------------------------------------------------------------------------


@pytest.fixture
def setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, AppRuntime]]:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "home").mkdir()

    def factory(settings: DaemonSettings, token: str) -> FastAPI:
        return create_app(
            settings,
            config_path=tmp_path / ".aios" / "config.yaml",
            token=token,
            pool_factory=slow_mock_pool,
            env_factory=empty_env,
            health_checks_factory=lambda cfg, env: {},
            aios_home=tmp_path / ".aios",
            home=tmp_path / "home",
            doctor_factory=fake_doctor,
            probe_factory=probe_factory(),
        )

    rt = AppRuntime(
        settings=DaemonSettings(),
        config_path=tmp_path / ".aios" / "config.yaml",
        full_app_factory=factory,
        doctor_factory=fake_doctor,
        probe_factory=probe_factory(),
    )
    with TestClient(rt, base_url=BASE_URL) as client:
        yield client, rt


def test_setup_mode_detect_and_overlay_then_bootstrap_merges(
    setup: tuple[TestClient, AppRuntime], tmp_path: Path
) -> None:
    client, rt = setup
    h = {"Authorization": f"Bearer {rt.token}", "Origin": ALLOWED_ORIGIN}
    assert client.get("/api/system/providers/detect", headers=h).status_code == 200
    assert client.get("/api/system/providers", headers=h).json()["providers"] == []
    r = client.post("/api/system/providers", json=LM, headers=h)
    assert r.status_code == 201 and r.json()["restart_required"] is False
    assert not (tmp_path / ".aios" / "config.yaml").exists()  # config.yaml'a dokunulmadı
    assert client.get("/api/health").json()["mode"] == "setup"
    boot = client.post("/api/system/bootstrap", headers=h)
    assert boot.status_code == 200 and boot.json()["mode"] == "normal"
    listed = client.get("/api/system/providers", headers=h).json()
    by = {p["name"]: p for p in listed["providers"]}
    assert by["local_lm"]["source"] == "overlay" and by["claude_cli"]["source"] == "config"
    assert listed["restart_pending"] is False  # geçişte katman yüklendi
    assert json.loads(json.dumps(listed))["overlay_errors"] == []


def test_setup_mode_still_guarded(setup: tuple[TestClient, AppRuntime]) -> None:
    client, _ = setup
    assert client.get("/api/system/providers").status_code == 401
    assert isinstance(HttpResponse(200, ""), HttpResponse)


def test_local_generation_settings(full: Daemon) -> None:
    path = "/api/system/providers"
    for invalid in (0, -1, True, 1.5):
        assert (
            full.client.post(path, headers=H(full), json={**LM, "max_tokens": invalid}).status_code
            == 422
        )
    for patch in ({"thinking": False, "max_tokens": 256}, {}):
        response = full.client.post(path, headers=H(full), json={**LM, **patch})
        provider = response.json()["provider"]
        assert provider["thinking"] is False and provider["max_tokens"] == 256
    response = full.client.post(path, headers=H(full), json={**LM, "thinking": None})
    provider = response.json()["provider"]
    assert provider["thinking"] is None and provider["max_tokens"] == 256
