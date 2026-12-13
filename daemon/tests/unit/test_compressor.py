import asyncio
from collections.abc import Awaitable
from pathlib import Path

from aios_daemon.contracts.config import ModelRef, Profile, ProviderConfig
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.core.compressor import compress_failure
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
    d = _run(compress_failure(_outcome(_det(), tmp_path), pool=pool, profile=prof))
    assert d.compressor == "deterministic" and not ad.calls


def test_llm_path(tmp_path: Path) -> None:
    from aios_daemon.contracts.drivers import InvokeResult

    res = InvokeResult(provider="m", model="m", raw_output="özet", exit_code=0, duration_ms=1)
    ad = MockAdapter("m", script=[res])
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=pool, profile=prof))
    assert d.compressor == "local_llm" and d.summary == "özet" and d.fingerprint == "fp1"
    assert ad.calls[0].mode == "text_only" and "boom" in ad.calls[0].prompt


def test_llm_error_falls_back(tmp_path: Path) -> None:
    ad = MockAdapter("m", script=[mock_result("m", error_kind="crash")])
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=pool, profile=prof))
    assert d.compressor == "tail" and d.summary == "raw"


def test_llm_exception_falls_back(tmp_path: Path) -> None:
    def boom(_req: object) -> dict[str, object]:
        raise RuntimeError("x")

    ad = MockAdapter("m", script=[boom])  # type: ignore[list-item]
    pool, prof = _pool(ad)
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=pool, profile=prof))
    assert d.compressor == "tail"


def test_no_pool(tmp_path: Path) -> None:
    d = _run(compress_failure(_outcome(_tail(), tmp_path), pool=None, profile=Profile()))
    assert d.compressor == "tail"


def test_passed_outcome(tmp_path: Path) -> None:
    d = _run(compress_failure(_outcome(None, tmp_path), pool=None, profile=Profile()))
    assert d.fingerprint == "none"
