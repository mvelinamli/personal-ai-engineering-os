"""``/api/system/*`` ve ``POST /api/projects/init`` (ADR-009 D9): koruma, doctor, bootstrap."""

import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aios_daemon.api import routes_system
from aios_daemon.api.app import create_app
from aios_daemon.contracts.config import DaemonSettings
from aios_daemon.contracts.system import (
    DoctorCheckItem,
    DoctorReport,
    ProjectInitRequest,
    ProjectInitResult,
)
from aios_daemon.system.ports import HttpResponse
from tests.api.conftest import (
    ALLOWED_ORIGIN,
    BASE_URL,
    Daemon,
    empty_env,
    git_repo,
    make_settings,
    slow_mock_pool,
)

REPORT = DoctorReport(
    overall_status="degraded",
    checks=[
        DoctorCheckItem(
            id="core.git", category="core", name="git", status="pass", detail="git 2.45"
        ),
        DoctorCheckItem(
            id="daemon.health",
            category="daemon",
            name="health",
            status="warn",
            detail="x",
            fix_hint="aios serve",
        ),
    ],
)


@pytest.fixture
def sysd(tmp_path: Path) -> Iterator[Daemon]:
    calls: list[str] = []

    async def doctor() -> DoctorReport:
        calls.append(threading.current_thread().name)
        return REPORT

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
        doctor_factory=doctor,
    )
    with TestClient(app, base_url=BASE_URL) as client:
        yield Daemon(client=client, app=app, tmp_path=tmp_path)


ENDPOINTS = [
    ("get", "/api/system/doctor", None),
    ("post", "/api/system/bootstrap", None),
    ("post", "/api/projects/init", {"project_path": "/tmp/x"}),
]


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
def test_protected_endpoints(sysd: Daemon, method: str, path: str, body: object) -> None:
    c = sysd.client

    def call(url: str, **kw: object):  # type: ignore[no-untyped-def]
        if body is None:
            return c.request(method.upper(), url, **kw)  # type: ignore[arg-type]
        return c.request(method.upper(), url, json=body, **kw)  # type: ignore[arg-type]

    assert call(path).status_code == 401
    assert call(path, headers={"Authorization": "Bearer yanlis"}).status_code == 401
    evil = {**sysd.auth, "Origin": "http://evil.example"}
    assert call(path, headers=evil).status_code == 403
    assert call(path, headers={**sysd.auth, "Host": "evil.example"}).status_code == 400
    assert path not in {"/api/health"}  # PUBLIC_PATHS'te değil


def test_public_paths_unchanged() -> None:
    from aios_daemon.api.security import PUBLIC_PATHS

    assert frozenset({"/api/health"}) == PUBLIC_PATHS


def test_doctor_uses_injected_factory(sysd: Daemon) -> None:
    r = sysd.client.get("/api/system/doctor", headers={**sysd.auth, "Origin": ALLOWED_ORIGIN})
    assert r.status_code == 200
    assert r.json() == REPORT.model_dump(mode="json")


