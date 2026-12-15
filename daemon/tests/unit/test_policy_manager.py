"""lab/policy_manager (ADR-007 D10): açık onay, iyimser kilit, yedek izinleri, atomik yazım, yorum
koruma, runs.db kaydı, geri alma, gölge anahtarı."""

import hashlib
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from aios_daemon.config.loader import load_app_config, load_routing_policy
from aios_daemon.contracts.config import RoutingPolicy
from aios_daemon.contracts.lab import (
    AdvisorReport,
    PolicyApplyRequest,
    PolicyMutation,
    PolicyRevision,
    ShadowToggleRequest,
)
from aios_daemon.lab import policy_manager as pm_mod
from aios_daemon.lab.policy_manager import (
    PolicyConflictError,
    PolicyManager,
    PolicyNotFoundError,
    PolicyValidationError,
)
from aios_daemon.lab.run_store import RunStore

TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def mut(mid: str, path: str, old: str | None, new: str, group: str | None = None) -> PolicyMutation:
    return PolicyMutation(
        mutation_id=mid,
        group_id=group,
        rule_id="R1",
        yaml_path=path,
        old_value=old,
        new_value=new,
        supporting_metric="m",
        window="son 30 gün",
        based_on_policy_revision="default-v1",
        expected_impact="e",
        risk="r",
        rollback_hint="h",
    )


REPORT = AdvisorReport(
    report_id="rep1",
    based_on_policy_revision="default-v1",
    snapshot_hash="abc",
    executive_summary="s",
    mutations=[
        mut("m1", "routing_rules.by_category.docs", '"coder_light"', '"coder_reasoning"'),
        mut(
            "g1a",
            "profiles.lab_test_opus",
            None,
            '{"primary": {"provider": "claude_cli", "model": "opus"}, "fallback": []}',
            group="g1",
        ),
        mut("g1b", "routing_rules.by_category.test", '"coder_standard"', '"lab_test_opus"', "g1"),
        mut("bad", "routing_rules.by_category.chore", '"coder_light"', '"ghost"'),
        mut("stale", "verification.max_findings", "4", "3"),
        mut("forbidden", "verification.max_attempts", "2", "3"),
        mut(
            "list",
            "verification.skip_categories",
            '["docs", "chore"]',
            '["docs"]',
        ),
    ],
)


@dataclass
class Env:
    manager: PolicyManager
    path: Path
    history: Path
    store: RunStore
    applied: list[tuple[RoutingPolicy, PolicyRevision]]

    def sha(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def rollback(self, revision: str) -> pm_mod.ApplyResult:
        """Güncel dosyanın revizyon/sha'sıyla (iyimser kilit zorunlu) geri alma."""
        return self.manager.rollback(
            revision,
            base_revision=load_routing_policy(self.path).policy_revision,
            base_sha256=self.sha(),
        )

    def req(self, ids: list[str], group: str | None = None, **kw: Any) -> PolicyApplyRequest:
        base: dict[str, Any] = {
            "report_id": "rep1",
            "mutation_ids": ids,
            "group_id": group,
            "base_revision": load_routing_policy(self.path).policy_revision,
            "base_sha256": self.sha(),
        }
        base.update(kw)
        return PolicyApplyRequest(**base)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    path = tmp_path / "routing_policy.yaml"
    path.write_bytes((TEMPLATES / "routing.yaml").read_bytes())
    os.chmod(path, 0o600)
    store = RunStore(tmp_path / "runs.db")
    applied: list[tuple[RoutingPolicy, PolicyRevision]] = []
    manager = PolicyManager(
        policy_path=path,
        history_dir=tmp_path / "policy_history",
        run_store=store,
        app_config=load_app_config(TEMPLATES / "app.yaml"),
        load_report=lambda rid: REPORT if rid == REPORT.report_id else None,
        on_applied=lambda p, r: applied.append((p, r)),
        now=lambda: NOW,
    )
    yield Env(manager, path, tmp_path / "policy_history", store, applied)
    store.close()


def comment_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip().startswith("#")]


