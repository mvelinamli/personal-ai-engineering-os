"""Koruma: kaynakta yayınlanan her olay tipi OSEvent.event_type Literal'ında olmalı."""

import ast
from pathlib import Path
from typing import get_args

from aios_daemon.contracts.events import OSEvent

SRC = Path(__file__).resolve().parents[2] / "src" / "aios_daemon"
EMITTERS = {"_emit", "emit", "sink", "append_event", "on_event", "_on_event"}
# Havuz-içi olaylar OSEvent değildir; ajan köprüsü onları task.progress yapar.
POOL_INTERNAL_PREFIX = "pool."


def _strings(expr: ast.expr | None, names: dict[str, set[str]]) -> set[str]:
    """İfadenin alabileceği sabit string'ler: sabit, ternary'nin iki dalı, ada atanmış sabitler.

    Çözülemeyen ifadeler (parametre, öznitelik, çağrı sonucu) boş küme verir; bu statik tarama
    onları göremez, yalnızca değişkenin kaynakta atandığı sabitleri toplar.
    """
    if isinstance(expr, ast.Constant):
        return {expr.value} if isinstance(expr.value, str) else set()
    if isinstance(expr, ast.IfExp):
        return _strings(expr.body, names) | _strings(expr.orelse, names)
    if isinstance(expr, ast.Name):
        return names.get(expr.id, set())
    return set()


def _name_assignments(tree: ast.AST) -> dict[str, set[str]]:
    """Dosyadaki (modül düzeyi dahil, her kapsamdaki) `ad = <string ifadesi>` atamaları."""
    names: dict[str, set[str]] = {}
    for _ in range(2):  # ada ad atamalarını (a = b) çözmek için ikinci tur
        for node in ast.walk(tree):
            targets: list[ast.expr] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            for t in targets:
                if isinstance(t, ast.Name):
                    names.setdefault(t.id, set()).update(_strings(value, names))
    return names


def _emitted(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = _name_assignments(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        if name not in EMITTERS:
            continue
        exprs = [kw.value for kw in node.keywords if kw.arg == "event_type"] + list(node.args)
        for expr in exprs:
            got = _strings(expr, names)
            if got:
                found |= got
                break
    return found


def _pool_dict_types(path: Path) -> set[str]:
    """pool.py olay sözlüklerindeki `"type": ...` değerleri (OSEvent değil, dict olaylar)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = _name_assignments(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=True):
                if isinstance(k, ast.Constant) and k.value == "type":
                    found |= _strings(v, names)
    return found


def test_all_emitted_event_types_are_declared() -> None:
    allowed = set(get_args(OSEvent.model_fields["event_type"].annotation))
    files = [*(SRC / "core").rglob("*.py"), SRC / "drivers" / "pool.py"]
    emitted: set[str] = set()
    for f in files:
        emitted |= _emitted(f)
    emitted = {e for e in emitted if not e.startswith(POOL_INTERNAL_PREFIX)}
    assert "integration.skipped_empty" in emitted  # çıkarıcı gerçekten çalışıyor
    assert emitted - allowed == set()


def test_pool_dict_events_match_agents_bridge() -> None:
    """Havuz dict olayları Literal'a karşı değil, agents.py köprüsünün eşlediği kümeye karşı denir:
    `quota.circuit_opened` OSEvent olur, geri kalanı `pool.*` olup task.progress'e çevrilir."""
    pool_types = _pool_dict_types(SRC / "drivers" / "pool.py")
    assert "quota.circuit_opened" in pool_types and "pool.skipped" in pool_types
    bridged = {"quota.circuit_opened"}
    assert {
        t for t in pool_types if t not in bridged and not t.startswith(POOL_INTERNAL_PREFIX)
    } == set()
    assert "quota.circuit_opened" in set(get_args(OSEvent.model_fields["event_type"].annotation))
