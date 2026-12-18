"""Uçtan uca test düzeneği: gerçek geçici git repo + MockAdapter'lı gerçek ProviderPool."""

import asyncio
import re
import subprocess
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aios_daemon.contracts.config import (
    GateSpec,
    ModelRef,
    Profile,
    ProjectConfig,
    ProviderConfig,
    RoutingPolicy,
    RoutingRules,
)
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult, ModelFamily
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import (
    ResolveAction,
    ResolveRequest,
    RunSnapshot,
    RunState,
    TaskState,
)
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter, MockStep
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.osutil.winargv import quote_arg
from aios_daemon.workspace.worktree import WorktreeManager

IDENT = ["-c", "user.name=test", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
_TASK_RE = re.compile(r"^Task (\S+):", re.MULTILINE)

# Deterministik kapı: src/ altında "BUG" içeren her dosya pytest biçiminde hata üretir.
CHECK_PY = """\
import pathlib
import sys

bad = sorted(p for p in pathlib.Path("src").rglob("*.py") if "BUG" in p.read_text())
for p in bad:
    print(f"FAILED tests/test_{p.stem}.py::test_{p.stem} - AssertionError: BUG")
sys.exit(1 if bad else 0)
"""

# Bir işçi denemesi: yazılacak dosyalar ya da "blocked".
WorkerAction = dict[str, str] | str


def run_async[T](factory: Callable[[], Awaitable[T]]) -> T:
    async def wrap() -> T:
        return await factory()

    return asyncio.run(wrap())


def sh_git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *IDENT, *args],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


