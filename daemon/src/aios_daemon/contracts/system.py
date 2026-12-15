"""Sistem teşhisi, kurulum ve proje başlatma şemaları (Faz 8, ADR-009). Yalnız Pydantic; I/O yok.

``aios doctor`` / ``aios init`` / ``POST /api/system/bootstrap`` ve ``/api/health`` mod alanı
bu şemaları paylaşır. Hiçbir alan sır (token, anahtar) taşımaz.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DoctorCategory = Literal["core", "config", "provider", "local_llm", "daemon"]
DoctorStatus = Literal["pass", "warn", "fail"]
OverallStatus = Literal["ready", "degraded", "blocked"]
# Daemon çalışma kipi (ADR-009 D8): config.yaml yoksa "setup" (kısıtlı kurulum modu).
DaemonMode = Literal["setup", "normal"]

DOCTOR_DETAIL_MAX_CHARS = 500
DOCTOR_HINT_MAX_CHARS = 300


def _truncate(text: str, limit: int) -> str:
    """Sınırı aşan metni ``…`` ile kırpar (sonuç en çok ``limit`` karakter)."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


class DoctorCheckItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=100)  # ör. "core.git", "provider.claude"
    category: DoctorCategory
    name: str = Field(min_length=1, max_length=100)
    status: DoctorStatus
    detail: str = Field(max_length=DOCTOR_DETAIL_MAX_CHARS)
    fix_hint: str | None = Field(default=None, max_length=DOCTOR_HINT_MAX_CHARS)  # tek satır

    @field_validator("detail", mode="before")
    @classmethod
    def _clip_detail(cls, value: object) -> object:
        # Aşımda hata değil kırpma: doctor hata fırlatmaz (ADR-009 D3).
        return _truncate(value, DOCTOR_DETAIL_MAX_CHARS) if isinstance(value, str) else value

    @field_validator("fix_hint", mode="before")
    @classmethod
    def _one_line_hint(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        lines = value.strip().splitlines()
        first = lines[0].strip() if lines else ""
        return _truncate(first, DOCTOR_HINT_MAX_CHARS) if first else None  # boş → None


class DoctorReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overall_status: OverallStatus
    checks: list[DoctorCheckItem] = Field(default_factory=list[DoctorCheckItem])


class ProjectInitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_path: str = Field(min_length=1)
    init_git_if_missing: bool = False  # yalnız `git init`; commit atılmaz (ADR-009 D6)
    overwrite: bool = False  # False iken mevcut dosyaya asla yazılmaz


class ProjectInitResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_name: str
    detected_language: str
    created_files: list[str] = Field(default_factory=list[str])
    detected_gates: list[str] = Field(default_factory=list[str])
    skipped_files: list[str] = Field(default_factory=list[str])  # var olduğu için yazılmadı
    git_initialized: bool = False
    registered: bool = False  # yalnız API yolunda: ProjectRegistry'ye eklendi
    hints: list[str] = Field(default_factory=list[str])  # ör. "ilk commit yok"


class BootstrapResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    created_files: list[str] = Field(default_factory=list[str])
    skipped_files: list[str] = Field(default_factory=list[str])
    mode: DaemonMode = "normal"  # bootstrap sonrası daemon kipi
    hints: list[str] = Field(default_factory=list[str])  # ör. izin sıkılaştırılamadı uyarısı
    # True → çalışan daemon'un host/port/token_path/aios_home'u config'ten farklı; yeniden başlat.
    restart_required: bool = False
    # True → güvenlik nedeniyle (sembolik bağ, dizin değil, başka sahip, erişilemez) hiçbir şey
    # yazılmadı; API 409 `unsafe_home` döner (ADR-009 D8/D9).
    blocked: bool = False


class SystemHealth(BaseModel):
    """``GET /api/health`` gövdesi (``contracts.api.HealthResponse`` bunun takma adıdır)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    mode: DaemonMode = "normal"
