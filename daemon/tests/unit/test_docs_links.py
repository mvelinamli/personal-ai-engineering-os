"""README*/CONTRIBUTING*: göreli markdown bağlantılarının hedefleri var."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCS = sorted([*ROOT.glob("README*.md"), *ROOT.glob("CONTRIBUTING*.md")])
_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)


def test_docs_found() -> None:
    names = {p.name for p in DOCS}
    assert {"README.md", "README.tr.md", "CONTRIBUTING.md", "CONTRIBUTING.tr.md"} <= names


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_relative_links_resolve(doc: Path) -> None:
    text = _FENCE_RE.sub("", doc.read_text(encoding="utf-8"))
    missing: list[str] = []
    for target in _LINK_RE.findall(text):
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
            continue  # http(s)://, mailto: ve sayfa içi bağlantılar
        path = target.split("#", 1)[0]
        if path and not (doc.parent / path).exists():
            missing.append(target)
    assert missing == []
