from aios_daemon.contracts.blackboard import (
    CriterionCheck,
    ReviewFinding,
    TaskCategory,
    TaskContract,
    VerifierVerdict,
    WorkerReport,
)
from aios_daemon.contracts.control import (
    DiffStats,
    FailureDigest,
    FileChange,
    VerificationPolicy,
)
from aios_daemon.core.control_loop import (
    build_fix_packet,
    choose_verification,
    clip_diff,
    decide_after_failure,
    decide_after_verdict,
    precheck,
    worker_invoke_failure,
)

POLICY = VerificationPolicy()


def contract(category: TaskCategory = "feature") -> TaskContract:
    return TaskContract(
        task_id="W1",
        title="t",
        objective="o",
        context_files=[],
        allowed_paths=["src/**"],
        acceptance_criteria=["c1"],
        task_category=category,
        assigned_profile="coder_standard",
    )


def report(status: str = "completed") -> WorkerReport:
    return WorkerReport.model_validate(
        {
            "task_id": "W1",
            "attempt": 1,
            "status": status,
            "summary": "s",
            "modified_files": [],
            "decisions_made": [],
            "block_reason": "spec belirsiz",
        }
    )


def diff(*files: tuple[str, int], h: str = "h1") -> DiffStats:
    return DiffStats(files=[FileChange(path=p, added=n, deleted=0) for p, n in files], diff_hash=h)


def finding(sev: str, path: str = "src/a.py") -> ReviewFinding:
    return ReviewFinding.model_validate(
        {"severity": sev, "file_path": path, "issue": f"{sev} x", "suggested_fix": "y"}
    )


# --- K0 ---------------------------------------------------------------------------------------


def test_precheck_passes_clean_diff() -> None:
    assert precheck(report(), diff(("src/a.py", 5)), [], previous_diff_hash="h0") is None


def test_precheck_blocked_worker_escalates_without_retry() -> None:
    f = precheck(report("blocked"), diff(), [], None)
    assert f is not None and f.source == "blocked"
    assert decide_after_failure(f, attempt=1, max_attempts=2).action == "escalate"


def test_precheck_empty_diff_retries() -> None:
    f = precheck(report(), diff(), [], None)
    assert f is not None and f.source == "report"
    assert decide_after_failure(f, attempt=1, max_attempts=2).action == "retry"


def test_precheck_same_diff_is_no_progress() -> None:
    f = precheck(report(), diff(("src/a.py", 5), h="same"), [], previous_diff_hash="same")
    assert f is not None and f.source == "no_progress"
    assert decide_after_failure(f, attempt=1, max_attempts=3).action == "escalate"


def test_precheck_scope_violation_before_gate() -> None:
    f = precheck(report(), diff(("src/a.py", 5)), [".env"], None)
    assert f is not None and f.source == "scope" and f.focus_files == [".env"]


# --- K4 ---------------------------------------------------------------------------------------


def test_docs_only_skips_verifier() -> None:
    plan = choose_verification(contract("feature"), diff(("README.md", 300)), POLICY)
    assert plan.tier == "skip"


def test_small_chore_skips_large_chore_goes_light_then_full() -> None:
    assert choose_verification(contract("chore"), diff(("src/a.py", 10)), POLICY).tier == "skip"
    assert choose_verification(contract("chore"), diff(("src/a.py", 100)), POLICY).tier == "light"
    assert choose_verification(contract("chore"), diff(("src/a.py", 500)), POLICY).tier == "full"


def test_small_test_task_is_light_feature_is_full() -> None:
    assert choose_verification(contract("test"), diff(("tests/t.py", 60)), POLICY).tier == "light"
    assert choose_verification(contract("feature"), diff(("src/a.py", 5)), POLICY).tier == "full"


def test_critical_path_forces_full() -> None:
    plan = choose_verification(
        contract("docs"), diff(("src/auth/x.py", 2)), POLICY, critical_paths=["src/**/auth/**"]
    )
    assert plan.tier == "full" and "critical path" in plan.reason


def test_critical_path_case_insensitive() -> None:
    plan = choose_verification(
        contract("docs"), diff(("SRC/Auth/x.py", 2)), POLICY, critical_paths=["src/**/auth/**"]
    )
    assert plan.tier == "full" and "critical path" in plan.reason


def test_retry_never_downgrades_tier_and_uses_delta() -> None:
    first = choose_verification(contract("feature"), diff(("src/a.py", 200)), POLICY)
    again = choose_verification(
        contract("feature"),
        diff(("tests/t.py", 3)),
        POLICY,
        prior_plan=first,
        has_prior_findings=True,
    )
    assert again.tier == "full" and again.delta_mode


def test_clip_diff_respects_budget() -> None:
    chunk = "diff --git a/{0} b/{0}\n+" + "x" * 100 + "\n"
    text = "".join(chunk.format(f"f{i}.py") for i in range(10))
    clipped = clip_diff(text, budget=400)
    assert clipped.count("diff --git") < 10 and "f9.py" in clipped.splitlines()[-1]
    assert clip_diff(text, budget=10_000) == text


# --- Denetleyici ------------------------------------------------------------------------------


def verdict(*sevs: str) -> VerifierVerdict:
    return VerifierVerdict(
        task_id="W1",
        attempt=1,
        verdict="request_changes" if sevs else "approve",
        confidence=0.8,
        criteria_met=[CriterionCheck(criterion="c1", met=True)],
        findings=[finding(s) for s in sevs],
        summary="s",
    )


def test_minor_and_nit_do_not_trigger_retry() -> None:
    assert decide_after_verdict(verdict("minor", "nit"), POLICY).action == "approve"


def test_blocking_findings_retry_and_are_capped() -> None:
    d = decide_after_verdict(verdict("major", "blocker", *["major"] * 10, "nit"), POLICY)
    assert d.action == "retry" and d.failure is not None
    assert d.failure.summary.splitlines()[0].startswith("[blocker]")
    packet = build_fix_packet(
        contract(),
        2,
        d.failure,
        "aios-ckpt-W1-a1",
        verdict=verdict("major", "blocker", *["major"] * 10, "nit"),
        policy=POLICY,
    )
    assert len(packet.blocking_findings) == POLICY.max_findings
    assert all(f.severity in ("blocker", "major") for f in packet.blocking_findings)


# --- K5/K6 ------------------------------------------------------------------------------------


def gate_fail(fp: str) -> FailureDigest:
    return FailureDigest(source="gate", fingerprint=fp, summary="x")


def test_attempt_cap() -> None:
    assert decide_after_failure(gate_fail("a"), attempt=1, max_attempts=2).action == "retry"
    assert decide_after_failure(gate_fail("b"), attempt=2, max_attempts=2).action == "escalate"


def test_same_fingerprint_escalates_early() -> None:
    d = decide_after_failure(
        gate_fail("a"), attempt=2, max_attempts=5, previous_failure=gate_fail("a")
    )
    assert d.action == "escalate" and "fingerprint" in d.reason


def test_infra_escalates_immediately() -> None:
    f = FailureDigest(source="infra", fingerprint="i", summary="x")
    assert decide_after_failure(f, attempt=1, max_attempts=2).action == "escalate"


def test_driver_errors() -> None:
    assert worker_invoke_failure("schema_error").switch_to_fallback
    assert worker_invoke_failure("auth_error").source == "infra"
