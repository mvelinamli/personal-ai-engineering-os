"""core/dag.py: saf DAG doğrulaması, otomatik kenarlar, downstream ve zamanlayıcı (ADR-005)."""

import random
from collections.abc import Mapping

import pytest

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.run import TaskState
from aios_daemon.core import dag
from aios_daemon.core.dag import (
    PlanError,
    TaskGraph,
    active_count,
    downstream,
    is_blocker,
    schedule,
    topo_order,
    validate_plan,
    validate_task_ids,
    with_auto_edges,
)
from aios_daemon.workspace import worktree
from aios_daemon.workspace.scope_guard import patterns_overlap

S = TaskState


def c(tid: str, deps: list[str] | None = None, paths: list[str] | None = None) -> TaskContract:
    return TaskContract(
        task_id=tid,
        title=tid,
        objective="o",
        depends_on=deps or [],
        context_files=[],
        allowed_paths=paths if paths is not None else [f"src/{tid}/**"],
        acceptance_criteria=[],
        task_category="feature",
        assigned_profile="coder_standard",
    )


def graph(spec: Mapping[str, list[str]]) -> TaskGraph:
    return TaskGraph.from_tasks([c(t, d) for t, d in spec.items()])


# --- PlanError taşıması ------------------------------------------------------------------------


def test_plan_error_reexported_from_orchestrator_and_api() -> None:
    from aios_daemon.api import errors
    from aios_daemon.core import orchestrator

    assert orchestrator.PlanError is PlanError
    assert errors.PlanError is PlanError
    assert issubclass(PlanError, ValueError)


def test_reserved_prefix_matches_worktree() -> None:
    assert dag.RESERVED_TASK_PREFIX == worktree.RESERVED_TASK_PREFIX


# --- task_id doğrulaması -----------------------------------------------------------------------


@pytest.mark.parametrize("tid", ["T1", "a", "W-2", "x.y_z", "9", "A" * 64, "task.v2-final_1"])
def test_valid_task_ids(tid: str) -> None:
    validate_task_ids([c(tid)])


@pytest.mark.parametrize(
    ("tid", "fragment"),
    [
        ("../x", "geçersiz task_id"),
        ("a/b", "geçersiz task_id"),
        ("a b", "geçersiz task_id"),
        (" a", "geçersiz task_id"),
        ("a\n", "geçersiz task_id"),
        ("", "geçersiz task_id"),
        (".hidden", "geçersiz task_id"),
        ("-x", "geçersiz task_id"),
        ("A" * 65, "geçersiz task_id"),
        ("ş", "geçersiz task_id"),
        ("_staging", "ayrılmış task_id"),
        (worktree.BASELINE_TASK_ID, "ayrılmış task_id"),
        ("_integration", "ayrılmış task_id"),
        ("_x", "ayrılmış task_id"),
        # Desene uyan ama git dal adı olamayanlar (M-c; `git check-ref-format` ile tutarlı).
        ("a..b", "'..' içeremez"),
        ("v1.", "'..' içeremez"),
        ("main.lock", "'..' içeremez"),
    ],
)
def test_invalid_task_ids(tid: str, fragment: str) -> None:
    with pytest.raises(PlanError, match=fragment):
        validate_task_ids([c(tid, paths=["src/**"])])


def test_duplicate_ids_listed() -> None:
    with pytest.raises(PlanError, match=r"yinelenen task_id.*: \['A'\]"):
        validate_task_ids([c("A"), c("B"), c("A")])


def test_duplicate_ids_case_insensitive() -> None:
    # Büyük/küçük harf duyarsız dosya sisteminde `W1` ve `w1` aynı worktree dizinidir.
    with pytest.raises(PlanError, match=r"yinelenen task_id \(büyük/küçük.*\['W1', 'w1'\]"):
        validate_task_ids([c("W1"), c("w1")])


@pytest.mark.parametrize("tid", ["a..b", "v1.", "main.lock", "T1", "x.y", "a.lockx", "lock"])
def test_task_id_rules_agree_with_git_check_ref_format(tid: str) -> None:
    import subprocess

    ok = (
        subprocess.run(
            ["git", "check-ref-format", f"refs/heads/aios/r1/{tid}"], capture_output=True
        ).returncode
        == 0
    )
    try:
        validate_task_ids([c(tid)])
    except PlanError:
        accepted = False
    else:
        accepted = True
    assert accepted == ok, tid


