import pytest
from pydantic import ValidationError

from aios_daemon.contracts.system import (
    BootstrapResult,
    DoctorCheckItem,
    DoctorReport,
    ProjectInitRequest,
    ProjectInitResult,
    SystemHealth,
)


def _item(**kw: object) -> DoctorCheckItem:
    base: dict[str, object] = {
        "id": "core.git",
        "category": "core",
        "name": "git",
        "status": "pass",
        "detail": "2.45",
    }
    return DoctorCheckItem.model_validate({**base, **kw})


def test_check_item_defaults_and_roundtrip() -> None:
    item = _item()
    assert item.fix_hint is None
    assert DoctorCheckItem.model_validate_json(item.model_dump_json()) == item


@pytest.mark.parametrize(
    "kw",
    [
        {"category": "bogus"},
        {"status": "ok"},
        {"id": ""},
        {"detail": "x" * 501},
        {"extra": 1},
    ],
)
def test_check_item_rejects_invalid(kw: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _item(**kw)


def test_report_rejects_unknown_overall() -> None:
    with pytest.raises(ValidationError):
        DoctorReport.model_validate({"overall_status": "fine"})
    assert DoctorReport(overall_status="ready").checks == []


def test_init_request_defaults_are_safe() -> None:
    req = ProjectInitRequest(project_path="/tmp/x")
    assert req.init_git_if_missing is False
    assert req.overwrite is False
    with pytest.raises(ValidationError):
        ProjectInitRequest(project_path="")
    with pytest.raises(ValidationError):
        ProjectInitRequest.model_validate({"project_path": "/x", "commit": True})


def test_init_result_and_bootstrap_defaults() -> None:
    res = ProjectInitResult(project_name="p", detected_language="python")
    assert res.created_files == [] and res.registered is False
    assert BootstrapResult().mode == "normal"
    with pytest.raises(ValidationError):
        BootstrapResult.model_validate({"mode": "weird"})


def test_system_health_mode() -> None:
    assert SystemHealth().model_dump() == {"status": "ok", "mode": "normal"}
    assert SystemHealth(mode="setup").mode == "setup"
    with pytest.raises(ValidationError):
        SystemHealth.model_validate({"mode": "other"})
