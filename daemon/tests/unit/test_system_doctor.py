import asyncio
import json
import os
import stat
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

import pytest

from aios_daemon.contracts.system import DoctorCheckItem, DoctorReport
from aios_daemon.system.doctor import run_doctor
from aios_daemon.system.ports import CommandResult, HttpResponse, ProbeError, Which

TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"
EXTRA = """
  codex_cli:
    driver: "openai_codex_cli"
    binary: "codex"
    models:
      codex: "gpt-x"
  local:
    driver: "openai_compatible_http"
    base_url: "http://127.0.0.1:11434/v1"
    models:
      qwen: "qwen2.5-coder"
"""
SECRET = "sk-super-secret-value-123456"


class FakeRunner:
    def __init__(self, outputs: dict[str, CommandResult] | None = None) -> None:
        self.outputs = outputs or {}
        self.calls: list[list[str]] = []
        self.envs: list[Mapping[str, str] | None] = []

    async def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        self.calls.append(list(argv))
        self.envs.append(env)
        name = Path(argv[0]).name
        if name in self.outputs:
            return self.outputs[name]
        versions = {"git": "git version 2.45.1", "uv": "uv 0.5.1", "claude": "2.0.1 (Claude Code)"}
        return CommandResult(0, versions.get(name, f"{name} 1.0.0") + "\n", "")


class FakeHttp:
    def __init__(self, routes: dict[str, HttpResponse | Exception]) -> None:
        self.routes = routes
        self.urls: list[str] = []

    async def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        self.urls.append(url)
        r = self.routes.get(url, ProbeError("ConnectError"))
        if isinstance(r, Exception):
            raise r
        return r


def which_all(missing: frozenset[str] = frozenset()) -> Which:
    def which(name: str, path: str | None = None) -> str | None:
        return None if name in missing else f"/fake/bin/{name}"

    return which


