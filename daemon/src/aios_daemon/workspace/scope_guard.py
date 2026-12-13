"""Kapsam koruması ve çakışmasız paralellik (Invariant 4). Saf fonksiyonlar."""

import re
from collections.abc import Iterable, Sequence

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.workspace.globs import matches_any, normalize_pattern, path_matches

_WILDCARD = re.compile(r"[*?\[]")


def find_violations(
    changed_paths: Iterable[str], allowed_paths: Sequence[str], protected_paths: Sequence[str]
) -> list[str]:
    """allowed_paths dışında kalan veya protected_paths ile eşleşen değişmiş dosyalar."""
    return sorted(
        {
            p
            for p in changed_paths
            if matches_any(p, protected_paths, case_insensitive=True)
            or not matches_any(p, allowed_paths)
        }
    )


def _literal_prefix(pattern: str) -> str:
    m = _WILDCARD.search(pattern)
    return pattern if m is None else pattern[: m.start()]


def patterns_overlap(a: str, b: str) -> bool:
    """İki glob aynı dosyayı kapsayabilir mi? Belirsizlikte True (güvenli taraf: sıralı koşu)."""
    # Büyük/küçük harf duyarsız (macOS APFS): şüpheli çakışma sıraya dizilir. Geçersiz desen
    # (normalize edilemeyen) → True (güvenli taraf); plan doğrulaması zaten reddeder.
    try:
        a, b = normalize_pattern(a).casefold(), normalize_pattern(b).casefold()
    except ValueError:
        return True
    a_lit, b_lit = _WILDCARD.search(a) is None, _WILDCARD.search(b) is None
    if a_lit and b_lit:
        return a == b
    if a_lit:
        return path_matches(a, b)
    if b_lit:
        return path_matches(b, a)
    pa, pb = _literal_prefix(a), _literal_prefix(b)
    return pa.startswith(pb) or pb.startswith(pa)


def _reaches(deps: dict[str, set[str]], src: str, dst: str) -> bool:
    stack, seen = [src], set[str]()
    while stack:
        cur = stack.pop()
        if cur == dst:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(deps.get(cur, ()))
    return False


def _overlaps(a: TaskContract, b: TaskContract) -> bool:
    return any(patterns_overlap(x, y) for x in a.allowed_paths for y in b.allowed_paths)


def overlapping_pairs(contracts: Sequence[TaskContract]) -> list[tuple[str, str]]:
    """Paralel koşabilecek (aralarında bağımlılık yolu olmayan) ama yazma alanı çakışan görevler."""
    deps = {c.task_id: set(c.depends_on) for c in contracts}
    pairs: list[tuple[str, str]] = []
    for i, a in enumerate(contracts):
        for b in contracts[i + 1 :]:
            independent = not _reaches(deps, a.task_id, b.task_id) and not _reaches(
                deps, b.task_id, a.task_id
            )
            if independent and _overlaps(a, b):
                pairs.append((a.task_id, b.task_id))
    return pairs


def enforce_disjoint(contracts: Sequence[TaskContract]) -> list[TaskContract]:
    """Çakışan bağımsız görevleri plan sırasına göre sıralı bağımlılığa çevirir (döngü üretmez)."""
    deps = {c.task_id: set(c.depends_on) for c in contracts}
    for i, a in enumerate(contracts):
        for b in contracts[i + 1 :]:
            if (
                _overlaps(a, b)
                and not _reaches(deps, a.task_id, b.task_id)
                and not _reaches(deps, b.task_id, a.task_id)
            ):
                deps[b.task_id].add(a.task_id)
    return [
        c.model_copy(
            update={"depends_on": [*c.depends_on, *sorted(deps[c.task_id] - set(c.depends_on))]}
        )
        for c in contracts
    ]
