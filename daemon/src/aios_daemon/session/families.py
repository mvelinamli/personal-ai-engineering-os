"""Sağlayıcı/model → model ailesi eşlemesi ve çapraz aile seçimi (ADR-008 D9, saf kısım).

Saf modül: yalnız ``contracts/``; I/O, saat, rastgelelik yok. Havuzun ``family_of`` bilgisi
varsa o esastır; bu modül ad tabanlı yedek eşleme ve "farklı aile seç" mantığını verir.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from aios_daemon.contracts.config import ModelRef
from aios_daemon.contracts.drivers import ModelFamily

_DRIVER_FAMILY: dict[str, ModelFamily] = {
    "claude_cli": "anthropic",
    "google_cli": "google",
    "antigravity_cli": "google",
    "codex_cli": "openai",
    "local_http": "local",
}
# Önek sırası önemlidir (ilk eşleşen kazanır).
_MODEL_PREFIX_FAMILY: tuple[tuple[str, ModelFamily], ...] = (
    ("claude", "anthropic"),
    ("opus", "anthropic"),
    ("sonnet", "anthropic"),
    ("haiku", "anthropic"),
    ("gemini", "google"),
    ("gpt", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("codex", "openai"),
)


def family_for(provider: str, model: str = "") -> ModelFamily | None:
    """Ad tabanlı yedek eşleme: önce sürücü/sağlayıcı adı, sonra model öneki; bilinmiyorsa None."""
    p = provider.casefold()
    for key, fam in _DRIVER_FAMILY.items():
        if p == key or p.startswith(key.split("_", maxsplit=1)[0]):
            return fam
    m = model.casefold()
    for prefix, fam in _MODEL_PREFIX_FAMILY:
        if m.startswith(prefix):
            return fam
    return None


FamilyResolver = Callable[[str], ModelFamily | None]


@dataclass(frozen=True)
class FamilyCandidate:
    provider: str
    model: str
    family: ModelFamily


def resolve_candidates(
    refs: Iterable[ModelRef], resolver: FamilyResolver | None = None
) -> list[FamilyCandidate]:
    """Zincir adaylarını ailesiyle eşler (``resolver`` = ``pool.family_of``; yoksa/None → ad
    tabanlı). Ailesi bilinmeyen aday atlanır (güvenli yön: aile doğrulanamayan eleştirmen olmaz)."""
    out: list[FamilyCandidate] = []
    for r in refs:
        fam = resolver(r.provider) if resolver is not None else None
        fam = fam or family_for(r.provider, r.model)
        if fam is not None:
            out.append(FamilyCandidate(r.provider, r.model, fam))
    return out


def exclude_families_for(active: ModelFamily | None) -> frozenset[ModelFamily]:
    """``ProviderPool.invoke(exclude_families=...)`` değeri: aktif aile dışlanır."""
    return frozenset({active}) if active is not None else frozenset()


def available_families(candidates: Iterable[FamilyCandidate]) -> frozenset[ModelFamily]:
    return frozenset(c.family for c in candidates)


def pick_cross_family(
    active: ModelFamily | None, candidates: Sequence[FamilyCandidate]
) -> FamilyCandidate | None:
    """Aktif aileden FARKLI ilk aday (zincir sırası korunur); yoksa ``None`` → 409
    ``no_cross_family`` (aynı aileye düşmek yok). Aktif aile bilinmiyorsa de ``None``:
    çapraz olduğu doğrulanamaz."""
    if active is None:
        return None
    for c in candidates:
        if c.family != active:
            return c
    return None


def has_cross_family(active: ModelFamily | None, candidates: Sequence[FamilyCandidate]) -> bool:
    return pick_cross_family(active, candidates) is not None


def family_changed(old: ModelFamily | None, new: ModelFamily | None) -> bool:
    """Model değişiminde sıkıştırma tetiği (D8): ikisi de biliniyorsa ve farklıysa."""
    return old is not None and new is not None and old != new
