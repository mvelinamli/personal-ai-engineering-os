"""K3 son halka: deterministik özet; gerekirse yerel LLM ile yeniden yazım. Asla raise etmez."""

import asyncio

from aios_daemon.contracts.config import Profile
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.core.failure_digest import TAIL_LINES, needs_llm_compression
from aios_daemon.core.gate_runner import GateOutcome
from aios_daemon.drivers.pool import ProviderPool

_LLM_TIMEOUT_SEC = 60
_PROMPT = (
    "Aşağıdaki derleme/test/lint hata çıktısını en fazla 12 satırda özetle. Dosya yollarını ve "
    "hata nedenlerini koru; yorum ekleme, yalnızca özeti yaz.\n\n{log}"
)


def _fallback(outcome: GateOutcome) -> FailureDigest:
    if outcome.digest is not None:
        return outcome.digest
    return FailureDigest(
        source="gate", fingerprint="none", summary="Kapılar geçti", compressor="deterministic"
    )


async def compress_failure(
    outcome: GateOutcome, *, pool: ProviderPool | None, profile: Profile
) -> FailureDigest:
    base = _fallback(outcome)
    if pool is None or outcome.digest is None or not needs_llm_compression(base):
        return base
    tail = "\n".join(outcome.failed_log.strip().splitlines()[-TAIL_LINES:])
    req = InvokeRequest(
        prompt=_PROMPT.format(log=tail),
        workdir=outcome.workdir,
        mode="text_only",
        timeout_sec=_LLM_TIMEOUT_SEC,
    )
    try:
        res = await asyncio.wait_for(pool.invoke(profile, req), timeout=_LLM_TIMEOUT_SEC + 5)
    except Exception:
        return base
    text = res.raw_output.strip()
    if res.error_kind != "none" or not text:
        return base
    return base.model_copy(update={"summary": text[:1500], "compressor": "local_llm"})
