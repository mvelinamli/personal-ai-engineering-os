"""Token-optimize kontrol döngüsünün sözleşmeleri (ARCHITECTURE.md §5.B–C)."""

from typing import Literal

from pydantic import BaseModel, Field

from aios_daemon.contracts.blackboard import ReviewFinding, Severity, TaskCategory, TaskContract

VerifyTier = Literal["skip", "light", "full"]
# blocked / no_progress / infra → tavan beklenmeden doğrudan ESCALATED (model tokenı harcanmaz)
FailureSource = Literal["blocked", "no_progress", "infra", "report", "scope", "gate", "verifier"]
Compressor = Literal["deterministic", "local_llm", "tail"]


class FileChange(BaseModel):
    path: str
    added: int = Field(ge=0)
    deleted: int = Field(ge=0)


class DiffStats(BaseModel):
    """`git diff --numstat` özeti + içerik hash'i (no-progress tespiti için)."""

    files: list[FileChange] = Field(default_factory=list[FileChange])
    diff_hash: str

    @property
    def changed_lines(self) -> int:
        return sum(f.added + f.deleted for f in self.files)

    @property
    def paths(self) -> list[str]:
        return [f.path for f in self.files]


class VerificationPolicy(BaseModel):
    """routing_policy.yaml → `verification` bölümü."""

    require_cross_family: bool = True
    block_on_severities: list[Severity] = Field(default_factory=lambda: ["blocker", "major"])
    max_attempts: int = Field(default=2, ge=1)
    skip_categories: list[TaskCategory] = Field(default_factory=lambda: ["docs", "chore"])
    skip_max_changed_lines: int = 40
    light_categories: list[TaskCategory] = Field(
        default_factory=lambda: ["test", "refactor", "docs", "chore"]
    )
    light_max_changed_lines: int = 120
    max_findings: int = 5
    diff_char_budget: int = 24_000
    doc_extensions: list[str] = Field(
        default_factory=lambda: [".md", ".mdx", ".rst", ".txt", ".adoc"]
    )


class VerificationPlan(BaseModel):
    tier: VerifyTier
    reason: str
    delta_mode: bool = False  # True: yalnız önceki bulgular + artımlı diff denetlenir
    max_findings: int
    diff_char_budget: int


class FailureDigest(BaseModel):
    """Taze düzeltme işçisine giden, sıkıştırılmış ve parmak izli hata özeti."""

    source: FailureSource
    fingerprint: str  # satır numarasız, normalize edilmiş hata kümesinin hash'i
    summary: str = Field(max_length=1500)  # ≤15 satır hedeflenir
    focus_files: list[str] = Field(default_factory=list)
    compressor: Compressor | None = None
    switch_to_fallback: bool = False  # şema/zaman aşımı → sonraki deneme yedek profile


class FixPacket(BaseModel):
    """Ölü İşçi Kuralı: düzeltme işçisi sohbet geçmişi değil yalnızca bunu alır."""

    contract: TaskContract
    attempt: int
    failure: FailureDigest
    blocking_findings: list[ReviewFinding] = Field(default_factory=list[ReviewFinding])
    checkpoint_ref: str


class LoopDecision(BaseModel):
    action: Literal["proceed", "retry", "escalate", "verify", "approve"]
    reason: str
    failure: FailureDigest | None = None
    verification: VerificationPlan | None = None
