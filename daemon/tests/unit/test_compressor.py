import asyncio
from collections.abc import Awaitable
from datetime import datetime
from pathlib import Path

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.telemetry import ExecutionTelemetry
from aios_daemon.core.compressor import TelemetryFactory, compress_failure
from aios_daemon.core.gate_runner import GateOutcome
from aios_daemon.drivers.mock import MockAdapter, mock_result
from aios_daemon.drivers.pool import ProviderPool


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


def _pool(adapter: MockAdapter) -> tuple[ProviderPool, Profile]:
    cfg = ProviderConfig(driver="mock", models={"fast": "m"})
    pool = ProviderPool({adapter.name: adapter}, {adapter.name: cfg})
    return pool, Profile(primary=ModelRef(provider=adapter.name, model="fast"))


def _outcome(digest: FailureDigest | None, tmp: Path) -> GateOutcome:
    return GateOutcome(
        digest is None, [], tmp, "test" if digest else None, digest, False, "a\nb\nboom"
    )


def _tail() -> FailureDigest:
    return FailureDigest(source="gate", fingerprint="fp1", summary="raw", compressor="tail")


def _det() -> FailureDigest:
    return FailureDigest(
        source="gate", fingerprint="fp2", summary="x.py err", compressor="deterministic"
    )


def test_deterministic_no_llm_call(tmp_path: Path) -> None:
    ad = MockAdapter("m", script=[{}])
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_det(), tmp_path), pool=pool, profile=prof)).digest
    assert d.compressor == "deterministic" and not ad.calls


def test_llm_path(tmp_path: Path) -> None:
    res = InvokeResult(provider="m", model="m", raw_output="özet", exit_code=0, duration_ms=1)
    ad = MockAdapter("m", script=[res])
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=pool, profile=prof)).digest
    assert d.compressor == "local_llm" and d.summary == "özet" and d.fingerprint == "fp1"
    assert ad.calls[0].mode == "text_only" and "boom" in ad.calls[0].prompt


def test_llm_error_falls_back(tmp_path: Path) -> None:
    ad = MockAdapter("m", script=[mock_result("m", error_kind="crash")])
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=pool, profile=prof)).digest
    assert d.compressor == "tail" and d.summary == "raw"


def test_llm_exception_falls_back(tmp_path: Path) -> None:
    def boom(_req: object) -> dict[str, object]:
        raise RuntimeError("x")

    ad = MockAdapter("m", script=[boom])  # type: ignore[list-item]
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=pool, profile=prof)).digest
    assert d.compressor == "tail"


def test_no_pool(tmp_path: Path) -> None:
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=None, profile=Profile())).digest
    assert d.compressor == "tail"


def test_passed_outcome(tmp_path: Path) -> None:
    d = _run(compress_failure(_outcome(None, tmp_path), pool=None, profile=Profile())).digest
    assert d.fingerprint == "none"


# --- ADR-007 eksik 5: sıkıştırıcı LLM çağrısı telemetri üretir --------------------------------


def _factory(seen: list[tuple[str, str, str]]) -> TelemetryFactory:
    def make(req: InvokeRequest, res: InvokeResult, started: datetime) -> ExecutionTelemetry:
        seen.append((req.mode, res.provider, res.error_kind))
        return ExecutionTelemetry(
            event_id=f"e{len(seen)}",
            run_id="R",
            project_name="p",
            project_lang="python",
            role="compressor",
            task_category="feature",
            attempt=1,
            provider=res.provider,
            model_family="local",
            model_name=res.model,
            started_at=started,
            duration_ms=res.duration_ms,
            prompt_chars=len(req.prompt),
            process_exit_code=res.exit_code if res.exit_code is not None else -1,
            schema_valid=res.ok,
        )

    return make


def test_llm_call_returns_telemetry(tmp_path: Path) -> None:
    res = InvokeResult(provider="m", model="m", raw_output="özet", exit_code=0, duration_ms=1)
    ad = MockAdapter("m", script=[res])
    pool, prof = _pool(ad)
    seen: list[tuple[str, str, str]] = []
    out = _run(
        compress_failure(
            _outcome(_tail(), tmp_path), pool=pool, profile=prof, telemetry_factory=_factory(seen)
        )
    )
    assert out.digest.compressor == "local_llm"
    assert out.telemetry is not None and out.telemetry.role == "compressor"
    assert seen == [("text_only", "m", "none")]


def test_failed_or_raising_llm_call_still_returns_telemetry(tmp_path: Path) -> None:
    def boom(_req: object) -> dict[str, object]:
        raise RuntimeError("x")

    for step in (mock_result("m", error_kind="crash"), boom):
        ad = MockAdapter("m", script=[step])  # type: ignore[list-item]
        pool, prof = _pool(ad)
        seen: list[tuple[str, str, str]] = []
        out = _run(
            compress_failure(
                _outcome(_tail(), tmp_path),
                pool=pool,
                profile=prof,
                telemetry_factory=_factory(seen),
            )
        )
        assert out.digest.compressor == "tail"
        assert out.telemetry is not None and not out.telemetry.schema_valid
        assert len(seen) == 1 and seen[0][2] != "none"


def test_deterministic_path_has_no_telemetry_and_factory_error_is_swallowed(
    tmp_path: Path,
) -> None:
    ad = MockAdapter("m", script=[{}])
    pool, prof = _pool(ad)
    seen: list[tuple[str, str, str]] = []
    out = _run(
        compress_failure(
            _outcome(_det(), tmp_path), pool=pool, profile=prof, telemetry_factory=_factory(seen)
        )
    )
    assert out.telemetry is None and not seen

    def broken(_req: InvokeRequest, _res: InvokeResult, _s: datetime) -> ExecutionTelemetry:
        raise ValueError("bozuk")

    res = InvokeResult(provider="m", model="m", raw_output="özet", exit_code=0, duration_ms=1)
    pool2, prof2 = _pool(MockAdapter("m", script=[res]))
    out2 = _run(
        compress_failure(
            _outcome(_tail(), tmp_path), pool=pool2, profile=prof2, telemetry_factory=broken
        )
    )
    assert out2.digest.compressor == "local_llm" and out2.telemetry is None


def test_pool_exception_telemetry_has_unknown_provider(tmp_path: Path) -> None:
    """Havuz istisnasında hangi adayın (hatta herhangi birinin) çağrıldığı bilinmez: telemetri
    sağlayıcı/model boş taşır, `lab/stats.py` onu "bilinmiyor" dilimine koyar (ADR-007 D8);
    zincirin ilk adayına yazılmaz (R3'ü yanlış şişirirdi)."""
    pool, prof = _pool(MockAdapter("m", script=[{}]))

    async def raising(*_a: object, **_k: object) -> InvokeResult:
        raise RuntimeError("havuz bozuk")

    pool.invoke = raising  # type: ignore[method-assign]
    models: list[str] = []
    seen: list[tuple[str, str, str]] = []
    factory = _factory(seen)

    def capture(req: InvokeRequest, res: InvokeResult, started: datetime) -> ExecutionTelemetry:
        models.append(res.model)
        return factory(req, res, started)

    out = _run(
        compress_failure(
            _outcome(_tail(), tmp_path), pool=pool, profile=prof, telemetry_factory=capture
        )
    )
    assert out.digest.compressor == "tail"
    assert seen == [("text_only", "", "crash")]
    assert models == [""]
