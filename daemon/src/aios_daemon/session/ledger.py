"""Karar Defteri saf mantığı (ADR-008 D7, D8): tetik, silme koruması, geri alma, metin biçimi.

Saf modül: yalnız ``contracts/`` ve izinli stdlib; I/O, saat, rastgelelik, asyncio yok. Saat
``SessionTime`` olarak dışarıdan gelir.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from aios_daemon.contracts.config import SessionLimits
from aios_daemon.contracts.session import ChatTurn, DecisionLedger, SessionTime

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_JACCARD_MIN = 0.5
_CONTAIN_MIN = 0.8


def empty_ledger(now: SessionTime) -> DecisionLedger:
    """Hiç sıkıştırma yapılmamış oturumun başlangıç defteri (revizyon 0)."""
    return DecisionLedger(updated_at=now)


def normalize(text: str) -> frozenset[str]:
    """Karşılaştırma için kelime kümesi (casefold, noktalama yok)."""
    return frozenset(_WORD_RE.findall(text.casefold()))


def similar(a: str, b: str) -> bool:
    """Normalize benzerlik: Jaccard >= 0.5 ya da küçük kümenin >= %80'i büyükte (saf, simetrik)."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return not na and not nb
    inter = len(na & nb)
    if inter == 0:
        return False
    if inter / len(na | nb) >= _JACCARD_MIN:
        return True
    return inter / min(len(na), len(nb)) >= _CONTAIN_MIN


def dropped_decisions(prev: DecisionLedger | None, new: DecisionLedger) -> list[str]:
    """Önceki ``decided_items``'tan yeni defterde ne ``decided_items`` ne ``rejected_ideas``'da
    karşılığı kalmayan öğeler (D8 madde 3)."""
    if prev is None:
        return []
    kept = [*new.decided_items, *new.rejected_ideas]
    return [d for d in prev.decided_items if not any(similar(d, k) for k in kept)]


@dataclass(frozen=True)
class LedgerCheck:
    accepted: bool
    dropped: tuple[str, ...] = ()
    reason: str = ""


def check_ledger_update(
    prev: DecisionLedger | None, new: DecisionLedger, max_dropped: int
) -> LedgerCheck:
    """Silme koruması. Düşen öğe sayısı ``max_dropped`` + ``new.revised_decisions`` (gerekçeli
    düşüş payı) sayısını aşarsa güncelleme reddedilir."""
    dropped = dropped_decisions(prev, new)
    allowed = max_dropped + len(new.revised_decisions)
    if len(dropped) > allowed:
        return LedgerCheck(
            accepted=False,
            dropped=tuple(dropped),
            reason=f"{len(dropped)} karar sessizce düştü (izin: {allowed})",
        )
    return LedgerCheck(accepted=True, dropped=tuple(dropped))


def next_revision(
    prev: DecisionLedger | None, new: DecisionLedger, *, based_on_turn_idx: int, now: SessionTime
) -> DecisionLedger:
    """Doğrulanmış yeni defteri revizyon + temel tur + zaman ile mühürler."""
    rev = (prev.revision if prev is not None else 0) + 1
    return new.model_copy(
        update={"revision": rev, "based_on_turn_idx": based_on_turn_idx, "updated_at": now}
    )


def revert_to(current: DecisionLedger, target: DecisionLedger, now: SessionTime) -> DecisionLedger:
    """Eski revizyonun içeriğiyle YENİ bir revizyon üretir (geri alma geçmişi silmez; depo
    revizyonun artmasını ister). ``based_on_turn_idx`` hedefinki kalır: sonraki turlar yeniden
    sıkıştırmaya girer."""
    return target.model_copy(update={"revision": current.revision + 1, "updated_at": now})


def user_turn_count(turns: Sequence[ChatTurn]) -> int:
    return sum(1 for t in turns if t.role == "user" and t.status == "complete")


def should_compress(
    turns: Sequence[ChatTurn],
    ledger: DecisionLedger | None,
    limits: SessionLimits,
    *,
    family_changed: bool = False,
) -> bool:
    """D8 tetik: ``ledger_mode == "llm"`` iken (a) aile değişti ve defterin kapsamadığı tur var,
    ya da (b) defterin kapsamadığı tamamlanmış kullanıcı turu sayısı ``ledger_every_n_turns``'e
    ulaştı. Saf; çağıran tur TAMAMLANDIKTAN sonra sorar."""
    if limits.ledger_mode != "llm":
        return False
    base = ledger.based_on_turn_idx if ledger is not None else -1
    fresh = [t for t in turns if t.idx > base and t.status == "complete"]
    if not fresh:
        return False
    if family_changed:
        return True
    return sum(1 for t in fresh if t.role == "user") >= limits.ledger_every_n_turns


def _bullets(items: Sequence[str]) -> str:
    return "\n".join(f"- {x}" for x in items) if items else "- (yok)"


def render_ledger(ledger: DecisionLedger) -> str:
    """Defter → istem metni (deterministik)."""
    parts = [
        f"## Karar Defteri (revizyon {ledger.revision})",
        "### Kararlar\n" + _bullets(ledger.decided_items),
        "### Reddedilenler\n" + _bullets(ledger.rejected_ideas),
        "### Açık sorular\n" + _bullets(ledger.open_questions),
    ]
    if ledger.revised_decisions:
        parts.append("### Gerekçeli değişiklikler\n" + _bullets(ledger.revised_decisions))
    if ledger.active_spec_markdown:
        parts.append("### Aktif spec\n" + ledger.active_spec_markdown)
    return "\n\n".join(parts)


@dataclass(frozen=True)
class RevisionDiff:
    added: list[str] = field(default_factory=list[str])
    removed: list[str] = field(default_factory=list[str])


def decisions_diff(old: DecisionLedger, new: DecisionLedger) -> RevisionDiff:
    """UI "önceki revizyon" farkı: yalnız ``decided_items`` (saf, sıralı)."""
    return RevisionDiff(
        added=[x for x in new.decided_items if not any(similar(x, o) for o in old.decided_items)],
        removed=[x for x in old.decided_items if not any(similar(x, n) for n in new.decided_items)],
    )
