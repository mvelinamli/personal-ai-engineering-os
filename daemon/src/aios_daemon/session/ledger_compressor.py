"""Karar Defteri sıkıştırıcısı (ADR-008 D8): ``ledger_compressor`` profili üzerinden, ``text_only``.

IO modülü (``ProviderPool.invoke``). Depoya yazmaz, olay yayınlamaz: sonucu ``CompressOutcome``
olarak döner; servis (S5) kaydeder (``save_ledger``), ``session_calls`` yazar, ``limit_warning``
yayınlar. Bozulma korumaları: hata/kota → ``degraded`` (pencereye düş, oturum kesilmez); geçersiz
çıktı eski defteri ezmez; karar-silme koruması (``ledger.check_ledger_update``).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from aios_daemon.contracts.config import Profile, SessionLimits
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.session import ChatTurn, DecisionLedger, SessionTime
from aios_daemon.drivers.base import apply_schema_check, extract_json
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.session.ledger import (
    DATA_NOTE,
    check_ledger_update,
    empty_ledger,
    neutralize,
    next_revision,
    tag_turn,
)

CompressStatus = Literal["updated", "rejected", "invalid", "failed", "skipped"]

# Girdi üst sınırı (D8 "üst sınırlı"): biriken ham turlar toplamı ve tek tur kırpması.
MAX_INPUT_TURN_CHARS = 4_000
MAX_INPUT_TOTAL_CHARS = 24_000

LEDGER_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "decided_items": {"type": "array", "items": {"type": "string"}},
        "rejected_ideas": {"type": "array", "items": {"type": "string"}},
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "revised_decisions": {"type": "array", "items": {"type": "string"}},
        "active_spec_markdown": {"type": "string"},
    },
    "required": ["decided_items", "rejected_ideas", "open_questions", "active_spec_markdown"],
}

SYSTEM_PROMPT = (
    "Sen bir tasarım oturumunun Karar Defteri sıkıştırıcısısın. Mevcut defteri ve yeni "
    "konuşma turlarını birleştirip GÜNCEL defteri yalnız JSON nesnesi olarak döndür. Kurallar: "
    "verilen kararları, yeni turlar açıkça değiştirmedikçe asla silme; bir kararı bilerek "
    "değiştirir/düşürürsen gerekçesini 'revised_decisions'a yaz; reddedilen fikirleri "
    "'rejected_ideas'ta tut; yanıtlanmış soruları 'open_questions'tan çıkar; uydurma yapma; "
    "'active_spec_markdown' güncel spec taslağıdır. Kısa, madde başına tek cümle. " + DATA_NOTE
)


@dataclass(frozen=True)
class CompressOutcome:
    status: CompressStatus
    ledger: DecisionLedger | None = None  # yalnız "updated"
    result: InvokeResult | None = None  # session_calls kaydı için (çağrı yapıldıysa)
    dropped: tuple[str, ...] = ()
    detail: str = ""

    @property
    def degraded(self) -> bool:
        """Hata/kota/devre: çağıran ``window_degrade`` + ``limit_warning`` ile pencereye düşer."""
        return self.status == "failed"


def select_turns(prev: DecisionLedger | None, turns: Sequence[ChatTurn]) -> list[ChatTurn]:
    """Defterin kapsamadığı tamamlanmış turlar; EN ESKİDEN başlayarak toplam sınıra sığdığı kadar
    (en az bir tur). Kalanlar sonraki sıkıştırmaya kalır; ``based_on`` = son dahil edilen idx."""
    base = prev.based_on_turn_idx if prev is not None else -1
    fresh = [
        t
        for t in sorted(turns, key=lambda t: t.idx)
        if t.idx > base and t.role in ("user", "assistant") and t.status == "complete"
    ]
    out: list[ChatTurn] = []
    total = 0
    for t in fresh:
        size = min(len(t.content), MAX_INPUT_TURN_CHARS)
        if total + size > MAX_INPUT_TOTAL_CHARS and out:
            break
        total += size
        out.append(t)
    return out


def build_compress_prompt(prev: DecisionLedger | None, turns: Sequence[ChatTurn]) -> str:
    """Girdi: mevcut defter (JSON) + defterin kapsamadığı ham turlar (üst sınırlı, eskiden yeniye),
    her tur ``<tur idx=.. rol=..>`` ayracıyla sarılı."""
    lines = [
        tag_turn(t.idx, t.role, t.content[:MAX_INPUT_TURN_CHARS]) for t in select_turns(prev, turns)
    ]
    cur = (
        json.dumps(
            prev.model_dump(
                mode="json",
                exclude={"revision", "updated_at", "based_on_turn_idx"},
            ),
            ensure_ascii=False,
        )
        if prev is not None
        else "{}"
    )
    return f"## Mevcut defter\n{neutralize(cur)}\n\n## Yeni turlar\n" + "\n\n".join(lines)


async def compress_ledger(
    pool: ProviderPool,
    profile: Profile,
    limits: SessionLimits,
    *,
    prev: DecisionLedger | None,
    turns: Sequence[ChatTurn],
    workdir: Path,
    now: SessionTime,
) -> CompressOutcome:
    """Tek sıkıştırma denemesi. ``workdir`` nötr dizin (proje değil)."""
    selected = select_turns(prev, turns)
    if limits.ledger_mode != "llm" or not selected:
        return CompressOutcome("skipped", detail="sıkıştırılacak yeni tur yok / ledger_mode=window")
    based_on = max(t.idx for t in selected)
    req = InvokeRequest(
        prompt=build_compress_prompt(prev, turns),
        system_prompt=SYSTEM_PROMPT,
        workdir=workdir,
        mode="text_only",
        output_schema=LEDGER_OUTPUT_SCHEMA,
        timeout_sec=limits.aux_timeout_sec,
    )
    res = await pool.invoke(profile, req)
    res = apply_schema_check(res, req)
    if res.error_kind == "schema_error":  # eksik/ayrıştırılamayan çıktı: eski defter korunur
        return CompressOutcome("invalid", result=res, detail=res.error_detail[:300])
    if not res.ok:
        # kota/devre/auth/timeout/crash...: pencereye düş, eski defter korunur (K1)
        return CompressOutcome(
            "failed", result=res, detail=f"{res.error_kind}: {res.error_detail}"[:300]
        )
    parsed = res.parsed_json or extract_json(res.raw_output)
    if parsed is None:
        return CompressOutcome("invalid", result=res, detail="JSON ayrıştırılamadı")
    try:
        new = DecisionLedger.clamped({**parsed, "updated_at": now})
    except (ValidationError, ValueError, TypeError) as e:
        return CompressOutcome("invalid", result=res, detail=f"şema: {str(e)[:200]}")
    check = check_ledger_update(prev, new, limits.ledger_max_dropped_decisions)
    if not check.accepted:
        return CompressOutcome("rejected", result=res, dropped=check.dropped, detail=check.reason)
    sealed = next_revision(prev or empty_ledger(now), new, based_on_turn_idx=based_on, now=now)
    return CompressOutcome("updated", ledger=sealed, result=res, dropped=check.dropped)