def make_repo(tmp_path: Path, *, gitignore: bool = True) -> Path:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "src" / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (r / "src" / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    (r / "README.md").write_text("# demo\n", encoding="utf-8")
    (r / "check.py").write_text(CHECK_PY, encoding="utf-8")
    if gitignore:
        (r / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    sh_git(r, "init", "-q", "-b", "main")
    sh_git(r, "add", "-A")
    sh_git(r, "commit", "-q", "-m", "init")
    return r


def task_id_of(req: InvokeRequest) -> str:
    m = _TASK_RE.search(req.prompt)
    return m.group(1) if m else "?"


def worker_step(plan: dict[str, list[WorkerAction]]) -> MockStep:
    """Görev başına deneme sırasıyla worktree'ye dosya yazan sahte işçi."""
    counters: dict[str, int] = {}

    def step(req: InvokeRequest) -> dict[str, Any]:
        tid = task_id_of(req)
        n = counters.get(tid, 0)
        counters[tid] = n + 1
        actions = plan[tid]
        action = actions[min(n, len(actions) - 1)]
        if isinstance(action, str):
            return {
                "task_id": tid,
                "attempt": n + 1,
                "status": "blocked",
                "summary": "blocked",
                "modified_files": [],
                "decisions_made": [],
                "block_reason": action,
            }
        for rel, content in action.items():
            p = req.workdir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        return {
            "task_id": tid,
            "attempt": n + 1,
            "status": "completed",
            "summary": "done",
            "modified_files": sorted(action),
            "decisions_made": [],
        }

    return step


def verdict(tid: str, *, approve: bool = True, severity: str = "major") -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    if not approve:
        findings.append(
            {
                "severity": severity,
                "file_path": "src/a.py",
                "line_hint": 2,
                "issue": "returns wrong value",
                "suggested_fix": "return 42",
            }
        )
    return {
        "task_id": tid,
        "attempt": 1,
        "verdict": "approve" if approve else "request_changes",
        "confidence": 0.9,
        "criteria_met": [{"criterion": "c", "met": approve}],
        "findings": findings,
        "summary": "ok" if approve else "changes needed",
    }


def verifier_step(plan: dict[str, list[bool]] | None = None) -> MockStep:
    """Görev başına çağrı sırasıyla onay/ret; varsayılan onay."""
    counters: dict[str, int] = {}

    def step(req: InvokeRequest) -> dict[str, Any]:
        tid = task_id_of(req)
        n = counters.get(tid, 0)
        counters[tid] = n + 1
        seq = (plan or {}).get(tid, [True])
        return verdict(tid, approve=seq[min(n, len(seq) - 1)])

    return step


def triage_result(*, fast: bool) -> dict[str, Any]:
    return {
        "category": "feature",
        "complexity": "simple" if fast else "moderate",
        "fast_path_eligible": fast,
        "estimated_files": 1 if fast else 2,
        "rationale": "r",
    }


def contract(tid: str, path: str, depends_on: list[str] | None = None) -> dict[str, Any]:
    return {
        "task_id": tid,
        "title": f"edit {path}",
        "objective": f"change {path}",
        "depends_on": depends_on or [],
        "context_files": [path],
        "allowed_paths": [path],
        "acceptance_criteria": [f"{path} changed"],
        "task_category": "feature",
        "assigned_profile": "coder_standard",
    }


def _profile(*providers: str, candidates: bool = False) -> Profile:
    refs = [ModelRef(provider=p, model="m") for p in providers]
    if candidates:
        return Profile(candidates=refs)
    return Profile(primary=refs[0], fallback=refs[1:])


def make_policy(worker_chain: tuple[str, ...] = ("claude",)) -> RoutingPolicy:
    return RoutingPolicy(
        policy_revision="e2e",
        profiles={
            "triage": _profile("local"),
            "planner_default": _profile("claude"),
            "coder_standard": _profile(*worker_chain),
            "coder_light": _profile(*worker_chain),
            "verifier_light": _profile("codex", candidates=True),
            "verifier_full": _profile("codex", candidates=True),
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


def make_project(extra_gates: Sequence[GateSpec] = ()) -> ProjectConfig:
    return ProjectConfig(
        project_name="demo",
        primary_language="python",
        gates=[
            *extra_gates,
            GateSpec(name="test", command=f"{quote_arg(sys.executable)} check.py"),
        ],
    )


@dataclass
class Harness:
    repo: Path
    wt: WorktreeManager
    run_store: RunStore
    lab: LabStore
    pool: ProviderPool
    orch: Orchestrator
    adapters: dict[str, MockAdapter]
    events: list[OSEvent] = field(default_factory=list[OSEvent])

    def close(self) -> None:
        self.run_store.close()
        self.lab.close()

    def event_types(self, run_id: str) -> list[str]:
        return [e.event_type for e in self.events if e.run_id == run_id]

    async def wait_task(self, run_id: str, tid: str, state: TaskState) -> RunSnapshot:
        def pred(s: RunSnapshot) -> bool:
            return any(t.task_id == tid and t.state is state for t in s.tasks)

        return await self.orch.wait_until(run_id, pred)


def make_harness(
    tmp_path: Path,
    *,
    triage: dict[str, Any],
    worker: MockStep,
    verifier: MockStep | None = None,
    planner: list[MockStep] | None = None,
    worker_chain: tuple[str, ...] = ("claude",),
    extra: dict[str, MockAdapter] | None = None,
    worker_delay: float = 0.0,
    gitignore: bool = True,
    extra_gates: Sequence[GateSpec] = (),
) -> Harness:
    repo = make_repo(tmp_path, gitignore=gitignore)
    wt = WorktreeManager(repo, tmp_path / "aios-worktrees", "demo")
    families: dict[str, ModelFamily] = {"local": "local", "claude": "anthropic", "codex": "openai"}
    adapters: dict[str, MockAdapter] = {
        "local": MockAdapter("local", families["local"], script=[triage], can_edit=False),
        # Planlayıcı ve işçi aynı sağlayıcıda: çağrıyı istem içeriğine göre ayır.
        "claude": MockAdapter(
            "claude", "anthropic", script=[_route(worker, planner or [])], delay=worker_delay
        ),
        "codex": MockAdapter(
            "codex", "openai", script=[verifier or verifier_step()], can_edit=False
        ),
        **(extra or {}),
    }
    configs = {
        name: ProviderConfig(driver="mock", max_concurrency=2, models={"m": f"{name}-model"})
        for name in adapters
    }
    pool = ProviderPool(dict[str, ProviderAdapter](adapters), configs)
    run_store = RunStore(tmp_path / "runs.db")
    lab = LabStore(tmp_path / "lab.db")
    events: list[OSEvent] = []
    orch = Orchestrator(
        pool,
        make_policy(worker_chain),
        make_project(extra_gates),
        wt=wt,
        run_store=run_store,
        lab_store=lab,
        on_event=events.append,
    )
    return Harness(repo, wt, run_store, lab, pool, orch, adapters, events)


def _route(worker: MockStep, planner: list[MockStep]) -> MockStep:
    plans = list(planner)

    async def step(req: InvokeRequest) -> InvokeResult | dict[str, Any]:
        if req.mode == "read_only" and plans:  # planlayıcı salt okunur çağrılır
            out = plans.pop(0) if len(plans) > 1 else plans[0]
            return await _apply(out, req)
        return await _apply(worker, req)

    return step


async def _apply(step: MockStep, req: InvokeRequest) -> InvokeResult | dict[str, Any]:
    if callable(step):
        out: Any = step(req)
        if asyncio.iscoroutine(out):
            out = await out
        return out
    return step


# --- paylaşılan koşu yardımcıları (staging/DAG e2e testleri) -----------------------------------

APPROVE_PLAN = ResolveRequest(action=ResolveAction.APPROVE_PLAN)
APPROVE_MERGE = ResolveRequest(action=ResolveAction.APPROVE_MERGE)
ABORT = ResolveRequest(action=ResolveAction.ABORT)


def retry(tid: str) -> ResolveRequest:
    return ResolveRequest(action=ResolveAction.RETRY_ESCALATED, task_id=tid)


def skip(tid: str) -> ResolveRequest:
    return ResolveRequest(action=ResolveAction.SKIP_TASK, task_id=tid)


async def merge_and_finish(h: Harness, run_id: str) -> None:
    await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_MERGE)
    await h.orch.wait_for_state(run_id, RunState.COMPLETED)
    await h.orch.join(run_id)


def assert_clean(h: Harness) -> None:
    """Koşu sonrası: yalnız ana worktree; `refs/aios/` ve `aios/*` dalı kalmadı."""
    assert sh_git(h.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert sh_git(h.repo, "for-each-ref", "refs/aios/") == ""
    assert sh_git(h.repo, "branch", "--list", "aios/*") == ""


def transitions(h: Harness, tid: str) -> list[dict[str, Any]]:
    """Görevin `task.state_changed` yükleri (yayın sırasıyla)."""
    return [
        e.payload for e in h.events if e.event_type == "task.state_changed" and e.task_id == tid
    ]