MODELS = HttpResponse(200, json.dumps({"data": [{"id": "qwen2.5-coder:latest"}]}))
HEALTH = HttpResponse(200, json.dumps({"status": "ok", "mode": "normal"}))
ROUTES = {
    "http://127.0.0.1:11434/v1/models": MODELS,
    "http://127.0.0.1:7337/api/health": HEALTH,
}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def make_config(home: Path, extra: str = EXTRA) -> Path:
    d = home / ".aios"
    (d / "worktrees").mkdir(parents=True)
    (d / "config.yaml").write_text(
        (TEMPLATES / "app.yaml").read_text(encoding="utf-8") + extra, encoding="utf-8"
    )
    (d / "routing_policy.yaml").write_text(
        (TEMPLATES / "routing.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    return d


async def _login() -> Mapping[str, str]:
    return {"PATH": "/login/bin:/usr/bin"}


def doctor(
    home: Path,
    *,
    runner: FakeRunner | None = None,
    http: FakeHttp | None = None,
    which: Which | None = None,
    py: tuple[int, int, int] = (3, 13, 1),
    env: Mapping[str, str] | None = None,
    login: Callable[[], Awaitable[Mapping[str, str]]] = _login,
) -> DoctorReport:
    return asyncio.run(
        run_doctor(
            home=home,
            env=env or {"PATH": "/usr/bin"},
            runner=runner or FakeRunner(),
            http=http or FakeHttp(dict[str, HttpResponse | Exception](ROUTES)),
            which=which or which_all(),
            python_version=py,
            login_env_resolver=login,
        )
    )


def by_id(rep: DoctorReport) -> dict[str, DoctorCheckItem]:
    return {c.id: c for c in rep.checks}


def test_all_good_is_ready_with_fixed_order(home: Path) -> None:
    make_config(home)
    rep = doctor(home)
    assert rep.overall_status == "ready", [(c.id, c.status, c.detail) for c in rep.checks]
    assert [c.id for c in rep.checks] == [
        "core.git",
        "core.uv",
        "core.python",
        "core.login_path",
        "config.aios_home",
        "config.worktrees",
        "config.lab_db",
        "config.app_config",
        "config.routing_policy",
        "provider.claude_cli",
        "provider.codex_cli",
        "local_llm.local",
        "daemon.health",
    ]
    assert doctor(home).model_dump() == rep.model_dump()  # deterministik


def test_dir_check_messages_are_english(home: Path) -> None:
    make_config(home)
    items = by_id(doctor(home))
    assert items["config.aios_home"].detail.startswith("~/.aios directory ready: ")
    assert items["config.worktrees"].detail.startswith("worktrees directory ready: ")


def test_mock_driver_counts_as_ready_provider(home: Path) -> None:
    d = home / ".aios"
    (d / "worktrees").mkdir(parents=True)
    cfg = TEMPLATES.parent.parent / "examples" / "config.mock.example.yaml"
    (d / "config.yaml").write_text(cfg.read_text(encoding="utf-8"), encoding="utf-8")
    (d / "routing_policy.yaml").write_text(
        (TEMPLATES / "routing.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    item = by_id(doctor(home))["provider.claude_cli"]
    assert item.status == "pass" and "mock" in item.detail


def test_git_too_old_and_missing(home: Path) -> None:
    make_config(home)
    r = FakeRunner({"git": CommandResult(0, "git version 2.29.3\n", "")})
    rep = doctor(home, runner=r)
    git = by_id(rep)["core.git"]
    assert git.status == "fail" and git.fix_hint and rep.overall_status == "blocked"
    rep = doctor(home, which=which_all(frozenset({"git"})))
    assert by_id(rep)["core.git"].status == "fail"


def test_uv_missing_fails(home: Path) -> None:
    make_config(home)
    rep = doctor(home, which=which_all(frozenset({"uv"})))
    assert by_id(rep)["core.uv"].status == "fail"


def test_python_311_fails_312_passes(home: Path) -> None:
    make_config(home)
    assert by_id(doctor(home, py=(3, 11, 9)))["core.python"].status == "fail"
    assert by_id(doctor(home, py=(3, 12, 0)))["core.python"].status == "pass"


def test_login_path_warns_when_binary_only_in_login_path(home: Path) -> None:
    make_config(home)

    def which(name: str, path: str | None = None) -> str | None:
        return (
            f"/x/{name}"
            if path and "/login/bin" in path and name == "claude"
            else (None if name == "claude" else f"/x/{name}")
        )

    # GUI PATH'te claude yok; login'de var. search_path (login+gui) bulur → provider pass.
    rep = doctor(home, which=which)
    item = by_id(rep)["core.login_path"]
    assert item.status == "warn" and "claude" in item.detail
    assert rep.overall_status in ("degraded", "ready")


def test_login_path_unresolved_warns_only(home: Path) -> None:
    make_config(home)

    async def empty() -> Mapping[str, str]:
        return {}

    item = by_id(doctor(home, login=empty))["core.login_path"]
    assert item.status == "warn"


def test_login_resolver_exception_is_swallowed(home: Path) -> None:
    make_config(home)

    async def boom() -> Mapping[str, str]:
        raise RuntimeError("x")

    rep = doctor(home, login=boom)
    assert by_id(rep)["core.login_path"].status == "warn"


def test_config_missing_fails_with_bootstrap_hint(home: Path) -> None:
    rep = doctor(home, http=FakeHttp({}))  # ~/.aios yok, daemon kapalı
    ids = by_id(rep)
    for k in ("aios_home", "worktrees", "lab_db", "app_config", "routing_policy"):
        assert ids[f"config.{k}"].status == "fail"
    assert ids["config.app_config"].fix_hint == "aios bootstrap"
    assert rep.overall_status == "blocked"
    assert ids["daemon.health"].status == "warn"


def test_config_invalid_yaml_and_schema(home: Path) -> None:
    d = make_config(home)
    (d / "config.yaml").write_text("providers: [oops\n", encoding="utf-8")
    ids = by_id(doctor(home))
    assert ids["config.app_config"].status == "fail"
    (d / "config.yaml").write_text("version: 1\nproviders: 5\n", encoding="utf-8")
    assert by_id(doctor(home))["config.app_config"].status == "fail"


def test_routing_policy_cross_error(home: Path) -> None:
    d = make_config(home)
    text = (
        (d / "routing_policy.yaml")
        .read_text(encoding="utf-8")
        .replace("claude_cli", "yok_saglayici")
    )
    (d / "routing_policy.yaml").write_text(text, encoding="utf-8")
    item = by_id(doctor(home))["config.routing_policy"]
    assert item.status == "fail" and "yok_saglayici" in item.detail


def test_routing_policy_missing_only(home: Path) -> None:
    d = make_config(home)
    (d / "routing_policy.yaml").unlink()
    ids = by_id(doctor(home))
    assert ids["config.routing_policy"].status == "fail"
    assert ids["config.app_config"].status == "pass"


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root izinleri aşar")
def test_lab_db_parent_not_writable_and_no_write_side_effect(home: Path) -> None:
    d = make_config(home)
    before = sorted(p.name for p in d.rglob("*"))
    d.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        ids = by_id(doctor(home))
    finally:
        d.chmod(stat.S_IRWXU)
    assert ids["config.lab_db"].status == "fail"
    assert ids["config.aios_home"].status == "fail"
    assert sorted(p.name for p in d.rglob("*")) == before  # doctor hiçbir şey yazmaz


def test_provider_binary_missing_warns(home: Path) -> None:
    make_config(home)
    rep = doctor(home, which=which_all(frozenset({"codex"})))
    item = by_id(rep)["provider.codex_cli"]
    assert item.status == "warn" and item.fix_hint and "codex" in item.fix_hint
    assert by_id(rep)["provider.claude_cli"].status == "pass"


def test_provider_version_failure_and_timeout(home: Path) -> None:
    make_config(home)
    r = FakeRunner({"claude": CommandResult(1, "", "boom"), "codex": CommandResult(None, "", "")})
    ids = by_id(doctor(home, runner=r))
    assert ids["provider.claude_cli"].status == "warn"
    assert ids["provider.codex_cli"].status == "warn" and "did not respond" in (
        ids["provider.codex_cli"].detail
    )


def test_no_provider_ready_is_blocked(home: Path) -> None:
    make_config(home)
    rep = doctor(
        home,
        which=which_all(frozenset({"claude", "codex"})),
        http=FakeHttp({"http://127.0.0.1:7337/api/health": HEALTH}),
    )
    assert rep.overall_status == "blocked"


def test_local_llm_unreachable_empty_missing_model(home: Path) -> None:
    make_config(home)
    url = "http://127.0.0.1:11434/v1/models"
    health: dict[str, HttpResponse | Exception] = {"http://127.0.0.1:7337/api/health": HEALTH}
    down = by_id(doctor(home, http=FakeHttp(dict(health))))["local_llm.local"]
    assert down.status == "warn" and down.fix_hint
    empty = by_id(doctor(home, http=FakeHttp({**health, url: HttpResponse(200, '{"data": []}')})))
    assert empty["local_llm.local"].status == "warn"
    assert empty["local_llm.local"].fix_hint == "ollama pull qwen2.5-coder"
    other = HttpResponse(200, json.dumps({"data": [{"id": "llama3"}]}))
    miss = by_id(doctor(home, http=FakeHttp({**health, url: other})))["local_llm.local"]
    assert miss.status == "warn" and miss.fix_hint == "ollama pull qwen2.5-coder"
    bad = by_id(doctor(home, http=FakeHttp({**health, url: HttpResponse(200, "<html>")})))
    assert bad["local_llm.local"].status == "warn"
    err = by_id(doctor(home, http=FakeHttp({**health, url: HttpResponse(500, "")})))
    assert err["local_llm.local"].status == "warn"


def test_local_llm_alone_makes_system_ready_driver(home: Path) -> None:
    make_config(home)
    rep = doctor(home, which=which_all(frozenset({"claude", "codex"})))
    assert by_id(rep)["local_llm.local"].status == "pass"
    assert rep.overall_status == "degraded"  # provider warn var ama sürücü hazır → blocked değil


def test_daemon_down_and_setup_mode(home: Path) -> None:
    make_config(home)
    routes: dict[str, HttpResponse | Exception] = {
        k: v for k, v in ROUTES.items() if "7337" not in k
    }
    down = by_id(doctor(home, http=FakeHttp(routes)))["daemon.health"]
    assert down.status == "warn" and down.fix_hint == "aios serve"
    setup = HttpResponse(200, json.dumps({"status": "ok", "mode": "setup"}))
    item = by_id(doctor(home, http=FakeHttp({**routes, "http://127.0.0.1:7337/api/health": setup})))
    assert item["daemon.health"].status == "warn"
    assert item["daemon.health"].fix_hint == "aios bootstrap"
    bad = HttpResponse(503, "")
    item = by_id(doctor(home, http=FakeHttp({**routes, "http://127.0.0.1:7337/api/health": bad})))
    assert item["daemon.health"].status == "warn"


def test_daemon_url_uses_config_port_and_forces_loopback(home: Path) -> None:
    d = make_config(home)
    text = (d / "config.yaml").read_text(encoding="utf-8").replace("port: 7337", "port: 9911")
    (d / "config.yaml").write_text(text, encoding="utf-8")
    http = FakeHttp(dict[str, HttpResponse | Exception](ROUTES))
    doctor(home, http=http)
    assert "http://127.0.0.1:9911/api/health" in http.urls


def test_check_exception_becomes_fail_or_warn_without_raising(home: Path) -> None:
    make_config(home)

    class Exploding(FakeRunner):
        async def run(
            self,
            argv: Sequence[str],
            *,
            timeout: float,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            raise RuntimeError(f"patladı {SECRET}")

    rep = doctor(
        home,
        runner=Exploding(),
        env={"PATH": "/usr/bin", "MY_API_KEY": SECRET},
    )
    ids = by_id(rep)
    assert ids["core.git"].status == "fail"
    assert ids["provider.claude_cli"].status == "warn"
    assert SECRET not in rep.model_dump_json()


def test_http_exception_not_probe_error_is_caught(home: Path) -> None:
    make_config(home)
    routes: dict[str, HttpResponse | Exception] = {
        **ROUTES,
        "http://127.0.0.1:7337/api/health": RuntimeError("beklenmedik"),
    }
    assert by_id(doctor(home, http=FakeHttp(routes)))["daemon.health"].status == "warn"


def test_no_secret_leak_in_report(home: Path) -> None:
    d = make_config(home)
    (d / "config.yaml").write_text(f"providers: {SECRET}\n", encoding="utf-8")
    env = {"PATH": "/usr/bin", "ANTHROPIC_API_KEY": SECRET, "GH_TOKEN": SECRET}
    rep = doctor(home, env=env)
    dump = rep.model_dump_json()
    assert SECRET not in dump
    assert "/usr/bin" not in dump  # PATH değeri de basılmaz


def test_runner_gets_merged_path_not_in_output(home: Path) -> None:
    make_config(home)
    r = FakeRunner()
    doctor(home, runner=r)
    assert r.envs and all(e is not None and "/login/bin" in e["PATH"] for e in r.envs)
    assert all(c[1:] == ["--version"] for c in r.calls)


def _set_host_port(d: Path, host: str, port: int) -> str:
    text = (d / "config.yaml").read_text(encoding="utf-8")
    return text.replace('host: "127.0.0.1"', f'host: "{host}"', 1).replace(
        "port: 7337", f"port: {port}", 1
    )


@pytest.mark.parametrize("host", ["0.0.0.0", "example.com"])
def test_daemon_non_loopback_host_forced_to_127(home: Path, host: str) -> None:
    d = make_config(home)
    text = _set_host_port(d, host, 9911)
    (d / "config.yaml").write_text(text, encoding="utf-8")
    http = FakeHttp(dict[str, HttpResponse | Exception](ROUTES))
    rep = doctor(home, http=http)
    assert by_id(rep)["config.app_config"].status == "pass"
    daemon_urls = [u for u in http.urls if "/api/health" in u]
    assert daemon_urls == ["http://127.0.0.1:9911/api/health"]


def test_daemon_ipv6_loopback_probed_in_brackets(home: Path) -> None:
    d = make_config(home)
    (d / "config.yaml").write_text(_set_host_port(d, "::1", 9911), encoding="utf-8")
    http = FakeHttp(dict[str, HttpResponse | Exception](ROUTES))
    doctor(home, http=http)
    assert [u for u in http.urls if "/api/health" in u] == ["http://[::1]:9911/api/health"]


def test_daemon_localhost_host_kept(home: Path) -> None:
    d = make_config(home)
    text = _set_host_port(d, "localhost", 9911)
    (d / "config.yaml").write_text(text, encoding="utf-8")
    http = FakeHttp(dict[str, HttpResponse | Exception](ROUTES))
    doctor(home, http=http)
    assert [u for u in http.urls if "/api/health" in u] == ["http://localhost:9911/api/health"]


def test_daemon_foreign_service_warns(home: Path) -> None:
    make_config(home)
    url = "http://127.0.0.1:7337/api/health"
    for body in ("<html>nginx</html>", json.dumps({"hello": "x"}), json.dumps([1])):
        routes = {**ROUTES, url: HttpResponse(200, body)}
        item = by_id(doctor(home, http=FakeHttp(dict(routes))))["daemon.health"]
        assert item.status == "warn" and "another service" in item.detail


def test_local_llm_ollama_native_format(home: Path) -> None:
    make_config(home)
    url = "http://127.0.0.1:11434/v1/models"
    native = HttpResponse(200, json.dumps({"models": [{"name": "qwen2.5-coder:latest"}]}))
    item = by_id(doctor(home, http=FakeHttp({**ROUTES, url: native})))["local_llm.local"]
    assert item.status == "pass"


def test_local_llm_404_without_v1_hints_v1(home: Path) -> None:
    d = make_config(home)
    text = (
        (d / "config.yaml")
        .read_text(encoding="utf-8")
        .replace("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434")
    )
    (d / "config.yaml").write_text(text, encoding="utf-8")
    routes = {**ROUTES, "http://127.0.0.1:11434/models": HttpResponse(404, "")}
    item = by_id(doctor(home, http=FakeHttp(dict(routes))))["local_llm.local"]
    assert item.status == "warn" and item.fix_hint and "/v1" in item.fix_hint
    # /v1 ile biten base_url'de 404 → /v1 ipucu yok
    routes2 = {**ROUTES, "http://127.0.0.1:11434/v1/models": HttpResponse(404, "")}
    item2 = by_id(doctor(home, http=FakeHttp(dict(routes2))))["local_llm.local"]
    assert item2.fix_hint and "/v1 ekleyin" not in item2.fix_hint


def test_binary_tilde_rejected_by_config_with_clear_detail(home: Path) -> None:
    # Şema '~' içeren binary'yi zaten reddeder; doctor bunu app_config fail'i olarak gösterir
    # (savunmacı ~ açılımı _Ctx.version_of'ta, home'a göre; şema geçildiğinde de güvenli).
    d = make_config(home)
    text = (
        (d / "config.yaml")
        .read_text(encoding="utf-8")
        .replace('binary: "codex"', 'binary: "~/bin/codex"')
    )
    (d / "config.yaml").write_text(text, encoding="utf-8")
    item = by_id(doctor(home))["config.app_config"]
    assert item.status == "fail" and "~" in item.detail


def test_version_of_expands_tilde_against_home(home: Path) -> None:
    from aios_daemon.system.doctor import _Ctx  # pyright: ignore[reportPrivateUsage]

    seen: list[str] = []

    def which(name: str, path: str | None = None) -> str | None:
        seen.append(name)
        return name

    ctx = _Ctx(home, {}, FakeRunner(), FakeHttp({}), which, "/usr/bin", {})
    found, _ = asyncio.run(ctx.version_of("~/bin/codex"))
    assert found == str(home / "bin" / "codex") and seen == [found]


def test_version_output_scrubbed(home: Path) -> None:
    make_config(home)
    runner = FakeRunner({"claude": CommandResult(0, f"claude {SECRET}\n", "")})
    rep = doctor(home, runner=runner, env={"PATH": "/usr/bin", "API_TOKEN": SECRET})
    assert SECRET not in rep.model_dump_json()


def test_login_resolver_empty_falls_back_to_injected_env(home: Path) -> None:
    make_config(home)

    async def empty() -> Mapping[str, str]:
        return {}

    runner = FakeRunner()
    rep = doctor(home, runner=runner, env={"PATH": "/gui/bin", "FOO": "bar"}, login=empty)
    assert by_id(rep)["core.login_path"].status == "warn"
    assert runner.envs and all(e is not None and e["FOO"] == "bar" for e in runner.envs)
    assert all(e is not None and e["PATH"] == "/gui/bin" for e in runner.envs)


def test_antigravity_provider_is_checked_with_install_hint(home: Path) -> None:
    agy = """
  antigravity_cli:
    driver: "google_antigravity_cli"
    binary: "agy"
    models: { pro: "gemini-4-neon-high" }
"""
    make_config(home, agy)
    rep = by_id(doctor(home))
    assert rep["provider.antigravity_cli"].status == "pass"
    make_config_missing = by_id(doctor(home, which=which_all(frozenset({"agy"}))))
    item = make_config_missing["provider.antigravity_cli"]
    assert item.status == "warn"
    assert item.fix_hint is not None
    expected = (
        "antigravity.google/cli" if sys.platform == "win32" else "antigravity.google/cli/install.sh"
    )
    assert expected in item.fix_hint
