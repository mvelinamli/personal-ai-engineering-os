"""Faz 6C G — mimar profili uçtan uca (ADR-006 DoD 4, D10, K6/K7).

Gerçek git repo + gerçek ``Orchestrator``/``ProviderPool``/``LabStore`` (lab.db göç 2:
``profile_name``) + gerçek 6A dilimleyici; sağlayıcılar MockAdapter (istemleri kaydeder). Koşu
plan onayı → işçi → denetim → birleştirme ile sonuna dek gider.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import (
    ARCHITECT_PROFILE,
    ModelRef,
    Profile,
    ProviderConfig,
    RoutingPolicy,
)
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunState, TaskState
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.worktree import WorktreeManager

from .helpers import contract, make_policy, make_project, make_repo, run_async, sh_git, worker_step

NEW_A = "def a():\n    return 42\n"
PLAN = {"summary": "tek dosya", "tasks": [contract("T1", "src/a.py")]}
BUDGET = 6000
# Haritaya hiç girmemesi gereken izlenen gizli dosyalar (REPO_MAP_SECRET_GLOBS + protected_paths).
SECRETS = {
    ".env": "API_KEY=GIZLI_ENV",
    "deploy/id_ed25519": "GIZLI_ED25519",
    "home/.netrc": "machine h password GIZLI_NETRC",
    ".git-credentials": "https://u:GIZLI_GITCRED@h",
    "certs/app.p12": "GIZLI_P12",
    "android/app.jks": "GIZLI_JKS",
    "keys/tls.pem": "GIZLI_PEM",
}
_MAP_HEAD = "clipped to a fixed budget, read files yourself if needed):\n"
_MAP_TAIL = "\n\nProduce a PlanProposal"


def _triage(complexity: str, files: int) -> dict[str, Any]:
    return {
        "category": "feature",
        "complexity": complexity,
        "fast_path_eligible": False,
        "estimated_files": files,
        "rationale": "r",
    }


def _policy() -> RoutingPolicy:
    base = make_policy()
    profiles = dict(base.profiles)
    # Ayrı sağlayıcı: hangi profilin kullanıldığı çağrı kaydından doğrulanır.
    profiles[ARCHITECT_PROFILE] = Profile(
        primary=ModelRef(provider="arch", model="m"), context_budget_chars=BUDGET
    )
    return base.model_copy(update={"profiles": profiles})


def _claude_step(req: InvokeRequest) -> dict[str, Any]:
    if req.mode == "read_only":
        return PLAN
    step = worker_step({"T1": [{"src/a.py": NEW_A}]})
    assert callable(step)
    out = step(req)
    assert isinstance(out, dict)
    return out


@dataclass
class Result:
    run_id: str
    plan_req: InvokeRequest
    arch: MockAdapter
    claude: MockAdapter
    lab_db: Path
    repo: Path


def _run(tmp_path: Path, triage: dict[str, Any]) -> Result:
    repo = make_repo(tmp_path)
    for rel, body in SECRETS.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(body, encoding="utf-8")
    (repo / "src" / "util.py").write_text(
        "def helper(x: int) -> int:\n    return x + 1\n", encoding="utf-8"
    )
    sh_git(repo, "add", "-f", "-A")
    sh_git(repo, "commit", "-q", "-m", "gizli + util")

    arch = MockAdapter("arch", "anthropic", script=[PLAN], can_edit=False)
    claude = MockAdapter("claude", "anthropic", script=[_claude_step])
    adapters: dict[str, ProviderAdapter] = {
        "local": MockAdapter("local", "local", script=[triage], can_edit=False),
        "claude": claude,
        "codex": MockAdapter(
            "codex",
            "openai",
            script=[
                {
                    "task_id": "T1",
                    "attempt": 1,
                    "verdict": "approve",
                    "confidence": 0.9,
                    "criteria_met": [{"criterion": "c", "met": True}],
                    "findings": [],
                    "summary": "ok",
                }
            ],
            can_edit=False,
        ),
        "arch": arch,
    }
    configs = {
        n: ProviderConfig(driver="mock", max_concurrency=2, models={"m": f"{n}-model"})
        for n in adapters
    }
    run_store = RunStore(tmp_path / "runs.db")
    lab = LabStore(tmp_path / "lab.db")
    orch = Orchestrator(
        ProviderPool(adapters, configs),
        _policy(),
        make_project(),
        wt=WorktreeManager(repo, tmp_path / "aios-worktrees", "demo"),
        run_store=run_store,
        lab_store=lab,
        context_cache_dir=tmp_path / "ctx-cache",
    )

    async def go() -> str:
        run_id = await orch.start_run("a() 42 dönsün", repo)
        await orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
        await orch.resolve(run_id, ResolveRequest(action=ResolveAction.APPROVE_PLAN))
        await orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        await orch.resolve(run_id, ResolveRequest(action=ResolveAction.APPROVE_MERGE))
        await orch.wait_for_state(run_id, RunState.COMPLETED)
        await orch.join(run_id)
        snap = orch.snapshot(run_id)
        assert snap is not None and [t.state for t in snap.tasks] == [TaskState.APPROVED]
        return run_id

    try:
        run_id = run_async(go)
    finally:
        run_store.close()
        lab.close()
    plan_reqs = [c for a in (arch, claude) for c in a.calls if c.mode == "read_only"]
    assert len(plan_reqs) == 1
    assert sh_git(repo, "show", "main:src/a.py") + "\n" == NEW_A
    return Result(run_id, plan_reqs[0], arch, claude, tmp_path / "lab.db", repo)


def _planner_telemetry(res: Result) -> list[tuple[str | None, str]]:
    with LabStore(res.lab_db) as lab:  # diskten yeniden açılış: profile_name kalıcı
        return [(t.profile_name, t.provider) for t in lab.fetch(res.run_id) if t.role == "planner"]


@pytest.mark.parametrize(
    ("complexity", "files"),
    [("complex", 2), ("moderate", 9)],
    ids=["complex-triage", "files-over-threshold"],
)
def test_architect_profile_plans_with_sliced_repo_map(
    tmp_path: Path, complexity: str, files: int
) -> None:
    res = _run(tmp_path, _triage(complexity, files))
    prompt = res.plan_req.prompt
    assert res.plan_req in res.arch.calls  # mimar sağlayıcısı planladı
    assert [c.mode for c in res.claude.calls] == ["workspace_write"]  # planner_default yok
    assert "Repo summary" not in prompt
    start = prompt.index(_MAP_HEAD) + len(_MAP_HEAD)
    repo_map = prompt[start : prompt.index(_MAP_TAIL, start)]
    assert "def a():\n    return 1" in repo_map  # 0. halka tam içerik
    assert "def helper(x: int) -> int" in repo_map
    assert len(repo_map) <= BUDGET  # DoD 4: bütçe aşılmaz
    assert "GIZLI" not in prompt  # gizli dosyalar ne içerik ne ad olarak
    for rel in SECRETS:
        assert rel not in repo_map
    assert _planner_telemetry(res) == [(ARCHITECT_PROFILE, "arch")]


def test_below_threshold_uses_planner_default(tmp_path: Path) -> None:
    res = _run(tmp_path, _triage("moderate", 8))  # 8 > 8 değil
    assert res.arch.calls == []
    assert res.plan_req in res.claude.calls
    assert "Repo summary:\n" in res.plan_req.prompt and "Repo map" not in res.plan_req.prompt
    assert _planner_telemetry(res) == [("planner_default", "claude")]
