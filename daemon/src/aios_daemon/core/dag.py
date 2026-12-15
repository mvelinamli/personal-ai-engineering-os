"""Saf DAG modülü (ADR-005 D7, D8, D11).

Plan doğrulaması (`task_id` deseni, bağımlılıklar, döngü), kararlı topolojik sıra, görünür otomatik
kenarlar ve durumlardan bir sonraki zamanlama adımını türeten `schedule`. I/O, saat, rastgelelik ve
asyncio yoktur; yalnız `contracts/` ile saf `workspace/scope_guard` / `workspace/globs` kullanılır.
Aynı girdi her zaman aynı çıktıyı verir (sıralar plan sırasına ya da `sorted`'a bağlıdır).
"""

import re
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field
from types import MappingProxyType

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.run import DependencyEdge, TaskState
from aios_daemon.workspace.globs import normalize_pattern
from aios_daemon.workspace.scope_guard import enforce_disjoint, patterns_overlap

# `_` öneki daemon'un kendi worktree'lerine ayrılmıştır (`_baseline`, `_staging`).
# `workspace/worktree.RESERVED_TASK_PREFIX` ile aynıdır (saf modül oraya bağlanamaz; test eşitler).
RESERVED_TASK_PREFIX = "_"
# task_id worktree yolu ve dal adı olur: yol ayırıcı, boşluk, ön ek tire/nokta desenle yasak;
# desenin geçirdiği ama `git check-ref-format`'ın reddettiği biçimler (`..` içeren, `.` ya da
# `.lock` ile biten) `_ref_unsafe` ile ayrıca reddedilir.
TASK_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _ref_unsafe(tid: str) -> bool:
    return ".." in tid or tid.endswith(".") or tid.endswith(".lock")


# M1 (D11): bu durumlardaki görev slot tutmaz.
_NON_HOLDING = frozenset(
    {
        TaskState.APPROVED,
        TaskState.SKIPPED,
        TaskState.ESCALATED,
        TaskState.BLOCKED_UPSTREAM,
        TaskState.INTERRUPTED,
    }
)
# Bu durumlar görevin henüz başlatılmadığını gösterebilir (başlatıldığı `started` ile bildirilir).
_NOT_YET_STARTED = frozenset({TaskState.PENDING, TaskState.BLOCKED_UPSTREAM})


class PlanError(ValueError):
    """Planlayıcı çıktısı yürütülemez (boş plan, geçersiz/yinelenen kimlik, bilinmeyen/döngüsel
    bağımlılık, geçersiz `allowed_paths`)."""


# --- doğrulama ---------------------------------------------------------------------------------


def validate_task_ids(tasks: Sequence[TaskContract]) -> None:
    """Kimlikler: ayrılmış önek yok, desene uyar, git dal adı olarak geçerlidir, tekildir
    (büyük/küçük harf duyarsız: `W1`/`w1` duyarsız dosya sisteminde aynı worktree dizinidir);
    bağımlılıklar bilinir ve kendine değil.

    Kontrol sırası (ilk ihlal raporlanır): ayrılmış önek → desen → dal adı → yineleme → bağımlılık.
    """
    ids = [t.task_id for t in tasks]
    if reserved := sorted({i for i in ids if i.startswith(RESERVED_TASK_PREFIX)}):
        raise PlanError(f"reserved task_id ('{RESERVED_TASK_PREFIX}' prefix): {reserved}")
    if bad := sorted({i for i in ids if TASK_ID_PATTERN.fullmatch(i) is None}):
        raise PlanError(f"invalid task_id (pattern {TASK_ID_PATTERN.pattern}): {bad!r}")
    if bad := sorted({i for i in ids if _ref_unsafe(i)}):
        raise PlanError(
            f"invalid task_id (must not contain '..' or end with '.' or '.lock'): {bad!r}"
        )
    folded = [i.casefold() for i in ids]
    if dupes := sorted({i for i in ids if folded.count(i.casefold()) > 1}):
        raise PlanError(f"duplicate task_id (case-insensitive): {dupes}")
    known = set(ids)
    for t in tasks:
        invalid = set(t.depends_on) - known
        if t.task_id in t.depends_on:
            invalid.add(t.task_id)
        if invalid:
            raise PlanError(f"{t.task_id}: invalid dependency {sorted(invalid)}")


