"""Gölge çalıştırıcı (ADR-007 D1–D6, S adımı): gerçek geçici git reposu + MockAdapter'lı gerçek
ProviderPool + gerçek LabStore. Gerçek CLI'ye istem gönderilmez."""

import asyncio
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import (
    GateSpec,
    LabExperiments,
    ModelRef,
    Profile,
    ProjectConfig,
    ProviderConfig,
    RoutingPolicy,
    RoutingRules,
)
from aios_daemon.contracts.control import VerificationPolicy, VerifyTier
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.contracts.health import ProviderHealth
from aios_daemon.contracts.lab import (
    SHADOW_REASON_DAILY_CAP,
    SHADOW_REASON_DISABLED,
    CircuitEvent,
    PrimaryFirstAttempt,
    ShadowExperimentRecord,
)
from aios_daemon.contracts.run import TaskState
from aios_daemon.core.gate_runner import BaselineCache
from aios_daemon.core.shadow_runner import (
    REASON_PREEMPTED,
    REASON_QUEUE_FULL,
    REASON_QUOTA_TODAY,
    REASON_RECENT_QUOTA,
    REASON_VERIFIER_CIRCUIT,
    ShadowOffer,
    ShadowRunner,
    utc_day_bounds,
)
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter, MockStep, mock_result
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.lab.store import LabStore
from aios_daemon.osutil.winargv import quote_arg
from aios_daemon.workspace.worktree import WorktreeManager

