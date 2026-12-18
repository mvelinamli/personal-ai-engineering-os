"""ADR-009 DoD 10: README "LLM olmadan deneme" akışı uygulama üzerinden (geçici HOME, 0 token).

bootstrap → mock config kopyala → init (kayıt) → koşu başlat → uçtan sona. Varsayılan mock
sürücü kapalı yanıt ({}) döner: triyaj çıktısı geçersiz olduğundan koşu `ESCALATED/infra` olur —
koşu boru hattının (kayıt → hub → orkestratör → snapshot) çalıştığının kanıtıdır; kod değişikliği
üretmez. Gerçek bir koşu için gerçek CLI gerekir (elle duman).
"""

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api.app import create_app
from aios_daemon.config.loader import load_app_config
from aios_daemon.system.bootstrap import bootstrap
from tests.api.conftest import BASE_URL, empty_env
from tests.e2e.helpers import sh_git

REPO_ROOT = Path(__file__).resolve().parents[3]
TERMINAL = {"COMPLETED", "ESCALATED", "ABORTED", "FAILED"}


def test_onboarding_mock_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    # 1) aios bootstrap + mock config kopyası (README adımları)
    assert not bootstrap(home / ".aios").blocked
    config_path = home / ".aios" / "config.yaml"
    config_path.write_text(
        (REPO_ROOT / "examples" / "config.mock.example.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    # 2) Örnek git deposu
    repo = tmp_path / "sample"
    repo.mkdir()
    (repo / "README.md").write_text("# demo\n", encoding="utf-8")
    sh_git(repo, "init", "-q", "-b", "main")
    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "init")

    settings = load_app_config(config_path).daemon
    app = create_app(
        settings,
        config_path=config_path,
        env_factory=empty_env,
        health_checks_factory=lambda cfg, env: {},
        aios_home=home / ".aios",
        home=home,
    )
    with TestClient(app, base_url=BASE_URL) as client:
        token = (home / ".aios" / "daemon.token").read_text(encoding="utf-8").strip()
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/health").json() == {"status": "ok", "mode": "normal"}

        # 3) init projeyi kayıtlı projeler listesine de ekler
        init = client.post("/api/projects/init", json={"project_path": str(repo)}, headers=auth)
        assert init.status_code == 200, init.text
        assert init.json()["registered"] is True
        projects = client.get("/api/projects", headers=auth).json()
        assert [p["name"] for p in projects] == ["sample"]

        # 4) koşu başlat, uçtan sona kadar sorgula
        started = client.post(
            "/api/runs",
            json={"project_id": projects[0]["id"], "request": "README'ye bir satır ekle"},
            headers=auth,
        )
        assert started.status_code == 201, started.text
        run_id = started.json()["run_id"]
        snap: dict[str, object] = {}
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            snap = client.get(f"/api/runs/{run_id}/snapshot", headers=auth).json()
            if snap["state"] in TERMINAL:
                break
            time.sleep(0.1)
        assert snap["state"] == "ESCALATED"
        assert snap["escalation_reason"] == "infra"
        assert snap["tasks"] == []
        listed = client.get("/api/runs", headers=auth).json()
        assert [r["run_id"] for r in listed] == [run_id]

    # Depo dokunulmaz: koşu kod değişikliği üretmedi, worktree kalmadı.
    assert sh_git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert sh_git(repo, "log", "--oneline").count("\n") == 0
