"""Faz 7 C (ADR-007 D7): telemetri zenginleştirme uçtan uca — görev sonucu (`task_outcomes`),
birincil 1. deneme özeti (gölge `ShadowJob.primary` girdisi), staging kapısında düşen onaylı görev,
sıkıştırıcı telemetrisi ve koşu başına politika anlık görüntüsü."""

import sys
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import GateSpec, ModelRef, Profile
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.contracts.lab import PrimaryFirstAttempt
from aios_daemon.contracts.run import EscalationReason, RunState, TaskRecord, TaskState
from aios_daemon.core import task_runner as task_runner_mod
from aios_daemon.core.task_runner import StageResult
from aios_daemon.osutil.winargv import quote_arg

from .helpers import (
    ABORT,
    make_harness,
    merge_and_finish,
    retry,
    run_async,
    skip,
    triage_result,
    verifier_step,
    worker_step,
)

NEW_A = "def a():\n    return 42\n"
NEW_A2 = "def a():\n    return 43\n"


def test_outcome_first_attempt_and_policy_snapshot(tmp_path: Path) -> None:
    run_async(lambda: _outcome_first_attempt(tmp_path))


async def _outcome_first_attempt(tmp_path: Path) -> None:
    # 1. deneme: kapı geçer, denetçi major bulguyla reddeder → 2. deneme onaylanır.
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}, {"src/a.py": NEW_A2}]}),
        verifier=verifier_step({"T1": [False, True]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        # Koşu başladıktan sonra politika değişse de koşu kendi anlık görüntüsüyle biter.
        h.orch.policy = h.orch.policy.model_copy(update={"policy_revision": "sonraki"})
        await merge_and_finish(h, run_id)

        tels = h.lab.fetch(run_id)
        assert tels and {t.policy_revision for t in tels} == {"e2e"}
        assert {t.lane for t in tels} == {"primary"}
        verifiers = sorted((t for t in tels if t.role == "verifier"), key=lambda t: t.attempt)
        assert [(t.blocking_findings, t.minor_findings) for t in verifiers] == [(1, 0), (0, 0)]
        assert {t.subject_family for t in verifiers} == {"anthropic"}
        assert all(t.subject_family is None for t in tels if t.role != "verifier")

        [out] = h.lab.fetch_task_outcomes()
        assert out.run_id == run_id and out.task_id == "T1"
        assert out.final_state is TaskState.APPROVED and out.attempts == 2
        assert out.first_pass is False and out.staging_failed is False
        assert out.escalation_reason is None and out.policy_revision == "e2e"
        assert out.first_verify_tier in ("light", "full")
        assert out.assigned_profile == "coder_standard" and out.project_name == "demo"

        runner = h.orch._runs[run_id].runners["T1"]  # pyright: ignore[reportPrivateUsage]
        first = runner.first_attempt
        assert first is not None and runner.outcome().first_attempt == first
        assert first.worker == ModelRef(provider="claude", model="m")
        assert first.model_name == "claude-model" and first.model_family == "anthropic"
        assert first.precheck_passed and first.gate_passed is True
        assert first.verify_tier == out.first_verify_tier
        assert first.verifier == ModelRef(provider="codex", model="m")
        assert first.verifier_profile == f"verifier_{first.verify_tier}"
        assert first.blocking_findings == 1 and first.first_pass is False
        assert first.lines_changed >= 1 and first.prompt_chars > 0
    finally:
        h.close()


def test_staging_gate_failure_marks_outcome_and_worker_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_async(lambda: _staging_failed(tmp_path, monkeypatch))


async def _staging_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    async def red(_ctx: Any, _record: TaskRecord, _commit: str | None) -> StageResult:
        return StageResult(
            approved=False,
            reason=EscalationReason.INTEGRATION_GATE_FAILED,
            failure=FailureDigest(source="gate", fingerprint="fp-stg", summary="kırmızı"),
        )

    monkeypatch.setattr(h.orch, "_stage", red)
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        await h.orch.wait_for_state(run_id, RunState.ESCALATED)

        [out] = h.lab.fetch_task_outcomes()
        assert out.final_state is TaskState.ESCALATED and out.staging_failed is True
        assert out.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
        # 1. deneme tanımı staging'i içermez (D6): kapı ∧ denetçi geçti.
        assert out.first_pass is True and out.attempts == 1
        [worker] = [t for t in h.lab.fetch(run_id) if t.role == "worker"]
        assert worker.failure_tag == "gate_fail" and worker.gate_passed is True

        await h.orch.resolve(run_id, skip("T1"))
        await h.orch.wait_for_state(run_id, RunState.ESCALATED, RunState.ABORTED)
        await h.wait_task(run_id, "T1", TaskState.SKIPPED)
        [out2] = h.lab.fetch_task_outcomes()  # upsert: tek satır, son karar
        assert out2.final_state is TaskState.SKIPPED and out2.staging_failed is True
        await h.orch.resolve(run_id, ABORT)
        await h.orch.join(run_id)
    finally:
        h.close()


def test_compressor_llm_call_is_recorded(tmp_path: Path) -> None:
    run_async(lambda: _compressor(tmp_path))


# src/a.py "ZZZ" içerirse ayrıştırılamaz (deterministik özetsiz) çıktıyla düşen kapı → K3 LLM.
_ODD_GATE = (
    "import pathlib, sys\n"
    "bad = 'ZZZ' in pathlib.Path('src/a.py').read_text()\n"
    "print('tuhaf çıktı ' * 3 if bad else 'ok')\n"
    "sys.exit(1 if bad else 0)\n"
)


async def _compressor(tmp_path: Path) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": "ZZZ = 1\n"}, {"src/a.py": NEW_A}]}),
        extra_gates=[
            GateSpec(name="lint", command=f"{quote_arg(sys.executable)} -c {quote_arg(_ODD_GATE)}")
        ],
    )
    profiles = {
        **h.orch.policy.profiles,
        "err_compressor": Profile(primary=ModelRef(provider="local", model="m")),
    }
    h.orch.policy = h.orch.policy.model_copy(update={"profiles": profiles})
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        await merge_and_finish(h, run_id)
        [comp] = [t for t in h.lab.fetch(run_id) if t.role == "compressor"]
        assert comp.provider == "local" and comp.profile_name == "err_compressor"
        assert comp.attempt == 1 and comp.task_id == "T1" and comp.policy_revision == "e2e"
        [out] = h.lab.fetch_task_outcomes()
        assert out.first_pass is False and out.first_verify_tier is None
        runner = h.orch._runs[run_id].runners["T1"]  # pyright: ignore[reportPrivateUsage]
        first = runner.first_attempt
        assert first is not None and first.gate_passed is False and first.verify_tier is None
        assert first.verifier is None
    finally:
        h.close()


# --- denetim düzeltmeleri: D9 yeniden açılış, yazma hatası, ValidationError -------------------


def _red_once(h: Any, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """İlk staging denemesi staging KAPISINDA düşer; sonrakiler gerçek `_stage`."""
    real = h.orch._stage  # pyright: ignore[reportPrivateUsage]
    calls: list[int] = []

    async def stage(ctx: Any, record: TaskRecord, commit: str | None) -> StageResult:
        calls.append(1)
        if len(calls) == 1:
            return StageResult(
                approved=False,
                reason=EscalationReason.INTEGRATION_GATE_FAILED,
                failure=FailureDigest(source="gate", fingerprint="fp-stg", summary="kırmızı"),
            )
        return await real(ctx, record, commit)

    monkeypatch.setattr(h.orch, "_stage", stage)
    return calls


def test_reopen_after_staging_gate_failure_then_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_async(lambda: _reopen_approved(tmp_path, monkeypatch))


async def _reopen_approved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D9 yeniden açılış → APPROVED: `task_outcomes` tek satır (upsert), `staging_failed=True`
    korunur (yeniden açılışta sıfırlanmaz), `first_pass` 1. denemeden gelir."""
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}, {"src/b.py": "def b():\n    return 9\n"}]}),
    )
    calls = _red_once(h, monkeypatch)
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        [out1] = h.lab.fetch_task_outcomes()
        assert out1.final_state is TaskState.ESCALATED and out1.staging_failed is True
        await h.orch.resolve(run_id, retry("T1"))
        await merge_and_finish(h, run_id)
        assert len(calls) == 2
        [out] = h.lab.fetch_task_outcomes()
        assert out.final_state is TaskState.APPROVED and out.escalation_reason is None
        assert out.staging_failed is True and out.first_pass is True
        assert out.attempts == 2
        runner = h.orch._runs[run_id].runners["T1"]  # pyright: ignore[reportPrivateUsage]
        first = runner.first_attempt
        assert first is not None and first.first_pass is True
    finally:
        h.close()


def test_outcome_write_error_is_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run_async(lambda: _outcome_write_error(tmp_path, monkeypatch))
    assert "could not write task_outcomes" in caplog.text


async def _outcome_write_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )

    def boom(_: Any) -> None:
        raise OSError("disk dolu")

    monkeypatch.setattr(h.lab, "record_task_outcome", boom)
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        # Koşunun politikası derin kopyadır: canlı politikanın iç nesnesi yerinde değişse de
        # süren koşu etkilenmez (ADR-007 D10.7).
        h.orch.policy.profiles["yerinde"] = Profile(primary=ModelRef(provider="claude", model="m"))
        ctx = h.orch._runs[run_id]  # pyright: ignore[reportPrivateUsage]
        assert "yerinde" not in ctx.policy.profiles
        await merge_and_finish(h, run_id)  # görev/koşu etkilenmez
        snap = h.orch.snapshot(run_id)
        assert snap is not None and snap.tasks[0].state is TaskState.APPROVED
        assert h.lab.fetch_task_outcomes() == []
    finally:
        h.close()


def test_failed_reopen_rewrites_outcome_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_async(lambda: _failed_reopen(tmp_path, monkeypatch))


async def _failed_reopen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_reopen_from_staging` başarısız: durum ESCALATED kalır ama neden `infra` olur; görev
    sonucu satırı (upsert) yeni nedenle yeniden yazılır."""
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )
    _red_once(h, monkeypatch)
    real_base = h.orch._staging_base  # pyright: ignore[reportPrivateUsage]
    fail = [False]

    async def staging_base(ctx: Any) -> str:
        if fail[0]:
            fail[0] = False
            raise OSError("staging okunamadı")
        return await real_base(ctx)

    monkeypatch.setattr(h.orch, "_staging_base", staging_base)
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        await h.orch.wait_for_state(run_id, RunState.ESCALATED)
        [out1] = h.lab.fetch_task_outcomes()
        assert out1.escalation_reason is EscalationReason.INTEGRATION_GATE_FAILED
        fail[0] = True
        await h.orch.resolve(run_id, retry("T1"))
        await h.orch.wait_until(
            run_id,
            lambda s: (
                s.state is RunState.ESCALATED
                and s.tasks[0].escalation_reason is EscalationReason.INFRA
            ),
        )
        [out2] = h.lab.fetch_task_outcomes()
        assert out2.final_state is TaskState.ESCALATED
        assert out2.escalation_reason is EscalationReason.INFRA
        assert out2.staging_failed is True
        await h.orch.resolve(run_id, ABORT)
        await h.orch.join(run_id)
    finally:
        h.close()


def test_first_attempt_validation_error_gives_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run_async(lambda: _first_attempt_invalid(tmp_path, monkeypatch))
    assert "could not build first-attempt summary" in caplog.text


async def _first_attempt_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`PrimaryFirstAttempt` doğrulaması düşerse özet None olur; görev ve görev sonucu
    (`first_pass` izden) etkilenmez."""

    def invalid(**_: Any) -> PrimaryFirstAttempt:
        return PrimaryFirstAttempt.model_validate({})  # ValidationError

    monkeypatch.setattr(task_runner_mod, "PrimaryFirstAttempt", invalid)
    h = make_harness(
        tmp_path,
        triage=triage_result(fast=True),
        worker=worker_step({"T1": [{"src/a.py": NEW_A}]}),
    )
    try:
        run_id = await h.orch.start_run("a() 42 döndürsün", h.repo)
        await merge_and_finish(h, run_id)
        runner = h.orch._runs[run_id].runners["T1"]  # pyright: ignore[reportPrivateUsage]
        assert runner.first_attempt is None and runner.outcome().first_attempt is None
        [out] = h.lab.fetch_task_outcomes()
        assert out.final_state is TaskState.APPROVED and out.first_pass is True
    finally:
        h.close()
