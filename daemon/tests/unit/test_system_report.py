import pytest

from aios_daemon.contracts.system import DoctorCategory, DoctorCheckItem, DoctorStatus
from aios_daemon.system.report import aggregate, exit_code, overall_status, ready_providers


def c(cat: DoctorCategory, status: DoctorStatus, id_: str | None = None) -> DoctorCheckItem:
    return DoctorCheckItem(id=id_ or f"{cat}.x", category=cat, name="n", status=status, detail="d")


GOOD = [c("core", "pass"), c("config", "pass"), c("provider", "pass", "provider.claude")]


def test_all_pass_is_ready() -> None:
    rep = aggregate(GOOD)
    assert rep.overall_status == "ready"
    assert exit_code(rep) == 0
    assert [x.id for x in rep.checks] == [x.id for x in GOOD]


@pytest.mark.parametrize("cat", ["core", "config"])
def test_core_or_config_fail_blocks(cat: DoctorCategory) -> None:
    assert overall_status([*GOOD, c(cat, "fail", "z.fail")]) == "blocked"


@pytest.mark.parametrize("cat", ["core", "config"])
def test_core_or_config_warn_only_degrades(cat: DoctorCategory) -> None:
    assert overall_status([*GOOD, c(cat, "warn", "z.warn")]) == "degraded"


def test_no_ready_driver_blocks() -> None:
    checks = [c("core", "pass"), c("provider", "fail", "provider.a"), c("local_llm", "warn")]
    assert overall_status(checks) == "blocked"
    assert overall_status([]) == "blocked"
    assert exit_code(aggregate(checks)) == 2


def test_local_llm_alone_counts_as_ready_driver() -> None:
    checks = [c("core", "pass"), c("local_llm", "pass", "local_llm.m")]
    assert ready_providers(checks) == ["local_llm.m"]
    assert overall_status(checks) == "ready"


def test_other_fail_or_warn_degrades() -> None:
    assert overall_status([*GOOD, c("daemon", "fail")]) == "degraded"
    assert overall_status([*GOOD, c("provider", "fail", "provider.b")]) == "degraded"
    assert exit_code(aggregate([*GOOD, c("local_llm", "warn")])) == 1