def test_unknown_and_self_dependency() -> None:
    with pytest.raises(PlanError, match=r"B: geçersiz bağımlılık \['Z'\]"):
        validate_task_ids([c("A"), c("B", ["A", "Z"])])
    with pytest.raises(PlanError, match=r"A: geçersiz bağımlılık \['A'\]"):
        validate_task_ids([c("A", ["A"])])


def test_validate_plan_empty_and_paths() -> None:
    with pytest.raises(PlanError, match="plan boş"):
        validate_plan([])
    with pytest.raises(PlanError, match="A: geçersiz allowed_paths"):
        validate_plan([c("A", paths=["/etc/passwd"])])
    with pytest.raises(PlanError, match="geçersiz allowed_paths"):
        validate_plan([c("A", paths=["../out/**"])])
    validate_plan([c("A"), c("B", ["A"])])


# --- topolojik sıra ----------------------------------------------------------------------------


def test_topo_order_is_stable_plan_order() -> None:
    tasks = [c("C", ["A"]), c("A"), c("B"), c("D", ["C", "B"])]
    assert [t.task_id for t in topo_order(tasks)] == ["A", "B", "C", "D"]


def test_cycle_reports_only_cycle_members() -> None:
    tasks = [c("A"), c("B", ["A", "D"]), c("C", ["B"]), c("D", ["C"]), c("E", ["D"])]
    with pytest.raises(PlanError, match=r"^bağımlılık döngüsü: B, C, D$"):
        topo_order(tasks)


def test_two_disjoint_cycles_reported() -> None:
    tasks = [c("A", ["B"]), c("B", ["A"]), c("X", ["Y"]), c("Y", ["X"]), c("Z", ["A", "X"])]
    with pytest.raises(PlanError, match=r"^bağımlılık döngüsü: A, B, X, Y$"):
        topo_order(tasks)


def test_validate_plan_reports_cycle() -> None:
    with pytest.raises(PlanError, match="bağımlılık döngüsü"):
        validate_plan([c("A", ["B"]), c("B", ["A"])])


def _reference_topo(tasks: list[TaskContract]) -> list[str]:
    """Faz 6A orkestratörünün (`_topo_order`, D adımında kaldırıldı) kararlı Kahn sırası."""
    done: set[str] = set()
    out: list[str] = []
    remaining = list(tasks)
    while remaining:
        ready = [t for t in remaining if set(t.depends_on) <= done]
        assert ready
        out.extend(t.task_id for t in ready)
        done.update(t.task_id for t in ready)
        remaining = [t for t in remaining if t.task_id not in done]
    return out


def test_topo_order_matches_previous_orchestrator_order_on_random_dags() -> None:
    rng = random.Random(6061)
    for _ in range(200):
        tasks = _random_tasks(rng)
        assert [t.task_id for t in topo_order(tasks)] == _reference_topo(tasks)


# --- otomatik kenarlar -------------------------------------------------------------------------


def test_auto_edge_for_overlapping_independent_tasks() -> None:
    tasks = [c("A", paths=["src/**"]), c("B", paths=["src/b.py", "docs/x.md"])]
    out, edges = with_auto_edges(tasks)
    assert [t.depends_on for t in out] == [[], ["A"]]
    assert [(e.from_task, e.to_task, e.patterns) for e in edges] == [
        ("A", "B", ["src/**", "src/b.py"])
    ]


def test_auto_edge_skips_already_reachable_pairs() -> None:
    tasks = [
        c("A", paths=["src/**"]),
        c("B", ["A"], paths=["lib/**"]),
        c("C", ["B"], paths=["src/c.py"]),  # A ⇝ C zaten ulaşılabilir
    ]
    out, edges = with_auto_edges(tasks)
    assert edges == []
    assert [t.depends_on for t in out] == [[], ["A"], ["B"]]


def test_auto_edges_doublestar_chain_and_no_overlap() -> None:
    tasks = [
        c("A", paths=["**"]),
        c("B", paths=["src/x.py"]),
        c("C", paths=["docs/**"]),
    ]
    out, edges = with_auto_edges(tasks)
    # B ve C, A'ya bağlanır; B ve C kesişmez → aralarında kenar yok.
    assert [(e.from_task, e.to_task) for e in edges] == [("A", "B"), ("A", "C")]
    assert edges[0].patterns == ["**", "src/x.py"]
    assert out[2].depends_on == ["A"]
    topo_order(out)


