"""K3 son halka: deterministik özet; gerekirse yerel LLM ile yeniden yazım. Asla raise etmez.

LLM çağrısı yapılırsa `role="compressor"` telemetri satırı da döner (ADR-007 D7, eksik 5)."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import NamedTuple

from aios_daemon.contracts.config import Profile
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.telemetry import ExecutionTelemetry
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


# (istek, sonuç, başlama anı) → `role="compressor"` telemetri satırı (çağıran koşu bağlamını bilir).
TelemetryFactory = Callable[[InvokeRequest, InvokeResult, datetime], ExecutionTelemetry]


class Compression(NamedTuple):
    """`compress_failure` sonucu: özet + LLM çağrısı yapıldıysa telemetri satırı (ADR-007 eksik 5).

    `telemetry` yalnız gerçekten LLM çağrısı denendiğinde ve `telemetry_factory` verildiğinde
    doludur; deterministik yolda (0 token) None."""

    digest: FailureDigest
    telemetry: ExecutionTelemetry | None = None


async def compress_failure(
    outcome: GateOutcome,
    *,
    pool: ProviderPool | None,
    profile: Profile,
    telemetry_factory: TelemetryFactory | None = None,
) -> Compression:
    base = _fallback(outcome)
    if pool is None or outcome.digest is None or not needs_llm_compression(base):
        return Compression(base)
    tail = "\n".join(outcome.failed_log.strip().splitlines()[-TAIL_LINES:])
    req = InvokeRequest(
        prompt=_PROMPT.format(log=tail),
        workdir=outcome.workdir,
        mode="text_only",
        timeout_sec=_LLM_TIMEOUT_SEC,
    )
    started = datetime.now(UTC)
    try:
        res = await asyncio.wait_for(pool.invoke(profile, req), timeout=_LLM_TIMEOUT_SEC + 5)
    except Exception as exc:
        # Hangi adayda düştüğü (hatta hiç çağrı yapılıp yapılmadığı) bilinmez: sağlayıcı/model boş
        # bırakılır, `lab/stats.py` satırı "bilinmiyor" dilimine koyar (ADR-007 D8). Zincirin ilk
        # adayına yazmak hiç çağrılmamış bir modelin R3 hata oranını yanlış şişirirdi.
        res = InvokeResult(
            provider="",
            model="",
            raw_output="",
            exit_code=None,
            duration_ms=int((datetime.now(UTC) - started).total_seconds() * 1000),
            error_kind="timeout" if isinstance(exc, TimeoutError) else "crash",
            error_detail=f"sıkıştırıcı istisnası: {exc!r}"[:500],
        )
    tel = _telemetry(telemetry_factory, req, res, started)
    text = res.raw_output.strip()
    if res.error_kind != "none" or not text:
        return Compression(base, tel)
    digest = base.model_copy(update={"summary": text[:1500], "compressor": "local_llm"})
    return Compression(digest, tel)


def _telemetry(
    factory: TelemetryFactory | None, req: InvokeRequest, res: InvokeResult, started: datetime
) -> ExecutionTelemetry | None:
    """Telemetri üretimi sıkıştırmayı asla düşürmez (en iyi çaba)."""
    if factory is None:
        return None
    try:
        return factory(req, res, started)
    except Exception:
        return None
