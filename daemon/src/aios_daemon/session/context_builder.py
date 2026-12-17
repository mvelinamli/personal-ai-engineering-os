"""DESIGN bulut istemi kurucusu (ADR-008 D7): sistem istemi + defter + son 3 ham ÇİFT + yeni mesaj.

Saf ve deterministik modül (aynı girdi → aynı istem): I/O, saat, rastgelelik, asyncio yok.
Tüm geçmiş asla gönderilmez. Defter yoksa/bayatsa (K1) ya da ``ledger_mode="window"`` ise son
``fallback_window_turns`` ÇİFT (kullanıcı+asistan) gider. Kuyruk her zaman kullanıcı mesajıyla
başlar. Karakter bütçesi aşılırsa ESKİ turlar önce kırpılır; defter kırpılmaz. Sabit kısım
(sistem + defter + yeni mesaj) tek başına bütçeyi aşarsa ``over_budget`` işaretlenir.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from aios_daemon.contracts.config import SessionLimits
from aios_daemon.contracts.session import ChatTurn, DecisionLedger
from aios_daemon.session.ledger import DATA_NOTE, neutralize, render_ledger, tag_turn

ContextMode = Literal["ledger", "window"]
_ROLE_LABEL = {"user": "Kullanıcı", "assistant": "Asistan"}


@dataclass(frozen=True)
class DesignPrompt:
    system_prompt: str
    prompt: str
    mode: ContextMode
    turn_idxs: tuple[int, ...]  # istemde yer alan ham turlar (eskiden yeniye)
    truncated: bool  # bütçe nedeniyle tur düştü/kırpıldı
    over_budget: bool = False  # sabit kısım (sistem+defter+yeni mesaj) tek başına bütçeyi aşıyor
    # İstemde OLMAYAN ve defterin de kapsamadığı tamamlanmış kullanıcı turu sayısı (pencere ya da
    # bütçe nedeniyle düştü; sıkıştırma gecikti/başarısız). >0 → bu turlar model için kayıp.
    uncovered_dropped: int = 0

    @property
    def chars(self) -> int:
        return len(self.system_prompt) + len(self.prompt)


def _eligible(turns: Sequence[ChatTurn]) -> list[ChatTurn]:
    """Yalnız tamamlanmış kullanıcı/asistan turları (eleştiri, başarısız, yarım tur istemde yok)."""
    out = [t for t in turns if t.role in _ROLE_LABEL and t.status == "complete"]
    return sorted(out, key=lambda t: t.idx)


def _render_turn(t: ChatTurn) -> str:
    return tag_turn(t.idx, t.role, t.content)


def _tail_pairs(hist: Sequence[ChatTurn], pairs: int) -> list[ChatTurn]:
    """Son ``pairs`` KULLANICI mesajı ve her birinden sonra gelen asistan yanıtları; kullanıcıyla
    başlar (seçim mesaj sayısına değil kullanıcı mesajı sayısına göre)."""
    if pairs <= 0:
        return []
    user_pos = [i for i, t in enumerate(hist) if t.role == "user"]
    if not user_pos:
        return []
    return list(hist[user_pos[-pairs:][0] :])


def build_design_prompt(
    *,
    system_prompt: str,
    ledger: DecisionLedger | None,
    turns: Sequence[ChatTurn],
    new_message: str,
    limits: SessionLimits,
    ledger_stale: bool = False,
    window_pairs: int | None = None,
    extra_section: str = "",
) -> DesignPrompt:
    """``turns`` = yeni kullanıcı mesajından ÖNCEKİ geçmiş (yeni mesaj ayrıca ``new_message``).

    Defter modu: defter + son ``raw_tail_turns`` ÇİFT; defter henüz kapsamadığı kullanıcı turu varsa
    (sıkıştırma sürüyor, D8 eşzamanlılık) kuyruk bunları da içerir, ``fallback_window_turns`` çifti
    aşmaz. Pencere modu: defter None, ``ledger_stale`` ya da ``ledger_mode == "window"``.

    ``window_pairs`` (ADR-012 D3, chat): verilirse her iki modda kuyruk bu kadar ÇİFTTİR.
    ``extra_section`` (ör. depo bağlamı): defterden sonra eklenir, bütçeye SAYILMAZ (kendi sınırı
    çağıranda) ve kırpılmaz."""
    hist = _eligible(turns)
    use_ledger = ledger is not None and not ledger_stale and limits.ledger_mode == "llm"
    if use_ledger and ledger is not None:
        uncovered = sum(1 for t in hist if t.role == "user" and t.idx > ledger.based_on_turn_idx)
        n = min(max(limits.raw_tail_turns, uncovered), limits.fallback_window_turns)
        if window_pairs is not None:
            n = window_pairs
        head = render_ledger(ledger)
        mode: ContextMode = "ledger"
    else:
        n = limits.fallback_window_turns if window_pairs is None else window_pairs
        head = ""
        mode = "window"
    tail = _tail_pairs(hist, n)

    system = system_prompt if DATA_NOTE in system_prompt else f"{system_prompt}\n\n{DATA_NOTE}"
    new_section = f"<yeni_mesaj>\n{neutralize(new_message)}\n</yeni_mesaj>"

    def assemble(kept: Sequence[ChatTurn]) -> str:
        sections: list[str] = []
        if head:
            sections.append(head)
        if extra_section:
            sections.append(extra_section)
        if kept:
            sections.append("## Son turlar\n\n" + "\n\n".join(_render_turn(t) for t in kept))
        sections.append(new_section)
        return "\n\n".join(sections)

    budget = (
        limits.design_prompt_chars - len(system) + (len(extra_section) + 2 if extra_section else 0)
    )
    over_budget = len(assemble([])) > budget
    kept = list(tail)
    if not over_budget:
        # en eski çift önce düşer; kuyruk yine kullanıcıyla başlar
        while kept and len(assemble(kept)) > budget:
            kept.pop(0)
            while kept and kept[0].role != "user":
                kept.pop(0)
    else:
        kept = []
    kept_idx = {t.idx for t in kept}
    covered = ledger.based_on_turn_idx if use_ledger and ledger is not None else -1
    uncovered_dropped = sum(
        1 for t in hist if t.role == "user" and t.idx > covered and t.idx not in kept_idx
    )
    return DesignPrompt(
        system_prompt=system,
        prompt=assemble(kept),
        mode=mode,
        turn_idxs=tuple(t.idx for t in kept),
        truncated=len(kept) < len(tail) or over_budget,
        over_budget=over_budget,
        uncovered_dropped=uncovered_dropped,
    )
