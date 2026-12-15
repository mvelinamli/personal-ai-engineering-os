"""Tasarım taslak dizini (``~/.aios/drafts/<session_id>/``; ADR-008 D5, D15).

DESIGN/eleştiri/sıkıştırma çağrılarının nötr çalışma dizini. Dizin yalnız ``drafts_dir`` altında
açılır (kimlik regex'i + ``resolve`` sonrası ``is_relative_to``); silme ``shutil.rmtree`` değil,
yalnız bilinen dosya adları + boş dizin kaldırmadır (beklenmeyen dosyaya dokunulmaz).
"""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
from pathlib import Path

from aios_daemon.contracts.session import SESSION_ID_RE

logger = logging.getLogger(__name__)

SPEC_NAME = "spec.md"
LEDGER_NAME = "ledger.json"
KNOWN_FILES = (SPEC_NAME, LEDGER_NAME)
TMP_PREFIXES = tuple(f".{n}." for n in KNOWN_FILES)


class DraftPathError(ValueError):
    """Geçersiz oturum kimliği ya da taslak dizininin dışına çıkan yol."""


class DraftStore:
    def __init__(self, drafts_dir: Path) -> None:
        self.root = drafts_dir.expanduser().resolve()

    def path_for(self, session_id: str) -> Path:
        """Doğrulanmış taslak dizini yolu (oluşturmaz)."""
        if not SESSION_ID_RE.fullmatch(session_id):
            raise DraftPathError("geçersiz oturum kimliği")
        path = self.root / session_id
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise DraftPathError("taslak dizini drafts_dir dışına çıkıyor")
        return path

    def ensure(self, session_id: str) -> Path:
        """Taslak dizinini (yoksa) 0700 açar; yolunu döner."""
        path = self.path_for(session_id)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.mkdir(exist_ok=True, mode=0o700)
        for d in (self.root, path):  # var olan dizinler de 0700'e sıkılaştırılır
            with contextlib.suppress(OSError):
                os.chmod(d, 0o700)
        return path

    def write_spec(self, session_id: str, text: str) -> Path:
        return self._write(session_id, SPEC_NAME, text)

    def write_ledger(self, session_id: str, json_text: str) -> Path:
        return self._write(session_id, LEDGER_NAME, json_text)

    def _write(self, session_id: str, name: str, text: str) -> Path:
        d = self.ensure(session_id)
        fd, tmp = tempfile.mkstemp(prefix=f".{name}.", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, d / name)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        return d / name

    def remove(self, session_id: str) -> list[str]:
        """Bilinen dosyaları ve boş dizini siler. Beklenmeyen dosyalar varsa dizine dokunmaz ve
        adlarını döner (çağıran uyarır); dizin yoksa boş liste."""
        path = self.path_for(session_id)
        if not path.is_dir():
            return []
        for name in KNOWN_FILES:
            with contextlib.suppress(FileNotFoundError):
                (path / name).unlink()
        for p in path.iterdir():  # yarım kalmış atomik yazım artıkları (.spec.md.xxxx)
            if p.is_file() and not p.is_symlink() and p.name.startswith(TMP_PREFIXES):
                with contextlib.suppress(OSError):
                    p.unlink()
        leftovers = sorted(p.name for p in path.iterdir())
        if leftovers:
            logger.warning("taslak dizininde beklenmeyen dosyalar var, silinmedi: %s", leftovers)
            return leftovers
        path.rmdir()
        return []
