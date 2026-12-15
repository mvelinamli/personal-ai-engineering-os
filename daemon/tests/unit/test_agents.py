import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import (
    ModelRef,
    Profile,
    ProviderConfig,
    RoutingPolicy,
    RoutingRules,
)
from aios_daemon.contracts.control import VerificationPolicy
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.run import TriageResult
from aios_daemon.core.agents import AgentRunner
from aios_daemon.core.prompts import REPO_MAP_CLIP_MARKER, clip_repo_map
from aios_daemon.drivers.mock import MockAdapter, MockStep, mock_result
from aios_daemon.drivers.pool import ProviderPool


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


TASK = TaskContract(
    task_id="W1",
    title="t",
    objective="o",
    context_files=[],
    allowed_paths=["src/a.py"],
    acceptance_criteria=["c1"],
    task_category="feature",
    assigned_profile="p",
)
TRIAGE = TriageResult(
    category="feature",
    complexity="simple",
    fast_path_eligible=False,
    estimated_files=2,
    rationale="r",
)


def _runner(
    adapters: dict[str, MockAdapter],
    profiles: dict[str, list[str]],
    events: list[tuple[str, dict[str, Any]]] | None = None,
    policy_ver: VerificationPolicy | None = None,
    max_concurrency: int = 2,
) -> AgentRunner:
    # max_concurrency=2: gölge şeridi sağlayıcı başına en çok max-1 yuva kullanır (ADR-007 D3.4).
    pool = ProviderPool(
        dict(adapters),  # type: ignore[arg-type]
        {
            n: ProviderConfig(
                driver="mock", models={"m": "concrete"}, max_concurrency=max_concurrency
            )
            for n in adapters
        },
    )
    profs = {
        k: Profile(
            primary=ModelRef(provider=v[0], model="m"),
            fallback=[ModelRef(provider=x, model="m") for x in v[1:]],
        )
        for k, v in profiles.items()
    }
    policy = RoutingPolicy(
        policy_revision="r",
        profiles=profs,
        routing_rules=RoutingRules(by_category={}),
        verification=policy_ver or VerificationPolicy(),
    )

    def sink(t: str, p: dict[str, Any]) -> None:
        if events is not None:
            events.append((t, p))

    return AgentRunner(
        pool,
        policy,
        on_event=sink if events is not None else None,
        run_id="R1",
        project_name="proj",
    )


def _one(step: MockStep, family: Any = "anthropic") -> MockAdapter:
    return MockAdapter("a", family, script=[step])


VERDICT = {
    "task_id": "W1",
    "attempt": 1,
    "verdict": "approve",
    "confidence": 0.9,
    "criteria_met": [{"criterion": "c1", "met": True}],
    "summary": "ok",
}
REPORT = {
    "task_id": "W1",
    "attempt": 1,
    "status": "completed",
    "summary": "s",
    "modified_files": ["src/a.py"],
    "decisions_made": [],
}


def test_triage_ok_and_telemetry() -> None:
    ad = _one(
        {
            "category": "feature",
            "complexity": "simple",
            "fast_path_eligible": True,
            "estimated_files": 1,
            "rationale": "x",
        }
    )
    r = _runner({"a": ad}, {"triage": ["a"]})
    call = _run(r.triage("do it"))
    assert call.parsed is not None and call.parsed.fast_path_eligible
    t = call.telemetry
    assert t.role == "triage" and t.provider == "a" and t.model_name == "concrete"
    assert t.model_family == "anthropic" and t.run_id == "R1" and t.prompt_chars > 0
    assert t.schema_valid and t.failure_tag == "none" and t.process_exit_code == 0
    assert ad.calls[0].mode == "text_only" and ad.calls[0].output_schema is not None


def test_plan_ok() -> None:
    ad = _one({"summary": "s", "tasks": [TASK.model_dump()]})
    call = _run(_runner({"a": ad}, {"planner": ["a"]}).plan("req", TRIAGE, "repo"))
    assert call.parsed is not None and call.parsed.tasks[0].task_id == "W1"
    assert ad.calls[0].mode == "read_only"
    assert "Repo summary:\nrepo" in ad.calls[0].prompt and "Repo map" not in ad.calls[0].prompt