def test_auto_edges_keep_explicit_deps_first() -> None:
    tasks = [c("A", paths=["x/**"]), c("B", paths=["y/**"]), c("C", ["B"], paths=["x/a"])]
    out, edges = with_auto_edges(tasks)
    assert out[2].depends_on == ["B", "A"]
    assert [(e.from_task, e.to_task) for e in edges] == [("A", "C")]


def test_auto_edges_properties_on_random_plans() -> None:
    rng = random.Random(4242)
    for _ in range(300):
        tasks = _random_tasks(rng, with_paths=True)
        g0 = TaskGraph.from_tasks(tasks)
        out, edges = with_auto_edges(tasks)
        g1 = TaskGraph.from_tasks(out)  # döngü yok
        added = {(e.from_task, e.to_task) for e in edges}
        assert len(added) == len(edges)
        for t0, t1 in zip(tasks, out, strict=True):
            assert t1.depends_on[: len(t0.depends_on)] == t0.depends_on
            assert {(d, t1.task_id) for d in t1.depends_on if d not in t0.depends_on} == {
                (f, t) for f, t in added if t == t1.task_id
            }
        for e in edges:
            # Kenar yalnız orijinalde ulaşılamayan, gerçekten kesişen çifte eklenir.
            assert e.from_task not in g0.ancestors(e.to_task)
            assert e.to_task not in g0.ancestors(e.from_task)
            assert e.patterns
        by_id = {t.task_id: t for t in out}
        ids = list(by_id)
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                overlap = any(
                    patterns_overlap(x, y)
                    for x in by_id[a].allowed_paths
                    for y in by_id[b].allowed_paths
                )
                if overlap:  # sonuçta kesişen her çift sıralıdır
                    assert a in g1.ancestors(b) or b in g1.ancestors(a)


# --- downstream --------------------------------------------------------------------------------


def test_downstream_diamond() -> None:
    g = graph({"A": [], "B": ["A"], "C": ["A"], "D": ["B", "C"], "E": []})
    assert downstream(g, "A") == ["B", "C", "D"]
    assert downstream(g, "B") == ["D"]
    assert downstream(g, "D") == []
    assert downstream(g, "E") == []
    assert g.ancestors("D") == {"A", "B", "C"}


# --- schedule ----------------------------------------------------------------------------------


def _all(g: TaskGraph, state: TaskState, **over: TaskState) -> dict[str, TaskState]:
    return {t: over.get(t, state) for t in g.order}


def test_schedule_starts_roots_in_topo_order_within_limit() -> None:
    g = graph({"A": [], "B": [], "C": [], "D": ["A"]})
    step = schedule(g, _all(g, S.PENDING), 2)
    assert step.start == ("A", "B")
    assert not (step.block or step.unblock or step.skip)
    assert schedule(g, _all(g, S.PENDING), 10).start == ("A", "B", "C")


def test_schedule_max_parallel_counts_started_pending_and_staging() -> None:
    g = graph({"A": [], "B": [], "C": [], "D": []})
    # A başlatıldı ama staging kilidini bekliyor (hâlâ PENDING) → slot tutar, yeniden önerilmez.
    step = schedule(g, _all(g, S.PENDING), 2, started={"A"})
    assert step.start == ("B",)
    states = _all(g, S.PENDING, A=S.STAGING, B=S.WORKING)
    assert schedule(g, states, 2).start == ()
    assert active_count(states, set()) == 2


@pytest.mark.parametrize(
    "freed", [S.APPROVED, S.SKIPPED, S.ESCALATED, S.BLOCKED_UPSTREAM, S.INTERRUPTED]
)
def test_slot_released_by_non_holding_states(freed: TaskState) -> None:
    assert active_count({"A": freed, "B": S.PENDING}, {"A"}) == 0
    g = graph({"R": [], "A": ["R"], "B": []})
    states = {"R": S.ESCALATED, "A": freed, "B": S.PENDING}
    step = schedule(g, states, 1, started={"A"}, blocked_by={"A": ["R"]})
    assert step.start == ("B",)


