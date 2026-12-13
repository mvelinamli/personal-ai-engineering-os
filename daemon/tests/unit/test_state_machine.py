import itertools

import pytest

from aios_daemon.contracts.run import RunState, TaskState
from aios_daemon.core.state_machine import (
    RUN_TRANSITIONS,
    TASK_TRANSITIONS,
    InvalidTransition,
    can_transition_run,
    can_transition_task,
    is_terminal_run,
    is_terminal_task,
    transition_run,
    transition_task,
)

R = RunState
T = TaskState


def test_tables_cover_all_enum_values() -> None:
    assert set(RUN_TRANSITIONS) == set(RunState)
    assert set(TASK_TRANSITIONS) == set(TaskState)


@pytest.mark.parametrize(
    ("a", "b"), [(a, b) for a, targets in RUN_TRANSITIONS.items() for b in targets]
)
def test_valid_run_transitions(a: RunState, b: RunState) -> None:
    assert can_transition_run(a, b)
    assert transition_run(a, b) is b


@pytest.mark.parametrize(
    ("a", "b"), [(a, b) for a, targets in TASK_TRANSITIONS.items() for b in targets]
)
def test_valid_task_transitions(a: TaskState, b: TaskState) -> None:
    assert can_transition_task(a, b)
    assert transition_task(a, b) is b


def test_happy_path_run() -> None:
    path = [
        R.INTAKE, R.TRIAGING, R.PLANNING, R.AWAITING_PLAN_APPROVAL, R.EXECUTING_TASKS,
        R.INTEGRATING, R.AWAITING_MERGE_APPROVAL, R.COMPLETED,
    ]  # fmt: skip
    for a, b in itertools.pairwise(path):
        assert can_transition_run(a, b)
    assert can_transition_run(R.TRIAGING, R.FAST_PATH)
    assert can_transition_run(R.FAST_PATH, R.INTEGRATING)
    assert can_transition_run(R.AWAITING_PLAN_APPROVAL, R.PLANNING)


def test_happy_path_task() -> None:
    path = [
        T.PENDING, T.WORKTREE_READY, T.WORKING, T.PRECHECK, T.AUTOFIX, T.GATE_CHECKING,
        T.VERIFYING, T.RETRY_CHECK, T.WORKING, T.PRECHECK, T.AUTOFIX, T.GATE_CHECKING,
        T.COMPRESSING_ERR, T.RETRY_CHECK, T.ESCALATED, T.WORKING,
    ]  # fmt: skip
    for a, b in itertools.pairwise(path):
        assert can_transition_task(a, b)
    # Onay önce staging'e uygulanır (ADR-005 D3).
    assert can_transition_task(T.GATE_CHECKING, T.STAGING)
    assert can_transition_task(T.VERIFYING, T.STAGING)
    assert can_transition_task(T.STAGING, T.APPROVED)


def test_approved_only_from_staging() -> None:
    sources = {a for a, targets in TASK_TRANSITIONS.items() if T.APPROVED in targets}
    assert sources == {T.STAGING}
    assert not can_transition_task(T.GATE_CHECKING, T.APPROVED)
    assert not can_transition_task(T.VERIFYING, T.APPROVED)


def test_staging_exits() -> None:
    assert TASK_TRANSITIONS[T.STAGING] == {T.APPROVED, T.ESCALATED, T.INTERRUPTED}
    assert not is_terminal_task(T.STAGING)


def test_blocked_upstream_transitions() -> None:
    assert can_transition_task(T.PENDING, T.BLOCKED_UPSTREAM)
    assert TASK_TRANSITIONS[T.BLOCKED_UPSTREAM] == {T.PENDING, T.SKIPPED, T.INTERRUPTED}
    assert not is_terminal_task(T.BLOCKED_UPSTREAM)
    # Yalnız bekleyen görev engellenir; çalışan görev engellenmez.
    sources = {a for a, targets in TASK_TRANSITIONS.items() if T.BLOCKED_UPSTREAM in targets}
    assert sources == {T.PENDING}
    assert not can_transition_task(T.BLOCKED_UPSTREAM, T.WORKTREE_READY)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (R.INTAKE, R.COMPLETED),
        (R.TRIAGING, R.EXECUTING_TASKS),
        (R.PLANNING, R.INTEGRATING),
        (R.EXECUTING_TASKS, R.AWAITING_MERGE_APPROVAL),
        (R.INTAKE, R.INTAKE),
    ],
)
def test_invalid_run_transitions(a: RunState, b: RunState) -> None:
    assert not can_transition_run(a, b)
    with pytest.raises(InvalidTransition):
        transition_run(a, b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (T.PENDING, T.WORKING),
        (T.WORKING, T.APPROVED),
        (T.PRECHECK, T.VERIFYING),
        (T.VERIFYING, T.GATE_CHECKING),
        (T.WORKING, T.WORKING),
        (T.STAGING, T.WORKING),
        (T.STAGING, T.PENDING),
        (T.BLOCKED_UPSTREAM, T.APPROVED),
        (T.WORKING, T.BLOCKED_UPSTREAM),
    ],
)
def test_invalid_task_transitions(a: TaskState, b: TaskState) -> None:
    assert not can_transition_task(a, b)
    with pytest.raises(InvalidTransition):
        transition_task(a, b)


def test_terminal_has_no_exit() -> None:
    for s in RunState:
        assert is_terminal_run(s) == (s in {R.COMPLETED, R.ABORTED})
        if is_terminal_run(s):
            assert not any(can_transition_run(s, t) for t in RunState)
    for ts in TaskState:
        assert is_terminal_task(ts) == (ts in {T.APPROVED, T.SKIPPED})
        if is_terminal_task(ts):
            assert not any(can_transition_task(ts, t) for t in TaskState)


def test_abort_and_interrupt_from_every_active_run_state() -> None:
    for s in RunState:
        if is_terminal_run(s):
            continue
        assert can_transition_run(s, R.ABORTED)
        if s is not R.INTERRUPTED:
            assert can_transition_run(s, R.INTERRUPTED)


def test_precheck_and_driver_failures_go_through_retry_check() -> None:
    assert can_transition_task(T.WORKING, T.RETRY_CHECK)  # sürücü hatası
    assert can_transition_task(T.PRECHECK, T.RETRY_CHECK)  # boş diff / scope ihlali
    assert can_transition_task(T.RETRY_CHECK, T.WORKING)
    assert can_transition_task(T.RETRY_CHECK, T.ESCALATED)


def test_merge_rejection_escalates_run() -> None:
    assert can_transition_run(R.AWAITING_MERGE_APPROVAL, R.ESCALATED)  # base_moved/dirty


def test_escalated_returns() -> None:
    assert can_transition_task(T.ESCALATED, T.WORKING)
    assert can_transition_task(T.ESCALATED, T.SKIPPED)
    assert can_transition_run(R.ESCALATED, R.INTEGRATING)


def test_invalid_transition_message() -> None:
    with pytest.raises(InvalidTransition, match="INTAKE -> COMPLETED"):
        transition_run(R.INTAKE, R.COMPLETED)