def test_apply_single_mutation_writes_revision_backup_and_record(env: Env) -> None:
    original = env.path.read_bytes()
    result = env.manager.apply(env.req(["m1"]))
    assert result.revision.revision == "lab-v1"
    assert result.revision.parent_revision == "default-v1"
    assert result.revision.source == "advisor" and result.revision.report_id == "rep1"
    assert [d.yaml_path for d in result.revision.diff] == ["routing_rules.by_category.docs"]
    assert result.policy.routing_rules.by_category["docs"] == "coder_reasoning"
    assert result.sha256 == env.sha() == result.revision.file_sha256
    # Okuma yolu (PyYAML) aynı politikayı görür.
    assert load_routing_policy(env.path) == result.policy
    assert result.policy.policy_revision == "lab-v1"
    # Kayıt ve geri çağırma.
    assert env.store.get_policy_revision("lab-v1") == result.revision
    assert env.store.max_lab_revision_number() == 1
    assert env.applied == [(result.policy, result.revision)]
    # Yedek: eski içerik birebir, 0600, dizin 0700.
    backup = Path(result.revision.backup_path or "")
    sha8 = hashlib.sha256(original).hexdigest()[:8]
    assert backup.name == f"routing_policy.default-v1.{sha8}.yaml"
    assert backup.read_bytes() == original
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(env.history.stat().st_mode) == 0o700
    assert stat.S_IMODE(env.path.stat().st_mode) == 0o600
    assert result.document.revision == "lab-v1"


def test_comments_order_and_quotes_preserved(env: Env) -> None:
    original = env.path.read_text("utf-8")
    env.manager.apply(env.req(["m1"]))
    env.manager.apply(env.req(["list"]))
    text = env.path.read_text("utf-8")
    assert comment_lines(text) == comment_lines(original)
    assert "  coder_light:  # docs/chore: yerel model yok, Sonnet" in text
    assert 'docs: "coder_reasoning"' in text  # tırnak biçimi korunur
    assert 'skip_categories: ["docs"]' in text  # akış biçimi korunur
    assert 'policy_revision: "lab-v2"' in text
    top = [ln.split(":")[0] for ln in text.splitlines() if ln and not ln[0].isspace()]
    assert [k for k in top if not k.startswith("#")] == [
        "version",
        "policy_revision",
        "profiles",
        "routing_rules",
        "verification",
        "lab_experiments",
        "sessions",
    ]
    # Değişmeyen satırlar birebir korunur (akış eşlemesi boşlukları dahil).
    changed = set(original.splitlines()) ^ set(text.splitlines())
    assert changed == {
        'policy_revision: "default-v1"',
        'policy_revision: "lab-v2"',
        '    docs: "coder_light"',
        '    docs: "coder_reasoning"',
        '  skip_categories: ["docs", "chore"]',
        '  skip_categories: ["docs"]',
    }


def test_group_apply_adds_profile_atomically(env: Env) -> None:
    result = env.manager.apply(env.req(["g1b", "g1a"], group="g1"))
    assert result.policy.routing_rules.by_category["test"] == "lab_test_opus"
    prof = result.policy.profiles["lab_test_opus"]
    assert prof.primary is not None and prof.primary.model == "opus"
    text = env.path.read_text("utf-8")
    assert '  lab_test_opus:\n    primary: {provider: "claude_cli", model: "opus"}\n' in text


@pytest.mark.parametrize(
    ("ids", "group"),
    [
        (["g1a"], "g1"),  # eksik üye
        (["g1a", "g1b", "m1"], "g1"),  # fazla üye
        (["g1a"], None),  # grup üyesi tek başına
        (["m1"], "g1"),  # başka grup
        (["m1"], "nope"),  # olmayan grup
        (["zzz"], None),  # raporda yok
    ],
)
def test_group_membership_must_match_exactly(env: Env, ids: list[str], group: str | None) -> None:
    before = env.path.read_bytes()
    with pytest.raises(PolicyValidationError):
        env.manager.apply(env.req(ids, group=group))
    assert env.path.read_bytes() == before
    assert env.store.list_policy_revisions() == []


