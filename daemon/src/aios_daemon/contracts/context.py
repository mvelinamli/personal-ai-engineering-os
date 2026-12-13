"""AST bağlam dilimleyici sözleşmeleri (Faz 6A, ADR-004). Yalnız veri; I/O yok.

Bu modeller şimdilik API'ye çıkmaz (UI tipi üretilmez); `context/` katmanının önbellek biçimi
ve dilimleyici çıktısıdır.
"""

from typing import Literal

from pydantic import BaseModel, Field

SymbolKind = Literal["class", "function", "method", "interface", "type"]
SourceLanguage = Literal["python", "typescript", "tsx", "javascript"]


class SymbolSignature(BaseModel):
    kind: SymbolKind
    name: str
    # Gövde yok; örn: "async def invoke(self, req: InvokeRequest) -> InvokeResult"
    signature: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)


class FileIndex(BaseModel):
    """Tek dosyanın AST özeti; önbellekte `(path, content_sha256)` anahtarıyla saklanır."""

    path: str  # repo-göreli, POSIX
    content_sha256: str
    language: SourceLanguage
    size_chars: int = Field(ge=0)
    signatures: list[SymbolSignature] = Field(default_factory=list[SymbolSignature])
    # Ham import belirteçleri (Python: "a.b" / ".mod"; TS/JS: "./x"); çözümleme dilimleyicide.
    imports: list[str] = Field(default_factory=list[str])
    summary: str = ""  # tek satır modül özeti
    parse_error: bool = False  # ağaçta ERROR düğümü vardı; çıkarılabilenler yine de dolu


class RepoMapSlice(BaseModel):
    full_files: list[str]  # 0. halka: tam içerik
    signature_map: dict[str, list[SymbolSignature]]  # 1. halka: yalnızca AST imzaları
    summary_files: list[str]  # 2. halka: yalnızca yol referansı (+ tek satır özet)
    summaries: dict[str, str] = Field(default_factory=dict[str, str])  # 2. halka özetleri
    omitted_files: list[str] = Field(default_factory=list[str])  # bütçeye sığmayanlar
    estimated_chars: int = Field(ge=0)  # render edilen bağlam metninin uzunluğu
    budget_chars: int = Field(ge=0)
    raw_chars: int = Field(default=0, ge=0)  # aday dosyaların ham toplam uzunluğu (ölçüm)
    rendered: str = ""  # işçi istemine eklenecek metin