def test_schedule_invalid_inputs() -> None:
    g = graph({"A": []})
    with pytest.raises(ValueError, match="max_parallel"):
        schedule(g, {"A": S.PENDING}, 0)
    with pytest.raises(ValueError, match="durumu verilmeyen"):
        schedule(g, {}, 1)


def test_dependent_starts_only_after_all_deps_approved() -> None:
    g = graph({"A": [], "B": [], "C": ["A", "B"]})
    assert schedule(g, _all(g, S.PENDING, A=S.APPROVED, B=S.STAGING), 3).start == ()
    assert schedule(g, _all(g, S.PENDING, A=S.APPROVED, B=S.APPROVED), 3).start == ("C",)


def test_indirect_block_with_root_blocked_by() -> None:
    g = graph({"W1": [], "W2": ["W1"], "W3": ["W2"], "W5": []})
    states = _all(g, S.PENDING, W1=S.ESCALATED)
    step = schedule(g, states, 3)
    assert step.block == {"W2": ("W1",), "W3": ("W1",)}
    assert step.start == ("W5",)  # bağımsız dal sürer


def test_blocked_by_lists_multiple_roots_sorted_and_only_changes() -> None:
    g = graph({"B": [], "A": [], "M": [], "D": ["B", "A"], "E": ["D", "M"]})
    states = _all(g, S.PENDING, A=S.ESCALATED, B=S.ESCALATED, M=S.APPROVED)
    step = schedule(g, states, 3)
    assert step.block == {"D": ("A", "B"), "E": ("A", "B")}
    # Kayıtlı liste aynıysa yeniden önerilmez.
    blocked = _all(g, S.BLOCKED_UPSTREAM, A=S.ESCALATED, B=S.ESCALATED, M=S.APPROVED)
    same = schedule(g, blocked, 3, blocked_by={"D": ["A", "B"], "E": ["A", "B"]})
    assert same.empty
    # Biri APPROVED → listeden düşer, görev BLOCKED_UPSTREAM'de kalır (from == to).
    blocked["A"] = S.APPROVED
    step = schedule(g, blocked, 3, blocked_by={"D": ["A", "B"], "E": ["A", "B"]})
    assert step.block == {"D": ("B",), "E": ("B",)}
    assert step.unblock == ()


def test_blocked_by_excludes_blocker_below_another_blocker() -> None:
    g = graph({"A": [], "B": ["A"], "C": ["B"]})
    # A yeniden deneniyor (henüz APPROVED değil); B de ESCALATED. Orkestratörde oluşmaz (B ancak
    # A APPROVED olunca başlar ve APPROVED terminaldir); `schedule`'ın saf sözleşmesini sınar.
    states = {"A": S.WORKING, "B": S.ESCALATED, "C": S.PENDING}
    assert schedule(g, states, 3, retrying={"A"}).block == {"C": ("A",)}


def test_block_persists_while_blocker_retries() -> None:
    g = graph({"W1": [], "W2": ["W1"]})
    for retry_state in (S.WORKTREE_READY, S.WORKING, S.GATE_CHECKING, S.STAGING, S.INTERRUPTED):
        states = {"W1": retry_state, "W2": S.BLOCKED_UPSTREAM}
        step = schedule(g, states, 3, retrying={"W1"}, blocked_by={"W2": ["W1"]})
        assert step.empty, retry_state
        assert is_blocker("W1", states, {"W1"})
    # Yeniden deneme yeniden ESCALATED → engel sürer.
    states = {"W1": S.ESCALATED, "W2": S.BLOCKED_UPSTREAM}
    assert schedule(g, states, 3, retrying={"W1"}, blocked_by={"W2": ["W1"]}).empty


def test_unblock_only_when_all_blockers_approved_then_start() -> None:
    g = graph({"A": [], "B": [], "C": ["A", "B"]})
    states = {"A": S.APPROVED, "B": S.WORKING, "C": S.BLOCKED_UPSTREAM}
    step = schedule(g, states, 3, retrying={"B"}, blocked_by={"C": ["B"]})
    assert step.unblock == ()
    states["B"] = S.APPROVED
    step = schedule(g, states, 3, retrying={"B"}, blocked_by={"C": ["B"]})
    assert step.unblock == ("C",)
    assert step.start == ("C",)  # tüm atalar APPROVED → aynı adımda başlatılabilir
    assert not is_blocker("B", states, {"B"})


