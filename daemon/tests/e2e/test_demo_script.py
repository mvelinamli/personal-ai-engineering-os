"""`scripts/demo_daemon.py`: alt süreçte gerçek daemon (mock), HTTP ile uçtan uca."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo_daemon.py"
START_TIMEOUT = 40.0
STATE_TIMEOUT = 40.0
STOP_TIMEOUT = 20.0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class Demo:
    proc: subprocess.Popen[bytes]
    port: int
    home: Path
    token_path: Path

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self.token_path.read_text(encoding='utf-8').strip()}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers=headers
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None

    def wait_state(self, run_id: str, state: str) -> None:
        deadline = time.monotonic() + STATE_TIMEOUT
        last = ""
        while time.monotonic() < deadline:
            last = self.call("GET", f"/api/runs/{run_id}/snapshot")["state"]
            if last == state:
                return
            assert last not in ("ESCALATED", "ABORTED", "INTERRUPTED"), last
            time.sleep(0.2)
        raise AssertionError(f"{state} beklendi, son durum {last}")

    def run_to_completion(self, request: str, *, expect_plan: bool) -> None:
        project = self.call("GET", "/api/projects")[0]["id"]
        run_id = self.call("POST", "/api/runs", {"project_id": project, "request": request})[
            "run_id"
        ]
        if expect_plan:
            self.wait_state(run_id, "AWAITING_PLAN_APPROVAL")
            self.call("POST", f"/api/runs/{run_id}/plan/approve", {})
        self.wait_state(run_id, "AWAITING_MERGE_APPROVAL")
        snap = self.call("GET", f"/api/runs/{run_id}/snapshot")
        # Hızlı yolda da tek görevlik sentetik plan vardır ("Fast Path: ...").
        assert snap["plan"]["summary"].startswith("Fast Path") is (not expect_plan)
        self.call("POST", f"/api/runs/{run_id}/merge")
        self.wait_state(run_id, "COMPLETED")


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Demo]:
    root = tmp_path_factory.mktemp("demo")
    port = _free_port()
    home = root / "home"
    token_path = root / "tok" / "daemon.token"  # AIOS_TOKEN_PATH ile verilir
    env = {k: v for k, v in os.environ.items() if not k.startswith("AIOS_")}
    env["AIOS_TOKEN_PATH"] = str(token_path)
    err = (root / "stderr.log").open("wb")
    out_f = (root / "stdout.log").open("wb")  # PIPE okunmazsa tampon dolup süreç bloklanır
    proc = subprocess.Popen(
        [
            sys.executable,
            str(SCRIPT),
            "--aios-home",
            str(home),
            "--port",
            str(port),
            "--demo-repo",
            "--delay",
            "0",
        ],
        env=env,
        stdout=out_f,
        stderr=err,
        start_new_session=True,
    )
    d = Demo(proc, port, home, token_path)
    try:
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            assert proc.poll() is None, (root / "stderr.log").read_text(encoding="utf-8")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)
        else:
            raise AssertionError(
                "health zaman aşımı:\n" + (root / "stderr.log").read_text(encoding="utf-8")
            )
        yield d
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
        err.close()
        out_f.close()


def test_health_project_and_token_path(demo: Demo) -> None:
    assert demo.token_path.exists() and demo.token_path.stat().st_mode & 0o777 == 0o600
    projects = demo.call("GET", "/api/projects")
    assert [p["id"] for p in projects] == ["demo"]
    assert Path(projects[0]["path"]).joinpath(".git").exists()


def test_fast_path_run_completes(demo: Demo) -> None:
    demo.run_to_completion("hızlı küçük bir değişiklik", expect_plan=False)


def test_plan_approval_run_completes(demo: Demo) -> None:
    demo.run_to_completion("selamlayıcıyı ve notları güncelle", expect_plan=True)


def test_zz_sigterm_clean_shutdown_and_no_token_on_stdout(demo: Demo) -> None:
    token = demo.token_path.read_text(encoding="utf-8").strip()
    demo.proc.send_signal(signal.SIGTERM)
    demo.proc.wait(timeout=STOP_TIMEOUT)
    out = (demo.home.parent / "stdout.log").read_bytes()
    # uvicorn işleyiciyi çalıştırıp sinyali yeniden yükseltir: 0 ya da -SIGTERM.
    assert demo.proc.returncode in (0, -signal.SIGTERM)
    assert not demo.token_path.exists()  # lifespan kapanışı token'ı sildi
    assert token.encode() not in out
    assert token not in (demo.home.parent / "stderr.log").read_text(encoding="utf-8")
