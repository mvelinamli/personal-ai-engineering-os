"""DESIGN bulut istemi kurucusu (ADR-008 D7): sistem istemi + defter + son 3 ham tur + yeni mesaj.

Saf ve deterministik modül (aynı girdi → aynı istem): I/O, saat, rastgelelik, asyncio yok.
Tüm geçmiş asla gönderilmez. Defter yoksa/bayatsa (K1) ya da ``ledger_mode="window"`` ise son
``fallback_window_turns`` tur gider. Karakter bütçesi aşılırsa ESKİ turlar önce kırpılır; defter
kırpılmaz.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from aios_daemon.contracts.config import SessionLimits
from aios_daemon.contracts.session import ChatTurn, DecisionLedger
from aios_daemon.session.ledger import render_ledger

ContextMode = Literal["ledger", "window"]
_ROLE_LABEL = {"user": "Kullanıcı", "assistant": "Asistan"}


@dataclass(frozen=True)
class DesignPrompt:
    system_prompt: str
    prompt: str
    mode: ContextMode
    turn_idxs: tuple[int, ...]  # istemde yer alan ham turlar (eskiden yeniye)
    truncated: bool  # bütçe nedeniyle tur düştü/kırpıldı

    @property
    def chars(self) -> int:
        return len(self.system_prompt) + len(self.prompt)


def _eligible(turns: Sequence[ChatTurn]) -> list[ChatTurn]:
    """Yalnız tamamlanmış kullanıcı/asistan turları (eleştiri, başarısız, yarım tur istemde yok)."""
    out = [t for t in turns if t.role in _ROLE_LABEL and t.status == "complete"]
    return sorted(out, key=lambda t: t.idx)


def _render_turn(t: ChatTurn) -> str:
    return f"[{_ROLE_LABEL[t.role]}]\n{t.content}"


def build_design_prompt(
    *,
    system_prompt: str,
    ledger: DecisionLedger | None,
    turns: Sequence[ChatTurn],
    new_message: str,
    limits: SessionLimits,
    ledger_stale: bool = False,
) -> DesignPrompt:
    """``turns`` = yeni kullanıcı mesajından ÖNCEKİ geçmiş (yeni mesaj ayrıca ``new_message``).

    Defter modu: defter + son ``raw_tail_turns`` tur; defter henüz kapsamadığı tur varsa (sıkıştırma
    sürüyor, D8 eşzamanlılık) kuyruk bunları da içerir, ``fallback_window_turns``'ı aşmaz.
    Pencere modu: defter None, ``ledger_stale`` ya da ``ledger_mode == "window"``."""
    hist = _eligible(turns)
    use_ledger = ledger is not None and not ledger_stale and limits.ledger_mode == "llm"
    if use_ledger and ledger is not None:
        uncovered = sum(1 for t in hist if t.idx > ledger.based_on_turn_idx)
        n = min(max(limits.raw_tail_turns, uncovered), limits.fallback_window_turns)
        head = render_ledger(ledger)
        mode: ContextMode = "ledger"
    else:
        n = limits.fallback_window_turns
        head = ""
        mode = "window"
    tail = hist[-n:] if n > 0 else []

    tail_budget_tail = f"[Kullanıcı — yeni mesaj]\n{new_message}"
    fixed = len(system_prompt) + len(head) + len(tail_budget_tail) + 8
    budget = max(limits.design_prompt_chars - fixed, 0)
    kept: list[ChatTurn] = []
    used = 0
    truncated = False
    for t in reversed(tail):  # en yeni önce; sığmayan eski turlar düşer
        r = len(_render_turn(t)) + 2
        if used + r > budget:
            truncated = True
            break
        kept.append(t)
        used += r
    kept.reverse()

    sections: list[str] = []
    if head:
        sections.append(head)
    if kept:
        sections.append("## Son turlar\n\n" + "\n\n".join(_render_turn(t) for t in kept))
    sections.append(tail_budget_tail)
    return DesignPrompt(
        system_prompt=system_prompt,
        prompt="\n\n".join(sections),
        mode=mode,
        turn_idxs=tuple(t.idx for t in kept),
        truncated=truncated,
    )
