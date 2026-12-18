"""Bounded, local-only AI Lab comparisons. Never feed benchmark data to routing."""

import asyncio
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, TypeAdapter

from aios_daemon.api.deps import DaemonState, get_state
from aios_daemon.api.errors import ApiException
from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.contracts.drivers import InvokeRequest
from aios_daemon.drivers.registry import build_adapter
from aios_daemon.osutil.fsperm import write_private_atomic

router = APIRouter(prefix="/api/lab", tags=["lab"])
State = Annotated[DaemonState, Depends(get_state)]
OLLAMA = "http://127.0.0.1:11434"
CASES = (
    (
        "turkish",
        "İzmir geçen yıl 40, bu yıl 60 otobüs aldı. "
        "İki yılda toplam kaç otobüs alındı? Yalnız sayı.",
        "100",
    ),
    (
        "python",
        "Python: s bir str. for c in s: s.count(c) döngüsünün "
        "en kötü zaman karmaşıklığını O(...) biçiminde yaz.",
        "O(n^2)",
    ),
    (
        "logic",
        "Ece Deniz’den önce, Ali Ece’den sonra ama Deniz’den önce bitirdi. "
        "Can Ali’den önce ama Ece’den sonra bitirdi. "
        "İsimleri ilkten sona virgülle ayır.",
        "Ece,Can,Ali,Deniz",
    ),
)


class BenchmarkRequest(BaseModel):
    models: list[str] = Field(min_length=1, max_length=2)


class BenchmarkResult(BaseModel):
    model: str
    task: str
    expected: str
    answer: str
    correct: bool
    duration_ms: int
    tokens_in: int | None
    tokens_out: int | None
    error: str | None


class BenchmarkRun(BaseModel):
    load_ms: dict[str, int] = Field(default_factory=dict)
    started_at: datetime
    results: list[BenchmarkResult]


class BenchmarkPage(BaseModel):
    models: list[str]
    running: bool
    runs: list[BenchmarkRun]


_HISTORY = TypeAdapter(list[BenchmarkRun])


def _path(state: DaemonState) -> Path:
    return Path(state.settings.lab_db_path).expanduser().with_name("benchmarks-v1.json")


def _history(path: Path) -> list[BenchmarkRun]:
    try:
        return _HISTORY.validate_json(path.read_bytes())
    except FileNotFoundError:
        return []


def _save(path: Path, run: BenchmarkRun) -> None:
    write_private_atomic(path, _HISTORY.dump_json([run, *_history(path)[:19]]))


def _models(state: DaemonState) -> list[str]:
    return sorted(
        {
            tag
            for cfg in state.app_config.providers.values()
            if cfg.driver == "openai_compatible_http"
            and (cfg.base_url or "").rstrip("/") in (OLLAMA + "/v1", "http://localhost:11434/v1")
            for tag in cfg.models.values()
            if "cloud" not in tag.lower()
        }
    )


@router.get("/benchmarks")
async def benchmarks(state: State) -> BenchmarkPage:
    return BenchmarkPage(
        models=_models(state),
        running=state.benchmark_lock.locked(),
        runs=await asyncio.to_thread(_history, _path(state)),
    )


def _norm(value: str) -> str:
    return value.replace(" ", "").replace("²", "^2").lower()


async def _measure(tag: str, directory: Path) -> list[BenchmarkResult]:
    cfg = ProviderConfig(
        driver="openai_compatible_http",
        base_url=OLLAMA + "/v1",
        models={"target": tag},
        thinking=False,
        max_tokens=256,
    )
    adapter = build_adapter("local_ollama", cfg)
    rows: list[BenchmarkResult] = []
    for task, question, expected in CASES:
        result = await adapter.invoke(
            InvokeRequest(
                prompt=question + ' Sadece JSON döndür: {"answer":"..."}',
                model="target",
                workdir=directory,
                mode="text_only",
                output_schema={
                    "type": "object",
                    "properties": {"answer": {"type": "string"}},
                    "required": ["answer"],
                    "additionalProperties": False,
                },
                timeout_sec=120,
            )
        )
        answer = (result.parsed_json or {}).get("answer")
        error = None if result.error_kind == "none" else result.error_kind
        if not isinstance(answer, str):
            answer = ""
            error = error or "invalid_answer"
        rows.append(
            BenchmarkResult(
                model=tag,
                task=task,
                expected=expected,
                answer=answer,
                correct=not error and _norm(answer) == _norm(expected),
                duration_ms=result.duration_ms,
                tokens_in=result.tokens_in,
                tokens_out=result.tokens_out,
                error=error,
            )
        )
    return rows


async def _load(client: httpx.AsyncClient, tag: str, keep_alive: str | int) -> None:
    response = await client.post(
        "/api/generate", json={"model": tag, "stream": False, "keep_alive": keep_alive}
    )
    response.raise_for_status()


@router.post("/benchmarks")
async def compare(body: BenchmarkRequest, state: State) -> BenchmarkRun:
    tags = body.models
    if len(set(tags)) != len(tags) or not set(tags) <= set(_models(state)):
        raise ApiException(
            422, "validation_error", "Select distinct configured local Ollama models"
        )
    if state.benchmark_lock.locked():
        raise ApiException(409, "conflict", "Benchmark already running")
    async with state.benchmark_lock:
        run = BenchmarkRun(started_at=state.now(), results=[])
        path = _path(state)
        try:
            async with httpx.AsyncClient(base_url=OLLAMA, timeout=120, trust_env=False) as client:
                for tag in tags:
                    info = (
                        (await client.post("/api/show", json={"model": tag}))
                        .raise_for_status()
                        .json()
                    )
                    if info.get("remote_model") or info.get("remote_host"):
                        raise ApiException(
                            422, "validation_error", "Remote models are not supported"
                        )
                loaded = (await client.get("/api/ps")).raise_for_status().json()["models"]
                for item in loaded:
                    if item["name"] not in tags:
                        raise ApiException(409, "conflict", "Unload other Ollama models first")
                for item in loaded:
                    await _load(client, item["name"], 0)
                for tag in tags:
                    try:
                        start = perf_counter()
                        await _load(client, tag, "5m")
                        run.load_ms[tag] = round((perf_counter() - start) * 1000)
                        run.results.extend(await _measure(tag, path.parent))
                    finally:
                        await _load(client, tag, 0)
        except httpx.HTTPError as exc:
            raise ApiException(503, "unavailable", "Check Ollama and installed models") from exc
        await asyncio.to_thread(_save, path, run)
        return run