def validate_plan(tasks: Sequence[TaskContract]) -> None:
    """Planın yapısal doğrulaması (orkestratörün `_validate_plan`'ındaki saf kısım): boş plan,
    kimlikler ve bağımlılıklar, döngü, `allowed_paths` desenleri. Profil seçimi burada değildir."""
    if not tasks:
        raise PlanError("plan is empty")
    validate_task_ids(tasks)
    topo_order(tasks)  # döngü varsa PlanError
    for t in tasks:  # mutlak / kökten kaçan / boş desenler kapsamı delebilir
        for pat in t.allowed_paths:
            try:
                normalize_pattern(pat)
            except ValueError as e:
                raise PlanError(f"{t.task_id}: invalid allowed_paths: {e}") from e


# --- topolojik sıra ----------------------------------------------------------------------------


def _cycle_members(remaining: Sequence[TaskContract]) -> list[str]:
    """Kahn sonrası kalanlardan yalnız döngü üzerindekiler: döngünün aşağısında kalan (kendisine
    kalanlardan kimse bağımlı olmayan) düğümler tekrar tekrar budanır. Plan sırası korunur."""
    alive = {t.task_id: set(t.depends_on) for t in remaining}
    changed = True
    while changed:
        changed = False
        needed = set[str]().union(*alive.values())
        for tid in [i for i in alive if i not in needed]:
            del alive[tid]
            changed = True
    return [t.task_id for t in remaining if t.task_id in alive]


def topo_order(tasks: Sequence[TaskContract]) -> list[TaskContract]:
    """Plan sırasını koruyan kararlı Kahn sırası (her turda hazır olanlar plan sırasıyla).

    Döngüde döngü üzerindeki düğümleri listeleyen `PlanError`; bilinmeyen bağımlılık da
    `PlanError`'dır (önce `validate_task_ids` çağrılması beklenir).
    """
    known = {t.task_id for t in tasks}
    for t in tasks:
        if missing := set(t.depends_on) - known:
            raise PlanError(f"{t.task_id}: invalid dependency {sorted(missing)}")
    done: set[str] = set()
    out: list[TaskContract] = []
    remaining = list(tasks)
    while remaining:
        ready = [t for t in remaining if set(t.depends_on) <= done]
        if not ready:
            raise PlanError("dependency cycle: " + ", ".join(_cycle_members(remaining)))
        out.extend(ready)
        done.update(t.task_id for t in ready)
        remaining = [t for t in remaining if t.task_id not in done]
    return out


# --- otomatik kenarlar (Invariant 4) -----------------------------------------------------------


def _overlapping_patterns(a: TaskContract, b: TaskContract) -> list[str]:
    out: list[str] = []
    for x in a.allowed_paths:
        for y in b.allowed_paths:
            if patterns_overlap(x, y):
                out.extend(p for p in (x, y) if p not in out)
    return out


def with_auto_edges(
    tasks: Sequence[TaskContract],
) -> tuple[list[TaskContract], list[DependencyEdge]]:
    """`scope_guard.enforce_disjoint`'i sarar: yazma alanı kesişen bağımsız görevler plan sırasıyla
    sıralanır. Kenarlı görevleri ve eklenen kenarları (`from_task` önce koşar; `patterns` kesişen
    kalıplar) döner. Döngü üretmez; zaten ulaşılabilir çifte kenar eklemez (enforce_disjoint).

    Sıralar: dönen görevler girdiyle aynı (plan) sırada; kenarlar önce `to_task`'ın plan sırasına,
    aynı `to_task` için `enforce_disjoint`'in `depends_on`'a ekleme sırasına göre dizilir."""
    by_id = {t.task_id: t for t in tasks}
    out = enforce_disjoint(tasks)
    edges: list[DependencyEdge] = []
    for before, after in zip(tasks, out, strict=True):
        for dep in after.depends_on[len(before.depends_on) :]:
            edges.append(
                DependencyEdge(
                    from_task=dep,
                    to_task=after.task_id,
                    patterns=_overlapping_patterns(by_id[dep], before),
                )
            )
    return out, edges


