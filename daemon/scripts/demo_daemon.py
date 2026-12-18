"""Ücretsiz deneme daemon'u: mock sağlayıcılarla normal API daemon'u (sıfır LLM maliyeti).

Gerçek `python -m aios_daemon.api` ile aynı kod yolunu (kilit, token, loopback, WS, günlük
maskeleme) çalıştırır; yalnız sağlayıcı havuzu betikli MockAdapter'lardır. Masaüstü uygulamasında
plan onayı, birleştirme onayı ve bildirimler hiç token harcamadan denenir.

Her şey ayrı bir AIOS_HOME'da yaşar; gerçek `~/.aios` kullanılmaz (işaret edilirse reddedilir).

Kullanım (daemon/ dizininden):
    uv run python scripts/demo_daemon.py --demo-repo
    uv run python scripts/demo_daemon.py --aios-home /tmp/aios-demo --port 7337 --demo-repo \
        --scenario plan --delay 1.0

Bayraklar / ortam:
    --aios-home DIR   ya da AIOS_HOME   (varsayılan: geçici dizin aios-demo-*/aios-home)
    --token-path P    ya da AIOS_TOKEN_PATH (varsayılan: <aios-home>/daemon.token)
    --port N          (varsayılan 7337)
    --scenario        auto | fast | plan (varsayılan auto)
        fast: her istek hızlı yol (plan onayı yok); plan: her istek plan onayı ister;
        auto: istekte "hızlı"/"fast"/"quick" geçerse hızlı yol, aksi halde plan onaylı yol.
    --demo-repo [DIR] küçük bir deneme git reposu hazırlar ve "demo" adıyla proje olarak kaydeder
        (varsayılan DIR: <aios-home>-demo-repo; var olan bir git reposu verilirse olduğu gibi
        kaydedilir, dosyalarına dokunulmaz).
    --delay SEC       her sahte model çağrısının gecikmesi (varsayılan 0.4; UI'da ara durumlar
        görünsün diye).

Masaüstü uygulaması bu betiği AIOS_DAEMON_CMD ile başlatır (token yolu iki tarafta aynı olmalı):
    export AIOS_TOKEN_PATH=/tmp/aios-demo/daemon.token
    export AIOS_DAEMON_CMD='cd <repo>/daemon && uv run python scripts/demo_daemon.py \
        --aios-home /tmp/aios-demo --demo-repo'

Çıktı yalnız stdout/stderr'e gider (başlangıç bilgisi stderr). Token ASLA basılmaz; yalnız
dosya yolu yazılır. Sonlanma: SIGTERM/SIGINT ile temiz kapanış (token dosyası silinir).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aios_daemon.api import __main__ as api_main
from aios_daemon.api import app as api_app
from aios_daemon.api.app import (
    DaemonAlreadyRunning,
    PoolWiring,
    acquire_instance_lock,
    release_instance_lock,
)
from aios_daemon.contracts.api import ProjectInfo
from aios_daemon.contracts.config import AppConfig, ModelRef, Profile, RoutingPolicy, RoutingRules
from aios_daemon.contracts.drivers import InvokeRequest, ModelFamily
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore

DEFAULT_PORT = 7337
DEMO_PROJECT_ID = "demo"
FAST_HINTS = ("hızlı", "hizli", "fast", "quick")
_FAMILIES: dict[str, ModelFamily] = {"local": "local", "claude": "anthropic", "codex": "openai"}
_TASK_RE = re.compile(r"^Task (\S+):", re.MULTILINE)
_ALLOWED_RE = re.compile(r"Allowed paths \(touch nothing else\):\n((?:- .*\n?)+)")

REPO_FILES = {
    "README.md": "# Deneme projesi\n\nAIOS ücretsiz deneme (mock) reposu.\n",
    "src/greeter.py": 'def greet(name: str) -> str:\n    return f"Merhaba, {name}"\n',
    "docs/NOTES.md": "# Notlar\n",
    ".aios/project.yaml": "project_name: demo\nprimary_language: python\nbase_branch: main\n",
}


# --- sahte model davranışı ------------------------------------------------------------------


def _task_id(req: InvokeRequest) -> str:
    m = _TASK_RE.search(req.prompt)
    return m.group(1) if m else "T1"


def _triage(scenario: str) -> Callable[[InvokeRequest], dict[str, Any]]:
    def step(req: InvokeRequest) -> dict[str, Any]:
        # Şablon metni de "fast path" içerir: yalnız kullanıcı isteği bölümüne bakılır.
        text = req.prompt.split("\n\nDecide category", 1)[0].lower()
        fast = scenario == "fast" or (scenario == "auto" and any(h in text for h in FAST_HINTS))
        return {
            "category": "feature",
            "complexity": "simple" if fast else "moderate",
            "fast_path_eligible": fast,
            "estimated_files": 1 if fast else 2,
            "rationale": "deneme: hızlı yol" if fast else "deneme: plan onaylı yol",
        }

    return step


def _contract(tid: str, path: str, depends_on: list[str] | None = None) -> dict[str, Any]:
    return {
        "task_id": tid,
        "title": f"{path} dosyasını güncelle",
        "objective": f"{path} dosyasına deneme değişikliği yap",
        "depends_on": depends_on or [],
        "context_files": [path],
        "allowed_paths": [path],
        "acceptance_criteria": [f"{path} güncellendi"],
        "task_category": "feature",
        "assigned_profile": "coder_standard",
    }


def _plan() -> dict[str, Any]:
    return {
        "summary": "Deneme planı: selamlayıcıyı ve notları güncelle (2 görev)",
        "tasks": [_contract("T1", "src/greeter.py"), _contract("T2", "docs/NOTES.md")],
    }


def _worker(req: InvokeRequest) -> dict[str, Any]:
    tid = _task_id(req)
    m = _ALLOWED_RE.search(req.prompt)
    allowed = [ln[2:].strip() for ln in m.group(1).splitlines()] if m else []
    # Hızlı yolda kapsam "**": sabit bir deneme dosyası. Planda: görevin tek dosyası.
    rel = next((p for p in allowed if not any(c in p for c in "*?[")), "DEMO.md")
    path = req.workdir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now(UTC).isoformat(timespec='seconds')} {time.monotonic_ns()}"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    comment = "#" if rel.endswith(".py") else "<!--"
    tail = "" if comment == "#" else " -->"
    path.write_text(
        f"{old}{'' if old.endswith(chr(10)) or not old else chr(10)}"
        f"{comment} deneme değişikliği {tid} {stamp}{tail}\n",
        encoding="utf-8",
    )
    return {
        "task_id": tid,
        "attempt": 1,
        "status": "completed",
        "summary": f"{rel} güncellendi (mock)",
        "modified_files": [rel],
        "decisions_made": [],
    }


def _verifier(req: InvokeRequest) -> dict[str, Any]:
    return {
        "task_id": _task_id(req),
        "attempt": 1,
        "verdict": "approve",
        "confidence": 0.9,
        "criteria_met": [{"criterion": "deneme", "met": True}],
        "findings": [],
        "summary": "mock: onaylandı",
    }


def _claude_step(req: InvokeRequest) -> dict[str, Any]:
    """Planlayıcı salt okunur, işçi workspace_write çağrılır; ikisi de `claude` sağlayıcısında."""
    return _plan() if req.mode == "read_only" else _worker(req)


def make_pool_factory(
    scenario: str, delay: float
) -> Callable[[AppConfig, Mapping[str, str], PoolWiring], ProviderPool]:
    def factory(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
        del env
        adapters: dict[str, ProviderAdapter] = {
            "local": MockAdapter(
                "local", _FAMILIES["local"], script=[_triage(scenario)], can_edit=False, delay=delay
            ),
            "claude": MockAdapter(
                "claude", _FAMILIES["claude"], script=[_claude_step], delay=delay
            ),
            "codex": MockAdapter(
                "codex", _FAMILIES["codex"], script=[_verifier], can_edit=False, delay=delay
            ),
        }
        return ProviderPool(
            adapters, app_cfg.providers, now=wiring.now, persistence=wiring.persistence
        )

    return factory


class MockPoolError(RuntimeError):
    """Sahte havuz kurulamadı; gerçek havuza düşmek yerine açılış reddedilir (LLM maliyeti)."""


def install_mock_pool(
    factory: Callable[[AppConfig, Mapping[str, str], PoolWiring], ProviderPool],
) -> None:
    """`api.app._default_pool`'u sahte fabrikayla değiştirir ve sonucu doğrular.

    Kanca yoksa/çağrılamazsa ya da değiştirme tutmazsa `MockPoolError`: betik gerçek havuza
    sessizce düşmez. Açılışta (lifespan) yüklenen yapılandırmadaki her sağlayıcının `mock`
    sürücüsü olduğu da denetlenir; değilse açılış reddedilir.
    """
    current = getattr(api_app, "_default_pool", None)
    if current is None or not callable(current):
        raise MockPoolError(
            "aios_daemon.api.app._default_pool bulunamadı; sahte havuz kurulamıyor "
            "(gerçek sağlayıcılara düşülmez)"
        )

    def guarded(app_cfg: AppConfig, env: Mapping[str, str], wiring: PoolWiring) -> ProviderPool:
        real = sorted(n for n, c in app_cfg.providers.items() if c.driver != "mock")
        if real:
            raise MockPoolError(f"demo yapılandırmasında mock olmayan sağlayıcı var: {real}")
        pool = factory(app_cfg, env, wiring)
        print("demo_daemon: sağlayıcı havuzu mock (doğrulandı)", file=sys.stderr, flush=True)
        return pool

    try:
        setattr(api_app, "_default_pool", guarded)  # noqa: B010
    except (AttributeError, TypeError) as exc:
        raise MockPoolError(f"_default_pool değiştirilemedi: {exc}") from exc
    if getattr(api_app, "_default_pool", None) is not guarded:
        raise MockPoolError("_default_pool değiştirilemedi; gerçek sağlayıcılara düşülmez")


def _policy() -> RoutingPolicy:
    def prof(*names: str, candidates: bool = False) -> Profile:
        refs = [ModelRef(provider=n, model="m") for n in names]
        return (
            Profile(candidates=refs) if candidates else Profile(primary=refs[0], fallback=refs[1:])
        )

    return RoutingPolicy(
        policy_revision="demo",
        profiles={
            "triage": prof("local"),
            "planner_default": prof("claude"),
            "coder_standard": prof("claude"),
            "coder_light": prof("claude"),
            "verifier_light": prof("codex", candidates=True),
            "verifier_full": prof("codex", candidates=True),
        },
        routing_rules=RoutingRules(
            by_category={
                "feature": "coder_standard",
                "bugfix": "coder_standard",
                "refactor": "coder_standard",
                "test": "coder_standard",
                "docs": "coder_light",
                "chore": "coder_light",
            }
        ),
    )


# --- hazırlık -------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    ident = ["-c", "user.name=aios-demo", "-c", "user.email=demo@aios.local"]
    return subprocess.run(
        ["git", *ident, "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,  # stdout/stderr ayrı yakalanır (birleştirilmez)
        text=True,
        encoding="utf-8",
        start_new_session=True,
    ).stdout.strip()


def prepare_repo(repo: Path) -> Path:
    """Boş/olmayan yola küçük deneme reposu kurar; var olan git reposuna dokunmaz."""
    repo = repo.expanduser().resolve()
    if repo.exists() and any(repo.iterdir()):
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        )
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != repo:
            raise SystemExit(f"demo repo dizini boş değil ve git reposu değil: {repo}")
        return repo
    for rel, text in REPO_FILES.items():
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def register_project(runs_db: Path, repo: Path) -> None:
    """Projeyi runs.db'ye yazar (daemon açılmadan önce; idempotent)."""
    store = RunStore(runs_db)
    try:
        if any(p.path == str(repo) for p in store.list_projects()):
            return
        store.add_project(
            ProjectInfo(id=DEMO_PROJECT_ID, name="demo", path=str(repo), added_at=datetime.now(UTC))
        )
    finally:
        store.close()