def test_unknown_report_is_not_found(env: Env) -> None:
    with pytest.raises(PolicyNotFoundError) as exc:
        env.manager.apply(env.req(["m1"], report_id="other"))
    assert exc.value.status == 404


def test_optimistic_lock_conflicts(env: Env) -> None:
    before = env.path.read_bytes()
    with pytest.raises(PolicyConflictError) as exc:
        env.manager.apply(env.req(["m1"], base_sha256="0" * 64))
    assert exc.value.status == 409 and exc.value.code == "conflict"
    with pytest.raises(PolicyConflictError):
        env.manager.apply(env.req(["m1"], base_revision="lab-v9"))
    # old_value güncel değerle eşleşmiyor → 409
    with pytest.raises(PolicyConflictError):
        env.manager.apply(env.req(["stale"]))
    # İlk uygulama sonrası eski taban → 409
    stale_req = env.req(["m1"])
    env.manager.apply(env.req(["list"]))
    with pytest.raises(PolicyConflictError):
        env.manager.apply(stale_req)
    assert env.path.read_bytes() != before  # yalnız 'list' uygulandı
    assert [r.revision for r in env.store.list_policy_revisions()] == ["lab-v1"]


def test_manual_edit_detected_by_sha(env: Env) -> None:
    req = env.req(["m1"])
    env.path.write_text(env.path.read_text("utf-8") + "\n# elle not\n", "utf-8")
    with pytest.raises(PolicyConflictError):
        env.manager.apply(req)


@pytest.mark.parametrize("mid", ["bad", "forbidden"])
def test_invalid_or_forbidden_never_touches_disk(env: Env, mid: str) -> None:
    before = env.path.read_bytes()
    with pytest.raises(PolicyValidationError) as exc:
        env.manager.apply(env.req([mid]))
    assert exc.value.status == 422
    assert env.path.read_bytes() == before
    assert not env.history.exists()
    assert env.store.list_policy_revisions() == []
    assert env.applied == []


