"""lab/policy_patch: izin listesi (ADR-007 D9), old_value denetimi, grup atomikliği, doğrulama."""

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from aios_daemon.config.loader import load_app_config, validate_cross
from aios_daemon.contracts.config import RoutingPolicy
from aios_daemon.lab import policy_patch
from aios_daemon.lab.policy_patch import PolicyChange, PolicyPatchError

TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"


@pytest.fixture
def doc() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((TEMPLATES / "routing.yaml").read_text("utf-8"))
    return data


def ch(path: str, old: str | None, new: str) -> PolicyChange:
    return PolicyChange(yaml_path=path, old_value=old, new_value=new)


@pytest.mark.parametrize(
    "path",
    [
        "verification.max_attempts",
        "verification.require_cross_family",
        "verification.block_on_severities",
        "verification.doc_extensions",
        "lab_experiments.shadow_enabled",
        "lab_experiments.candidates",
        "lab_experiments",
        "policy_revision",
        "version",
        "routing_rules.fast_path_max_files",
        "routing_rules.architect_min_files",
        "routing_rules.by_category.unknown_cat",
        "profiles.coder_light.context_budget_chars",
        "profiles.coder_light.candidates",
        "profiles.my_new_profile",
        "profiles.coder_light",
    ],
)
def test_forbidden_paths_rejected(doc: dict[str, Any], path: str) -> None:
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.check_allowed(doc, path)
    assert exc.value.code in ("forbidden_path", "bad_path")


def test_never_mutated_paths_are_forbidden_even_with_matching_old_value(
    doc: dict[str, Any],
) -> None:
    for path, old, new in [
        ("verification.max_attempts", "2", "5"),
        ("verification.require_cross_family", "false", "true"),
        ("verification.block_on_severities", '["blocker", "major"]', '["blocker"]'),
        ("lab_experiments.shadow_enabled", "false", "true"),
    ]:
        with pytest.raises(PolicyPatchError) as exc:
            policy_patch.apply(doc, [ch(path, old, new)])
        assert exc.value.code == "forbidden_path"


@pytest.mark.parametrize(
    "path",
    [
        "routing_rules.by_category.docs",
        "profiles.coder_light.primary",
        "profiles.coder_light.fallback",
        "verification.skip_max_changed_lines",
        "verification.light_max_changed_lines",
        "verification.skip_categories",
        "verification.light_categories",
        "verification.max_findings",
        "verification.diff_char_budget",
        "profiles.lab_docs_opus",
    ],
)
def test_allowed_paths(doc: dict[str, Any], path: str) -> None:
    assert policy_patch.check_allowed(doc, path) == tuple(path.split("."))


def test_unknown_profile_subpath_is_bad_path(doc: dict[str, Any]) -> None:
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.check_allowed(doc, "profiles.nope.primary")
    assert exc.value.code == "bad_path"


def test_existing_lab_profile_cannot_be_replaced(doc: dict[str, Any]) -> None:
    doc["profiles"]["lab_docs_opus"] = {"primary": {"provider": "claude_cli", "model": "opus"}}
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.check_allowed(doc, "profiles.lab_docs_opus")
    assert exc.value.code == "bad_path"


@pytest.mark.parametrize("path", ["", "a..b", "profiles.x/y", "routing_rules.by_category.do cs"])
def test_malformed_paths(doc: dict[str, Any], path: str) -> None:
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.check_allowed(doc, path)
    assert exc.value.code == "bad_path"


def test_apply_returns_new_doc_and_leaves_input(doc: dict[str, Any]) -> None:
    before = copy.deepcopy(doc)
    new = policy_patch.apply(
        doc,
        [
            ch("routing_rules.by_category.docs", '"coder_light"', '"coder_reasoning"'),
            ch("verification.light_max_changed_lines", "120", "60"),
        ],
    )
    assert doc == before
    assert new["routing_rules"]["by_category"]["docs"] == "coder_reasoning"  # type: ignore[index]
    assert new["verification"]["light_max_changed_lines"] == 60  # type: ignore[index]
    policy = policy_patch.validate(new)
    assert policy.routing_rules.by_category["docs"] == "coder_reasoning"


def test_old_value_mismatch_is_stale(doc: dict[str, Any]) -> None:
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.apply(doc, [ch("verification.skip_max_changed_lines", "41", "20")])
    assert exc.value.code == "stale_value"
    # yol yok sanılıyordu ama var
    doc["profiles"]["lab_x"] = {"primary": {"provider": "claude_cli", "model": "opus"}}
    with pytest.raises(PolicyPatchError) as exc2:
        policy_patch.apply_in_place(doc, [ch("profiles.lab_x", None, "{}")])
    assert exc2.value.code in ("stale_value", "bad_path")


def test_group_is_atomic_in_place(doc: dict[str, Any]) -> None:
    """Grubun ikinci değişikliği geçersizse ilk değişiklik de uygulanmaz (önce hepsi denetlenir)."""
    before = copy.deepcopy(doc)
    group = [
        ch(
            "profiles.lab_docs_opus",
            None,
            '{"primary": {"provider": "claude_cli", "model": "opus"}, "fallback": []}',
        ),
        ch("routing_rules.by_category.docs", '"WRONG"', '"lab_docs_opus"'),
    ]
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.apply_in_place(doc, group)
    assert exc.value.code == "stale_value"
    assert doc == before
    group[1] = ch("routing_rules.by_category.docs", '"coder_light"', '"lab_docs_opus"')
    diff = policy_patch.apply_in_place(doc, group)
    assert [d.yaml_path for d in diff] == [
        "profiles.lab_docs_opus",
        "routing_rules.by_category.docs",
    ]
    assert diff[0].old_value is None
    policy = policy_patch.validate(doc)
    assert policy.profiles["lab_docs_opus"].primary is not None