def test_unblock_requires_recorded_blockers_approved() -> None:
    """M-b: engelleyici kalmasa bile kayıtlı `blocked_by` öğelerinin tümü APPROVED değilse açılmaz
    (ör. ata INTERRUPTED ya da çağıran `retrying`'e eklemeyi unuttu)."""
    g = graph({"W1": [], "W2": ["W1"]})
    for state in (S.INTERRUPTED, S.WORKING, S.STAGING):
        states = {"W1": state, "W2": S.BLOCKED_UPSTREAM}
        assert schedule(g, states, 3, blocked_by={"W2": ["W1"]}).empty, state
    states = {"W1": S.APPROVED, "W2": S.BLOCKED_UPSTREAM}
    assert schedule(g, states, 3, blocked_by={"W2": ["W1"]}).unblock == ("W2",)


def test_graph_mappings_are_read_only() -> None:
    g = graph({"A": [], "B": ["A"]})
    with pytest.raises(TypeError):
        g.deps["C"] = frozenset()  # type: ignore[index]
    with pytest.raises(TypeError):
        g.children["A"] = frozenset()  # type: ignore[index]


def test_active_count_in_schedule_ignores_non_graph_ids() -> None:
    g = graph({"A": []})
    states = {"A": S.PENDING, "X": S.WORKING, "Y": S.WORKING}
    assert schedule(g, states, 1).start == ("A",)


def test_unblocked_task_waits_for_non_blocking_running_dep() -> None:
    g = graph({"A": [], "B": [], "C": ["A", "B"]})
    states = {"A": S.APPROVED, "B": S.WORKING, "C": S.BLOCKED_UPSTREAM}
    step = schedule(g, states, 3, blocked_by={"C": ["A"]})  # B yeniden denemede değil
    assert step.unblock == ("C",)
    assert step.start == ()


def test_unblock_respects_max_parallel() -> None:
    g = graph({"A": [], "B": ["A"], "X": []})
    states = {"A": S.APPROVED, "B": S.BLOCKED_UPSTREAM, "X": S.WORKING}
    step = schedule(g, states, 1, retrying={"A"}, blocked_by={"B": ["A"]})
    assert step.unblock == ("B",)
    assert step.start == ()


def test_skip_chain_has_priority_over_block() -> None:
    g = graph({"A": [], "B": ["A"], "C": ["B"], "E": [], "F": ["C", "E"]})
    states = _all(g, S.PENDING, A=S.SKIPPED, E=S.ESCALATED)
    step = schedule(g, states, 3)
    assert step.skip == ("B", "C", "F")
    assert step.block == {}
    # Zaten BLOCKED_UPSTREAM olan görev de ata SKIPPED olunca atlanır.
    states = {"A": S.SKIPPED, "B": S.BLOCKED_UPSTREAM, "C": S.BLOCKED_UPSTREAM}
    g2 = graph({"A": [], "B": ["A"], "C": ["B"]})
    assert schedule(g2, states, 3, blocked_by={"B": ["A"], "C": ["A"]}).skip == ("B", "C")


def test_settled_states_produce_empty_step() -> None:
    g = graph({"A": [], "B": ["A"]})
    assert schedule(g, {"A": S.APPROVED, "B": S.APPROVED}, 1).empty
    assert schedule(g, {"A": S.APPROVED, "B": S.ESCALATED}, 1).empty


# --- rastgele DAG'lerde değişmezler (tohum sabit; modülde rastgelelik yok) -------------------

_PATHS = ["src/**", "src/a.py", "src/b/**", "docs/*.md", "lib/x.py", "**", "tests/t.py"]


def _random_tasks(rng: random.Random, *, with_paths: bool = False) -> list[TaskContract]:
    n = rng.randint(1, 9)
    ids = [f"T{i}" for i in range(n)]
    tasks: list[TaskContract] = []
    for i, tid in enumerate(ids):
        deps = sorted(rng.sample(ids[:i], k=rng.randint(0, min(i, 3)))) if i else []
        paths = rng.sample(_PATHS, k=rng.randint(1, 2)) if with_paths else None
        tasks.append(c(tid, deps, paths))
    rng.shuffle(tasks)  # plan sırası topolojik olmak zorunda değil
    return tasks


