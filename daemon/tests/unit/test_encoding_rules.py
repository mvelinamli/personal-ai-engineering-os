"""Örtük (yerel) kodlama koruması: PLW1514'ün görmediği metin-kipi G/Ç kalıpları (AST)."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN = [ROOT / "src", ROOT / "scripts", ROOT / "tests" / "fixtures"]
_SUBPROCESS = {"run", "Popen", "check_output", "check_call", "call"}


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _truthy(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and bool(node.value)


def _text_mode(call: ast.Call, mode_index: int = 1) -> bool:
    mode = call.args[mode_index] if len(call.args) > mode_index else _kw(call, "mode")
    if mode is None:
        return True
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return "b" not in mode.value
    return False  # dinamik kip: denetlenemez


def _violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        base = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
        has_enc = _kw(n, "encoding") is not None
        where = f"{path.relative_to(ROOT)}:{n.lineno}"
        if base == "subprocess" and name in _SUBPROCESS:
            text = _truthy(_kw(n, "text")) or _truthy(_kw(n, "universal_newlines"))
            if text and not has_enc:
                out.append(f"{where}: subprocess.{name}(text=True) encoding= olmadan")
        elif (
            (
                (base == "os" and name == "fdopen")
                or (name == "open" and isinstance(f, ast.Name))
                or (name == "open" and base == "io")
                or (name == "open" and isinstance(f, ast.Attribute) and base == "")  # Path.open
            )
            and _text_mode(n, 0 if base == "" and isinstance(f, ast.Attribute) else 1)
            and not has_enc
        ):
            out.append(f"{where}: {name}() metin kipinde encoding= olmadan")
    return out


def test_no_implicit_locale_text_io() -> None:
    hits: list[str] = []
    for root in SCAN:
        for p in sorted(root.rglob("*.py")):
            hits += _violations(p)
    assert not hits, "\n".join(hits)
