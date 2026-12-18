"""Mimar profili + 6A dilimleyici bağlaması (ADR-006 D10, K6/K7): git repo + sahte sürücü."""

import asyncio
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

import aios_daemon.core.orchestrator as orch_mod
from aios_daemon.context.ast_indexer import AstIndexer
from aios_daemon.contracts.config import (
    ModelRef,
    Profile,
    ProviderConfig,
    RoutingPolicy,
    RoutingRules,
)
from aios_daemon.contracts.context import RepoMapSlice
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunState
from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.core.prompts import REPO_MAP_CLIP_MARKER
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.osutil.proc import ProcResult
from aios_daemon.workspace.git import GitError
from aios_daemon.workspace.worktree import WorktreeManager
from tests.e2e.helpers import contract, make_project, make_repo, sh_git

_MAP_HEAD = "clipped to a fixed budget, read files yourself if needed):\n"
_MAP_TAIL = "\n\nProduce a PlanProposal"

# Büyük dosya: gövdeler bütçeye sığmaz, dilimleyici imzaya/özete düşürür.
BIG = "".join(
    f"def func_{i}(x: int) -> int:\n    BODY_MARKER_{i} = x * {i}\n    return BODY_MARKER_{i}\n\n"
    for i in range(200)
)


def _profile(provider: str, **kw: Any) -> Profile:
    return Profile(primary=ModelRef(provider=provider, model="m"), **kw)


def _policy(*, architect: bool = True, budget: int | None = None) -> RoutingPolicy:
    profiles = {
        "triage": _profile("local"),
        "planner_default": _profile("claude"),
        "coder_standard": _profile("claude"),
    }
    if architect:
        extra: dict[str, Any] = {} if budget is None else {"context_budget_chars": budget}
        # Ayrı sağlayıcı: hangi profilin kullanıldığı çağrı kaydından doğrulanır.
        profiles["architect_wide_context"] = _profile("arch", **extra)
    return RoutingPolicy(
        policy_revision="arch",
        profiles=profiles,
        routing_rules=RoutingRules(by_category={"feature": "coder_standard"}),
    )


def _triage(complexity: str, files: int) -> dict[str, Any]:
    return {
        "category": "feature",
        "complexity": complexity,
        "fast_path_eligible": False,
        "estimated_files": files,
        "rationale": "r",
    }


class _Env:
    def __init__(
        self,
        tmp_path: Path,
        *,
        triage: dict[str, Any],
        policy: RoutingPolicy,
        cache_dir: Path | None = None,
        big: bool = False,
    ) -> None:
        self.repo = make_repo(tmp_path)
        if big:
            (self.repo / "src" / "big.py").write_text(BIG, encoding="utf-8")
            sh_git(self.repo, "add", "-A")
            sh_git(self.repo, "commit", "-q", "-m", "big")
        plan = {"summary": "p", "tasks": [contract("T1", "src/a.py")]}
        self.planner = MockAdapter("claude", "anthropic", script=[plan])
        self.architect = MockAdapter("arch", "anthropic", script=[plan])
        adapters: dict[str, MockAdapter] = {
            "local": MockAdapter("local", "local", script=[triage], can_edit=False),
            "claude": self.planner,
            "arch": self.architect,
        }
        configs = {
            n: ProviderConfig(driver="mock", max_concurrency=2, models={"m": f"{n}-model"})
            for n in adapters
        }
        self.store = RunStore(tmp_path / "runs.db")
        self.events: list[OSEvent] = []
        self.orch = Orchestrator(
            ProviderPool(dict[str, ProviderAdapter](adapters), configs),
            policy,
            make_project(),
            wt=WorktreeManager(self.repo, tmp_path / "aios-worktrees", "demo"),
            run_store=self.store,
            lab_store=None,
            on_event=self.events.append,
            context_cache_dir=cache_dir,
        )
        self.telemetry: list[ExecutionTelemetry] = []
        self.orch._record = self.telemetry.append  # type: ignore[method-assign]

    def plan_calls(self) -> list[InvokeRequest]:
        """Planlama çağrıları (mimar + planlayıcı sağlayıcıları, read_only)."""
        return [c for a in (self.architect, self.planner) for c in a.calls if c.mode == "read_only"]

    def plan_once(self, *, revise: bool = False) -> InvokeRequest:
        """Plan önerisine kadar sürer (``revise``: bir REVISE_PLAN turu), planı reddeder;
        son planlama isteğini döner."""

        async def go() -> None:
            run_id = await self.orch.start_run("big refactor", self.repo)
            await self.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
            if revise:
                await self.orch.resolve(
                    run_id, ResolveRequest(action=ResolveAction.REVISE_PLAN, feedback="daha küçük")
                )
                await self.orch.wait_until(
                    run_id,
                    lambda s: (
                        s.state is RunState.AWAITING_PLAN_APPROVAL and len(self.plan_calls()) == 2
                    ),
                )
            await self.orch.resolve(run_id, ResolveRequest(action=ResolveAction.REJECT_PLAN))
            await self.orch.join(run_id)

        try:
            asyncio.run(go())
        finally:
            self.store.close()
        reqs = self.plan_calls()
        assert len(reqs) == (2 if revise else 1)
        return reqs[-1]

    def warnings(self) -> list[dict[str, Any]]:
        return [
            e.payload
            for e in self.events
            if e.event_type == "task.progress" and e.payload.get("kind") == "warning"
        ]


