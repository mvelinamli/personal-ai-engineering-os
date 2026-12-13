from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.workspace.scope_guard import (
    enforce_disjoint,
    find_violations,
    overlapping_pairs,
    patterns_overlap,
)


def c(tid: str, paths: list[str], deps: list[str] | None = None) -> TaskContract:
    return TaskContract(
        task_id=tid,
        title=tid,
        objective="o",
        depends_on=deps or [],
        context_files=[],
        allowed_paths=paths,
        acceptance_criteria=[],
        task_category="feature",
        assigned_profile="coder_standard",
    )


def test_find_violations() -> None:
    changed = ["src/a.py", "tests/t.py", ".env", "src/.env.local"]
    assert find_violations(changed, ["src/**"], [".env*", "**/.env*"]) == [
        ".env",
        "src/.env.local",
        "tests/t.py",
    ]


def test_patterns_overlap() -> None:
    assert patterns_overlap("src/a.py", "src/a.py")
    assert not patterns_overlap("src/a.py", "src/b.py")
    assert patterns_overlap("src/a.py", "src/**")
    assert not patterns_overlap("tests/a.py", "src/**")
    assert patterns_overlap("src/**", "src/api/**")
    assert not patterns_overlap("src/api/**", "src/db/**")


def test_overlapping_independent_tasks_become_sequential() -> None:
    plan = [c("W1", ["src/api/**"]), c("W2", ["src/api/routes.py"]), c("W3", ["src/db/**"])]
    assert overlapping_pairs(plan) == [("W1", "W2")]
    fixed = enforce_disjoint(plan)
    assert [x.depends_on for x in fixed] == [[], ["W1"], []]
    assert overlapping_pairs(fixed) == []


def test_existing_dependency_is_respected_and_no_cycle() -> None:
    plan = [c("W1", ["src/**"], deps=["W2"]), c("W2", ["src/x.py"])]
    assert overlapping_pairs(plan) == []
    assert [x.depends_on for x in enforce_disjoint(plan)] == [["W2"], []]
