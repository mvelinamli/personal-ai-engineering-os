import pytest

from aios_daemon.contracts.blackboard import TaskCategory
from aios_daemon.contracts.config import ModelRef, Profile, RoutingPolicy, RoutingRules
from aios_daemon.contracts.control import VerificationPolicy
from aios_daemon.contracts.run import TriageResult
from aios_daemon.core.router import (
    Role,
    UnknownProfile,
    select_planner_profile,
    select_profile,
    should_fast_path,
    verifier_exclusions,
)


def _p(name: str) -> Profile:
    return Profile(primary=ModelRef(provider="c", model=name))


def _policy(
    cross: bool = True, by_category: dict[TaskCategory, str] | None = None
) -> RoutingPolicy:
    names = [
        "triage", "planner_default", "err_compressor", "coder_light", "coder_standard",
        "coder_reasoning", "verifier_light", "verifier_full",
    ]  # fmt: skip
    return RoutingPolicy(
        policy_revision="t",
        profiles={n: _p("m") for n in names},
        routing_rules=RoutingRules(
            fast_path_max_files=1,
            by_category=by_category
            or {"bugfix": "coder_reasoning", "docs": "coder_light", "feature": "coder_standard"},
        ),
        verification=VerificationPolicy(require_cross_family=cross),
    )


def _triage(**kw: object) -> TriageResult:
    base: dict[str, object] = {
        "category": "bugfix",
        "complexity": "simple",
        "fast_path_eligible": True,
        "estimated_files": 1,
        "rationale": "x",
    }
    base.update(kw)
    return TriageResult.model_validate(base)


@pytest.mark.parametrize(
    ("category", "expected"),
    [("bugfix", "coder_reasoning"), ("docs", "coder_light"), ("feature", "coder_standard")],
)
def test_worker_by_category(category: str, expected: str) -> None:
    assert select_profile(_policy(), category, "worker") == expected


def test_worker_unknown_category_defaults() -> None:
    assert select_profile(_policy(), "test", "worker") == "coder_standard"


def test_worker_default_falls_back_to_first_rule() -> None:
    p = _policy(by_category={"docs": "coder_light"})
    p.profiles.pop("coder_standard")
    assert select_profile(p, "test", "worker") == "coder_light"


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("triage", "triage"),
        ("planner", "planner_default"),
        ("architect", "architect_wide_context"),
        ("verifier_light", "verifier_light"),
        ("verifier_full", "verifier_full"),
        ("err_compressor", "err_compressor"),
    ],
)
def test_fixed_roles(role: Role, expected: str) -> None:
    p = _policy()
    p.profiles["architect_wide_context"] = _p("opus")
    assert select_profile(p, "bugfix", role) == expected


def test_missing_profile_raises() -> None:
    p = _policy()
    p.profiles.pop("triage")
    with pytest.raises(UnknownProfile):
        select_profile(p, "bugfix", "triage")


def test_fast_path() -> None:
    p = _policy()
    assert should_fast_path(_triage(), p)
    assert should_fast_path(_triage(complexity="trivial", estimated_files=0), p)
    assert not should_fast_path(_triage(fast_path_eligible=False), p)
    assert not should_fast_path(_triage(estimated_files=2), p)
    assert not should_fast_path(_triage(complexity="moderate"), p)
    assert not should_fast_path(_triage(complexity="complex"), p)


def test_verifier_exclusions() -> None:
    assert verifier_exclusions("anthropic", _policy(cross=True)) == frozenset({"anthropic"})
    assert verifier_exclusions("openai", _policy(cross=False)) == frozenset()


def _arch_policy(*, with_architect: bool = True, min_files: int = 8) -> RoutingPolicy:
    p = _policy()
    p.routing_rules.architect_min_files = min_files
    if with_architect:
        p.profiles["architect_wide_context"] = _p("opus")
    return p


# ADR-006 D10 / K6 (a): complex ya da estimated_files > architect_min_files (sıkı büyüktür).
@pytest.mark.parametrize(
    ("complexity", "files", "expected"),
    [
        ("complex", 1, "architect_wide_context"),
        ("complex", 0, "architect_wide_context"),
        ("moderate", 8, "planner_default"),
        ("moderate", 9, "architect_wide_context"),
        ("simple", 9, "architect_wide_context"),
        ("simple", 2, "planner_default"),
        ("trivial", 0, "planner_default"),
    ],
)
def test_select_planner_profile_table(complexity: str, files: int, expected: str) -> None:
    t = _triage(complexity=complexity, estimated_files=files, fast_path_eligible=False)
    assert select_planner_profile(_arch_policy(), t) == expected


@pytest.mark.parametrize(("complexity", "files"), [("complex", 1), ("moderate", 50)])
def test_select_planner_profile_without_architect_falls_back(complexity: str, files: int) -> None:
    t = _triage(complexity=complexity, estimated_files=files, fast_path_eligible=False)
    assert select_planner_profile(_arch_policy(with_architect=False), t) == "planner_default"


def test_select_planner_profile_respects_min_files_rule() -> None:
    t = _triage(complexity="moderate", estimated_files=3, fast_path_eligible=False)
    assert select_planner_profile(_arch_policy(min_files=2), t) == "architect_wide_context"
    assert select_planner_profile(_arch_policy(min_files=3), t) == "planner_default"
    # min 0: tek dosyalık iş bile mimara gider (ge=0 sınırı).
    one = _triage(complexity="simple", estimated_files=1, fast_path_eligible=False)
    assert select_planner_profile(_arch_policy(min_files=0), one) == "architect_wide_context"
