import pytest

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.workspace.globs import normalize_pattern, path_matches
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


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("./src/a.py", "src/a.py"),
        ("./src/*", "src/*"),
        ("src//a.py", "src/a.py"),
        ("src/./a.py", "src/a.py"),
        ("src/x/../a.py", "src/a.py"),
        ("SRC/a.py", "src/a.py"),
        ("SRC/*", "src/*"),
        ("src/a.py/", "src/a.py"),
    ],
)
def test_overlap_is_normalized(a: str, b: str) -> None:
    assert patterns_overlap(a, b)
    assert patterns_overlap(b, a)


def test_unnormalized_paths_become_sequential() -> None:
    plan = [c("W1", ["src/a.py"]), c("W2", ["./src/a.py"])]
    assert [x.depends_on for x in enforce_disjoint(plan)] == [[], ["W1"]]


def test_violations_normalize_but_stay_case_sensitive() -> None:
    assert find_violations(["src/a.py"], ["./src/a.py"], []) == []
    assert find_violations(["./src/a.py"], ["src/*"], []) == []
    assert find_violations(["SRC/a.py"], ["src/a.py"], []) == ["SRC/a.py"]
    assert find_violations(["src/a.py"], ["src/a.py"], ["./src/**"]) == ["src/a.py"]
    assert find_violations(["../x.py", "/etc/passwd"], ["**"], []) == ["../x.py", "/etc/passwd"]


@pytest.mark.parametrize("bad", ["../dışarı.py", "/etc/passwd", "a/../..", "..", ".", "", "//x"])
def test_invalid_patterns_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        normalize_pattern(bad)
    assert not path_matches("src/a.py", bad)


def test_normalize_keeps_globs() -> None:
    assert normalize_pattern("./src/**/a?.py") == "src/**/a?.py"
    assert normalize_pattern("src/[ab]*/") == "src/[ab]*"


def test_protected_paths_case_insensitive() -> None:
    changed = [".ENV", ".Env.local", ".AIOS/project.yaml", "src/a.py"]
    assert find_violations(changed, ["**"], [".env*", ".aios/**"]) == [
        ".AIOS/project.yaml",
        ".ENV",
        ".Env.local",
    ]


def test_matches_any_case_insensitive_flag() -> None:
    from aios_daemon.workspace.globs import matches_any

    assert not matches_any("SRC/A.py", ["src/**"])
    assert matches_any("SRC/A.py", ["src/**"], case_insensitive=True)