def _repo_map(prompt: str) -> str:
    start = prompt.index(_MAP_HEAD) + len(_MAP_HEAD)
    return prompt[start : prompt.index(_MAP_TAIL, start)]


class _SliceSpy:
    """`slice_repo`'yu kaydeder; `result`/`error` verilmezse gerçek dilimleyiciye geçer."""

    def __init__(
        self,
        result: RepoMapSlice | None = None,
        error: Exception | None = None,
        sleep: float = 0.0,
    ):
        self.calls: list[dict[str, Any]] = []
        self.results: list[RepoMapSlice] = []
        self._result = result
        self._error = error
        self._sleep = sleep
        self._real = orch_mod.slice_repo

    def __call__(
        self,
        root: Path,
        *,
        allowed_paths: Sequence[str],
        context_files: Sequence[str],
        indexer: AstIndexer,
        max_context_chars: int,
        files: Sequence[str] | None = None,
    ) -> RepoMapSlice:
        self.calls.append(
            {
                "root": root,
                "allowed_paths": list(allowed_paths),
                "context_files": list(context_files),
                "indexer": indexer,
                "budget": max_context_chars,
                "files": list(files) if files is not None else None,
            }
        )
        if self._sleep:
            time.sleep(self._sleep)  # iş parçacığında (asyncio.to_thread)
        if self._error is not None:
            raise self._error
        out = self._result or self._real(
            root,
            allowed_paths=allowed_paths,
            context_files=context_files,
            indexer=indexer,
            max_context_chars=max_context_chars,
            files=files,
        )
        self.results.append(out)
        return out


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> _SliceSpy:
    s = _SliceSpy()
    monkeypatch.setattr(orch_mod, "slice_repo", s)
    return s


def test_complex_triage_uses_architect_with_sliced_repo_map(tmp_path: Path, spy: _SliceSpy) -> None:
    cache = tmp_path / "ctx-cache"
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy(), cache_dir=cache)
    req = env.plan_once()

    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["allowed_paths"] == ["**"] and call["context_files"] == []
    assert call["budget"] == 400_000  # profil varsayılanı (DEFAULT_CONTEXT_BUDGET_CHARS)
    assert call["root"] == env.repo  # worktree değil, ana repo kökü
    assert sorted(call["files"] or []) == sorted(sh_git(env.repo, "ls-files").splitlines())
    # IndexCache koşu başına, verilen önbellek dizininde.
    assert call["indexer"].cache is not None and call["indexer"].cache.root == cache
    assert any(cache.rglob("*.json"))

    prompt = req.prompt
    assert "Repo summary" not in prompt
    repo_map = _repo_map(prompt)
    assert "def a():\n    return 1" in repo_map.replace("\r\n", "\n")  # 0. halka: tam içerik
    assert repo_map == spy.results[0].rendered.strip()
    assert env.warnings() == []
    # Mimar profili kendi sağlayıcısıyla çağrıldı; planlayıcı profili hiç çağrılmadı.
    assert [c.mode for c in env.architect.calls] == ["read_only"]
    assert [c for c in env.planner.calls if c.mode == "read_only"] == []
    planner_tel = [t for t in env.telemetry if t.role == "planner"]
    assert [t.profile_name for t in planner_tel] == ["architect_wide_context"]
    assert planner_tel[0].provider == "arch"


