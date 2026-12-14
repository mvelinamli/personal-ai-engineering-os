"""AI Lab telemetri kaydı (lab.db)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from aios_daemon.contracts.control import Compressor, VerifyTier


class ExecutionTelemetry(BaseModel):
    event_id: str
    run_id: str
    task_id: str | None = None
    project_name: str
    project_lang: str
    role: Literal["triage", "planner", "worker", "compressor", "verifier"]
    # Çağrının profil adı (ör. mimar ile planlayıcıyı ayırır; ADR-006 D10). Geriye uyumlu: eski
    # kayıtlarda yok. lab.db'de henüz sütunu yok (lab/store.py ``UNPERSISTED_FIELDS``).
    profile_name: str | None = None
    task_category: str
    attempt: int
    provider: str
    model_family: str
    model_name: str
    started_at: datetime
    duration_ms: int
    prompt_chars: int
    tokens_in: int | None = None
    tokens_out: int | None = None
    lines_added: int = 0
    lines_deleted: int = 0
    process_exit_code: int
    schema_valid: bool
    gate_passed: bool | None = None
    verifier_approved: bool | None = None
    verify_tier: VerifyTier | None = None
    compressor: Compressor | None = None
    failure_tag: Literal[
        "none",
        "quota_limit",
        "timeout",
        "schema_error",
        "scope_violation",
        "gate_fail",
        "verifier_reject",
        "no_progress",
        "infra_error",
        "worker_blocked",
    ] = "none"


class ModelStat(BaseModel):
    """Lab tablosu satırı: ilk deneme başarısı (First-Pass Yield) ve maliyet sinyalleri."""

    role: str
    task_category: str
    provider: str
    model_name: str
    runs: int
    first_pass_yield: float  # ilk denemede kapı geçti ve denetleyici reddetmedi
    avg_duration_ms: float
    avg_prompt_chars: float
