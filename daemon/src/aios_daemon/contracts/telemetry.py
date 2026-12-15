"""AI Lab telemetri kaydı (lab.db)."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from aios_daemon.contracts.control import Compressor, VerifyTier

FailureTag = Literal[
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
]
# Telemetri kanalı (ADR-007 D2.5): üretim çağrısı mı, gölge deney çağrısı mı.
Lane = Literal["primary", "shadow"]


class ExecutionTelemetry(BaseModel):
    event_id: str
    run_id: str
    task_id: str | None = None
    project_name: str
    project_lang: str
    role: Literal["triage", "planner", "worker", "compressor", "verifier"]
    # Çağrının profil adı (ör. mimar ile planlayıcıyı ayırır; ADR-006 D10). Geriye uyumlu: eski
    # kayıtlarda yok (NULL → None). lab.db sütunu: lab/store.py göç 2 (Faz 6C G).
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
    failure_tag: FailureTag = "none"
    # --- Faz 7 (ADR-007 D7; lab.db göç 3). Hepsi geriye uyumlu varsayılanlı: eski satırlar
    # NULL/'primary' okunur.
    # Çağrının yapıldığı politika revizyonu (RoutingPolicy.policy_revision); eski satırlarda None
    # → istatistikte "bilinmiyor" dilimi.
    policy_revision: str | None = None
    # "shadow": gölge deney çağrısı (işçi ya da denetçi, ADR-007 D2.5); mevcut Lab toplamları
    # varsayılan olarak yalnız "primary" satırlarını sayar.
    lane: Lane = "primary"
    experiment_id: str | None = None  # yalnız lane == "shadow"
    # Yalnız denetçi satırı: block_on_severities'e giren (blocker/major) ve geri kalan bulgu sayısı.
    blocking_findings: int | None = Field(default=None, ge=0)
    minor_findings: int | None = Field(default=None, ge=0)
    # Yalnız denetçi satırı: denetlenen işçinin model ailesi (Cross-Family Catch Rate).
    subject_family: str | None = None

    @model_validator(mode="after")
    def _lane_matches_experiment(self) -> Self:
        if (self.lane == "shadow") != (self.experiment_id is not None):
            raise ValueError("experiment_id is present if and only if the row has lane='shadow'")
        return self


class ModelStat(BaseModel):
    """Lab tablosu satırı: ilk deneme başarısı (First-Pass Yield) ve maliyet sinyalleri."""

    role: str
    task_category: str
    provider: str
    model_name: str
    runs: int
    # İlk denemede kapı geçti ve denetleyici reddetmedi (aynı görevin 1. deneme denetçi satırı
    # verifier_approved=0 ise ya da işçi satırı failure_tag != 'none' ise geçmedi; ADR-007).
    first_pass_yield: float
    avg_duration_ms: float
    avg_prompt_chars: float
