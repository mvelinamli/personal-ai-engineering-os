"""Koşu ve görev durum makinelerinin saf geçiş tabloları (ARCHITECTURE.md §5.A–B).

I/O, saat, rastgelelik yok; yalnız contracts import edilir.
"""

from aios_daemon.contracts.run import RunState, TaskState


class InvalidTransition(Exception):
    """Tabloda olmayan durum geçişi."""

    def __init__(self, kind: str, source: str, target: str) -> None:
        super().__init__(f"invalid {kind} transition: {source} -> {target}")
        self.kind = kind
        self.source = source
        self.target = target


_R = RunState
_T = TaskState

RUN_TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    _R.INTAKE: frozenset({_R.TRIAGING, _R.ABORTED, _R.INTERRUPTED}),
    _R.TRIAGING: frozenset({_R.FAST_PATH, _R.PLANNING, _R.ESCALATED, _R.ABORTED, _R.INTERRUPTED}),
    _R.FAST_PATH: frozenset({_R.INTEGRATING, _R.ESCALATED, _R.ABORTED, _R.INTERRUPTED}),
    _R.PLANNING: frozenset({_R.AWAITING_PLAN_APPROVAL, _R.ESCALATED, _R.ABORTED, _R.INTERRUPTED}),
    _R.AWAITING_PLAN_APPROVAL: frozenset(
        {_R.PLANNING, _R.EXECUTING_TASKS, _R.ABORTED, _R.INTERRUPTED}
    ),
    _R.EXECUTING_TASKS: frozenset({_R.INTEGRATING, _R.ESCALATED, _R.ABORTED, _R.INTERRUPTED}),
    _R.INTEGRATING: frozenset(
        {_R.AWAITING_MERGE_APPROVAL, _R.ESCALATED, _R.ABORTED, _R.INTERRUPTED}
    ),
    # Birleştirme reddedilirse (base_moved / worktree_dirty) insana gidilir; otomatik rebase yok.
    _R.AWAITING_MERGE_APPROVAL: frozenset({_R.COMPLETED, _R.ESCALATED, _R.ABORTED, _R.INTERRUPTED}),
    _R.COMPLETED: frozenset(),
    # İnsan kararından sonra ilgili aşamaya dönülür.
    _R.ESCALATED: frozenset(
        {
            _R.FAST_PATH,
            _R.PLANNING,
            _R.EXECUTING_TASKS,
            _R.INTEGRATING,
            _R.ABORTED,
            _R.INTERRUPTED,
        }
    ),
    _R.ABORTED: frozenset(),
    # Açılışta yarım bulunan koşu: devam ettirilebilir ya da iptal edilir.
    _R.INTERRUPTED: frozenset(
        {
            _R.TRIAGING,
            _R.PLANNING,
            _R.EXECUTING_TASKS,
            _R.INTEGRATING,
            _R.ABORTED,
        }
    ),
}

_TASK_ACTIVE_EXITS = frozenset({_T.ESCALATED, _T.INTERRUPTED})

TASK_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    # Atası ESCALATED olan bekleyen görev BLOCKED_UPSTREAM'e alınır (ADR-005 D8).
    _T.PENDING: frozenset({_T.WORKTREE_READY, _T.BLOCKED_UPSTREAM, _T.SKIPPED, _T.INTERRUPTED}),
    _T.WORKTREE_READY: frozenset({_T.WORKING}) | _TASK_ACTIVE_EXITS,
    # Sürücü hatası (WORKING) ve K0 precheck hatası (boş diff / scope) da K5 kararına gider.
    _T.WORKING: frozenset({_T.PRECHECK, _T.RETRY_CHECK}) | _TASK_ACTIVE_EXITS,
    _T.PRECHECK: frozenset({_T.AUTOFIX, _T.RETRY_CHECK}) | _TASK_ACTIVE_EXITS,
    _T.AUTOFIX: frozenset({_T.GATE_CHECKING}) | _TASK_ACTIVE_EXITS,
    # Onay (SKIP kademesi ya da denetçi) APPROVED'a değil STAGING'e gider (ADR-005 D3).
    _T.GATE_CHECKING: frozenset({_T.COMPRESSING_ERR, _T.VERIFYING, _T.STAGING})
    | _TASK_ACTIVE_EXITS,
    _T.COMPRESSING_ERR: frozenset({_T.RETRY_CHECK}) | _TASK_ACTIVE_EXITS,
    _T.VERIFYING: frozenset({_T.RETRY_CHECK, _T.STAGING}) | _TASK_ACTIVE_EXITS,
    _T.RETRY_CHECK: frozenset({_T.WORKING}) | _TASK_ACTIVE_EXITS,
    # Staging'e uygulama: başarı APPROVED; çakışma / staging kapısı kırmızı ESCALATED.
    _T.STAGING: frozenset({_T.APPROVED}) | _TASK_ACTIVE_EXITS,
    _T.APPROVED: frozenset(),
    # retry_escalated / switch_profile_retry taze işçiyle geri döner; skip_task SKIPPED.
    _T.ESCALATED: frozenset({_T.WORKTREE_READY, _T.WORKING, _T.SKIPPED, _T.INTERRUPTED}),
    _T.SKIPPED: frozenset(),
    _T.INTERRUPTED: frozenset({_T.PENDING, _T.WORKTREE_READY, _T.WORKING, _T.SKIPPED}),
    # Ata yeniden APPROVED → PENDING; ata SKIPPED → SKIPPED (ADR-005 D8).
    _T.BLOCKED_UPSTREAM: frozenset({_T.PENDING, _T.SKIPPED, _T.INTERRUPTED}),
}

_TERMINAL_RUN: frozenset[RunState] = frozenset({_R.COMPLETED, _R.ABORTED})
_TERMINAL_TASK: frozenset[TaskState] = frozenset({_T.APPROVED, _T.SKIPPED})


def can_transition_run(source: RunState, target: RunState) -> bool:
    return target in RUN_TRANSITIONS[source]


def can_transition_task(source: TaskState, target: TaskState) -> bool:
    return target in TASK_TRANSITIONS[source]


def transition_run(source: RunState, target: RunState) -> RunState:
    if not can_transition_run(source, target):
        raise InvalidTransition("run", source.value, target.value)
    return target


def transition_task(source: TaskState, target: TaskState) -> TaskState:
    if not can_transition_task(source, target):
        raise InvalidTransition("task", source.value, target.value)
    return target


def is_terminal_run(state: RunState) -> bool:
    return state in _TERMINAL_RUN


def is_terminal_task(state: TaskState) -> bool:
    return state in _TERMINAL_TASK