IDENT = ["-c", "user.name=test", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
SONNET = ModelRef(provider="claude", model="sonnet")
OPUS = ModelRef(provider="claude", model="opus")
CODEX = ModelRef(provider="codex", model="m")
SALT = "salt"
CHECK_PY = """\
import pathlib
import sys

bad = sorted(p for p in pathlib.Path("src").rglob("*.py") if "BUG" in p.read_text())
for p in bad:
    print(f"FAILED tests/test_{p.stem}.py::test_{p.stem} - AssertionError: BUG")
sys.exit(1 if bad else 0)
"""
GOOD = "def a():\n    return 42\n"
BAD = "def a():\n    return 'BUG'\n"


def sh_git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *IDENT, *args],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "src" / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (r / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (r / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    sh_git(r, "init", "-q", "-b", "main")
    sh_git(r, "add", "-A")
    sh_git(r, "commit", "-q", "-m", "init")
    return r


def worker(content: str | None = GOOD, *, gate: asyncio.Event | None = None) -> MockStep:
    """Sahte aday işçi: `src/a.py`'yi yazar (None → hiçbir şey yazmaz)."""

    async def step(req: InvokeRequest) -> dict[str, Any]:
        if gate is not None:
            await gate.wait()
        if content is not None:
            (req.workdir / "src" / "a.py").write_text(content, encoding="utf-8")
        return {
            "task_id": "T1",
            "attempt": 1,
            "status": "completed",
            "summary": "done",
            "modified_files": ["src/a.py"],
            "decisions_made": [],
        }

    return step


def verdict(approve: bool = True) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    if not approve:
        findings.append(
            {
                "severity": "major",
                "file_path": "src/a.py",
                "line_hint": 2,
                "issue": "wrong",
                "suggested_fix": "fix",
            }
        )
    return {
        "task_id": "T1",
        "attempt": 1,
        "verdict": "approve" if approve else "request_changes",
        "confidence": 0.9,
        "criteria_met": [{"criterion": "c", "met": approve}],
        "findings": findings,
        "summary": "s",
    }


def make_policy(*, enabled: bool = True, max_per_day: int = 3, cross: bool = True) -> RoutingPolicy:
    return RoutingPolicy(
        policy_revision="lab-test",
        profiles={
            "coder_standard": Profile(primary=SONNET),
            "verifier_light": Profile(candidates=[CODEX]),
            "verifier_full": Profile(candidates=[CODEX]),
        },
        routing_rules=RoutingRules(by_category={"test": "coder_standard"}),
        verification=VerificationPolicy(require_cross_family=cross),
        lab_experiments=LabExperiments(
            shadow_enabled=enabled,
            shadow_sample_rate=1.0,
            shadow_max_per_day=max_per_day,
            candidates=[OPUS],
        ),
    )


def contract(task_id: str = "T1") -> TaskContract:
    return TaskContract(
        task_id=task_id,
        title="t",
        objective="a() 42 döndürsün",
        context_files=["src/a.py"],
        allowed_paths=["src/**"],
        acceptance_criteria=["ok"],
        task_category="test",
        assigned_profile="coder_standard",
    )


def primary(tier: VerifyTier | None = "light", *, blocking: int = 0) -> PrimaryFirstAttempt:
    needs = tier in ("light", "full")
    gate_ok = tier is not None
    return PrimaryFirstAttempt(
        worker=SONNET,
        model_family="anthropic",
        model_name="claude-sonnet",
        precheck_passed=True,
        gate_passed=gate_ok,
        verify_tier=tier,
        verifier=CODEX if needs else None,
        verifier_profile=f"verifier_{tier}" if needs else None,
        blocking_findings=blocking if needs else None,
        tokens_in=100,
        tokens_out=10,
        prompt_chars=500,
        duration_ms=5,
        lines_changed=2,
    )


class Env:
    def __init__(
        self,
        tmp_path: Path,
        *,
        claude: list[MockStep],
        codex: list[MockStep] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.repo = _repo(tmp_path)
        self.wt = WorktreeManager(self.repo, tmp_path / "aios-worktrees", "demo")
        self.adapters = {
            "claude": MockAdapter("claude", "anthropic", script=claude),
            "codex": MockAdapter("codex", "openai", script=codex or [verdict()], can_edit=False),
        }
        configs = {
            "claude": ProviderConfig(
                driver="mock",
                max_concurrency=2,
                models={"sonnet": "claude-sonnet", "opus": "claude-opus"},
            ),
            "codex": ProviderConfig(driver="mock", max_concurrency=2, models={"m": "codex-m"}),
        }
        self.pool = ProviderPool(dict[str, ProviderAdapter](self.adapters), configs)
        self.lab = LabStore(tmp_path / "lab.db")
        self.policy = make_policy()
        self.current = self.policy  # güncel politika (bütçe denetimi)
        self.busy = False
        self.runner = ShadowRunner(
            self.pool, self.lab, policy=lambda: self.current, salt=SALT, now=now
        )
        self.runner.register_activity(lambda: self.busy)
        self.project = ProjectConfig(
            project_name="demo",
            primary_language="python",
            gates=[GateSpec(name="test", command=f"{quote_arg(sys.executable)} check.py")],
        )
        self.base = sh_git(self.repo, "rev-parse", "HEAD")
        self.notes: list[dict[str, Any]] = []

    def offer(
        self,
        first: PrimaryFirstAttempt | None = None,
        *,
        task_id: str = "T1",
        policy: RoutingPolicy | None = None,
    ) -> ShadowOffer:
        return ShadowOffer(
            run_id="r1",
            run_base=self.base,
            task_base=self.base,
            contract=contract(task_id),
            primary=first or primary(),
            final_state=TaskState.APPROVED,
            attempts=1,
            policy=policy or self.policy,
            project=self.project,
            wt=self.wt,
            baselines=BaselineCache(),
            notify=self.notes.append,
        )

    def stored(self) -> list[ShadowExperimentRecord]:
        return self.lab.query_shadow_experiments().items

    def usage(self) -> int:
        start, end = utc_day_bounds(datetime.now(UTC))
        return self.lab.shadow_usage(start, end).experiments

    def assert_no_side_effects(self) -> None:
        """Ağaç/dal/ref kalmadı; ana dal ve dallar değişmedi (staging'e/base'e inmez, D2)."""
        assert sh_git(self.repo, "rev-parse", "main") == self.base
        assert sh_git(self.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
        assert sh_git(self.repo, "for-each-ref", "refs/aios/") == ""
        assert sh_git(self.repo, "branch", "--list", "aios/*") == ""
        assert sh_git(self.repo, "status", "--porcelain") == ""

    def close(self) -> None:
        self.lab.close()


def run[T](coro: Callable[[], Any]) -> Any:
    async def wrap() -> Any:
        return await coro()

    return asyncio.run(wrap())


# --- tamamlanan deneyler ----------------------------------------------------------------------


def test_completed_light_tier_same_verifier(tmp_path: Path) -> None:
    run(lambda: _completed_light(tmp_path))


async def _completed_light(tmp_path: Path) -> None:
    seen: list[tuple[str, int]] = []
    env: Env

    def verifier_step(req: InvokeRequest) -> dict[str, Any]:
        # Denetçi çağrısından ÖNCE yer tutucu llm_calls=2 ile yazılmış olmalı (D3.1).
        [row] = env.stored()
        seen.append((row.status, row.llm_calls))
        assert row.status_reason == "interrupted" and row.verify_tier == "light"
        return verdict(approve=True)

    env = Env(tmp_path, claude=[worker()], codex=[verifier_step])
    try:
        decision = await env.runner.offer(env.offer())
        assert decision is not None and decision.sample and decision.candidate == OPUS
        assert env.runner.queue_len == 1
        exp = env.runner.queued_ids()[0]
        assert sh_git(env.repo, "rev-parse", f"refs/aios/lab/{exp}") == env.base  # D2.2

        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "completed", rec
        assert seen == [("error", 2)]
        assert rec.llm_calls == 2
        assert (rec.verify_tier, rec.tier_source, rec.candidate_tier_would_be) == (
            "light",
            "primary",
            "light",
        )
        assert rec.verifier_provider == "codex" and rec.verifier_model == "m"  # takma ad
        assert rec.candidate_model == "opus" and rec.primary_model == "sonnet"
        assert rec.candidate_first_pass and rec.primary_first_pass and rec.winner == "tie"
        assert rec.candidate_blocking_findings == 0 and rec.finished_at is not None
        assert not rec.tier_mismatch

        # İşçi aday model ile, gölge kanalında, yedek zinciri olmadan çağrıldı.
        claude_calls = env.adapters["claude"].calls
        assert [c.model for c in claude_calls] == ["claude-opus"]
        assert [c.mode for c in env.adapters["codex"].calls] == ["read_only"]
        tels, _ = env.lab.query_executions(lane="shadow")
        assert sorted(t.role for t in tels) == ["verifier", "worker"]
        assert {t.experiment_id for t in tels} == {rec.experiment_id}
        assert {t.lane for t in tels} == {"shadow"}
        assert all(t.policy_revision == "lab-test" for t in tels)
        v = next(t for t in tels if t.role == "verifier")
        assert v.subject_family == "anthropic" and v.verifier_approved is True
        w = next(t for t in tels if t.role == "worker")
        assert w.model_name == "claude-opus" and w.gate_passed is True and w.lines_added >= 1
        assert env.lab.query_executions() == ([], 0)  # birincil toplamları kirlenmez
        env.assert_no_side_effects()
        assert [n["kind"] for n in env.notes] == ["shadow_started", "shadow_finished"]
        assert env.usage() == 1
    finally:
        env.close()


def test_skip_tier_single_call(tmp_path: Path) -> None:
    run(lambda: _skip_tier(tmp_path))


async def _skip_tier(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        await env.runner.offer(env.offer(primary("skip")))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "completed"
        assert rec.llm_calls == 1 and rec.verify_tier == "skip" and rec.tier_source == "primary"
        assert rec.verifier_provider is None and env.adapters["codex"].calls == []
        assert rec.candidate_first_pass is True and rec.winner == "tie"
        env.assert_no_side_effects()
    finally:
        env.close()


def test_candidate_tier_source_when_primary_failed_gate(tmp_path: Path) -> None:
    run(lambda: _candidate_source(tmp_path))


async def _candidate_source(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()], codex=[verdict(approve=False)])
    try:
        await env.runner.offer(env.offer(primary(None)))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "completed"
        assert (rec.verify_tier, rec.tier_source) == ("light", "candidate")
        assert rec.candidate_tier_would_be == "light" and rec.llm_calls == 2
        assert rec.candidate_blocking_findings == 1 and rec.candidate_first_pass is False
        assert rec.candidate_failure_tag == "verifier_reject"
        assert rec.primary_first_pass is False and rec.winner == "tie"
        env.assert_no_side_effects()
    finally:
        env.close()


def test_candidate_gate_fail_keeps_primary_tier(tmp_path: Path) -> None:
    run(lambda: _gate_fail(tmp_path))


async def _gate_fail(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker(BAD)])
    try:
        await env.runner.offer(env.offer(primary("full")))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "completed"
        # Birincil kapıyı geçti → kademe HER ZAMAN birincilinki; aday kademesi kaydedilmez.
        assert (rec.verify_tier, rec.tier_source, rec.candidate_tier_would_be) == (
            "full",
            "primary",
            None,
        )
        assert rec.candidate_gate_passed is False and rec.llm_calls == 1
        assert rec.candidate_failure_tag == "gate_fail" and rec.winner == "primary"
        assert env.adapters["codex"].calls == []
        env.assert_no_side_effects()
    finally:
        env.close()


def test_precheck_fail_empty_diff(tmp_path: Path) -> None:
    run(lambda: _precheck_fail(tmp_path))


async def _precheck_fail(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker(None)])
    try:
        await env.runner.offer(env.offer(primary("light")))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "completed"
        assert rec.candidate_precheck_passed is False and rec.candidate_gate_passed is None
        assert rec.verify_tier == "light" and rec.tier_source == "primary"
        assert rec.llm_calls == 1 and rec.winner == "primary"
        env.assert_no_side_effects()
    finally:
        env.close()


# --- başlangıç denetimi: tavan, kapalı, kota ----------------------------------------------------


def test_start_check_daily_cap_and_disabled(tmp_path: Path) -> None:
    run(lambda: _start_check(tmp_path))


async def _start_check(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        await env.runner.offer(env.offer(task_id="T1"))
        await env.runner.offer(env.offer(task_id="T2"))
        # Kuyruğa girişten sonra kullanıcı tavanı düşürdü → başlatılmaz (güncel politika).
        env.current = make_policy(max_per_day=0)
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "dropped"
        assert rec.status_reason == SHADOW_REASON_DAILY_CAP and rec.llm_calls == 0
        env.current = make_policy(enabled=False)
        rec2 = await env.runner.run_next()
        assert rec2 is not None and rec2.status_reason == SHADOW_REASON_DISABLED
        assert env.adapters["claude"].calls == [] and env.usage() == 0  # tavana sayılmaz
        env.assert_no_side_effects()
    finally:
        env.close()


def test_daily_cap_counts_queue_at_offer(tmp_path: Path) -> None:
    run(lambda: _cap_at_offer(tmp_path))


async def _cap_at_offer(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        for i in range(3):
            d = await env.runner.offer(env.offer(task_id=f"T{i}"))
            assert d is not None and d.sample
        d = await env.runner.offer(env.offer(task_id="T9"))
        assert d is not None and d.reason == "daily_cap"
        assert env.runner.queue_len == 3 and env.runner.last_skip_reason == "daily_cap"
        await env.runner.aclose()
        assert sh_git(env.repo, "for-each-ref", "refs/aios/") == ""
    finally:
        env.close()


def test_recent_quota_and_open_circuit_skip(tmp_path: Path) -> None:
    run(lambda: _quota_skip(tmp_path))


async def _quota_skip(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        now = datetime.now(UTC)
        env.lab.record_circuit_event(
            CircuitEvent(
                provider="claude",
                from_state="closed",
                to_state="open",
                reason="quota_limit",
                at=now - timedelta(hours=1),
            )
        )
        await env.runner.offer(env.offer(task_id="T1"))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "skipped_quota"
        assert rec.status_reason == REASON_RECENT_QUOTA and rec.llm_calls == 0

        # Denetçi sağlayıcısının devresi açık (kademe biliniyor) → yine 0 çağrı.
        env.lab.prune_circuit_events(now + timedelta(days=1))
        env.pool.load_health(
            [
                ProviderHealth(
                    provider="codex",
                    state="open",
                    reason="quota_limit",
                    cooldown_until=now + timedelta(hours=1),
                    opened_at=now,
                    updated_at=now,
                )
            ]
        )
        await env.runner.offer(env.offer(task_id="T2"))
        rec2 = await env.runner.run_next()
        assert rec2 is not None and rec2.status == "skipped_quota" and rec2.llm_calls == 0
        assert env.adapters["claude"].calls == [] and env.usage() == 0
        env.assert_no_side_effects()
    finally:
        env.close()


def test_worker_quota_stops_the_day(tmp_path: Path) -> None:
    run(lambda: _worker_quota(tmp_path))


async def _worker_quota(tmp_path: Path) -> None:
    quota = mock_result("claude", error_kind="quota_limit", detail="limit")
    env = Env(tmp_path, claude=[quota, worker()])
    try:
        await env.runner.offer(env.offer(task_id="T1"))
        await env.runner.offer(env.offer(task_id="T2"))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "error"
        assert rec.status_reason == "worker_quota_limit" and rec.llm_calls == 1
        # Devre açıldı ve bugün durduruldu: sonraki iş çağrı yapmadan atlanır.
        rec2 = await env.runner.run_next()
        assert rec2 is not None and rec2.status == "skipped_quota" and rec2.llm_calls == 0
        assert rec2.status_reason in (REASON_QUOTA_TODAY, "circuit_pressure")
        assert len(env.adapters["claude"].calls) == 1
        assert env.usage() == 1  # error sayılır, skipped_quota sayılmaz
        env.assert_no_side_effects()
    finally:
        env.close()


def test_quota_today_flag_without_circuit(tmp_path: Path) -> None:
    run(lambda: _quota_flag(tmp_path))


async def _quota_flag(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        env.runner._stop_today(datetime.now(UTC))  # pyright: ignore[reportPrivateUsage]
        await env.runner.offer(env.offer())
        rec = await env.runner.run_next()
        assert rec is not None and rec.status_reason == REASON_QUOTA_TODAY
        assert rec.status == "skipped_quota" and rec.llm_calls == 0
    finally:
        env.close()


def test_verifier_circuit_opens_after_worker_is_error(tmp_path: Path) -> None:
    run(lambda: _verifier_circuit(tmp_path))


async def _verifier_circuit(tmp_path: Path) -> None:
    env: Env

    async def opening_worker(req: InvokeRequest) -> dict[str, Any]:
        now = datetime.now(UTC)
        env.pool.load_health(
            [
                ProviderHealth(
                    provider="codex",
                    state="open",
                    reason="unavailable",
                    cooldown_until=now + timedelta(hours=1),
                    opened_at=now,
                    updated_at=now,
                )
            ]
        )
        return await worker()(req)  # type: ignore[misc]

    env = Env(tmp_path, claude=[opening_worker])
    try:
        await env.runner.offer(env.offer(primary("light")))
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "error"
        assert rec.status_reason == REASON_VERIFIER_CIRCUIT and rec.llm_calls == 1
        assert env.adapters["codex"].calls == [] and env.usage() == 1
        env.assert_no_side_effects()
    finally:
        env.close()


# --- boşta / önalım / kuyruk ------------------------------------------------------------------


def test_busy_does_not_start(tmp_path: Path) -> None:
    run(lambda: _busy(tmp_path))


async def _busy(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        await env.runner.offer(env.offer())
        env.busy = True
        assert await env.runner.run_next() is None
        assert env.runner.queue_len == 1 and env.stored() == []
        env.busy = False
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "completed"
    finally:
        env.close()


def test_preempted_by_primary_work(tmp_path: Path) -> None:
    run(lambda: _preempt(tmp_path))


async def _preempt(tmp_path: Path) -> None:
    release = asyncio.Event()  # hiç set edilmez: işçi "uzun" sürer
    env = Env(tmp_path, claude=[worker(gate=release)])
    try:
        await env.runner.offer(env.offer())
        job = asyncio.create_task(env.runner.run_next())
        # Worktree + kapılar alt süreçle koşar (Windows'ta yavaş): koşulu cömert bir
        # zaman aşımıyla bekle (sabit süre değil).
        for _ in range(3000):  # en çok ~30 sn
            if env.adapters["claude"].active == 1 and env.runner.running is not None:
                break
            await asyncio.sleep(0.01)
        assert env.adapters["claude"].active == 1 and env.runner.running is not None
        assert env.pool.slot_usage("claude") == (0, 1)  # gölge yuvası
        env.busy = True
        env.runner.preempt()
        rec = await asyncio.wait_for(job, 10)
        assert rec is not None and rec.status == "preempted"
        assert rec.status_reason == REASON_PREEMPTED and rec.llm_calls == 1
        assert rec.winner == "none" and rec.finished_at is not None
        assert env.adapters["claude"].active == 0 and env.pool.slot_usage("claude") == (0, 0)
        assert env.runner.running is None and env.runner.queue_len == 0  # geri konmaz
        assert env.usage() == 1  # önalınan deney tavana sayılır
        env.assert_no_side_effects()
    finally:
        env.close()


def test_guard_blocks_call_when_busy_before_llm(tmp_path: Path) -> None:
    run(lambda: _guard(tmp_path))


async def _guard(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    probe_calls = 0

    def flips() -> bool:
        # Başlangıçta boş; işçi çağrısından hemen önceki denetimde meşgul.
        nonlocal probe_calls
        probe_calls += 1
        return probe_calls > 1

    env.runner.register_activity(flips)
    try:
        await env.runner.offer(env.offer())
        rec = await env.runner.run_next()
        assert rec is not None and rec.status == "preempted" and rec.llm_calls == 0
        assert env.adapters["claude"].calls == []
        assert env.usage() == 0  # hiç token harcanmadı: günlük tavana sayılmaz (D4)
        env.assert_no_side_effects()
    finally:
        env.close()


def test_unexpected_cleanup_error_still_notifies(tmp_path: Path) -> None:
    run(lambda: _cleanup_unexpected(tmp_path))


async def _cleanup_unexpected(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])

    async def boom(info: Any) -> None:
        raise RuntimeError("beklenmeyen")

    env.wt.remove_lab = boom  # type: ignore[method-assign]
    try:
        await env.runner.offer(env.offer())
        rec = await asyncio.wait_for(env.runner.run_next(), 30)
        assert rec is not None and rec.status == "completed"  # kayıt temizlikten önce yazıldı
        [stored] = env.stored()
        assert stored.status == "completed"
        assert [n["kind"] for n in env.notes] == ["shadow_started", "shadow_finished"]
    finally:
        env.close()


def test_preempt_during_cleanup_keeps_completed_result(tmp_path: Path) -> None:
    run(lambda: _preempt_cleanup(tmp_path))


async def _preempt_cleanup(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    entered, release = asyncio.Event(), asyncio.Event()
    original = env.wt.remove_lab

    async def slow_remove(info: Any) -> None:
        entered.set()
        await release.wait()
        await original(info)

    env.wt.remove_lab = slow_remove  # type: ignore[method-assign]
    try:
        await env.runner.offer(env.offer())
        job = asyncio.create_task(env.runner.run_next())
        await asyncio.wait_for(entered.wait(), 30)  # değerlendirme bitti, temizlik sürüyor
        env.runner.preempt()
        await asyncio.sleep(0.05)
        release.set()
        rec = await asyncio.wait_for(job, 30)
        assert rec is not None and rec.status == "completed"
        [stored] = env.stored()
        assert stored.status == "completed" and stored.status_reason != "interrupted"
        env.assert_no_side_effects()
    finally:
        env.close()


def test_cancelled_before_start_unpins_ref(tmp_path: Path) -> None:
    run(lambda: _cancel_before_start(tmp_path))


async def _cancel_before_start(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        await env.runner.offer(env.offer())
        assert sh_git(env.repo, "for-each-ref", "refs/aios/lab/") != ""
        job = asyncio.create_task(env.runner.run_next())
        await asyncio.sleep(0)  # görev yaratıldı ama henüz başlamadı
        env.runner.preempt()
        assert await asyncio.wait_for(job, 30) is None
        assert sh_git(env.repo, "for-each-ref", "refs/aios/lab/") == ""
        env.assert_no_side_effects()
    finally:
        env.close()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="os.kill(pid, 0)/getpgid/killpg Unix'e özgü; Windows'ta CTRL_C_EVENT (ADR-014 D8)",
)
def test_preempt_kills_real_subprocess_group(tmp_path: Path) -> None:
    run(lambda: _preempt_kills_group(tmp_path))


async def _preempt_kills_group(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX süreç grupları gerektirir (ADR-014 D8)")
    pidfile = tmp_path / "gate.pid"
    code = (
        "import os,pathlib,time;"
        f"pathlib.Path({str(pidfile)!r}).write_text(str(os.getpid()));time.sleep(120)"
    )
    env = Env(tmp_path, claude=[worker()])
    env.project = ProjectConfig(
        project_name="demo",
        primary_language="python",
        gates=[GateSpec(name="test", command=f"{quote_arg(sys.executable)} -c {quote_arg(code)}")],
    )
    pid = 0
    try:
        await env.runner.offer(env.offer())
        job = asyncio.create_task(env.runner.run_next())
        for _ in range(1500):  # en çok ~30 sn
            if pidfile.exists() and pidfile.read_text(encoding="utf-8"):
                pid = int(pidfile.read_text(encoding="utf-8"))
                break
            await asyncio.sleep(0.02)
        assert pid > 0 and _alive(pid)
        pgid = os.getpgid(pid)  # önalımdan ÖNCE alınır (sonra süreç yok → getpgid hata verir)
        assert pgid != os.getpgrp()  # kendi oturum/süreç grubu (start_new_session)
        env.busy = True
        env.runner.preempt()
        rec = await asyncio.wait_for(job, 30)
        assert rec is not None and rec.status == "preempted"
        for _ in range(500):
            if not _alive(pid):
                break
            await asyncio.sleep(0.02)
        assert not _alive(pid)
        with pytest.raises(ProcessLookupError):
            os.killpg(pgid, 0)  # süreç grubu da yok
    finally:
        if pid and _alive(pid):
            os.kill(pid, signal.SIGKILL)
        env.close()


def test_queue_drops_oldest_when_full(tmp_path: Path) -> None:
    run(lambda: _queue_full(tmp_path))


async def _queue_full(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    env.policy = make_policy(max_per_day=50)
    try:
        for i in range(21):
            d = await env.runner.offer(env.offer(task_id=f"T{i:02d}"))
            assert d is not None and d.sample
        assert env.runner.queue_len == 20
        [dropped] = env.stored()
        assert dropped.status == "dropped" and dropped.status_reason == REASON_QUEUE_FULL
        assert dropped.task_id == "T00" and dropped.llm_calls == 0
        refs = sh_git(env.repo, "for-each-ref", "--format=%(refname)", "refs/aios/lab/")
        assert len(refs.splitlines()) == 20
        await env.runner.aclose()
        assert sh_git(env.repo, "for-each-ref", "refs/aios/") == ""
    finally:
        env.close()


def test_not_sampled_leaves_nothing(tmp_path: Path) -> None:
    run(lambda: _not_sampled(tmp_path))


async def _not_sampled(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        d = await env.runner.offer(env.offer(policy=make_policy(enabled=False)))
        assert d is not None and d.reason == "disabled" and env.runner.queue_len == 0
        assert env.runner.last_skip_reason == "disabled"
        env.assert_no_side_effects()
    finally:
        env.close()


def test_background_loop_runs_when_poked(tmp_path: Path) -> None:
    run(lambda: _loop(tmp_path))


async def _loop(tmp_path: Path) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        env.busy = True
        env.runner.start()
        await env.runner.offer(env.offer())
        await asyncio.sleep(0.05)
        assert env.stored() == [] and env.runner.queue_len == 1  # meşgulken başlamaz
        env.busy = False
        env.runner.poke()
        for _ in range(500):
            rows = env.stored()
            if rows and rows[0].finished_at is not None:
                break
            await asyncio.sleep(0.02)
        [rec] = env.stored()
        assert rec.status == "completed"
        await env.runner.aclose()
        env.assert_no_side_effects()
    finally:
        await env.runner.aclose()  # assert patlasa da döngü görevi asılı kalmasın
        env.close()


def test_day_bounds_are_utc() -> None:
    start, end = utc_day_bounds(datetime(2026, 12, 14, 23, 30, tzinfo=UTC))
    assert start == datetime(2026, 12, 14, tzinfo=UTC) and end - start == timedelta(days=1)
    naive = utc_day_bounds(datetime(2026, 12, 15, 0, 5))
    assert naive[0] == datetime(2026, 12, 15, tzinfo=UTC)


@pytest.mark.parametrize("hours", [5, 7])
def test_recent_quota_window_is_six_hours(tmp_path: Path, hours: int) -> None:
    run(lambda: _window(tmp_path, hours))


async def _window(tmp_path: Path, hours: int) -> None:
    env = Env(tmp_path, claude=[worker()])
    try:
        env.lab.record_circuit_event(
            CircuitEvent(
                provider="codex",
                from_state="closed",
                to_state="open",
                reason="quota_limit",
                at=datetime.now(UTC) - timedelta(hours=hours),
            )
        )
        await env.runner.offer(env.offer())
        rec = await env.runner.run_next()
        assert rec is not None
        assert rec.status == ("skipped_quota" if hours < 6 else "completed")
    finally:
        env.close()