def test_more_files_than_threshold_uses_architect(tmp_path: Path, spy: _SliceSpy) -> None:
    env = _Env(tmp_path, triage=_triage("moderate", 9), policy=_policy())
    req = env.plan_once()
    assert len(spy.calls) == 1 and "Repo map" in req.prompt


@pytest.mark.parametrize(("complexity", "files"), [("moderate", 8), ("simple", 2)])
def test_non_architect_path_never_slices(
    tmp_path: Path, spy: _SliceSpy, complexity: str, files: int
) -> None:
    env = _Env(tmp_path, triage=_triage(complexity, files), policy=_policy())
    req = env.plan_once()
    assert spy.calls == []
    assert "Repo summary:\n" in req.prompt and "Repo map" not in req.prompt
    assert "src/a.py" in req.prompt
    assert env.architect.calls == []
    assert [t.profile_name for t in env.telemetry if t.role == "planner"] == ["planner_default"]


def test_missing_architect_profile_falls_back_to_planner(tmp_path: Path, spy: _SliceSpy) -> None:
    env = _Env(tmp_path, triage=_triage("complex", 20), policy=_policy(architect=False))
    req = env.plan_once()
    assert spy.calls == []
    assert "Repo summary:\n" in req.prompt


def test_budget_exceeded_degrades_and_stays_within_budget(tmp_path: Path, spy: _SliceSpy) -> None:
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy(budget=1000), big=True)
    req = env.plan_once()

    assert spy.calls[0]["budget"] == 1000
    sliced = spy.results[0]
    assert sliced.raw_chars > 1000 and sliced.estimated_chars <= 1000  # ADR-006 DoD 4
    repo_map = _repo_map(req.prompt)
    assert len(repo_map) <= 1000
    assert "BODY_MARKER_199" not in repo_map  # gövde bütçeye sığmadı, düşürüldü


def test_oversized_slice_is_clipped_defensively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fat = RepoMapSlice(
        full_files=[],
        signature_map={},
        summary_files=[],
        estimated_chars=5000,
        budget_chars=1000,
        rendered="y" * 5000,
    )
    monkeypatch.setattr(orch_mod, "slice_repo", _SliceSpy(result=fat))
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy(budget=1000))
    repo_map = _repo_map(env.plan_once().prompt)
    assert len(repo_map) == 1000 and repo_map.endswith(REPO_MAP_CLIP_MARKER.strip())


def test_slicer_error_falls_back_to_file_list_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = _SliceSpy(error=RuntimeError("tree-sitter patladı"))
    monkeypatch.setattr(orch_mod, "slice_repo", broken)
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy())
    req = env.plan_once()  # koşu düşmedi: plan önerildi ve reddedildi

    assert len(broken.calls) == 1
    assert "Repo summary:\n" in req.prompt and "src/a.py" in req.prompt
    assert "Repo map" not in req.prompt
    warns = env.warnings()
    assert len(warns) == 1 and warns[0]["role"] == "planner"
    assert "tree-sitter patladı" in warns[0]["summary"]


