"""Sağlayıcı sağlığı / kalıcı devre kesici şemaları (ADR-006 D5, D7, D9). Yalnız Pydantic; I/O yok.

Durum geçişleri saf ``drivers/circuit.py``'dedir; kalıcılık runs.db ``provider_health`` tablosu.
Tüm anlar UTC'dir (duvar saati): yeniden başlatma ve uyku sonrası anlamlı kalan tek saat budur.
"""

from datetime import UTC, datetime
from typing import Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from aios_daemon.contracts.config import DriverName
from aios_daemon.contracts.drivers import ErrorKind, ModelFamily, QuotaScope

CircuitState = Literal["closed", "open", "half_open"]

LAST_ERROR_MAX_CHARS = 500  # error_detail'in ilk 500 karakteri; istem metni hiç saklanmaz
# Devreyi açabilen (yedeğe geçiren) hata türleri (ADR-006 D6).
CIRCUIT_OPENING_KINDS: frozenset[str] = frozenset({"quota_limit", "auth_error", "unavailable"})


def _to_utc(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value is not None else None


class ProviderHealth(BaseModel):
    """Bir sağlayıcının devre durumu; runs.db ``provider_health`` satırının birebir karşılığı.

    Değişmezdir (``frozen``). Geçişler yalnız ``evolve(**değişiklikler)`` ile yapılır: tüm
    doğrulayıcılar (UTC'ye çevirme, tz'siz tarih reddi, ``last_error`` kırpma, durum tutarlılığı)
    yeniden çalışır. ``model_copy(update=…)`` doğrulamayı atladığı için KULLANILMAZ (ADR-006 D5).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str = Field(min_length=1)
    state: CircuitState = "closed"
    reason: ErrorKind = "none"  # devreyi son açan hata türü
    quota_scope: QuotaScope | None = None  # yalnız reason == "quota_limit" iken anlamlı
    cooldown_until: AwareDatetime | None = None  # open + None ⇒ süresiz (auth_error)
    consecutive_failures: int = Field(default=0, ge=0)  # açılışla birlikte artar (geri çekilme n)
    last_error: str = ""  # en çok LAST_ERROR_MAX_CHARS karakter (fazlası kırpılır)
    opened_at: AwareDatetime | None = None
    updated_at: AwareDatetime

    @field_validator("cooldown_until", "opened_at", "updated_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return _to_utc(value)

    @field_validator("last_error")
    @classmethod
    def _cap_error(cls, value: str) -> str:
        return value[:LAST_ERROR_MAX_CHARS]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.state == "closed" and self.cooldown_until is not None:
            raise ValueError("cooldown_until must be empty when state is closed")
        if self.quota_scope is not None and self.reason != "quota_limit":
            raise ValueError("quota_scope may only be set when reason == 'quota_limit'")
        if self.state == "open":
            if self.reason not in CIRCUIT_OPENING_KINDS:
                raise ValueError(
                    f"when state is open, reason must be a circuit-opening kind: {self.reason}"
                )
            if self.cooldown_until is None and self.reason != "auth_error":
                raise ValueError(
                    "open without expiry (empty cooldown_until) is only allowed for auth_error"
                )
        return self

    def evolve(self, **changes: Any) -> Self:
        """Doğrulayarak yeni örnek döner (geçişlerin tek yolu; model_copy kullanılmaz).

        Bilinmeyen anahtar (yazım hatası: ``stat="open"``) ``ValidationError`` verir
        (``extra="forbid"``); sessizce yutulmaz.
        """
        return self.model_validate({**self.model_dump(), **changes})

    @property
    def permanent(self) -> bool:
        """Süresiz açık (yalnız elle sıfırlama ya da yeniden başlatmada yarı açık, K3)."""
        return self.state == "open" and self.cooldown_until is None


class ProviderHealthView(BaseModel):
    """``GET /api/providers/health`` satırı: kalıcı durum + yapılandırma + çalışma anı bilgisi."""

    provider: str
    driver: DriverName
    model_family: ModelFamily
    state: CircuitState
    reason: ErrorKind
    quota_scope: QuotaScope | None
    cooldown_until: AwareDatetime | None  # UTC'ye çevrilir
    # server_time'a göre kalan süre (≥ 0); süre yoksa (closed, süresiz açık) None.
    cooldown_remaining_sec: int | None = Field(default=None, ge=0)
    permanent: bool  # open + cooldown_until None
    # Şu an çağrı kabul ediyor mu: closed, ya da deneme çağrısı sürmeyen half_open.
    active: bool
    # `{binary} --version` önbelleği (en çok 5 dk); CLI olmayan sürücülerde None.
    binary_found: bool | None
    last_error: str = Field(max_length=LAST_ERROR_MAX_CHARS)
    updated_at: AwareDatetime | None  # hiç kayıt yoksa None; UTC'ye çevrilir

    @field_validator("cooldown_until", "updated_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return _to_utc(value)


class ProviderHealthList(BaseModel):
    """``GET /api/providers/health`` yanıtı. Geri sayım istemci saatine değil server_time'a göre
    çizilir (istemci saat kayması)."""

    server_time: AwareDatetime  # UTC'ye çevrilir
    providers: list[ProviderHealthView]

    @field_validator("server_time")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)
