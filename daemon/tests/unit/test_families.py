from aios_daemon.contracts.config import ModelRef
from aios_daemon.session.families import (
    FamilyCandidate,
    available_families,
    exclude_families_for,
    family_changed,
    family_for,
    has_cross_family,
    pick_cross_family,
    resolve_candidates,
)

CLAUDE = FamilyCandidate("claude_cli", "opus", "anthropic")
GEMINI = FamilyCandidate("google_cli", "pro", "google")


def test_family_for_names() -> None:
    assert family_for("claude_cli") == "anthropic"
    assert family_for("google_cli") == "google"
    assert family_for("x", "gemini-4-neon-high") == "google"
    assert family_for("x", "claude-opus-5") == "anthropic"
    assert family_for("codex_cli") == "openai"
    assert family_for("bilinmeyen", "bilinmeyen") is None


def test_pick_other_family_both_directions() -> None:
    assert pick_cross_family("anthropic", [CLAUDE, GEMINI]) == GEMINI
    assert pick_cross_family("google", [GEMINI, CLAUDE]) == CLAUDE
    assert pick_cross_family("google", [CLAUDE, GEMINI]) == CLAUDE  # zincir sırası


def test_single_family_means_no_cross_family() -> None:
    other_claude = FamilyCandidate("claude_cli", "sonnet", "anthropic")
    assert pick_cross_family("anthropic", [CLAUDE, other_claude]) is None
    assert not has_cross_family("anthropic", [CLAUDE])
    assert pick_cross_family("anthropic", []) is None
    assert pick_cross_family(None, [CLAUDE, GEMINI]) is None  # doğrulanamaz


def test_resolve_prefers_pool_resolver_and_skips_unknown() -> None:
    refs = [ModelRef(provider="a", model="m"), ModelRef(provider="zzz", model="zzz")]
    got = resolve_candidates(refs, lambda p: "local" if p == "a" else None)
    assert got == [FamilyCandidate("a", "m", "local")]
    assert available_families(resolve_candidates([ModelRef(provider="claude_cli", model="o")])) == {
        "anthropic"
    }


def test_exclude_and_changed() -> None:
    assert exclude_families_for("google") == frozenset({"google"})
    assert exclude_families_for(None) == frozenset()
    assert family_changed("anthropic", "google")
    assert not family_changed("anthropic", "anthropic")
    assert not family_changed(None, "google")