def test_revise_plan_reuses_repo_map(tmp_path: Path, spy: _SliceSpy) -> None:
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy())
    env.plan_once(revise=True)
    assert len(spy.calls) == 1  # harita yalnız bir kez üretilir
    first, second = env.plan_calls()
    assert all(c in env.architect.calls for c in (first, second))
    assert _repo_map(first.prompt) == _repo_map(second.prompt)
    assert "daha küçük" in second.prompt and "Repo summary" not in second.prompt


def test_git_ls_files_error_falls_back_to_file_list(
    tmp_path: Path, spy: _SliceSpy, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = orch_mod.git_out

    async def flaky(repo: Path, *args: str, **kw: Any) -> str:
        if args == ("ls-files", "-z"):
            raise GitError(ProcResult(("git", *args), 128, "", "ls-files patladı", 1))
        return await real(repo, *args, **kw)

    monkeypatch.setattr(orch_mod, "git_out", flaky)
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy())
    req = env.plan_once()
    assert spy.calls == []  # dilimleyiciye hiç gidilmedi
    assert "Repo summary:\n" in req.prompt and "src/a.py" in req.prompt
    assert req in env.architect.calls  # mimar profili yine kullanıldı
    warns = env.warnings()
    assert len(warns) == 1 and "ls-files patladı" in warns[0]["summary"]


def test_secret_files_never_reach_repo_map(tmp_path: Path, spy: _SliceSpy) -> None:
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy())
    secrets = {
        ".env": "API_KEY=GIZLI_ENV",
        "sub/.ENV.local": "X=GIZLI_SUB_ENV",
        "keys/server.PEM": "GIZLI_PEM",
        "keys/tls.key": "GIZLI_KEY",
        "home/id_rsa": "GIZLI_RSA",
        ".npmrc": "//r/:_authToken=GIZLI_NPM",
        "pkg/.pypirc": "password=GIZLI_PYPI",
        "aws/credentials": "GIZLI_AWS",
        "home/.ssh/id_ed25519": "GIZLI_ED25519",
        "home/.ssh/id_ed25519.pub": "GIZLI_ED25519_PUB",
        "home/.ssh/id_ecdsa": "GIZLI_ECDSA",
        "home/.ssh/ID_DSA": "GIZLI_DSA",
        "home/.netrc": "machine x password GIZLI_NETRC",
        ".git-credentials": "https://u:GIZLI_GITCRED@h",
        "certs/client.p12": "GIZLI_P12",
        "certs/client.PFX": "GIZLI_PFX",
        "android/release.keystore": "GIZLI_KEYSTORE",
        "android/release.jks": "GIZLI_JKS",
        ".aios/project.yaml": "project_name: GIZLI_PROJ",
    }
    for rel, body in secrets.items():
        (env.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (env.repo / rel).write_text(body, encoding="utf-8")
    sh_git(env.repo, "add", "-f", "-A")
    sh_git(env.repo, "commit", "-q", "-m", "secrets")
    req = env.plan_once()
    files: list[str] = spy.calls[0]["files"] or []
    assert "src/a.py" in files
    assert not set(secrets) & set(files)
    assert "GIZLI" not in req.prompt


def test_slicer_timeout_falls_back_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = _SliceSpy(sleep=0.5)
    monkeypatch.setattr(orch_mod, "slice_repo", slow)
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy())
    env.orch.architect_slice_timeout_sec = 0.05
    req = env.plan_once()
    assert len(slow.calls) == 1
    assert "Repo summary:\n" in req.prompt and "Repo map" not in req.prompt
    warns = env.warnings()
    assert len(warns) == 1 and "TimeoutError" in warns[0]["summary"]


def test_empty_slice_falls_back_to_file_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = RepoMapSlice(
        full_files=[],
        signature_map={},
        summary_files=[],
        estimated_chars=0,
        budget_chars=1000,
        rendered="  \n",
    )
    monkeypatch.setattr(orch_mod, "slice_repo", _SliceSpy(result=empty))
    env = _Env(tmp_path, triage=_triage("complex", 2), policy=_policy())
    req = env.plan_once()
    assert "Repo summary:\n" in req.prompt and "Repo map" not in req.prompt
    assert env.warnings() == []