def test_doctor_timeout_504(sysd: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    async def slow() -> DoctorReport:
        await asyncio.sleep(5)
        return REPORT

    sysd.app.state.system.doctor = slow
    monkeypatch.setattr(routes_system, "DOCTOR_TIMEOUT_SEC", 0.05)
    r = sysd.client.get("/api/system/doctor", headers=sysd.auth)
    assert r.status_code == 504 and r.json()["code"] == "doctor_timeout"


def test_self_aware_probe_never_touches_network() -> None:
    import asyncio

    class Boom:
        async def get(self, url: str, *, timeout: float, headers: object = None) -> HttpResponse:
            raise AssertionError(f"ağa çıkıldı: {url}")

    probe = routes_system.SelfAwareProbe(Boom(), DaemonSettings(), lambda: "setup")  # type: ignore[arg-type]

    async def go() -> None:
        for host in ("127.0.0.1", "localhost", "[::1]"):
            r = await probe.get(f"http://{host}:7337/api/health", timeout=1)
            assert r.status == 200 and '"mode":"setup"' in r.body
        with pytest.raises(AssertionError):
            await probe.get("http://127.0.0.1:9999/api/health", timeout=1)

    asyncio.run(go())


def test_bootstrap_creates_files_under_aios_root(sysd: Daemon) -> None:
    aios = sysd.tmp_path / ".aios"
    r = sysd.client.post("/api/system/bootstrap", headers=sysd.auth)
    assert r.status_code == 200
    body = r.json()
    # make_settings zaten config.yaml + routing_policy.yaml yazdı → atlanır
    assert body["created_files"] == [] and len(body["skipped_files"]) == 2
    assert body["blocked"] is False
    assert all(Path(f).parent == aios for f in body["skipped_files"])


def test_bootstrap_unsafe_home_409(sysd: Daemon) -> None:
    aios = sysd.tmp_path / ".aios"
    sysd.app.state.system.aios_root = sysd.tmp_path / "linked"
    (sysd.tmp_path / "linked").symlink_to(aios)
    r = sysd.client.post("/api/system/bootstrap", headers=sysd.auth)
    assert r.status_code == 409 and r.json()["code"] == "unsafe_home"


def test_bootstrap_partial_oserror_is_200_with_hints(
    sysd: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deny(path: Path, data: bytes, mode: int = 0o600) -> bool:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("aios_daemon.system.bootstrap.write_private_new", deny)
    r = sysd.client.post("/api/system/bootstrap", headers=sysd.auth)
    assert r.status_code == 200 and r.json()["hints"]


def test_bootstrap_runs_in_worker_thread(sysd: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []

    def spy(root: Path, *, running: DaemonSettings | None = None, **_: object):  # type: ignore[no-untyped-def]
        seen.append(threading.current_thread() is threading.main_thread())
        from aios_daemon.contracts.system import BootstrapResult

        return BootstrapResult()

    monkeypatch.setattr(routes_system, "run_bootstrap", spy)
    assert sysd.client.post("/api/system/bootstrap", headers=sysd.auth).status_code == 200
    assert seen == [False]


# --- POST /api/projects/init ----------------------------------------------------------------


def _init(d: Daemon, path: Path | str, **extra: object):  # type: ignore[no-untyped-def]
    return d.client.post(
        "/api/projects/init", json={"project_path": str(path), **extra}, headers=d.auth
    )


def test_init_writes_files_and_registers_project(sysd: Daemon) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    r = _init(sysd, repo)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["registered"] is True and body["project_name"] == "repo"
    assert (repo / ".aios" / "project.yaml").is_file()
    projects = sysd.client.get("/api/projects", headers=sysd.auth).json()
    assert [p["name"] for p in projects] == ["repo"]
    assert projects[0]["path"] == str(repo.resolve())


def test_init_already_registered_is_not_an_error(sysd: Daemon) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    assert _init(sysd, repo).json()["registered"] is True
    again = _init(sysd, repo)
    assert again.status_code == 200
    body = again.json()
    assert body["registered"] is True and body["created_files"] == []
    assert len(sysd.client.get("/api/projects", headers=sysd.auth).json()) == 1


def test_init_runs_in_worker_thread(sysd: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    real = routes_system.init_project
    seen: list[bool] = []

    def spy(req: ProjectInitRequest, **k: Any) -> ProjectInitResult:
        seen.append(threading.current_thread() is threading.main_thread())
        return real(req, **k)

    monkeypatch.setattr(routes_system, "init_project", spy)
    assert _init(sysd, repo).status_code == 200
    assert seen == [False]


def test_init_git_flag_initializes_repo(sysd: Daemon) -> None:
    plain = sysd.tmp_path / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text('[project]\nname="p"\n', encoding="utf-8")
    assert _init(sysd, plain).json()["code"] == "not_git_repo"
    r = _init(sysd, plain, init_git_if_missing=True)
    assert r.status_code == 200 and r.json()["git_initialized"] is True
    assert r.json()["registered"] is True


@pytest.mark.parametrize(
    ("kind", "status", "code"),
    [
        ("missing", 400, "invalid_project"),
        ("relative", 400, "invalid_project"),
        ("plain", 400, "not_git_repo"),
        ("aios", 403, "forbidden_path"),
        ("home", 403, "forbidden_path"),
        ("root", 403, "forbidden_path"),
    ],
)
def test_init_error_codes(sysd: Daemon, kind: str, status: int, code: str) -> None:
    t = sysd.tmp_path
    (t / "plain").mkdir()
    paths: dict[str, str] = {
        "missing": str(t / "nope"),
        "relative": "relative/path",
        "plain": str(t / "plain"),
        "aios": str(t / ".aios"),
        "home": str(t / "home"),
        "root": t.anchor,  # Windows: "/" sürücüsüz (göreli) sayılır
    }
    r = _init(sysd, paths[kind])
    assert r.status_code == status and r.json()["code"] == code
    assert str(t) not in r.text  # yollar maskelenir


def test_init_unsafe_target_403(sysd: Daemon) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    (repo / ".aios").symlink_to(sysd.tmp_path)
    r = _init(sysd, repo)
    assert r.status_code == 403 and r.json()["code"] == "unsafe_target"


def test_init_failed_500(sysd: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    from aios_daemon.system.initializer import InitError

    def boom(*a: object, **k: object) -> None:
        raise InitError("init_failed", "dosya yazılamadı")

    monkeypatch.setattr(routes_system, "init_project", boom)
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    r = _init(sysd, repo)
    assert r.status_code == 500 and r.json()["code"] == "init_failed"


def test_init_rejects_unknown_fields(sysd: Daemon) -> None:
    r = _init(sysd, sysd.tmp_path, extra_field=1)
    assert r.status_code == 422


def test_init_rejected_path_writes_nothing(sysd: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    """Kayıt reddedilecek yola init dosya YAZMAZ (ön doğrulama init_project'ten önce)."""
    calls: list[object] = []

    def spy(*a: object, **k: object) -> None:
        calls.append(a)
        raise AssertionError("init_project çağrılmamalıydı")

    monkeypatch.setattr(routes_system, "init_project", spy)
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    sub = repo / "pkg"
    sub.mkdir()
    # git kökü olmayan alt dizin (init_git kapalı) → 400 not_git_repo
    r = _init(sysd, sub)
    assert r.status_code == 400 and r.json()["code"] == "not_git_repo"
    # yasak yol, init_git açık olsa da → 403
    r = _init(sysd, sysd.tmp_path / "home", init_git_if_missing=True)
    assert r.status_code == 403 and r.json()["code"] == "forbidden_path"
    assert calls == []
    assert not (sub / ".aios").exists()


def test_init_uses_single_resolved_path(sysd: Daemon, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    link = sysd.tmp_path / "link"
    link.symlink_to(repo)
    seen: list[str] = []
    real = routes_system.init_project

    def spy(req: ProjectInitRequest, **k: Any) -> ProjectInitResult:
        seen.append(req.project_path)
        return real(req, **k)

    monkeypatch.setattr(routes_system, "init_project", spy)
    assert _init(sysd, link).status_code == 200
    assert seen == [str(repo.resolve())]


def test_init_subdir_of_repo_rejected_nothing_written(sysd: Daemon) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    sub = repo / "sub"
    sub.mkdir()
    for flag in (True, False):
        r = _init(sysd, sub, init_git_if_missing=flag)
        assert r.status_code in (400, 422), r.text
        assert r.json()["code"] == "not_git_repo"
    assert list(sub.iterdir()) == []
    assert not (repo / ".aios").exists()
    assert sysd.client.get("/api/projects", headers=sysd.auth).json() == []


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("kind", ["gitdir", "hooks", "bare"])
def test_init_git_dir_and_bare_rejected(sysd: Daemon, kind: str, flag: bool) -> None:
    repo = git_repo(sysd.tmp_path / "repo", project_yaml=False)
    if kind == "bare":
        target = sysd.tmp_path / "bare.git"
        target.mkdir()
        subprocess.run(["git", "init", "-q", "--bare"], cwd=target, check=True)
    else:
        target = repo / ".git" if kind == "gitdir" else repo / ".git" / "hooks"
    before = sorted(p.name for p in target.iterdir())
    r = _init(sysd, target, init_git_if_missing=flag)
    assert r.status_code == 400 and r.json()["code"] == "not_git_repo", r.text
    assert sorted(p.name for p in target.iterdir()) == before
    assert not (target / ".git").exists() and not (target / ".aios").exists()
    assert sysd.client.get("/api/projects", headers=sysd.auth).json() == []
