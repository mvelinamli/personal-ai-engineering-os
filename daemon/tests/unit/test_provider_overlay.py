"""Katman (providers.local.yaml): birleştirme, doğrulama, atomik yazım (ADR-011 D1)."""

import os
import stat
import sys
from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config
from aios_daemon.config.overlay import (
    OVERLAY_NAME,
    load_overlay,
    overlay_path_for,
    write_overlay,
)
from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.osutil.fsperm import write_private_atomic

BASE = """\
# my hand-written comment
version: 1
providers:
  claude_cli:
    driver: "claude_code_cli"
    models: { sonnet: "claude-sonnet-5-5" }
"""


def cfg(driver: str = "openai_codex_cli", **kw: object) -> ProviderConfig:
    return ProviderConfig.model_validate({"driver": driver, "models": {"default": "m"}, **kw})


def test_overlay_path_is_sibling() -> None:
    assert overlay_path_for("/x/.aios/config.yaml") == Path("/x/.aios") / OVERLAY_NAME


def test_merge_config_wins_and_config_is_untouched(tmp_path: Path) -> None:
    conf = tmp_path / "config.yaml"
    conf.write_text(BASE, encoding="utf-8")
    write_overlay(
        overlay_path_for(conf),
        {
            "claude_cli": cfg("mock"),  # çakışma: config.yaml kazanır
            "codex_cli": cfg(),
        },
    )
    app = load_app_config(conf)
    assert app.providers["claude_cli"].driver == "claude_code_cli"
    assert app.providers["codex_cli"].driver == "openai_codex_cli"
    assert conf.read_text(encoding="utf-8") == BASE  # yorumlar dahil byte-byte aynı
    assert set(load_app_config(conf, with_overlay=False).providers) == {"claude_cli"}


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_write_is_private_atomic_and_roundtrips(tmp_path: Path) -> None:
    path = tmp_path / OVERLAY_NAME
    local = cfg("openai_compatible_http", base_url="http://127.0.0.1:1234/v1")
    write_overlay(path, {"lm": local})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    loaded = load_overlay(path)
    assert loaded.errors == []
    assert loaded.providers["lm"].base_url == "http://127.0.0.1:1234/v1"
    write_overlay(path, {})  # üzerine yazar
    assert load_overlay(path).providers == {}


def test_invalid_entries_are_skipped_not_fatal(tmp_path: Path) -> None:
    path = tmp_path / OVERLAY_NAME
    path.write_text(
        "version: 1\nproviders:\n  ok:\n    driver: mock\n    models: {m: x}\n"
        "  bad:\n    driver: nope\n    models: {}\n  worse:\n    driver: mock\n",
        encoding="utf-8",
    )
    out = load_overlay(path)
    assert set(out.providers) == {"ok"}
    assert len(out.errors) == 2
    conf = tmp_path / "config.yaml"
    conf.write_text(BASE, encoding="utf-8")
    assert "ok" in load_app_config(conf).providers  # açılış düşmez


@pytest.mark.parametrize("content", ["not: [valid", "- a\n- b\n", "providers: 3\n"])
def test_garbage_overlay_reports_error(tmp_path: Path, content: str) -> None:
    path = tmp_path / OVERLAY_NAME
    path.write_text(content, encoding="utf-8")
    out = load_overlay(path)
    assert out.providers == {}
    assert out.errors


def test_missing_overlay_is_empty(tmp_path: Path) -> None:
    out = load_overlay(tmp_path / OVERLAY_NAME)
    assert out.providers == {} and out.errors == []


def test_atomic_write_refuses_symlink_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "real"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    os.symlink(target, link)
    with pytest.raises(OSError, match="symlink"):
        write_private_atomic(link, b"x")
    assert target.read_text(encoding="utf-8") == "keep"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link", "real"]


@pytest.mark.parametrize("content", [b"\xff\xfe\x00\x80garbage", b"- a\n- b\n", b"just a scalar"])
def test_load_overlay_never_raises_on_bad_content(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / OVERLAY_NAME
    path.write_bytes(content)
    loaded = load_overlay(path)
    assert loaded.providers == {}
    assert loaded.errors


def test_load_overlay_directory_at_path(tmp_path: Path) -> None:
    path = tmp_path / OVERLAY_NAME
    path.mkdir()
    loaded = load_overlay(path)
    assert loaded.providers == {}
    assert any("unreadable" in e for e in loaded.errors)


def test_load_app_config_survives_binary_overlay(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(BASE, encoding="utf-8")
    (tmp_path / OVERLAY_NAME).write_bytes(b"\xff\xfe\x00")
    assert "claude_cli" in load_app_config(cfg).providers