def test_plan_with_repo_map_replaces_summary() -> None:
    """Mimar çağrısı (ADR-006 D10): dilimlenmiş harita dosya listesinin yerine geçer."""
    ad = _one({"summary": "s", "tasks": [TASK.model_dump()]})
    runner = _runner({"a": ad}, {"architect_wide_context": ["a"]})
    call = _run(
        runner.plan(
            "req", TRIAGE, "LIST", profile="architect_wide_context", repo_map="--- src/a.py ---"
        )
    )
    assert call.parsed is not None and call.telemetry.role == "planner"
    prompt = ad.calls[0].prompt
    assert "Repo map" in prompt and "--- src/a.py ---" in prompt
    assert "Repo summary" not in prompt and "LIST" not in prompt
    assert ad.calls[0].mode == "read_only"


def test_clip_repo_map() -> None:
    assert clip_repo_map("abc", 10) == "abc"
    out = clip_repo_map("x" * 5000, 1000)
    assert len(out) == 1000 and out.endswith(REPO_MAP_CLIP_MARKER)
    assert clip_repo_map("x" * 50, 5) == "xxxxx"


def test_work_require_edit_skips_noneditor() -> None:
    ro = MockAdapter("ro", "openai", script=[REPORT], can_edit=False)
    rw = MockAdapter("rw", "anthropic", script=[REPORT])
    r = _runner({"ro": ro, "rw": rw}, {"p": ["ro", "rw"]})
    call = _run(r.work(TASK, Path(".")))
    assert call.parsed is not None and call.parsed.status == "completed"
    assert not ro.calls and rw.calls[0].mode == "workspace_write"
    assert "src/a.py" in rw.calls[0].prompt


def test_verify_excludes_worker_family_and_clips_diff() -> None:
    same = MockAdapter("same", "anthropic", script=[VERDICT])
    other = MockAdapter("other", "openai", script=[VERDICT])
    pol = VerificationPolicy(diff_char_budget=100)
    r = _runner(
        {"same": same, "other": other},
        {"verifier_full": ["same", "other"]},
        policy_ver=pol,
    )
    diff = "".join(f"diff --git a/f{i} b/f{i}\n" + "x" * 80 + "\n" for i in range(5))
    call = _run(r.verify(TASK, Path("."), diff, "ok", tier="full", worker_family="anthropic"))
    assert call.parsed is not None and call.parsed.verdict == "approve"
    assert not same.calls and other.calls[0].mode == "read_only"
    assert "çıkarıldı" in other.calls[0].prompt
    assert call.telemetry.verify_tier == "full" and call.telemetry.role == "verifier"


def test_verify_light_profile_and_delta_prompt() -> None:
    ad = _one(VERDICT)
    r = _runner({"a": ad}, {"verifier_light": ["a"]})
    first = _run(r.verify(TASK, Path("."), "d", "g", tier="light"))
    assert first.parsed is not None
    _run(r.verify(TASK, Path("."), "d", "g", tier="light", delta_of=first.parsed))
    assert "DELTA" in ad.calls[1].prompt and "DELTA" not in ad.calls[0].prompt


def test_bad_json_gives_none_and_schema_error() -> None:
    bad = InvokeResult(provider="a", model="m", raw_output="not json", exit_code=0, duration_ms=1)
    call = _run(_runner({"a": _one(bad)}, {"triage": ["a"]}).triage("x"))
    assert call.parsed is None
    assert call.result.error_kind == "schema_error"
    assert call.telemetry.failure_tag == "schema_error" and not call.telemetry.schema_valid


def test_invalid_schema_fields_and_fenced_json() -> None:
    call = _run(_runner({"a": _one({"category": "nope"})}, {"triage": ["a"]}).triage("x"))
    assert call.parsed is None and call.result.error_kind == "schema_error"
    fenced = InvokeResult(
        provider="a",
        model="m",
        raw_output='```json\n{"category":"docs","complexity":"trivial",'
        '"fast_path_eligible":true,"estimated_files":0,"rationale":"r"}\n```',
        exit_code=0,
        duration_ms=1,
    )
    call2 = _run(_runner({"a": _one(fenced)}, {"triage": ["a"]}).triage("x"))
    assert call2.parsed is not None and call2.parsed.category == "docs"