def test_duplicate_path_in_one_patch(doc: dict[str, Any]) -> None:
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.apply(
            doc,
            [
                ch("verification.max_findings", "5", "4"),
                ch("verification.max_findings", "5", "3"),
            ],
        )
    assert exc.value.code == "bad_path"


def test_invalid_value_text(doc: dict[str, Any]) -> None:
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.apply(doc, [ch("verification.max_findings", "5", "{not json")])
    assert exc.value.code == "invalid_value"


def test_validate_schema_and_cross_check(doc: dict[str, Any]) -> None:
    bad = policy_patch.apply(doc, [ch("verification.max_findings", "5", '"çok"')])
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.validate(bad)
    assert exc.value.code == "invalid_policy"

    app = load_app_config(TEMPLATES / "app.yaml")
    ghost = policy_patch.apply(
        doc, [ch("routing_rules.by_category.docs", '"coder_light"', '"ghost_profile"')]
    )
    policy_patch.validate(ghost)  # şema geçer
    with pytest.raises(PolicyPatchError) as exc2:
        policy_patch.validate(ghost, cross_check=lambda p: validate_cross(app, p))
    assert exc2.value.code == "invalid_policy"
    assert any("ghost_profile" in e for e in exc2.value.errors)

    unknown_model = policy_patch.apply(
        doc,
        [
            ch(
                "profiles.coder_light.primary",
                '{"provider": "claude_cli", "model": "sonnet"}',
                '{"provider": "claude_cli", "model": "gpt-9"}',
            )
        ],
    )
    with pytest.raises(PolicyPatchError):
        policy_patch.validate(unknown_model, cross_check=lambda p: validate_cross(app, p))


def test_manual_toggle_scope(doc: dict[str, Any]) -> None:
    new = policy_patch.apply(
        doc, [ch("lab_experiments.shadow_enabled", "false", "true")], scope="manual_toggle"
    )
    assert policy_patch.validate(new).lab_experiments.shadow_enabled is True
    for path in ("lab_experiments.candidates", "verification.max_findings"):
        with pytest.raises(PolicyPatchError) as exc:
            policy_patch.check_allowed(doc, path, scope="manual_toggle")
        assert exc.value.code == "forbidden_path"


def test_convert_hook_receives_old_node(doc: dict[str, Any]) -> None:
    seen: list[tuple[object, object]] = []

    def conv(old: object | None, new: object) -> object:
        seen.append((old, new))
        return new

    policy_patch.apply_in_place(
        doc, [ch("verification.skip_categories", '["docs", "chore"]', '["docs"]')], convert=conv
    )
    assert seen == [(["docs", "chore"], ["docs"])]


def test_diff_docs_and_value_roundtrip(doc: dict[str, Any]) -> None:
    new = copy.deepcopy(doc)
    new["policy_revision"] = "lab-v1"
    new["verification"]["skip_categories"] = ["docs"]
    new["profiles"]["lab_x"] = {"primary": {"provider": "claude_cli", "model": "opus"}}
    del new["profiles"]["triage"]
    diff = policy_patch.diff_docs(doc, new)
    paths = [d.yaml_path for d in diff]
    assert paths == [
        "policy_revision",
        "profiles.triage",
        "profiles.lab_x",
        "verification.skip_categories",
    ]
    assert diff[1].new_value is None and diff[2].old_value is None
    assert policy_patch.parse_value(policy_patch.dump_value({"a": [1, "b"]})) == {"a": [1, "b"]}
    assert policy_patch.get_value(doc, "verification.max_attempts") == (True, 2)
    assert policy_patch.get_value(doc, "verification.nope") == (False, None)


def test_diff_docs_is_type_sensitive() -> None:
    """``1`` → ``1.0`` ve ``True`` → ``1`` gerçek değişikliktir (yöneticinin kapsam denetimiyle aynı
    kural); listeler içindeki tür farkı da yakalanır."""
    assert not policy_patch.same_value(1, 1.0)
    assert not policy_patch.same_value(True, 1)
    assert not policy_patch.same_value([1], [1.0])
    assert not policy_patch.same_value({"a": 1}, {"a": 1.0})
    assert policy_patch.same_value({"a": [1, "b"]}, {"a": [1, "b"]})
    old = {"a": 1, "b": True, "c": [1, 2], "d": "x"}
    new = {"a": 1.0, "b": 1, "c": [1, 2.0], "d": "x"}
    assert [d.yaml_path for d in policy_patch.diff_docs(old, new)] == ["a", "b", "c"]


def test_template_policy_is_valid_after_noop_validate(doc: dict[str, Any]) -> None:
    assert isinstance(policy_patch.validate(doc), RoutingPolicy)


@pytest.mark.parametrize(
    "path",
    [
        "sessions",
        "sessions.max_calls_per_day",
        "sessions.ledger_mode",
        "profiles.ask_default",
        "profiles.ask_default.candidates",
        "profiles.design_default.context_budget_chars",
        "profiles.design_critic.candidates",
        "profiles.ledger_compressor.primary",
    ],
)
def test_session_paths_never_mutated(doc: dict[str, Any], path: str) -> None:
    """ADR-008 D5/D13: oturum limitleri ve oturum profilleri danışmana kapalı."""
    with pytest.raises(PolicyPatchError) as exc:
        policy_patch.check_allowed(doc, path)
    assert exc.value.code == "forbidden_path"
    assert "the advisor can never change this field" in str(exc.value)