_ANY_STATES = list(TaskState)


def _check_step(
    g: TaskGraph,
    states: dict[str, TaskState],
    started: set[str],
    retrying: set[str],
    max_parallel: int,
) -> None:
    step = schedule(g, states, max_parallel, started=started, retrying=retrying)
    assert step == schedule(g, dict(states), max_parallel, started=started, retrying=retrying)
    skip, block, unblock = set(step.skip), set(step.block), set(step.unblock)
    assert not (skip & block) and not (skip & unblock) and not (block & unblock)
    for t in step.skip:
        assert any(states[a] is S.SKIPPED for a in g.ancestors(t))
    for t, roots in step.block.items():
        assert roots and list(roots) == sorted(roots)
        for r in roots:
            assert r in g.ancestors(t) and is_blocker(r, states, retrying)
            assert not any(is_blocker(x, states, retrying) for x in g.ancestors(r))
        assert not any(states[a] is S.SKIPPED for a in g.ancestors(t))
    for t in step.unblock:
        assert states[t] is S.BLOCKED_UPSTREAM
        assert not any(is_blocker(a, states, retrying) for a in g.ancestors(t))
    assert len(step.start) <= max(0, max_parallel - active_count(states, started))
    assert list(step.start) == [t for t in g.order if t in step.start]
    for t in step.start:
        assert t not in started and t not in skip and t not in block
        assert states[t] is S.PENDING or t in unblock
        assert all(states[d] is S.APPROVED for d in g.deps[t])


def test_schedule_invariants_on_random_states() -> None:
    rng = random.Random(1337)
    for _ in range(500):
        g = TaskGraph.from_tasks(_random_tasks(rng))
        states = {t: rng.choice(_ANY_STATES) for t in g.order}
        started = {t for t in g.order if states[t] is S.PENDING and rng.random() < 0.2}
        retrying = {t for t in g.order if rng.random() < 0.2}
        _check_step(g, states, started, retrying, rng.randint(1, 4))


def test_simulated_runs_respect_limits_and_settle() -> None:
    """Adımları uygulayıp görevleri rastgele bitiren simülasyon: aktif ≤ max_parallel, engelli
    görev başlamaz, koşu her zaman sakinleşir ve sonda bekleyen görev kalmaz."""
    rng = random.Random(20261213)
    for _ in range(300):
        g = TaskGraph.from_tasks(_random_tasks(rng))
        max_parallel = rng.randint(1, 3)
        states = {t: S.PENDING for t in g.order}
        started: set[str] = set()
        retrying: set[str] = set()
        blocked_by: dict[str, tuple[str, ...]] = {}
        retries_left = 2
        for _tick in range(200):
            step = schedule(
                g, states, max_parallel, started=started, retrying=retrying, blocked_by=blocked_by
            )
            for t in step.skip:
                states[t] = S.SKIPPED
                blocked_by.pop(t, None)
            for t, roots in step.block.items():
                states[t] = S.BLOCKED_UPSTREAM
                blocked_by[t] = roots
            for t in step.unblock:
                states[t] = S.PENDING
                blocked_by.pop(t)
            for t in step.start:
                assert states[t] is S.PENDING
                started.add(t)
            assert active_count(states, started) <= max_parallel
            running = [t for t in g.order if t in started and states[t] not in dag._NON_HOLDING]  # pyright: ignore[reportPrivateUsage]
            escalated = [t for t in g.order if states[t] is S.ESCALATED]
            if not running and not escalated and step.empty:
                break
            if running:
                t = rng.choice(running)
                states[t] = rng.choices([S.APPROVED, S.ESCALATED, S.STAGING], [5, 2, 1])[0]
                if states[t] is S.APPROVED:
                    retrying.discard(t)
            elif escalated and step.empty:
                t = escalated[0]
                if retries_left:  # insan kararı: yeniden dene
                    retries_left -= 1
                    retrying.add(t)
                    states[t] = S.WORKING
                else:  # insan kararı: atla
                    states[t] = S.SKIPPED
                    retrying.discard(t)
        else:
            pytest.fail("simülasyon sakinleşmedi")
        assert all(s in (S.APPROVED, S.SKIPPED) for s in states.values()), states