def test_pool_error_does_not_raise() -> None:
    err = mock_result("a", None, error_kind="timeout", detail="t")
    call = _run(_runner({"a": _one(err)}, {"triage": ["a"]}).triage("x"))
    assert call.parsed is None and call.result.error_kind == "timeout"
    assert call.telemetry.failure_tag == "timeout"
    missing = _run(_runner({"a": _one(err)}, {}).triage("x"))
    assert missing.parsed is None and missing.result.error_kind == "unavailable"


def test_pool_exception_is_swallowed() -> None:
    def boom(_: InvokeRequest) -> dict[str, Any]:
        raise RuntimeError("x")

    call = _run(_runner({"a": _one(boom)}, {"triage": ["a"]}).triage("x"))
    assert call.parsed is None and call.result.error_kind == "crash"


def test_events_bridged() -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    r = _runner({"a": _one(REPORT)}, {"p": ["a"]}, events)
    _run(r.work(TASK, Path(".")))
    assert any(t == "task.progress" and p.get("role") == "worker" for t, p in events)


# --- ADR-007 C: telemetri zenginleştirme -------------------------------------------------------

FINDINGS_VERDICT = {
    **VERDICT,
    "verdict": "request_changes",
    "findings": [
        {"severity": s, "file_path": "src/a.py", "line_hint": 1, "issue": "i", "suggested_fix": "f"}
        for s in ("blocker", "major", "major", "minor", "nit")
    ],
}


def test_telemetry_carries_policy_revision_and_primary_lane() -> None:
    call = _run(_runner({"a": _one(REPORT)}, {"p": ["a"]}).work(TASK, Path(".")))
    t = call.telemetry
    assert t.policy_revision == "r" and t.lane == "primary" and t.experiment_id is None
    assert t.blocking_findings is None and t.minor_findings is None and t.subject_family is None


def test_verify_counts_findings_untruncated_and_subject_family() -> None:
    # max_findings=1 kırpması sayımı etkilemez: 3 blocking (blocker+2 major), 2 diğer.
    pol = VerificationPolicy(max_findings=1)
    ad = MockAdapter("v", "openai", script=[FINDINGS_VERDICT])
    r = _runner({"v": ad}, {"verifier_full": ["v"]}, policy_ver=pol)
    call = _run(r.verify(TASK, Path("."), "d", "g", tier="full", worker_family="anthropic"))
    t = call.telemetry
    assert (t.blocking_findings, t.minor_findings) == (3, 2)
    assert t.subject_family == "anthropic" and t.model_family == "openai"


def test_verify_failed_call_has_no_counts() -> None:
    bad = InvokeResult(provider="a", model="m", raw_output="x", exit_code=0, duration_ms=1)
    r = _runner({"a": _one(bad)}, {"verifier_light": ["a"]})
    t = _run(r.verify(TASK, Path("."), "d", "g", tier="light", worker_family="google")).telemetry
    assert t.blocking_findings is None and t.minor_findings is None
    assert t.subject_family == "google"


def test_verify_frozen_profile_spec_and_verification_override() -> None:
    """Gölge (S adımı) dondurulmuş denetçi modeli + politika görüntüsüyle çağırabilir."""
    frozen = MockAdapter("frozen", "openai", script=[FINDINGS_VERDICT])
    other = MockAdapter("other", "openai", script=[VERDICT])
    r = _runner({"frozen": frozen, "other": other}, {"verifier_full": ["other"]})
    pol = VerificationPolicy(block_on_severities=["blocker"])
    call = _run(
        r.verify(
            TASK,
            Path("."),
            "d",
            "g",
            tier="full",
            worker_family="anthropic",
            profile_spec=Profile(primary=ModelRef(provider="frozen", model="m")),
            verification=pol,
            lane="shadow",
            experiment_id="E1",
        )
    )
    assert frozen.calls and not other.calls
    t = call.telemetry
    assert (t.blocking_findings, t.minor_findings) == (1, 4)
    assert t.lane == "shadow" and t.experiment_id == "E1"


