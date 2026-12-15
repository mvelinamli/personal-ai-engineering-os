"""``DoctorReport`` toplama kuralı (ADR-009 D3). Saf: I/O, saat, rastgelelik, asyncio yok."""

from collections.abc import Sequence

from aios_daemon.contracts.system import DoctorCheckItem, DoctorReport, OverallStatus

EXIT_READY = 0
EXIT_DEGRADED = 1
EXIT_BLOCKED = 2
_BLOCKING_CATEGORIES = frozenset({"core", "config"})
_DRIVER_CATEGORIES = frozenset({"provider", "local_llm"})


def ready_providers(checks: Sequence[DoctorCheckItem]) -> list[str]:
    """Hazır (``pass``) bulut/yerel sürücü kalemlerinin kimlikleri."""
    return [c.id for c in checks if c.category in _DRIVER_CATEGORIES and c.status == "pass"]


def overall_status(checks: Sequence[DoctorCheckItem]) -> OverallStatus:
    """core/config'te herhangi ``fail`` → blocked; hazır sürücü yok → blocked;
    başka ``fail``/``warn`` → degraded; hepsi ``pass`` → ready."""
    if any(c.category in _BLOCKING_CATEGORIES and c.status == "fail" for c in checks):
        return "blocked"
    if not ready_providers(checks):
        return "blocked"
    if any(c.status != "pass" for c in checks):
        return "degraded"
    return "ready"


def aggregate(checks: Sequence[DoctorCheckItem]) -> DoctorReport:
    return DoctorReport(overall_status=overall_status(checks), checks=list(checks))


def exit_code(report: DoctorReport) -> int:
    """``aios doctor`` çıkış kodu: ready=0, degraded=1, blocked=2."""
    return {"ready": EXIT_READY, "degraded": EXIT_DEGRADED, "blocked": EXIT_BLOCKED}[
        report.overall_status
    ]
