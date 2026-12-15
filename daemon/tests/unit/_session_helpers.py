"""S2 testleri için ortak yardımcılar (sohbet turu/defter üreticileri)."""

from datetime import UTC, datetime

from aios_daemon.contracts.session import ChatTurn, DecisionLedger, TurnRole

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def turn(idx: int, role: TurnRole, content: str = "", status: str = "complete") -> ChatTurn:
    return ChatTurn.model_validate(
        {
            "turn_id": f"t{idx}",
            "session_id": "0123456789ab",
            "idx": idx,
            "role": role,
            "content": content or f"{role}-{idx}",
            "status": status,
            "created_at": NOW,
        }
    )


def convo(n_user: int) -> list[ChatTurn]:
    """n_user kullanıcı turu + her birine asistan yanıtı (idx 0..2n-1)."""
    out: list[ChatTurn] = []
    for i in range(n_user):
        out.append(turn(2 * i, "user", f"soru {i}"))
        out.append(turn(2 * i + 1, "assistant", f"cevap {i}"))
    return out


def ledger(
    decided: list[str] | None = None,
    *,
    revision: int = 1,
    based_on: int = -1,
    rejected: list[str] | None = None,
    revised: list[str] | None = None,
    spec: str = "",
) -> DecisionLedger:
    return DecisionLedger(
        revision=revision,
        updated_at=NOW,
        based_on_turn_idx=based_on,
        decided_items=decided or [],
        rejected_ideas=rejected or [],
        revised_decisions=revised or [],
        active_spec_markdown=spec,
    )