def test_interrupted_write_keeps_old_file(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    before = env.path.read_bytes()

    def boom(src: str, dst: object) -> None:
        raise OSError("disk dolu")

    monkeypatch.setattr(pm_mod.os, "replace", boom)
    with pytest.raises(OSError):
        env.manager.apply(env.req(["m1"]))
    assert env.path.read_bytes() == before
    assert [p.name for p in env.path.parent.iterdir() if p.name.endswith(".tmp")] == []
    assert env.store.list_policy_revisions() == []


def test_record_failure_restores_file(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    before = env.path.read_bytes()

    def fail(rev: PolicyRevision) -> None:
        raise RuntimeError("db kilitli")

    monkeypatch.setattr(env.store, "add_policy_revision", fail)
    with pytest.raises(RuntimeError):
        env.manager.apply(env.req(["m1"]))
    assert env.path.read_bytes() == before
    assert env.applied == []


def test_callback_failure_does_not_undo(env: Env) -> None:
    def bad_cb(p: RoutingPolicy, r: PolicyRevision) -> None:
        raise RuntimeError("hub yok")

    env.manager._on_applied = bad_cb  # pyright: ignore[reportPrivateUsage]
    result = env.manager.apply(env.req(["m1"]))
    assert load_routing_policy(env.path).policy_revision == result.revision.revision


def test_rollback_creates_new_revision_with_old_content(env: Env) -> None:
    original = env.path.read_text("utf-8")
    env.manager.apply(env.req(["m1"]))
    env.manager.apply(env.req(["g1a", "g1b"], group="g1"))
    result = env.rollback("default-v1")
    assert result.revision.revision == "lab-v3"
    assert result.revision.source == "rollback" and result.revision.report_id is None
    assert result.revision.parent_revision == "lab-v2"
    text = env.path.read_text("utf-8")
    assert text == original.replace('"default-v1"', '"lab-v3"')
    restored = load_routing_policy(env.path)
    template = load_routing_policy(TEMPLATES / "routing.yaml")
    assert restored.model_copy(update={"policy_revision": "default-v1"}) == template
    paths = {d.yaml_path for d in result.revision.diff}
    assert "routing_rules.by_category.docs" in paths and "profiles.lab_test_opus" in paths
    assert "policy_revision" not in paths
    # Geçmiş silinmez; ara revizyona da dönülebilir.
    assert [r.revision for r in env.store.list_policy_revisions()][:1] == ["lab-v3"]
    mid = env.rollback("lab-v1")
    assert mid.revision.revision == "lab-v4"
    assert load_routing_policy(env.path).routing_rules.by_category["docs"] == "coder_reasoning"
    assert "lab_test_opus" not in load_routing_policy(env.path).profiles


def test_rollback_errors(env: Env) -> None:
    with pytest.raises(PolicyNotFoundError):
        env.rollback("lab-v7")
    env.manager.apply(env.req(["m1"]))
    with pytest.raises(PolicyValidationError):
        env.rollback("lab-v1")  # zaten güncel
    with pytest.raises(PolicyConflictError):
        env.manager.rollback("default-v1", base_revision="lab-v1", base_sha256="0" * 64)
    # Yedek dosyası silinmişse 404.
    backup = env.store.get_policy_revision("lab-v1")
    assert backup is not None and backup.backup_path is not None
    Path(backup.backup_path).unlink()
    with pytest.raises(PolicyNotFoundError):
        env.rollback("default-v1")


def test_revision_number_continues_from_file_when_db_lost(env: Env) -> None:
    text = env.path.read_text("utf-8").replace('"default-v1"', '"lab-v7"')
    env.path.write_text(text, "utf-8")
    result = env.manager.apply(env.req(["m1"], base_revision="lab-v7"))
    assert result.revision.revision == "lab-v8"


def test_toggle_shadow_manual_source(env: Env) -> None:
    req = ShadowToggleRequest(
        enabled=True,
        sample_rate=0.5,
        base_revision="default-v1",
        base_sha256=env.sha(),
    )
    result = env.manager.toggle_shadow(req)
    assert result.revision.source == "manual_toggle"
    assert result.policy.lab_experiments.shadow_enabled is True
    assert result.policy.lab_experiments.shadow_sample_rate == 0.5
    assert {d.yaml_path for d in result.revision.diff} == {
        "lab_experiments.shadow_enabled",
        "lab_experiments.shadow_sample_rate",
    }
    text = env.path.read_text("utf-8")
    assert "shadow_sample_rate: 0.5          # 0..1" in text
    with pytest.raises(PolicyValidationError):  # değişiklik yok
        env.manager.toggle_shadow(
            ShadowToggleRequest(enabled=True, base_revision="lab-v1", base_sha256=env.sha())
        )


def test_rollback_with_only_type_difference_is_allowed(env: Env) -> None:
    """Yalnız tür farkı (``0`` → ``0.0``) olan geri alma 422 almamalı: ``diff_docs`` (izinli yollar)
    ile kapsam denetimi (``_leaf_diff``) aynı tür-duyarlı kuralı kullanır."""
    text = env.path.read_text("utf-8").replace(
        "shadow_sample_rate: 0.0 ", "shadow_sample_rate: 0   "
    )
    env.path.write_text(text, "utf-8")
    assert yaml.safe_load(text)["lab_experiments"]["shadow_sample_rate"] == 0
    env.manager.toggle_shadow(
        ShadowToggleRequest(
            enabled=True, sample_rate=0.5, base_revision="default-v1", base_sha256=env.sha()
        )
    )
    env.manager.toggle_shadow(
        ShadowToggleRequest(
            enabled=False, sample_rate=0.0, base_revision="lab-v1", base_sha256=env.sha()
        )
    )
    rate = yaml.safe_load(env.path.read_text("utf-8"))["lab_experiments"]["shadow_sample_rate"]
    assert isinstance(rate, float) and rate == 0.0
    result = env.rollback("default-v1")
    assert [d.yaml_path for d in result.revision.diff] == ["lab_experiments.shadow_sample_rate"]
    restored = yaml.safe_load(env.path.read_text("utf-8"))["lab_experiments"]["shadow_sample_rate"]
    assert type(restored) is int and restored == 0


def test_anchored_bool_loaded_by_ruamel_is_not_a_phantom_diff(env: Env) -> None:
    """ruamel çapalı bool'u ``ScalarBoolean`` (int alt sınıfı) yükler; ``to_plain`` bool kalmalı."""
    from ruamel.yaml import YAML

    from aios_daemon.lab.policy_patch import diff_docs, to_plain

    doc: Any = YAML().load("a: &x true\nb: *x\nc: false\n")  # pyright: ignore[reportUnknownMemberType]
    assert type(doc["a"]).__name__ == "ScalarBoolean"
    plain = to_plain(doc)
    assert plain == {"a": True, "b": True, "c": False}
    assert isinstance(plain, dict)
    flags = cast("dict[str, object]", plain)
    assert all(type(v) is bool for v in flags.values())
    assert diff_docs(doc, {"a": True, "b": True, "c": False}) == []


def test_current_document(env: Env) -> None:
    doc = env.manager.current()
    assert doc.revision == "default-v1" and doc.sha256 == env.sha()
    assert doc.text == env.path.read_text("utf-8")
    assert env.manager.revisions() == []


def test_missing_policy_file(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.db")
    m = PolicyManager(
        policy_path=tmp_path / "none.yaml",
        history_dir=tmp_path / "h",
        run_store=store,
        app_config=lambda: load_app_config(TEMPLATES / "app.yaml"),
    )
    with pytest.raises(PolicyNotFoundError):
        m.current()
    store.close()


def test_backup_dir_permissions_tightened(env: Env) -> None:
    env.history.mkdir(mode=0o755)
    os.chmod(env.history, 0o755)
    env.manager.apply(env.req(["m1"]))
    assert stat.S_IMODE(env.history.stat().st_mode) == 0o700


def test_written_yaml_is_safe_load_equivalent(env: Env) -> None:
    env.manager.apply(env.req(["g1a", "g1b"], group="g1"))
    data = yaml.safe_load(env.path.read_text("utf-8"))
    assert data["profiles"]["lab_test_opus"] == {
        "primary": {"provider": "claude_cli", "model": "opus"},
        "fallback": [],
    }


def test_restore_unchanged_lines_keeps_original_spacing_only_when_equivalent() -> None:
    original = 'a: { x: "1", y: "2" }\nb: [1, 2]\n'
    dumped = 'a: {x: "1", y: "2"}\nb: [1, 3]\n'
    assert pm_mod.restore_unchanged_lines(original, dumped) == 'a: { x: "1", y: "2" }\nb: [1, 3]\n'
    # Tırnak içi ", " normalleştirmede eşit görünür ama değer farklıdır → dumped aynen döner.
    assert pm_mod.restore_unchanged_lines('a: "p, q"\n', 'a: "p,q"\n') == 'a: "p,q"\n'


# --- denetim düzeltmeleri: anchor/alias kapsamı, zorunlu kilit, bağlar ---------------------------

_ALIAS_REPORT = AdvisorReport(
    report_id="rep-alias",
    based_on_policy_revision="default-v1",
    snapshot_hash="abc",
    executive_summary="s",
    mutations=[
        mut(
            "a1",
            "profiles.coder_light.primary",
            '{"provider": "claude_cli", "model": "sonnet"}',
            '{"provider": "claude_cli", "model": "opus"}',
        ),
    ],
)


def _alias_report(_rid: str) -> AdvisorReport:
    return _ALIAS_REPORT


def _primary_model(path: Path, profile: str) -> str | None:
    ref = load_routing_policy(path).profiles[profile].primary
    return ref.model if ref is not None else None


def _with_shared_profile(env: Env, block: str) -> None:
    """``coder_light`` ile ``coder_standard`` YAML paylaşımıyla aynı düğümü kullansın."""
    text = env.path.read_text("utf-8")
    start = text.index("  coder_light:")
    end = text.index("  coder_reasoning:")
    env.path.write_text(text[:start] + block + text[end:], "utf-8")
    env.manager._load_report = _alias_report  # pyright: ignore[reportPrivateUsage]


def _assert_alias_rejected(env: Env) -> None:
    before = env.path.read_bytes()
    req = env.req(["a1"], report_id="rep-alias")
    with pytest.raises(PolicyValidationError) as exc:
        env.manager.apply(req)
    assert "profiles.coder_standard.primary" in str(exc.value)
    assert exc.value.status == 422
    assert env.path.read_bytes() == before
    assert not env.history.exists() or list(env.history.iterdir()) == []
    assert env.store.list_policy_revisions() == [] and env.applied == []


def test_alias_shared_node_change_is_rejected(env: Env) -> None:
    _with_shared_profile(
        env,
        "  coder_light: &base\n"
        '    primary: { provider: "claude_cli", model: "sonnet" }\n'
        "    fallback: []\n"
        "  coder_standard: *base\n",
    )
    assert _primary_model(env.path, "coder_standard") == "sonnet"
    _assert_alias_rejected(env)


def test_merge_key_shared_node_change_is_rejected(env: Env) -> None:
    _with_shared_profile(
        env,
        "  coder_light: &base\n"
        '    primary: { provider: "claude_cli", model: "sonnet" }\n'
        "    fallback: []\n"
        "  coder_standard:\n"
        "    <<: *base\n",
    )
    assert _primary_model(env.path, "coder_standard") == "sonnet"
    _assert_alias_rejected(env)


def test_unshared_profile_change_still_applies(env: Env) -> None:
    env.manager._load_report = _alias_report  # pyright: ignore[reportPrivateUsage]
    result = env.manager.apply(env.req(["a1"], report_id="rep-alias"))
    assert _primary_model(env.path, "coder_light") == "opus"
    assert _primary_model(env.path, "coder_standard") == "sonnet"
    assert [d.yaml_path for d in result.revision.diff] == ["profiles.coder_light.primary"]


def test_rollback_requires_optimistic_lock(env: Env) -> None:
    env.manager.apply(env.req(["m1"]))
    with pytest.raises(TypeError):
        env.manager.rollback("default-v1")  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]
    with pytest.raises(PolicyConflictError):
        env.manager.rollback("default-v1", base_revision="lab-v1", base_sha256="0" * 64)
    with pytest.raises(PolicyConflictError):
        env.manager.rollback("default-v1", base_revision="default-v1", base_sha256=env.sha())
    assert env.rollback("default-v1").revision.revision == "lab-v2"


def test_symlinked_policy_path_writes_real_file_and_keeps_link(tmp_path: Path, env: Env) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real = real_dir / "routing_policy.yaml"
    real.write_bytes(env.path.read_bytes())
    os.chmod(real, 0o640)
    env.path.unlink()
    env.path.symlink_to(real)
    result = env.manager.apply(env.req(["m1"]))
    assert env.path.is_symlink() and env.path.resolve() == real.resolve()
    assert hashlib.sha256(real.read_bytes()).hexdigest() == result.sha256
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    assert load_routing_policy(env.path).routing_rules.by_category["docs"] == "coder_reasoning"
    assert [p.name for p in real_dir.iterdir()] == ["routing_policy.yaml"]  # geçici dosya kalmadı


def test_symlinked_history_dir_is_rejected(tmp_path: Path, env: Env) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o755)
    os.chmod(elsewhere, 0o755)
    env.history.symlink_to(elsewhere)
    before = env.path.read_bytes()
    with pytest.raises(PolicyValidationError):
        env.manager.apply(env.req(["m1"]))
    assert env.path.read_bytes() == before
    assert list(elsewhere.iterdir()) == []
    assert stat.S_IMODE(elsewhere.stat().st_mode) == 0o755
    assert env.store.list_policy_revisions() == []