# --- grafik ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TaskGraph:
    """Doğrulanmış plan grafiği. `order` kararlı topolojik sıradır; `deps` doğrudan atalar.
    `from_tasks` ile kurulan grafiğin eşlemeleri salt okunurdur (`MappingProxyType`)."""

    order: tuple[str, ...]
    deps: Mapping[str, frozenset[str]]
    children: Mapping[str, frozenset[str]]

    @classmethod
    def from_tasks(cls, tasks: Sequence[TaskContract]) -> "TaskGraph":
        """Topolojik sırayı hesaplar (döngü/bilinmeyen bağımlılıkta `PlanError`)."""
        order = tuple(t.task_id for t in topo_order(tasks))
        deps = {t.task_id: frozenset(t.depends_on) for t in tasks}
        children: dict[str, set[str]] = {tid: set() for tid in order}
        for tid, ds in deps.items():
            for d in ds:
                children[d].add(tid)
        return cls(
            order,
            MappingProxyType(deps),
            MappingProxyType({k: frozenset(v) for k, v in children.items()}),
        )

    def ancestors(self, tid: str) -> frozenset[str]:
        """Doğrudan ve dolaylı atalar (kendisi hariç)."""
        return _closure(self.deps, tid)


def _closure(edges: Mapping[str, frozenset[str]], start: str) -> frozenset[str]:
    seen: set[str] = set()
    stack = list(edges[start])
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(edges[cur])
    return frozenset(seen)


def downstream(graph: TaskGraph, tid: str) -> list[str]:
    """Doğrudan ve dolaylı alt görevler (kendisi hariç), topolojik sırada."""
    below = _closure(graph.children, tid)
    return [t for t in graph.order if t in below]


# --- zamanlayıcı -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """`schedule`'ın önerdiği adım. Uygulama sırası: `skip` → `block` → `unblock` → `start`.

    - `skip`: `PENDING`/`BLOCKED_UPSTREAM` → `SKIPPED` (bir atası `SKIPPED`).
    - `block`: görev → engelleyici kök atalar (`sorted`). `PENDING` → `BLOCKED_UPSTREAM` geçişi
      ya da zaten `BLOCKED_UPSTREAM` olan görevin `blocked_by` listesinin değişmesi (D8: durum
      değişmeden olay `from == to` ile yeniden yayınlanır).
    - `unblock`: `BLOCKED_UPSTREAM` → `PENDING` (engelleyici ata kalmadı ve kayıtlı `blocked_by`
      listesinin tümü `APPROVED`).
    - `start`: başlatılacak görevler, topolojik sırada (unblock edilenler dahil olabilir).
    """

    start: tuple[str, ...] = ()
    block: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    unblock: tuple[str, ...] = ()
    skip: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.start or self.block or self.unblock or self.skip)


def is_blocker(tid: str, states: Mapping[str, TaskState], retrying: Set[str]) -> bool:
    """D8: `ESCALATED` ya da `ESCALATED`'dan yeniden deneniyor ve henüz `APPROVED` değil.
    `SKIPPED` engelleyici değildir (alt görevler atlanır)."""
    state = states[tid]
    if state is TaskState.ESCALATED:
        return True
    return tid in retrying and state not in (TaskState.APPROVED, TaskState.SKIPPED)


def active_count(states: Mapping[str, TaskState], started: Set[str]) -> int:
    """M1 (D11): slot tutan görev sayısı. Slot `schedule().start` anında ayrılır (`started`'a
    eklenir; görev staging kilidini beklerken `PENDING` görünse de sayılır). `PENDING` /
    `BLOCKED_UPSTREAM` dışındaki her durum başlatılmış sayılır; `APPROVED`, `SKIPPED`,
    `ESCALATED`, `BLOCKED_UPSTREAM`, `INTERRUPTED` slot tutmaz (`STAGING` tutar). Yalnız
    `states`'teki kimlikler sayılır (`schedule` yalnız graf düğümlerini verir)."""
    return sum(
        1
        for tid, s in states.items()
        if (tid in started or s not in _NOT_YET_STARTED) and s not in _NON_HOLDING
    )