def write_configs(home: Path, token_path: Path, port: int) -> Path:
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    policy_path = home / "routing_policy.yaml"
    policy_path.write_text(
        json.dumps(_policy().model_dump(mode="json"), indent=2), encoding="utf-8"
    )
    config = {
        "version": 1,
        "daemon": {
            "host": "127.0.0.1",
            "port": port,
            "aios_home": str(home),
            "worktree_root": str(home / "worktrees"),
            "lab_db_path": str(home / "lab.db"),
            "runs_db_path": str(home / "runs.db"),
            "sessions_db_path": str(home / "sessions.db"),
            "drafts_dir": str(home / "drafts"),
            "token_path": str(token_path),
            "routing_policy_path": str(policy_path),
        },
        "providers": {n: {"driver": "mock", "models": {"m": "mock"}} for n in _FAMILIES},
    }
    config_path = home / "config.yaml"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path


def _is_real_aios(path: Path) -> bool:
    real = (Path.home() / ".aios").resolve()
    p = path.expanduser().resolve()
    return p == real or p.is_relative_to(real)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="demo_daemon", description="Mock sağlayıcılı deneme daemon'u")
    ap.add_argument("--aios-home", type=Path, default=None)
    ap.add_argument("--token-path", type=Path, default=None)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--scenario", choices=("auto", "fast", "plan"), default="auto")
    ap.add_argument("--demo-repo", nargs="?", const="", default=None, metavar="DIR")
    ap.add_argument("--delay", type=float, default=0.4)
    args = ap.parse_args(argv)

    env_home = os.environ.get("AIOS_HOME")
    home: Path
    if args.aios_home is not None:
        home = args.aios_home
    elif env_home:
        home = Path(env_home)
    else:
        home = Path(tempfile.mkdtemp(prefix="aios-demo-")) / "aios-home"
    home = home.expanduser().resolve()
    env_token = os.environ.get("AIOS_TOKEN_PATH")
    token_path = args.token_path or (Path(env_token) if env_token else home / "daemon.token")
    token_path = token_path.expanduser().resolve()
    for label, p in (("aios-home", home), ("token yolu", token_path)):
        if _is_real_aios(p):
            print(f"demo_daemon: {label} gerçek ~/.aios altında olamaz: {p}", file=sys.stderr)
            return 2
    if not 1 <= args.port <= 65535:
        print(f"demo_daemon: geçersiz port: {args.port}", file=sys.stderr)
        return 2

    config_path = write_configs(home, token_path, args.port)
    repo: Path | None = None
    if args.demo_repo is not None:
        repo = Path(args.demo_repo) if args.demo_repo else home.with_name(home.name + "-demo-repo")
        repo = prepare_repo(repo)
        if repo.is_relative_to(home) or home.is_relative_to(repo):
            print(f"demo_daemon: demo repo aios-home ile çakışamaz: {repo}", file=sys.stderr)
            return 2
        try:  # kilit başkasındaysa kayıt yazılmaz; asıl hata aşağıda main() tarafından verilir
            lock_fd = acquire_instance_lock(home)
        except DaemonAlreadyRunning:
            pass
        else:
            try:
                register_project(home / "runs.db", repo)
            finally:
                release_instance_lock(lock_fd)

    print(
        "demo_daemon (mock, sıfır maliyet)\n"
        f"  aios_home : {home}\n"
        f"  port      : {args.port}\n"
        f"  token yolu: {token_path}   (içerik basılmaz; masaüstünde AIOS_TOKEN_PATH aynı olmalı)\n"
        f"  senaryo   : {args.scenario}"
        + (
            "  ('hızlı'/'fast' geçen istek hızlı yol, diğerleri plan onaylı)"
            if args.scenario == "auto"
            else ""
        )
        + (f"\n  demo proje: {repo} (id: {DEMO_PROJECT_ID})" if repo else ""),
        file=sys.stderr,
        flush=True,
    )
    # create_app'in varsayılan havuzu yerine sahte havuz; kalan her şey gerçek __main__ yoludur.
    try:
        install_mock_pool(make_pool_factory(args.scenario, args.delay))
    except MockPoolError as exc:
        print(f"demo_daemon: {exc}", file=sys.stderr)
        return 2
    return api_main.main(["--config", str(config_path)])


if __name__ == "__main__":
    raise SystemExit(main())
