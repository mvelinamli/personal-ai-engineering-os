"""Sürücü (ProviderAdapter) sözleşmeleri: çekirdek ↔ sağlayıcı arasındaki tek ortak dil."""

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

ModelFamily = Literal["anthropic", "openai", "google", "local"]
InvokeMode = Literal["read_only", "workspace_write", "text_only"]
# unavailable: ikili yok / sunucuya ulaşılamıyor → havuz yedeğe geçer (görev hatası sayılmaz)
ErrorKind = Literal[
    "none", "quota_limit", "auth_error", "unavailable", "timeout", "schema_error", "crash"
]
# quota_limit'in türü (ADR-006 D3): rate = kısa vadeli hız sınırı (RPM/TPM) → üstel geri çekilme;
# window = abonelik/günlük/5 saatlik pencere → cooldown_until. None = tür anlaşılamadı (K5).
QuotaScope = Literal["rate", "window"]
# Sürücü, istemi komut satırı sınırına sığmadığı için ÇAĞRIYI HİÇ YAPMADIYSA `crash` sonucunun
# `error_detail` önekidir. Havuz bunu sağlık bilgisi saymaz (devre değişmez, `unavailable`
# gibi 1 dk devre açmaz) ama zincirdeki sonraki adaya geçer.
PROMPT_TOO_LARGE_PREFIX = "prompt too large for agy argv"


class AdapterCapabilities(BaseModel):
    can_edit_files: bool
    supports_readonly_sandbox: bool
    supports_json_schema: bool
    reports_exact_tokens: bool
    model_family: ModelFamily


class InvokeRequest(BaseModel):
    prompt: str
    system_prompt: str = ""
    workdir: Path
    mode: InvokeMode
    model: str = ""  # somut model kimliği; havuz profil takma adından çözer
    output_schema: dict[str, Any] | None = None
    timeout_sec: int = 300
    # ADR-008 D6/D10 (oturumlar; BUILD varsayılanlarıyla davranış değişmez):
    # deny_read_globs: claude'a `--disallowedTools Read(**/<desen>)` olarak iletilecek desenler
    # (contracts.session.secret_read_deny_rules çıktısı; tam `Read(...)` kuralları, sürücü ekler).
    deny_read_globs: tuple[str, ...] = ()
    # stream_text: True iken sürücü `message_delta` olayları üretir; False iken hiç üretmez.
    stream_text: bool = False


class NormalizedEvent(BaseModel):
    # message_delta (ADR-008 D10): summary = metin parçası (KIRPILMAZ), raw_meta["offset"] = bu
    # parçadan ÖNCEKİ toplam karakter ofseti (int); yalnız InvokeRequest.stream_text=True iken.
    kind: Literal["thinking", "tool_call", "file_change", "message", "message_delta", "warning"]
    summary: str
    raw_meta: dict[str, Any] = Field(default_factory=dict[str, Any])


class InvokeResult(BaseModel):
    provider: str
    model: str
    raw_output: str  # son yanıt metni (ham olay akışı değil)
    parsed_json: dict[str, Any] | None = None
    exit_code: int | None  # None → zaman aşımı
    duration_ms: int
    tokens_in: int | None = None  # önbellekten okunan/yazılan girdiler dahil
    tokens_out: int | None = None
    cached_tokens: int | None = None
    error_kind: ErrorKind = "none"
    error_detail: str = ""
    quota_resets_at: datetime | None = None
    quota_scope: QuotaScope | None = None  # yalnız error_kind == "quota_limit" iken anlamlı

    @property
    def ok(self) -> bool:
        return self.error_kind == "none"
