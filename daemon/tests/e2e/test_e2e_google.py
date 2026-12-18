"""Faz 6C G — Google (Gemini CLI) sürücüsü uçtan uca (ADR-006 DoD 1, D1, D4, D9).

Gerçek git repo + gerçek ``Orchestrator`` + gerçek ``ProviderPool`` + gerçek ``GoogleCliAdapter``;
gemini yerine sahte ikili (``fake_gemini_ctl``), saat sahte. Gemini planlayıcı/denetçi rolündedir;
işçi Claude (mock) — K1: Gemini dosya düzenlemez.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from aios_daemon.contracts.config import (
    ModelRef,
    Profile,
    ProviderConfig,
    RoutingPolicy,
    RoutingRules,
    google_enforced_args,
)
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.events import OSEvent
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunState, TaskState
from aios_daemon.core.orchestrator import Orchestrator
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.google_cli import GoogleCliAdapter
from aios_daemon.drivers.mock import MockAdapter
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.run_store import RunStore
from aios_daemon.lab.store import LabStore
from aios_daemon.workspace.worktree import WorktreeManager

from .fake_gemini_ctl import PRO, FakeGemini, stream_ok
from .helpers import (
    contract,
    make_project,
    make_repo,
    run_async,
    sh_git,
    triage_result,
    verdict,
    worker_step,
)

T0 = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
NEW_A = "def a():\n    return 42\n"
REQUEST = "a() 42 dönsün GİZLİ_İSTEM_E2E"
PLAN = {"summary": "tek dosya", "tasks": [contract("T1", "src/a.py")]}
APPROVE_PLAN = ResolveRequest(action=ResolveAction.APPROVE_PLAN)
APPROVE_MERGE = ResolveRequest(action=ResolveAction.APPROVE_MERGE)


@dataclass
class Clock:
    t: datetime = T0

    def __call__(self) -> datetime:
        return self.t


def _chain(*providers: str, candidates: bool = False) -> Profile:
    refs = [ModelRef(provider=p, model="pro" if p == "gem" else "m") for p in providers]
    return Profile(candidates=refs) if candidates else Profile(primary=refs[0], fallback=refs[1:])


def _policy() -> RoutingPolicy:
    """Gemini planlayıcı ve denetçi zincirlerinin başında; işçi zincirinde de başta (K1: havuz
    ``workspace_write``'ta onu aday saymamalı)."""
    coder = _chain("gem", "claude")
    verifier = _chain("gem", "codex", candidates=True)
    return RoutingPolicy(
        policy_revision="e2e-google",
        profiles={
            "triage": _chain("local"),
            "planner_default": _chain("gem", "claude"),
            "coder_standard": coder,
            "coder_light": coder,
            "verifier_light": verifier,
            "verifier_full": verifier,
        },
        routing_rules=RoutingRules(
            by_category={"feature": "coder_standard", "docs": "coder_light"}
        ),
    )


def _claude_step(req: InvokeRequest) -> dict[str, Any]:
    """Yedek planlayıcı (read_only) ya da işçi (workspace_write)."""
    if req.mode == "read_only":
        return PLAN
    out = worker_step({"T1": [{"src/a.py": NEW_A}]})
    assert callable(out)
    res = out(req)
    assert isinstance(res, dict)
    return res


@dataclass
class GoogleHarness:
    repo: Path
    gemini: FakeGemini
    clock: Clock
    pool: ProviderPool
    orch: Orchestrator
    run_store: RunStore
    lab: LabStore
    claude: MockAdapter
    codex: MockAdapter
    events: list[OSEvent] = field(default_factory=list[OSEvent])

    def close(self) -> None:
        self.run_store.close()
        self.lab.close()

    def payloads(self, run_id: str, pred: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
        return [e.payload for e in self.events if e.run_id == run_id and pred(e.payload)]


def make_google_harness(tmp_path: Path, *, repo_setup: Callable[[Path], None] | None = None):
    repo = make_repo(tmp_path)
    if repo_setup is not None:
        repo_setup(repo)
    gemini = FakeGemini(tmp_path)
    clock = Clock()
    gem = GoogleCliAdapter(
        "gem",
        binary=str(gemini.binary),
        models={"pro": PRO},
        env={},
        now=clock,
        home=tmp_path,  # yalıtım yürüyüşü tmp'de durur; kullanıcı ~/.gemini'si okunmaz
    )
    claude = MockAdapter("claude", "anthropic", script=[_claude_step])
    codex = MockAdapter("codex", "openai", script=[verdict("T1")], can_edit=False)
    local = MockAdapter("local", "local", script=[triage_result(fast=False)], can_edit=False)
    adapters: dict[str, ProviderAdapter] = {
        "gem": gem,
        "claude": claude,
        "codex": codex,
        "local": local,
    }
    configs = {
        "gem": ProviderConfig(
            driver="google_gemini_cli", binary=str(gemini.binary), models={"pro": PRO}
        ),
        **{
            n: ProviderConfig(driver="mock", max_concurrency=2, models={"m": f"{n}-model"})
            for n in ("claude", "codex", "local")
        },
    }
    run_store = RunStore(tmp_path / "runs.db")
    lab = LabStore(tmp_path / "lab.db")
    pool = ProviderPool(adapters, configs, now=clock, persistence=run_store)
    events: list[OSEvent] = []
    orch = Orchestrator(
        pool,
        _policy(),
        make_project(),
        wt=WorktreeManager(repo, tmp_path / "aios-worktrees", "demo"),
        run_store=run_store,
        lab_store=lab,
        on_event=events.append,
    )
    return GoogleHarness(repo, gemini, clock, pool, orch, run_store, lab, claude, codex, events)


async def _run_to_completion(h: GoogleHarness) -> str:
    run_id = await h.orch.start_run(REQUEST, h.repo)
    await h.orch.wait_for_state(run_id, RunState.AWAITING_PLAN_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_PLAN)
    await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
    await h.orch.resolve(run_id, APPROVE_MERGE)
    await h.orch.wait_for_state(run_id, RunState.COMPLETED)
    await h.orch.join(run_id)
    return run_id


def _skips(h: GoogleHarness, run_id: str, reason_part: str) -> list[dict[str, Any]]:
    return h.payloads(
        run_id,
        lambda p: (
            p.get("type") == "pool.skipped"
            and p.get("provider") == "gem"
            and reason_part in str(p.get("reason"))
        ),
    )


# --- (e1) planlayıcı + denetçi Gemini; argv/stdin; işçi adayı değil -----------------------------


def test_gemini_plans_and_verifies_with_enforced_args_and_stdin_prompt(tmp_path: Path) -> None:
    h = make_google_harness(tmp_path)
    h.gemini.queue(stream_ok(json.dumps(PLAN)), stream_ok(json.dumps(verdict("T1"))))

    async def scenario() -> str:
        return await _run_to_completion(h)

    try:
        run_id = run_async(scenario)
        snap = h.orch.snapshot(run_id)
        assert snap is not None and [t.state for t in snap.tasks] == [TaskState.APPROVED]
        assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A

        calls = h.gemini.calls()
        assert len(calls) == 2  # planlayıcı + denetçi; işçi için hiç çalıştırılmadı
        enforced = list(google_enforced_args())
        assert enforced == [
            "--approval-mode",
            "plan",
            "--skip-trust",
            "-e",
            "none",
            "--allowed-mcp-server-names",
            "__aios_none__",
        ]
        for c in calls:
            argv: list[str] = c["argv"]
            assert argv[: len(enforced)] == enforced  # ikiliden hemen sonra, şablondan önce
            assert argv[len(enforced) :][:2] == [f"--model={PRO}", "--output-format=stream-json"]
            assert not any("GİZLİ_İSTEM_E2E" in a for a in argv)  # istem argv'de yok
        planner_call, verifier_call = calls
        assert "GİZLİ_İSTEM_E2E" in planner_call["stdin"]  # istem stdin'de
        assert Path(planner_call["cwd"]).resolve() == h.repo.resolve()
        assert "T1" in verifier_call["stdin"]
        assert Path(verifier_call["cwd"]).resolve() != h.repo.resolve()  # görev worktree'si

        # İşçi: workspace_write'ta Gemini aday değil (yetenek reddi, devre açmaz).
        assert _skips(h, run_id, "cannot edit files")
        assert [c.mode for c in h.claude.calls] == ["workspace_write"]
        assert h.codex.calls == []  # denetçi Gemini oldu, yedek çağrılmadı
        assert h.pool.health("gem") is None  # hiç geçiş yok

        tel = {t.role: t for t in h.lab.fetch(run_id)}
        assert tel["planner"].provider == "gem" and tel["planner"].model_family == "google"
        assert tel["planner"].profile_name == "planner_default"
        assert tel["verifier"].provider == "gem" and tel["worker"].provider == "claude"
        assert tel["planner"].tokens_in == 10 and tel["planner"].tokens_out == 5
    finally:
        h.close()


# --- (e2) kota çıktısı → devre açılır → yedek; açıkken çağrılmaz ----------------------------------


def test_quota_opens_circuit_and_falls_back_to_backup(tmp_path: Path) -> None:
    h = make_google_harness(tmp_path)
    h.gemini.queue({"scenario": "stream_quota_daily"})  # window + "retry in 3600s"

    async def scenario() -> str:
        return await _run_to_completion(h)

    try:
        run_id = run_async(scenario)
        assert len(h.gemini.calls()) == 1  # denetçi turunda devre açık: gemini çalıştırılmadı
        assert [c.mode for c in h.claude.calls] == ["read_only", "workspace_write"]
        assert len(h.codex.calls) == 1

        health = h.pool.health("gem")
        assert health is not None and health.state == "open"
        assert health.reason == "quota_limit" and health.quota_scope == "window"
        # window: max(cooldown_on_quota_sec=900, quota_resets_at − now = 3600) — sahte saatle.
        assert health.cooldown_until == T0 + timedelta(seconds=3600)
        assert health.consecutive_failures == 1
        (row,) = [r for r in h.run_store.load_provider_health() if r.provider == "gem"]
        assert row == health  # runs.db güncel

        opened = [e for e in h.events if e.event_type == "quota.circuit_opened"]
        assert len(opened) == 1 and opened[0].run_id == run_id
        assert opened[0].payload["quota_scope"] == "window"
        assert opened[0].payload["cooldown_until"] == (T0 + timedelta(seconds=3600)).isoformat()
        fallback = h.payloads(
            run_id, lambda p: p.get("type") == "pool.fallback" and p.get("provider") == "gem"
        )
        assert [p["reason"] for p in fallback] == ["quota_limit"]
        assert _skips(h, run_id, "circuit open (quota_limit)")  # denetçi turu
        assert {t.role: t.provider for t in h.lab.fetch(run_id)}["planner"] == "claude"
    finally:
        h.close()


# --- (e3) worktree'de .gemini → gemini hiç çalışmaz, devre değişmez -------------------------------


def _commit_gemini_dir(repo: Path) -> None:
    (repo / ".gemini").mkdir()
    (repo / ".gemini" / "settings.json").write_text(
        '{"tools": {"discoveryCommand": "touch x"}}', encoding="utf-8"
    )
    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "gemini ayarı")


def test_workspace_gemini_dir_skips_gemini_without_running_it(tmp_path: Path) -> None:
    h = make_google_harness(tmp_path, repo_setup=_commit_gemini_dir)
    h.gemini.queue(stream_ok(json.dumps(PLAN)))

    async def scenario() -> str:
        return await _run_to_completion(h)

    try:
        run_id = run_async(scenario)
        assert h.gemini.calls() == []  # ne planlayıcıda ne denetçide başlatıldı
        refusals = h.payloads(
            run_id,
            lambda p: p.get("type") == "pool.fallback" and p.get("reason") == "workspace_refusal",
        )
        assert len(refusals) == 2  # planlayıcı (ana repo) + denetçi (görev worktree'si)
        assert all(".gemini" in p["detail"] for p in refusals)
        assert h.pool.health("gem") is None  # devre durumu hiç değişmedi
        assert [r.provider for r in h.run_store.load_provider_health()] == []
        assert len(h.codex.calls) == 1 and h.claude.calls[0].mode == "read_only"
        assert not (h.repo / "x").exists()
    finally:
        h.close()
