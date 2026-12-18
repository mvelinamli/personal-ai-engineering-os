"""Faz 7.5 S4: Promote yol güvenliği, spec regex'i, kırpma, taslak dizini (ADR-008 D12/D15)."""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aios_daemon.contracts.session import (
    PROMOTE_REQUEST_MAX_CHARS,
    DecisionLedger,
    PromotePrepareRequest,
)
from aios_daemon.session.drafts import DraftPathError, DraftStore
from aios_daemon.session.promoter import (
    PromoteError,
    build_spec_document,
    check_spec_filename,
    check_target_path,
    guess_language,
    paths_overlap,
    same_path,
    skeleton_project_config,
    spec_path_in,
    truncate_request,
)


@pytest.fixture
def env(tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    aios = home / ".aios"
    aios.mkdir(parents=True)
    return home, aios, tmp_path


def _check(raw: str, env: tuple[Path, Path, Path]) -> tuple[Path, Path | None]:
    home, aios, _ = env
    return check_target_path(raw, forbidden_roots=[aios, aios / "drafts"], home=home)


def test_accepts_existing_and_new_dir(env: tuple[Path, Path, Path]) -> None:
    _, _, tmp = env
    (tmp / "proj").mkdir()
    assert _check(str(tmp / "proj"), env) == (tmp / "proj", None)
    target, anc = _check(str(tmp / "yeni" / "alt"), env)
    assert target == tmp / "yeni" / "alt" and anc == tmp


@pytest.mark.parametrize("raw", ["rel/path", "", "a\x00b"])
def test_rejects_relative_and_nul(raw: str, env: tuple[Path, Path, Path]) -> None:
    with pytest.raises(PromoteError) as ei:
        _check(raw or ".", env)
    assert ei.value.status == 422


def test_rejects_dotdot(env: tuple[Path, Path, Path]) -> None:
    _, _, tmp = env
    with pytest.raises(PromoteError) as ei:
        _check(str(tmp / "a" / ".." / "b"), env)
    assert ei.value.code == "invalid_path"


def test_rejects_symlink_target_and_ancestor(env: tuple[Path, Path, Path]) -> None:
    _home, aios, tmp = env
    real = tmp / "real"
    real.mkdir()
    link = tmp / "link"
    link.symlink_to(real)
    for raw in (str(link), str(link / "yeni")):
        with pytest.raises(PromoteError) as ei:
            _check(raw, env)
        assert ei.value.code == "symlink_not_allowed"
    # Yasak köke symlink ile kaçış
    esc = tmp / "esc"
    esc.symlink_to(aios)
    with pytest.raises(PromoteError) as ei:
        _check(str(esc / "x"), env)
    assert ei.value.code == "symlink_not_allowed"


def test_rejects_forbidden_roots(env: tuple[Path, Path, Path]) -> None:
    home, aios, tmp = env
    (aios / "drafts").mkdir()
    for raw in (
        str(home),
        str(aios),
        str(aios / "worktrees" / "x"),
        str(aios / "drafts" / "abcdef123456"),
        str(tmp),  # yasak kökü içeren üst dizin
        tmp.anchor,  # dosya sistemi kökü ("/" ya da "C:\\")
    ):
        with pytest.raises(PromoteError) as ei:
            _check(raw, env)
        assert ei.value.code == "forbidden_path", raw


def test_rejects_file_target(env: tuple[Path, Path, Path]) -> None:
    _, _, tmp = env
    f = tmp / "dosya"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(PromoteError):
        _check(str(f), env)


@pytest.mark.parametrize("name", ["ok.md", "a-b_c.1.md", "tasarim.v2.md"])
def test_spec_filename_ok(name: str) -> None:
    assert check_spec_filename(name) == name
    PromotePrepareRequest(target_project_path="/x", spec_filename=name)


@pytest.mark.parametrize(
    "name",
    [
        "../x.md",
        "a/b.md",
        "a\\b.md",
        ".gizli.md",
        "x.txt",
        "x",
        "",
        "a..b.md",
        "ç.md",
        "x.md\n",
        "a" * 118 + ".md",
    ],
)
def test_spec_filename_rejected(name: str) -> None:
    with pytest.raises(PromoteError):
        check_spec_filename(name)


def test_spec_path_blocks_symlinked_specs_dir(env: tuple[Path, Path, Path]) -> None:
    _, _, tmp = env
    repo = tmp / "repo"
    (repo / ".aios").mkdir(parents=True)
    outside = tmp / "outside"
    outside.mkdir()
    (repo / ".aios" / "specs").symlink_to(outside)
    with pytest.raises(PromoteError) as ei:
        spec_path_in(repo, "a.md")
    assert ei.value.code == "symlink_not_allowed"
    (repo / ".aios" / "specs").unlink()
    assert spec_path_in(repo, "a.md") == repo / ".aios" / "specs" / "a.md"


def test_spec_path_blocks_symlinked_file(env: tuple[Path, Path, Path]) -> None:
    _, _, tmp = env
    specs = tmp / "repo" / ".aios" / "specs"
    specs.mkdir(parents=True)
    victim = tmp / "victim.txt"
    victim.write_text("gizli", encoding="utf-8")
    (specs / "a.md").symlink_to(victim)
    with pytest.raises(PromoteError):
        spec_path_in(tmp / "repo", "a.md")
    assert victim.read_text(encoding="utf-8") == "gizli"


# --- kırpma -----------------------------------------------------------------------------------

HEADER = "Şu tasarımı uygula (kaynak: .aios/specs/a.md):\n\n"


def test_truncate_noop_when_fits() -> None:
    out, cut = truncate_request(HEADER, "kısa\nmetin\n", ".aios/specs/a.md", 20_000)
    assert not cut and out == HEADER + "kısa\nmetin\n"


@pytest.mark.parametrize("line_len", [1, 7, 80, 500, 30_000])
def test_truncate_bounded_line_aligned_and_keeps_header(line_len: int) -> None:
    spec = "\n".join(("x" * line_len) for _ in range(max(2, 60_000 // (line_len + 1))))
    out, cut = truncate_request(HEADER, spec, ".aios/specs/a.md", PROMOTE_REQUEST_MAX_CHARS)
    assert cut and len(out) <= PROMOTE_REQUEST_MAX_CHARS and out.startswith(HEADER)
    assert "kırpıldı; tam metin: .aios/specs/a.md" in out
    body = out[len(HEADER) :].split("\n\n[... kırpıldı")[0]
    # Yalnız tam satırlar kalır (satır sınırından kırpma)
    assert all(line == "x" * line_len for line in body.splitlines() if line)


def test_truncate_exact_limit_not_truncated() -> None:
    spec = "a" * (100 - len(HEADER))
    out, cut = truncate_request(HEADER, spec, "p", 100)
    assert not cut and len(out) == 100


def test_build_spec_document_sections() -> None:
    led = DecisionLedger(
        revision=3,
        updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        decided_items=["A seçildi"],
        rejected_ideas=["B"],
        active_spec_markdown="# Başlık\n\ngövde",
    )
    doc = build_spec_document("abcdef123456", led, datetime(2026, 1, 2, tzinfo=UTC))
    assert "oturum abcdef123456" in doc and "rev 3" in doc
    assert "## Kesinleşen kararlar\n- A seçildi" in doc and "## Reddedilen fikirler\n- B" in doc


def test_guess_language() -> None:
    assert guess_language("main.py ve util.py, ayrıca a.ts") == "python"
    assert guess_language("hiçbiri") == "unknown"
    assert guess_language("", ["a.rs", "b.rs"]) == "rust"


# --- taslak dizini ------------------------------------------------------------------------------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_draft_store(tmp_path: Path) -> None:
    ds = DraftStore(tmp_path / "drafts")
    sid = "0123456789ab"
    p = ds.write_spec(sid, "merhaba")
    ds.write_ledger(sid, "{}")
    assert (
        p.read_text(encoding="utf-8") == "merhaba"
        and oct(p.parent.stat().st_mode & 0o777) == "0o700"
    )
    (p.parent / "kullanici.txt").write_text("dokunma", encoding="utf-8")
    assert ds.remove(sid) == ["kullanici.txt"] and (p.parent / "kullanici.txt").exists()
    (p.parent / "kullanici.txt").unlink()
    assert ds.remove(sid) == [] and not p.parent.exists()


@pytest.mark.parametrize("sid", ["../etc", "ABC", "short", "0123456789abc", "x" * 12])
def test_draft_store_rejects_bad_ids(tmp_path: Path, sid: str) -> None:
    with pytest.raises(DraftPathError):
        DraftStore(tmp_path).path_for(sid)


def test_draft_store_rejects_symlink_dir(tmp_path: Path) -> None:
    root = tmp_path / "drafts"
    root.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    os.symlink(out, root / "0123456789ab")
    with pytest.raises(DraftPathError):
        DraftStore(root).path_for("0123456789ab")


@pytest.mark.parametrize("variant", [".AIOS", ".Aios/worktrees", ".aios/Drafts/x", ".AIOS/x/y"])
def test_case_variants_of_forbidden_roots_rejected(
    variant: str, env: tuple[Path, Path, Path]
) -> None:
    home, _, _ = env
    with pytest.raises(PromoteError) as ei:
        _check(str(home / variant), env)
    assert ei.value.code == "forbidden_path"


def test_case_variant_of_home_and_parent_of_root_rejected(env: tuple[Path, Path, Path]) -> None:
    home, _, _ = env
    variant = home.parent / home.name.upper()
    for raw in (str(variant), str(home)):
        with pytest.raises(PromoteError) as ei:
            _check(raw, env)
        assert ei.value.code == "forbidden_path"


def test_same_path_and_overlap_helpers(env: tuple[Path, Path, Path]) -> None:
    assert same_path(Path("/A/b"), Path("/a/B"))
    assert paths_overlap(Path("/x/.AIOS/z"), Path("/x/.aios"))
    assert paths_overlap(Path("/x"), Path("/X/.aios"))
    assert not paths_overlap(Path("/x/proj"), Path("/x/.aios"))


def test_truncation_note_and_header_say_read_only() -> None:
    out, cut = truncate_request("H:\n", "satır\n" * 100, ".aios/specs/a.md", 300)
    assert cut and "salt okunur referanstır" in out and "oluşturma/yazma" in out
    assert len(out) <= 300


def test_skeleton_protects_specs() -> None:
    cfg = skeleton_project_config("p", "python")
    assert cfg.protected_paths == [".env*", ".aios/project.yaml", ".aios/specs/**"]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_drafts_tighten_perms_and_remove_tmp(tmp_path: Path) -> None:
    root = tmp_path / "drafts"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    store = DraftStore(root)
    d = store.ensure("0123456789ab")
    assert os.stat(root).st_mode & 0o777 == 0o700 and os.stat(d).st_mode & 0o777 == 0o700
    (d / ".spec.md.abcd").write_text("artık", encoding="utf-8")
    (d / ".ledger.json.zz").write_text("artık", encoding="utf-8")
    assert store.remove("0123456789ab") == [] and not d.exists()