def schedule(
    graph: TaskGraph,
    states: Mapping[str, TaskState],
    max_parallel: int,
    *,
    started: Set[str] = frozenset(),
    retrying: Set[str] = frozenset(),
    blocked_by: Mapping[str, Sequence[str]] | None = None,
) -> Step:
    """Durumlardan bir sonraki adımı türetir (saf; aynı girdi → aynı adım).

    Girdiler:
    - `states`: her görevin güncel durumu (grafikteki tüm kimlikler).
    - `max_parallel`: koşu düzeyinde aktif görev sınırı (`ProjectConfig.max_parallel_tasks`, ≥1).
    - `started`: `start` ile döndürülüp çağıranın başlattığı görevler (durumu henüz `PENDING`
      olsa bile slot tutar ve yeniden önerilmez). `PENDING`/`BLOCKED_UPSTREAM` dışındaki durumlar
      zaten başlatılmış sayılır.
    - `retrying`: `RETRY_ESCALATED` / `SWITCH_PROFILE_RETRY` ile `ESCALATED`'dan yeniden denenen
      görevler. `APPROVED` olunca engelleyici sayılmaz; çağıran onları kümeden düşürebilir.
    - `blocked_by`: `BLOCKED_UPSTREAM` görevlerin kayıtlı listesi (`TaskRecord.blocked_by`);
      `block` yalnız değişen listeleri içersin diye kullanılır.

    Kurallar (D8): bir atası `SKIPPED` olan bekleyen görev atlanır (`block`'tan önceliklidir);
    bir atası engelleyiciyse (`is_blocker`) `BLOCKED_UPSTREAM` olur, `blocked_by` = atası
    engelleyici olmayan engelleyici atalar ("kök"), `sorted`; engelleyici kalmadığında ve kayıtlı
    `blocked_by` öğelerinin tümü `APPROVED` olduğunda `PENDING`'e döner (kayıtlı ata örneğin
    `INTERRUPTED` ise ya da çağıran `retrying`'i unuttuysa sahte açılma olmaz). Başlatma (D11,
    M1): doğrudan atalarının tümü `APPROVED` olan başlatılmamış `PENDING` görevler topolojik
    sırada, `max_parallel - active_count` kadar.
    """
    if max_parallel < 1:
        raise ValueError("max_parallel must be at least 1")
    if missing := set(graph.order) - set(states):
        raise ValueError(f"tasks with no state given: {sorted(missing)}")
    recorded = blocked_by or {}

    skip: list[str] = []
    block: dict[str, tuple[str, ...]] = {}
    unblock: list[str] = []
    for tid in graph.order:
        state = states[tid]
        waiting = state is TaskState.BLOCKED_UPSTREAM or (
            state is TaskState.PENDING and tid not in started
        )
        if not waiting:
            continue
        ancestors = graph.ancestors(tid)
        if any(states[a] is TaskState.SKIPPED for a in ancestors):
            skip.append(tid)
            continue
        blockers = {a for a in ancestors if is_blocker(a, states, retrying)}
        roots = tuple(
            sorted(b for b in blockers if not (graph.ancestors(b) & blockers)),
        )
        if roots:
            if state is TaskState.PENDING or tuple(recorded.get(tid, ())) != roots:
                block[tid] = roots
        elif state is TaskState.BLOCKED_UPSTREAM and all(
            states.get(b) is TaskState.APPROVED for b in recorded.get(tid, ())
        ):
            unblock.append(tid)

    free = max_parallel - active_count({t: states[t] for t in graph.order}, started)
    start: list[str] = []
    unblocked, skipped = set(unblock), set(skip)
    for tid in graph.order:
        if free <= 0:
            break
        candidate = tid in unblocked or (
            states[tid] is TaskState.PENDING
            and tid not in started
            and tid not in block
            and tid not in skipped
        )
        if candidate and all(states[d] is TaskState.APPROVED for d in graph.deps[tid]):
            start.append(tid)
            free -= 1
    return Step(start=tuple(start), block=block, unblock=tuple(unblock), skip=tuple(skip))
