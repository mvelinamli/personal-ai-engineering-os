"""Birleştirme koruması: yürüyen merge sırasında ikinci karar/iptal reddedilir; kapanış iptali
merge_into_base'i yarıda kesmez (kullanıcı reposunda index.lock kalmaz)."""

import asyncio
import logging
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.errors import DecisionRejected
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunState
from aios_daemon.core import orchestrator as orchestrator_mod
from aios_daemon.core.reconciler import interrupt_half_runs, settle_merged_runs

from .helpers import make_harness, run_async, sh_git, triage_result, worker_step

APPROVE_MERGE = ResolveRequest(action=ResolveAction.APPROVE_MERGE)
ABORT = ResolveRequest(action=ResolveAction.ABORT)
NEW_A = "def a():\n    return 42\n"


def _slow_merge(monkeypatch: pytest.MonkeyPatch, started: asyncio.Event, delay: float) -> None:
    real = orchestrator_mod.merge_into_base

    async def slow(*args: Any, **kwargs: Any) -> Any:
        started.set()
        await asyncio.sleep(delay)
        return await real(*args, **kwargs)

    monkeypatch.setattr(orchestrator_mod, "merge_into_base", slow)


def test_second_merge_and_abort_rejected_while_merging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_async(lambda: _merging(tmp_path, monkeypatch))


async def _merging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = make_harness(
        tmp_path, triage=triage_result(fast=True), worker=worker_step({"T1": [{"src/a.py": NEW_A}]})
    )
    started = asyncio.Event()
    _slow_merge(monkeypatch, started, 0.3)
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_MERGE)
        await asyncio.wait_for(started.wait(), 5)  # karar kuyruktan alındı, merge yürüyor
        with pytest.raises(DecisionRejected, match="merge in progress"):
            await h.orch.resolve(run_id, APPROVE_MERGE)
        with pytest.raises(DecisionRejected, match="merge in progress"):
            await h.orch.resolve(run_id, ABORT)
        await h.orch.wait_for_state(run_id, RunState.COMPLETED)
        await h.orch.join(run_id)
        # Terminal koşuya iptal: 409 (DecisionRejected), durum değişmez.
        with pytest.raises(DecisionRejected, match="run finished"):
            await h.orch.resolve(run_id, ABORT)
        assert h.orch.snapshot(run_id).state is RunState.COMPLETED  # type: ignore[union-attr]
    finally:
        h.close()


def test_shutdown_does_not_cut_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_async(lambda: _shutdown_mid_merge(tmp_path, monkeypatch))


async def _shutdown_mid_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = make_harness(
        tmp_path, triage=triage_result(fast=True), worker=worker_step({"T1": [{"src/a.py": NEW_A}]})
    )
    started = asyncio.Event()
    _slow_merge(monkeypatch, started, 0.3)
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_MERGE)
        await asyncio.wait_for(started.wait(), 5)
        await h.orch.shutdown()  # merge ortasında daemon kapanışı
        # Merge sonuna dek yürüdü: taban dal ilerledi, kilit kalmadı, sonuç kaydedildi.
        assert sh_git(h.repo, "show", "main:src/a.py") + "\n" == NEW_A
        assert not (h.repo / ".git" / "index.lock").exists()
        stored = h.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.COMPLETED
        assert "run.completed" in h.event_types(run_id)
    finally:
        h.close()


def test_shutdown_merge_error_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run_async(lambda: _shutdown_merge_error(tmp_path, monkeypatch, caplog))


async def _shutdown_merge_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    h = make_harness(
        tmp_path, triage=triage_result(fast=True), worker=worker_step({"T1": [{"src/a.py": NEW_A}]})
    )
    started = asyncio.Event()

    async def failing(*args: Any, **kwargs: Any) -> Any:
        started.set()
        await asyncio.sleep(0.2)
        raise RuntimeError("merge patladı")

    monkeypatch.setattr(orchestrator_mod, "merge_into_base", failing)
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_MERGE)
        await asyncio.wait_for(started.wait(), 5)
        with caplog.at_level(logging.ERROR, logger=orchestrator_mod.__name__):
            await h.orch.shutdown()
        assert any("merge failed" in r.getMessage() for r in caplog.records)
        assert not h.orch._runs[run_id].merging  # pyright: ignore[reportPrivateUsage]
    finally:
        h.close()


def test_merge_finishing_after_grace_settled_on_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run_async(lambda: _late_merge(tmp_path, monkeypatch, caplog))


async def _late_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    h = make_harness(
        tmp_path, triage=triage_result(fast=True), worker=worker_step({"T1": [{"src/a.py": NEW_A}]})
    )
    started = asyncio.Event()
    _slow_merge(monkeypatch, started, 0.3)
    monkeypatch.setattr(orchestrator_mod, "MERGE_GRACE_S", 0.02)
    try:
        run_id = await h.orch.start_run("a() 42", h.repo)
        await h.orch.wait_for_state(run_id, RunState.AWAITING_MERGE_APPROVAL)
        await h.orch.resolve(run_id, APPROVE_MERGE)
        await asyncio.wait_for(started.wait(), 5)
        with caplog.at_level(logging.WARNING, logger=orchestrator_mod.__name__):
            await h.orch.shutdown()  # bekleme süresi merge bitmeden dolar
        assert any("did not finish" in r.getMessage() for r in caplog.records)
        stored = h.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.AWAITING_MERGE_APPROVAL
        assert stored.merge_head is not None
        for _ in range(100):  # merge arka planda biter
            if sh_git(h.repo, "rev-parse", "main") == stored.merge_head:
                break
            await asyncio.sleep(0.02)
        # Açılış: base dal merge_head'i içeriyor → COMPLETED + olay; sonra yarım koşu kesimi.
        done = await settle_merged_runs(h.run_store, h.wt, "main", [run_id])
        assert done == [run_id]
        assert interrupt_half_runs(h.run_store) == []
        stored = h.run_store.load_run(run_id)
        assert stored is not None and stored.state is RunState.COMPLETED
        types = [e.event_type for e in h.run_store.events_since(run_id, 0)]
        assert types[-2:] == ["run.state_changed", "run.completed"]
        # İkinci çağrı idempotent.
        assert await settle_merged_runs(h.run_store, h.wt, "main", [run_id]) == []
    finally:
        h.close()