def test_shadow_worker_row_built_by_constructor() -> None:
    call = _run(
        _runner({"a": _one(REPORT)}, {"p": ["a"]}).work(
            TASK, Path("."), lane="shadow", experiment_id="E9"
        )
    )
    assert call.telemetry.lane == "shadow" and call.telemetry.experiment_id == "E9"


def test_call_telemetry_for_compressor() -> None:
    r = _runner({"a": _one(REPORT)}, {"p": ["a"]})
    req = InvokeRequest(prompt="abc", workdir=Path("."), mode="text_only")
    res = InvokeResult(provider="a", model="concrete", raw_output="ok", exit_code=0, duration_ms=5)
    t = r.call_telemetry(
        "compressor", TASK, 2, req, res, datetime.now(UTC), profile_name="compressor_local"
    )
    assert t.role == "compressor" and t.attempt == 2 and t.task_id == "W1"
    assert t.profile_name == "compressor_local" and t.policy_revision == "r"
    assert t.schema_valid and t.failure_tag == "none" and t.prompt_chars == 3
    failed = res.model_copy(update={"error_kind": "timeout"})
    t2 = r.call_telemetry("compressor", TASK, 2, req, failed, datetime.now(UTC))
    assert t2.failure_tag == "timeout" and not t2.schema_valid


def test_shadow_lane_reaches_pool_no_fallback_chain() -> None:
    """`lane` havuza iletilir: gölgede düşük öncelikli yuva, yedek zinciri yok (D3.4/D6)."""
    err = mock_result("a", None, error_kind="unavailable", detail="t")  # yedeğe geçiren tür
    primary = MockAdapter("a", "anthropic", script=[err, err])
    backup = MockAdapter("b", "anthropic", script=[REPORT, REPORT])
    r = _runner({"a": primary, "b": backup}, {"p": ["a", "b"]})
    seen: list[str] = []
    real_invoke = r._pool.invoke  # pyright: ignore[reportPrivateUsage]

    async def spy(*args: Any, **kwargs: Any) -> InvokeResult:
        seen.append(kwargs.get("lane", "<yok>"))
        return await real_invoke(*args, **kwargs)

    r._pool.invoke = spy  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    shadow = _run(r.work(TASK, Path("."), lane="shadow", experiment_id="E1"))
    assert seen == ["shadow"]
    assert shadow.result.error_kind == "unavailable" and primary.calls
    assert not backup.calls  # yedek denenmedi
    primary_call = _run(r.work(TASK, Path(".")))
    assert seen == ["shadow", "primary"]
    assert primary_call.parsed is not None and backup.calls  # birincilde yedek zinciri çalışır


def test_shadow_lane_single_slot_provider_is_not_used() -> None:
    """`max_concurrency=1` sağlayıcıyı gölge hiç kullanmaz (birincilin tek yuvası korunur)."""
    ad = MockAdapter("a", "anthropic", script=[REPORT])
    r = _runner({"a": ad}, {"p": ["a"]}, max_concurrency=1)
    call = _run(r.work(TASK, Path("."), lane="shadow", experiment_id="E1"))
    assert call.result.error_kind == "unavailable" and not ad.calls


def test_bridge_drops_message_delta() -> None:
    from aios_daemon.contracts.drivers import NormalizedEvent

    events: list[tuple[str, dict[str, Any]]] = []
    r = _runner({"a": _one(REPORT)}, {"p": ["a"]}, events)
    cb = r._bridge("worker", "W1")  # type: ignore[reportPrivateUsage]
    assert cb is not None
    cb(NormalizedEvent(kind="message_delta", summary="x", raw_meta={"offset": 0}))
    assert events == []
    cb(NormalizedEvent(kind="message", summary="y"))
    assert [p["kind"] for _, p in events] == ["message"]
