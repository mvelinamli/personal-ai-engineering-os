import pytest

from aios_daemon.contracts.blackboard import TaskCategory
from aios_daemon.contracts.config import ModelRef, Profile, RoutingPolicy, RoutingRules
from aios_daemon.contracts.control import VerificationPolicy
from aios_daemon.contracts.run import TriageResult
from aios_daemon.core.router import (
    Role,
    UnknownProfile,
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
        ("verifier_light", "verifier_light"),
        ("verifier_full", "verifier_full"),
        ("err_compressor", "err_compressor"),
    ],
)
def test_fixed_roles(role: Role, expected: str) -> None:
    assert select_profile(_policy(), "bugfix", role) == expected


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
