"""AI Lab (Faz 7) şemaları: gölge A/B deneyleri, istatistik anlık görüntüsü, danışman raporu,
politika revizyonları (ADR-007). Yalnız Pydantic; I/O yok, iç modül olarak yalnız ``contracts/``.

Gizlilik (ADR-007 D8): hiçbir modelde istem/yanıt/diff/bulgu **içeriği** yoktur; yalnız uzunluk,
sayı, etiket ve yapılandırma yolu.
"""

from datetime import datetime
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from aios_daemon.contracts.blackboard import TaskCategory, TaskContract
from aios_daemon.contracts.config import (
    SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT,
    ModelRef,
    reject_unknown_revision,
)
from aios_daemon.contracts.control import VerificationPolicy, VerifyTier
from aios_daemon.contracts.drivers import ErrorKind, ModelFamily, QuotaScope
from aios_daemon.contracts.health import CircuitState
from aios_daemon.contracts.run import EscalationReason, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry, FailureTag

# --- ilk deneme başarısı (K4 b) -----------------------------------------------------------------


def is_first_pass(
    *,
    precheck_passed: bool,
    gate_passed: bool | None,
    verify_tier: VerifyTier | None,
    blocking_findings: int | None,
) -> bool:
    """ "İlk denemede geçti" tanımı (ADR-007 D6, K4 b) — birincil 1. deneme ve gölge aday için aynı.

    precheck geçti ∧ kapı geçti ∧ (kademe ``skip`` ∨ denetçi ``block_on_severities`` kümesinde
    (blocker/major) bulgu vermedi). Kademe ``skip`` değilken denetçi sonucu yoksa
    (``blocking_findings is None``: çağrı hatası) geçmedi sayılır. Staging sonucu bu tanıma girmez
    (gölge asla staging'e inmez; eşleştirme iki tarafta da aynı ölçütle yapılır).
    """
    if not precheck_passed or gate_passed is not True:
        return False
    if verify_tier == "skip":
        return True
    return blocking_findings == 0


# --- gölge deneyler (ADR-007 D1–D6) -------------------------------------------------------------

ShadowStatus = Literal["completed", "preempted", "skipped_quota", "error", "dropped"]
# Gölge denetim kademesinin kaynağı (ADR-007 D6, M1): birincilin 1. deneme kademesi ya da —
# birincil kapıda düştüğü için kademe seçilmediyse — adayın kendi diff'inden choose_verification.
TierSource = Literal["primary", "candidate"]
ShadowWinner = Literal["candidate", "primary", "tie", "none"]  # "none": tamamlanmamış deney
BlindWinner = Literal["primary", "candidate", "tie", "not_judged"]  # K4: kör hakem yok
SampleReason = Literal[
    "sampled",
    "disabled",
    "no_candidate",
    # require_cross_family=true iken tüm uygun adaylar denetçiyle aynı ailede (D5; bütçe harcanmaz).
    "cross_family",
    "category",
    "too_large",
    "precheck_failed",
    "daily_cap",
    "rate",
]
# Günlük tavana sayılan durumlar: LLM çağrısı yapılmış (ya da başlamış) deneyler. İstisna:
# llm_calls=0 olan "preempted" deney sayılmaz (store.shadow_usage; ADR-007 D4).
SHADOW_COUNTED_STATUSES: frozenset[str] = frozenset({"completed", "preempted", "error"})
# Terminal görev durumları (task_outcomes.final_state; D7).
TERMINAL_TASK_STATES: frozenset[TaskState] = frozenset(
    {TaskState.APPROVED, TaskState.ESCALATED, TaskState.SKIPPED}
)
# Çökme dayanıklı yer tutucu (D3.1): ShadowRunner iş BAŞLARKEN status="error" +
# status_reason="interrupted" satırını yazar, bitişte üzerine yazar; çökmede satır kalır ve deney
# günlük tavana sayılır. Başlangıçta tavan dolmuşsa iş "dropped" + "daily_cap" olur.
SHADOW_REASON_INTERRUPTED = "interrupted"
SHADOW_REASON_DAILY_CAP = "daily_cap"
# Başlangıç denetiminde gölge kapatılmışsa iş "dropped" + "disabled" olur (D3.1; tavana sayılmaz).
SHADOW_REASON_DISABLED = "disabled"
# Kademe → denetçi eşlemesinin anahtarları (skip kademesinde denetçi yok).
VerifierTier = Literal["light", "full"]
_SHA256_HEX = r"^[0-9a-f]{64}$"


class PrimaryFirstAttempt(BaseModel):
    """Birincil görevin 1. denemesinin karşılaştırmaya giren özeti (ShadowJob içinde taşınır)."""

    model_config = ConfigDict(extra="forbid")

    worker: ModelRef
    model_family: str
    model_name: str  # sağlayıcının bildirdiği somut model kimliği
    precheck_passed: bool
    gate_passed: bool | None = None
    # choose_verification sonucu; gölge denetçisi AYNI kademeyle çağrılır (K4 b). Kapı geçmediyse
    # kademe seçilmez → None; o zaman gölge kademeyi adayın diff'inden seçer (D6, tier_source).
    verify_tier: VerifyTier | None = None
    # 1. denemeyi denetleyen profil/model; gölge denetçisi aynısıdır. skip/None kademede None.
    verifier: ModelRef | None = None
    verifier_profile: str | None = None
    blocking_findings: int | None = Field(default=None, ge=0)
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    prompt_chars: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=0, ge=0)
    lines_changed: int = Field(default=0, ge=0)

    @property
    def first_pass(self) -> bool:
        return is_first_pass(
            precheck_passed=self.precheck_passed,
            gate_passed=self.gate_passed,
            verify_tier=self.verify_tier,
            blocking_findings=self.blocking_findings,
        )

    @model_validator(mode="after")
    def _verifier_iff_tier(self) -> Self:
        needs = self.verify_tier in ("light", "full")
        if needs != (self.verifier is not None):
            raise ValueError("verifier is given if and only if the tier is light/full")
        if self.verifier is not None and not self.verifier_profile:
            raise ValueError("verifier_profile is required when verifier is given")
        gate_ok = self.precheck_passed and self.gate_passed is True
        if gate_ok != (self.verify_tier is not None):
            raise ValueError("verify_tier is chosen if and only if precheck and gate both passed")
        return self


class ResolvedVerifier(BaseModel):
    """Kuyruğa girişte çözülmüş gölge denetçisi: profil adı + model + aile (ADR-007 D5, D6)."""

    model_config = ConfigDict(extra="forbid")

    profile: str = Field(min_length=1)
    model: ModelRef
    model_family: ModelFamily


class ShadowJob(BaseModel):
    """Gölge kuyruğundaki iş (bellekte; ADR-007 D3.1). Sonucu: ShadowExperimentRecord.

    **Politika anlık görüntüsü kuyruğa girişte dondurulur** (D5, D6): gölge boşta ve sonradan
    koşar, bu arada politika değişebilir (K6). Değerlendirmeyi etkileyen her şey işte taşınır —
    ``verification`` (kademe eşikleri, ``require_cross_family``, ``max_findings``,
    ``diff_char_budget``), projenin ``critical_paths``'i (``choose_verification`` girdisi) ve
    kademe başına çözülmüş denetçiler (``tier_verifiers``). Çalışma anındaki politika
    değerlendirmede **kullanılmaz** (yalnız günlük tavan/açık-kapalı denetimi güncel politikadan).

    ``primary.verify_tier`` None ise (birincil 1. deneme kapıda düştü) gölge kademesi adayın
    diff'inden ``choose_verification(contract, diff, verification, critical_paths)`` ile seçilir ve
    denetçi ``tier_verifiers[kademe]``'dir (D6, ``tier_source="candidate"``); bu yüzden iki kademe
    denetçisi de zorunludur. Aksi halde en az birincilin kademesinin denetçisi verilir ve
    birincilin 1. deneme denetçisiyle aynıdır. ``require_cross_family`` açıksa gerekli her denetçi
    adayın ve birincil işçinin ailesinden farklıdır (örnekleme ``cross_family`` ile eler, D5).
    """

    model_config = ConfigDict(extra="forbid")

    experiment_id: str = Field(min_length=1)
    run_id: str
    task_id: str
    project_name: str
    project_path: str
    project_lang: str
    task_category: TaskCategory
    contract: TaskContract
    base_commit: str = Field(min_length=1)
    pinned_ref: str  # refs/aios/lab/<experiment_id> (D2.2)
    baseline_key: str  # (base_sha, gates_hash) önbellek anahtarı (D6, ADR-001 K2)
    policy_revision: str | None = None
    candidate: ModelRef
    candidate_family: ModelFamily
    primary: PrimaryFirstAttempt
    # Birincil görevin nihai durumu ve toplam deneme sayısı (kayıtta yalnız bilgi amaçlı).
    primary_final_state: TaskState | None = None
    primary_attempts: int | None = Field(default=None, ge=1)
    # --- kuyruğa girişte dondurulan politika anlık görüntüsü (D5, D6)
    verification: VerificationPolicy
    critical_paths: list[str]
    tier_verifiers: dict[VerifierTier, ResolvedVerifier] = Field(
        default_factory=dict[VerifierTier, ResolvedVerifier]
    )
    variant: str = "default"
    enqueued_at: AwareDatetime

    @property
    def required_verifier_tiers(self) -> tuple[VerifierTier, ...]:
        """Değerlendirmede kullanılabilecek kademeler: birincil kademesi yoksa ikisi de."""
        tier = self.primary.verify_tier
        if tier is None:
            return ("light", "full")
        return (tier,) if tier != "skip" else ()

    @model_validator(mode="after")
    def _candidate_differs(self) -> Self:
        p = self.primary.worker
        if (p.provider, p.model) == (self.candidate.provider, self.candidate.model):
            raise ValueError(
                "candidate must not be the same (provider, model) as the primary worker"
            )
        return self

    @model_validator(mode="after")
    def _frozen_verifiers(self) -> Self:
        needed = self.required_verifier_tiers
        missing = [t for t in needed if t not in self.tier_verifiers]
        if missing:
            raise ValueError(f"tier_verifiers missing (frozen at enqueue): {missing}")
        tier = self.primary.verify_tier
        if tier in ("light", "full"):
            tv = self.tier_verifiers[tier]
            if tv.model != self.primary.verifier or self.primary.verifier_profile != tv.profile:
                raise ValueError("shadow verifier must match the primary's first-attempt verifier")
        if self.verification.require_cross_family:
            for t in needed:
                fam = self.tier_verifiers[t].model_family
                if fam == self.candidate_family:
                    raise ValueError(
                        f"cross-family: {t} verifier is in the same family as the candidate"
                    )
                if fam == self.primary.model_family:
                    raise ValueError(
                        f"cross-family: {t} verifier is in the same family as the primary worker"
                    )
        return self


class SampleDecision(BaseModel):
    """Saf örnekleme kararı (``lab/shadow_policy.should_sample``; D5)."""

    model_config = ConfigDict(extra="forbid")

    sample: bool
    reason: SampleReason
    candidate: ModelRef | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.sample != (self.reason == "sampled"):
            raise ValueError("sample=True only with reason='sampled'")
        if self.sample and self.candidate is None:
            raise ValueError("a sampled experiment must have a candidate")
        return self


class ShadowExperimentRecord(BaseModel):
    """lab.db ``shadow_experiments`` satırı (göç 3) — sütunlar alan adlarıyla birebir.

    Eşleştirme (K4 b): birincil 1. deneme ↔ aday tek deneme, ikisi de ``is_first_pass`` ile; gölge
    denetçisi birincilinkiyle aynı profil/model ve aynı kademe (``verify_tier``).
    """

    model_config = ConfigDict(extra="forbid")

    experiment_id: str = Field(min_length=1)
    run_id: str
    task_id: str
    project_name: str
    project_lang: str
    task_category: TaskCategory
    policy_revision: str | None = None
    variant: str = "default"
    status: ShadowStatus
    # skipped_quota / error / dropped / preempted nedeni (etiket; içerik değil).
    status_reason: str | None = None
    # Adayın değerlendirildiği kademe (skip → gölge denetçisi çağrılmaz). tier_source="primary":
    # birincilin 1. deneme kademesi; "candidate": birincilin kademesi yoktu (kapıda düştü), adayın
    # diff'inden choose_verification (D6). Kademe kullanılmadıysa ikisi de None.
    verify_tier: VerifyTier | None = None
    tier_source: TierSource | None = None
    # Adayın kendi diff'i için choose_verification sonucu (kapı geçtiyse; ADR-001 K3–K6 dışı,
    # yalnız kayıt). verify_tier'dan farklıysa deney "kademe uyuşmazlığı" ile işaretlenir.
    candidate_tier_would_be: VerifyTier | None = None
    verifier_provider: str | None = None
    verifier_model: str | None = None
    # --- birincil (1. deneme)
    primary_provider: str
    primary_model: str
    primary_family: str
    primary_first_pass: bool
    primary_gate_passed: bool | None = None
    primary_blocking_findings: int | None = Field(default=None, ge=0)
    primary_tokens_in: int | None = Field(default=None, ge=0)
    primary_tokens_out: int | None = Field(default=None, ge=0)
    primary_prompt_chars: int = Field(default=0, ge=0)
    primary_duration_ms: int = Field(default=0, ge=0)
    primary_lines_changed: int = Field(default=0, ge=0)
    primary_final_state: TaskState | None = None  # bilgi amaçlı (aday tek denemeli)
    primary_attempts: int | None = Field(default=None, ge=1)
    # --- aday (tek deneme; tamamlanmamış deneyde None)
    candidate_provider: str
    candidate_model: str
    candidate_family: str
    candidate_first_pass: bool | None = None
    candidate_precheck_passed: bool | None = None
    candidate_gate_passed: bool | None = None
    candidate_blocking_findings: int | None = Field(default=None, ge=0)
    candidate_minor_findings: int | None = Field(default=None, ge=0)
    candidate_failure_tag: FailureTag | None = None
    # İşçi + denetçi toplamı; herhangi biri bilinmiyorsa None (uydurulmaz).
    candidate_tokens_in: int | None = Field(default=None, ge=0)
    candidate_tokens_out: int | None = Field(default=None, ge=0)
    candidate_prompt_chars: int = Field(default=0, ge=0)
    candidate_duration_ms: int = Field(default=0, ge=0)
    candidate_lines_changed: int = Field(default=0, ge=0)
    # Bu deneyin yaptığı gölge LLM çağrısı (işçi + denetçi), günlük bütçeye sayılır.
    llm_calls: int = Field(default=0, ge=0, le=SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT)
    winner: ShadowWinner = "none"
    blind_winner: BlindWinner = "not_judged"
    # Deneyin BAŞLAMA anı (ShadowRunner işi kuyruktan aldığı an; kuyruğa girme değil). Hiç
    # başlamayan ``dropped`` deneyde düşürülme anı. Günlük tavan (shadow_usage) bu ana göre sayar;
    # başlangıçta yazılan yer tutucu (error/interrupted) ve bitiş kaydı aynı created_at'i taşır.
    created_at: AwareDatetime
    finished_at: AwareDatetime | None = None

    @property
    def tier_mismatch(self) -> bool:
        """Adayın kendi kademesi değerlendirildiği kademeden farklı (istatistikte işaretlenir)."""
        return (
            self.candidate_tier_would_be is not None
            and self.verify_tier is not None
            and self.candidate_tier_would_be != self.verify_tier
        )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.blind_winner != "not_judged":
            raise ValueError("no blind judge (ADR-007 K4 b); blind_winner='not_judged'")
        if self.verify_tier in (None, "skip") and self.llm_calls > 1:
            raise ValueError(
                "a verifier-less (skip/no-tier) experiment makes at most 1 shadow call"
            )
        if self.status in ("skipped_quota", "dropped") and self.llm_calls != 0:
            raise ValueError(f"a {self.status} experiment made no LLM calls (llm_calls=0)")
        if self.tier_source == "primary" and self.primary_gate_passed is not True:
            raise ValueError("tier_source='primary' only if the primary gate passed")
        if (self.verify_tier is None) != (self.tier_source is None):
            raise ValueError("verify_tier and tier_source are given together")
        if self.candidate_tier_would_be is not None and self.candidate_gate_passed is not True:
            raise ValueError("candidate_tier_would_be only if the candidate gate passed")
        if self.tier_source == "candidate":
            if self.primary_gate_passed is True or self.primary_first_pass:
                raise ValueError("tier_source='candidate' only if the primary failed the gate")
            if self.verify_tier != self.candidate_tier_would_be:
                raise ValueError(
                    "when tier_source='candidate', verify_tier is the candidate's tier"
                )
        if self.status != "completed":
            if self.winner != "none":
                raise ValueError("an incomplete experiment has no winner (winner='none')")
            return self
        if self.candidate_precheck_passed is None or self.candidate_first_pass is None:
            raise ValueError("a completed experiment requires the candidate result")
        # Kademe temsili: "skip" seçilmiş kademedir (denetçisiz); None = hiç kademe seçilmedi
        # (iki taraf da kapıda düştü / aday kapıya ulaşmadı).
        if self.candidate_precheck_passed is False and self.candidate_gate_passed is not None:
            raise ValueError(
                "if the candidate failed precheck the gate does not run "
                "(candidate_gate_passed=None)"
            )
        if self.candidate_gate_passed is True and self.verify_tier is None:
            raise ValueError(
                "a candidate that passed the gate is evaluated at a tier; primary skip -> 'skip'"
            )
        # primary_gate_passed ∧ verify_tier ⇒ tier_source="primary": yukarıdaki iki kuraldan çıkar
        # (verify_tier ⇔ tier_source; "candidate" yalnız birincil kapıda düştüyse) — testli.
        if self.llm_calls < 1:
            raise ValueError("a completed experiment made at least one (worker) call")
        if self.candidate_gate_passed is True and self.verify_tier in ("light", "full"):
            if self.candidate_blocking_findings is None:
                raise ValueError("a completed verified experiment requires the verifier result")
            if self.llm_calls != SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT:
                raise ValueError(
                    "a completed verified experiment makes 2 calls (worker + verifier)"
                )
        if self.candidate_gate_passed is True and self.candidate_tier_would_be is None:
            raise ValueError("the choose_verification tier of a gate-passing candidate is recorded")
        expected = is_first_pass(
            precheck_passed=self.candidate_precheck_passed,
            gate_passed=self.candidate_gate_passed,
            verify_tier=self.verify_tier,
            blocking_findings=self.candidate_blocking_findings,
        )
        if self.candidate_first_pass != expected:
            raise ValueError(
                "candidate_first_pass is inconsistent with the is_first_pass definition"
            )
        if self.winner != compare_first_pass(self.primary_first_pass, self.candidate_first_pass):
            raise ValueError("winner is inconsistent with the first_pass comparison")
        return self


ShadowStubStatus = Literal["error", "dropped", "skipped_quota"]


def shadow_stub_record(
    job: ShadowJob,
    *,
    status: ShadowStubStatus,
    status_reason: str,
    at: datetime,
    llm_calls: int = 0,
    verify_tier: VerifyTier | None = None,
    tier_source: TierSource | None = None,
    verifier: ModelRef | None = None,
    candidate_precheck_passed: bool | None = None,
    candidate_gate_passed: bool | None = None,
    candidate_tier_would_be: VerifyTier | None = None,
) -> ShadowExperimentRecord:
    """Aday sonucu olmayan deney satırı (D3.1, D3.5): çökme yer tutucusu (``error`` +
    ``interrupted``, ``at`` = başlama anı), ``dropped`` (``at`` = düşürülme anı) ya da
    ``skipped_quota``. ``*_model`` alanları ``ModelRef`` takma adıdır (somut model kimliği çağrıdan
    önce bilinmez).

    Denetçi çağrısından önceki güncelleme (``llm_calls=2``) kademe alanlarını taşır; kademesiz
    satırda ``llm_calls=2`` geçersizdir. İsteğe bağlı kademe parametreleri:

    - ``tier_source="primary"``: ``verify_tier`` = birincilin 1. deneme kademesi
      (``job.primary.verify_tier``; birincil kapıyı geçmiş olmalı), ``verifier`` = o kademenin
      denetçisi. Aday kapıyı geçtiyse ``candidate_precheck_passed=True``,
      ``candidate_gate_passed=True`` ve ``candidate_tier_would_be`` (adayın kendi kademesi) verilir.
    - ``tier_source="candidate"`` (birincil kapıda düştü): ``candidate_precheck_passed=True``,
      ``candidate_gate_passed=True``, ``candidate_tier_would_be`` zorunlu ve ``verify_tier`` ona
      eşit; ``verifier`` = ``job.tier_verifiers[verify_tier].model`` (``skip`` değilse).
    """
    p = job.primary
    return ShadowExperimentRecord(
        experiment_id=job.experiment_id,
        run_id=job.run_id,
        task_id=job.task_id,
        project_name=job.project_name,
        project_lang=job.project_lang,
        task_category=job.task_category,
        policy_revision=job.policy_revision,
        variant=job.variant,
        status=status,
        status_reason=status_reason,
        primary_provider=p.worker.provider,
        primary_model=p.worker.model,
        primary_family=p.model_family,
        primary_first_pass=p.first_pass,
        primary_gate_passed=p.gate_passed,
        primary_blocking_findings=p.blocking_findings,
        primary_tokens_in=p.tokens_in,
        primary_tokens_out=p.tokens_out,
        primary_prompt_chars=p.prompt_chars,
        primary_duration_ms=p.duration_ms,
        primary_lines_changed=p.lines_changed,
        primary_final_state=job.primary_final_state,
        primary_attempts=job.primary_attempts,
        candidate_provider=job.candidate.provider,
        candidate_model=job.candidate.model,
        candidate_family=job.candidate_family,
        verify_tier=verify_tier,
        tier_source=tier_source,
        verifier_provider=None if verifier is None else verifier.provider,
        verifier_model=None if verifier is None else verifier.model,
        candidate_precheck_passed=candidate_precheck_passed,
        candidate_gate_passed=candidate_gate_passed,
        candidate_tier_would_be=candidate_tier_would_be,
        llm_calls=llm_calls,
        created_at=at,
    )


def compare_first_pass(primary: bool, candidate: bool) -> ShadowWinner:
    """Kazanan yalnız kaliteye göre (D6): aday > birincil → candidate, < → primary, = → tie."""
    if candidate == primary:
        return "tie"
    return "candidate" if candidate else "primary"


# --- görev sonucu ve devre olayları (lab.db göç 3) ----------------------------------------------


class TaskOutcome(BaseModel):
    """lab.db ``task_outcomes`` satırı: görev terminal olunca bir kez (upsert; D7)."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    task_id: str
    project_name: str
    project_lang: str
    task_category: TaskCategory
    assigned_profile: str
    policy_revision: str | None = None
    final_state: TaskState  # yalnız TERMINAL_TASK_STATES
    attempts: int = Field(ge=0)
    escalation_reason: EscalationReason | None = None
    first_verify_tier: VerifyTier | None = None
    # Onaydan sonra staging kapısında düştü (ADR-005 D4/D9; ADR-007 eksik 4).
    staging_failed: bool = False
    # 1. denemenin is_first_pass sonucu (C adımı doldurur; eski/eksik kayıtta None).
    first_pass: bool | None = None
    finished_at: AwareDatetime

    @model_validator(mode="after")
    def _terminal(self) -> Self:
        if self.final_state not in TERMINAL_TASK_STATES:
            raise ValueError("final_state must be terminal (APPROVED/ESCALATED/SKIPPED)")
        return self


class CircuitEvent(BaseModel):
    """lab.db ``circuit_events`` satırı (salt ekleme, 180 gün saklanır; D7)."""

    model_config = ConfigDict(extra="forbid")

    id: int | None = None  # AUTOINCREMENT; yazarken None
    provider: str
    from_state: CircuitState
    to_state: CircuitState
    reason: ErrorKind
    quota_scope: QuotaScope | None = None
    cooldown_until: AwareDatetime | None = None
    at: AwareDatetime


# --- istatistik (ADR-007 D8; saf lab/stats.py hesaplar) -----------------------------------------


class Rate(BaseModel):
    """k/n oranı + Wilson %95 güven aralığı. n == 0 → value/ci None."""

    model_config = ConfigDict(extra="forbid")

    k: int = Field(ge=0)
    n: int = Field(ge=0)
    value: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    insufficient_data: bool = False  # n < min_samples_display

    @model_validator(mode="after")
    def _k_le_n(self) -> Self:
        if self.k > self.n:
            raise ValueError("k must not exceed n")
        if self.n == 0 and self.value is not None:
            raise ValueError("there is no value when n == 0")
        return self


class StatsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_samples_display: int = Field(default=10, ge=1)
    min_samples_advise: int = Field(default=20, ge=1)
    z: float = 1.96  # Wilson %95 (tek kaynak; ``lab/stats.wilson`` varsayılan taşımaz)
    # Kategori başına "son N full denetim" penceresi (D8 ``full_verify``; danışman R2).
    recent_full_window: int = Field(default=20, ge=1)

    @model_validator(mode="after")
    def _advise_ge_display(self) -> Self:
        if self.min_samples_advise < self.min_samples_display:
            raise ValueError("min_samples_advise must be >= min_samples_display (K8 b)")
        return self


class StatsInput(BaseModel):
    """Depo (I/O) süzgeçlenmiş ham satırları verir; metrikleri saf modül hesaplar (D8)."""

    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    window_days: int | None = None  # yalnız etiket; pencereyi depo uygular
    # None: tüm revizyonlar; POLICY_REVISION_UNKNOWN (contracts/config): yalnız revizyonu
    # bilinmeyen (NULL) satırlar.
    policy_revision: str | None = None
    # Sözleşme doğrulayıcısını geçmediği için atlanan bozuk satır sayısı (tüm tablolar; D7).
    skipped_rows: int = Field(default=0, ge=0)
    telemetry: list[ExecutionTelemetry] = Field(default_factory=list[ExecutionTelemetry])
    outcomes: list[TaskOutcome] = Field(default_factory=list[TaskOutcome])
    experiments: list[ShadowExperimentRecord] = Field(default_factory=list[ShadowExperimentRecord])
    circuit_events: list[CircuitEvent] = Field(default_factory=list[CircuitEvent])


class StatsSlice(BaseModel):
    """Kırılım dilimi: (project_lang, task_category, role, provider, model_name, profile_name)."""

    model_config = ConfigDict(extra="forbid")

    project_lang: str | None = None
    task_category: str | None = None
    role: str | None = None
    provider: str | None = None
    model_name: str | None = None
    profile_name: str | None = None  # None → "bilinmiyor" (göç 2 öncesi satırlar)
    calls: int = Field(ge=0)
    fpy: Rate | None = None
    success: Rate | None = None
    retry_amplification: float | None = None
    scope_discipline: Rate | None = None
    schema_reliability: Rate | None = None
    tokens_known: int = Field(default=0, ge=0)
    tokens_unknown: int = Field(default=0, ge=0)
    avg_tokens_in: float | None = None
    median_tokens_in: float | None = None
    avg_tokens_out: float | None = None
    median_tokens_out: float | None = None
    avg_prompt_chars: float | None = None
    avg_duration_ms: float | None = None
    median_duration_ms: float | None = None
    p90_duration_ms: float | None = None
    insufficient_data: bool = False


class CrossFamilyRate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_family: str
    verifier_family: str
    catch_rate: Rate  # blocking_findings > 0 olan denetim / denetim


class ShadowLeaderboardRow(BaseModel):
    """Aday × birincil (× kategori) gölge özeti; eşleştirme K4 b tanımıyla."""

    model_config = ConfigDict(extra="forbid")

    candidate_provider: str
    candidate_model: str
    primary_provider: str
    primary_model: str
    task_category: str | None = None
    n: int = Field(ge=0)  # tamamlanan deney
    parity: Rate  # candidate_first_pass >= primary_first_pass
    candidate_fpy: Rate
    primary_fpy: Rate
    both_failed: int = Field(default=0, ge=0)
    # McNemar kesin (eşleştirilmiş işaret) testi: b = yalnız aday geçti, c = yalnız birincil geçti.
    discordant_candidate: int = Field(default=0, ge=0)
    discordant_primary: int = Field(default=0, ge=0)
    mcnemar_p: float | None = None
    median_token_ratio: float | None = None  # aday/birincil; iki taraf da token bildirdiyse
    token_ratio_n: int = Field(default=0, ge=0)  # medyanın dayandığı deney sayısı
    # Kademe uyuşmazlıklı (adayın kendi kademesi ≠ değerlendirme kademesi) deney sayısı; bu
    # deneyler eşleştirmeden çıkarılmaz, yalnız işaretlenir (D8).
    tier_mismatch: int = Field(default=0, ge=0)
    insufficient_data: bool = False

    @model_validator(mode="after")
    def _counts_le_n(self) -> Self:
        if self.token_ratio_n > self.n or self.tier_mismatch > self.n:
            raise ValueError("token_ratio_n and tier_mismatch must not exceed n")
        return self


class CircuitSummary(BaseModel):
    """Sağlayıcı başına devre özeti. ``open_seconds`` yalnız **kapanmış** açık aralıkların
    toplamıdır (snapshot duvar saatine bağlı değil); hâlâ açıksa açılış anı ``open_since``'tedir
    (süreyi gösterimde istemci hesaplar)."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    opened: int = Field(ge=0)
    by_reason: dict[str, int] = Field(default_factory=dict[str, int])
    open_seconds: float = Field(default=0.0, ge=0.0)
    open_since: AwareDatetime | None = None


class TierMissByCategory(BaseModel):
    """Kategori × kademe kaçırma: ``staging_failed`` / staging'e ulaşan görev (D8 tanımı)."""

    model_config = ConfigDict(extra="forbid")

    tier: Literal["skip", "light"]
    task_category: str
    miss: Rate


class FullVerifyStreak(BaseModel):
    """Kategori başına ``full`` denetimler (birincil kanal, ``blocking_findings`` bilinen)."""

    model_config = ConfigDict(extra="forbid")

    task_category: str
    full_verifications: int = Field(ge=0)
    recent_window: int = Field(ge=1)  # StatsParams.recent_full_window
    recent_n: int = Field(ge=0)  # min(recent_window, full_verifications)
    recent_blocking: int = Field(ge=0)  # son recent_n denetimde blocking toplamı
    # En yeni denetimden geriye, blocking == 0 olan ardışık denetim sayısı.
    zero_streak: int = Field(ge=0)


class ProviderCallStats(BaseModel):
    """(profil, sağlayıcı) başına birincil çağrı sayısı ve ``failure_tag`` dağılımı."""

    model_config = ConfigDict(extra="forbid")

    profile_name: str | None = None
    provider: str
    calls: int = Field(ge=0)
    failure_tags: dict[str, int] = Field(default_factory=dict[str, int])  # "none" hariç


class CategoryEscalation(BaseModel):
    """Kategori × eskalasyon nedeni; payda denenmiş (``attempts > 0``) görev."""

    model_config = ConfigDict(extra="forbid")

    task_category: str
    attempted: int = Field(ge=0)
    by_reason: dict[str, int] = Field(default_factory=dict[str, int])


class LabStatsSnapshot(BaseModel):
    """``GET /api/lab/stats`` yanıtı; aynı girdi → bayt bayt aynı snapshot (``snapshot_hash``)."""

    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    window_days: int | None = None
    policy_revision: str | None = None
    params: StatsParams = Field(default_factory=StatsParams)
    slices: list[StatsSlice] = Field(default_factory=list[StatsSlice])
    cross_family: list[CrossFamilyRate] = Field(default_factory=list[CrossFamilyRate])
    shadow: list[ShadowLeaderboardRow] = Field(default_factory=list[ShadowLeaderboardRow])
    escalation_reasons: dict[str, int] = Field(default_factory=dict[str, int])
    # Kademe kaçırma (ADR-001 Sonuçlar): first_verify_tier ∈ {skip, light} ∧ staging_failed.
    tier_miss: dict[str, Rate] = Field(default_factory=dict[str, Rate])
    circuit: list[CircuitSummary] = Field(default_factory=list[CircuitSummary])
    # Danışman (D9) toplamları — metrik tanımı tek yerde (lab/stats.py).
    tier_miss_by_category: list[TierMissByCategory] = Field(
        default_factory=list[TierMissByCategory]
    )
    full_verify: list[FullVerifyStreak] = Field(default_factory=list[FullVerifyStreak])
    provider_calls: list[ProviderCallStats] = Field(default_factory=list[ProviderCallStats])
    escalation_by_category: list[CategoryEscalation] = Field(
        default_factory=list[CategoryEscalation]
    )
    # Mimar profili (ADR-006 D10) çağrılarında timeout oranı.
    architect_timeout: Rate = Field(default_factory=lambda: Rate(k=0, n=0))
    # StatsInput.skipped_rows aynen (bozuk satır atlandı; veri eksik olabilir uyarısı).
    skipped_rows: int = Field(default=0, ge=0)
    snapshot_hash: str = ""


# --- danışman (ADR-007 D9; saf lab/advisor.py, 0 token) -----------------------------------------

AdvisorRuleId = Literal["R1", "R1b", "R2", "R3", "R4", "CTX"]


class AdvisorParams(BaseModel):
    """Kural eşikleri (D9). Sabit varsayılanlar; birim testli."""

    model_config = ConfigDict(extra="forbid")

    min_samples_advise: int = Field(default=20, ge=1)
    r1_max_p: float = 0.10
    r1_min_fpy_gain: float = 0.15
    r1b_min_parity: float = 0.90
    r1b_max_token_ratio: float = 0.7
    r2_quiet_window: int = 20  # son N full denetimde 0 blocking → light önerisi
    r2_max_miss_rate: float = 0.10
    r2_raise_min_n: int = 40
    r2_raise_factor: float = 1.5
    r2_skip_ceiling: int = 120
    r2_light_ceiling: int = 400
    r3_primary_fail_rate: float = 0.30
    r3_fallback_ok_rate: float = 0.10
    r4_min_schema_reliability: float = 0.80
    r4_escalation_share: float = 0.30
    r4_architect_timeout_rate: float = 0.20
    r4_unknown_tokens_rate: float = 0.50


class PolicyMutation(BaseModel):
    """Tek bir YAML yolu değişikliği; ``old_value``/``new_value`` YAML metnidir (D9)."""

    model_config = ConfigDict(extra="forbid")

    mutation_id: str = Field(min_length=1)
    # Aynı grup atomik uygulanır (ör. yeni lab_* profili + yönlendirme).
    group_id: str | None = None
    rule_id: AdvisorRuleId
    yaml_path: str = Field(min_length=1)
    old_value: str | None = None  # None: yol henüz yok (yeni profil)
    new_value: str
    supporting_metric: str
    window: str
    based_on_policy_revision: str
    expected_impact: str
    risk: str
    rollback_hint: str


class ContextSuggestion(BaseModel):
    """Deterministik öneri; Markdown üretilmez, dosyaya yazılmaz (D9)."""

    model_config = ConfigDict(extra="forbid")

    target_project: str
    reason: str
    paths: list[str] = Field(default_factory=list[str])


class AdvisorWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: AdvisorRuleId
    message: str
    metric: str


class AdvisorReport(BaseModel):
    """Aynı snapshot + politika + ``AdvisorParams`` → aynı rapor; ``report_id`` =
    sha256(snapshot_hash + policy_revision + sha256(params JSON))[:16]. Oluşturma anı raporda
    değil, ``advisor_reports`` satırındadır."""

    model_config = ConfigDict(extra="forbid")

    report_id: str = Field(min_length=1)
    based_on_policy_revision: str
    snapshot_hash: str
    executive_summary: str
    mutations: list[PolicyMutation] = Field(default_factory=list[PolicyMutation])
    context_suggestions: list[ContextSuggestion] = Field(default_factory=list[ContextSuggestion])
    warnings: list[AdvisorWarning] = Field(default_factory=list[AdvisorWarning])
    insufficient_data_slices: int = Field(default=0, ge=0)


# --- politika revizyonları (runs.db göç 4; ADR-007 D10) -----------------------------------------

PolicySource = Literal["advisor", "rollback", "manual_toggle"]


class PolicyDiffEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    yaml_path: str
    old_value: str | None = None
    new_value: str | None = None


class PolicyRevision(BaseModel):
    """runs.db ``policy_revisions`` satırı; ``diff`` sütunda ``diff_json`` olarak saklanır."""

    model_config = ConfigDict(extra="forbid")

    revision: str = Field(min_length=1)
    parent_revision: str | None = None
    applied_at: AwareDatetime
    source: PolicySource
    report_id: str | None = None
    diff: list[PolicyDiffEntry] = Field(default_factory=list[PolicyDiffEntry])
    file_sha256: str = Field(pattern=_SHA256_HEX)
    backup_path: str | None = None
    summary: str = ""

    @field_validator("revision", "parent_revision")
    @classmethod
    def _not_unknown_marker(cls, v: str | None) -> str | None:
        return reject_unknown_revision(v)

    @model_validator(mode="after")
    def _report_only_for_advisor(self) -> Self:
        if (self.source == "advisor") != (self.report_id is not None):
            raise ValueError(
                "report_id is present if and only if the revision has source='advisor'"
            )
        return self


# --- REST gövde/yanıt modelleri (D11; uçlar D adımında) -----------------------------------------


class ShadowStatusResponse(BaseModel):
    enabled: bool
    today_count: int = Field(ge=0)
    max_per_day: int = Field(ge=0)
    today_llm_calls: int = Field(default=0, ge=0)
    # Bugünkü gölge token toplamı (bilinen değerler); bilinmeyen deney sayısı ayrıca.
    today_tokens_in: int = Field(default=0, ge=0)
    today_tokens_out: int = Field(default=0, ge=0)
    today_tokens_unknown: int = Field(default=0, ge=0)
    queue_len: int = Field(ge=0)
    running: str | None = None  # çalışan deneyin experiment_id'si
    last_skip_reason: str | None = None


class ShadowExperimentPage(BaseModel):
    items: list[ShadowExperimentRecord]
    # Süzgece uyan satır sayısı (bozuklar dahil); skipped_rows: bu sayfada doğrulanamayıp atlanan.
    total: int = Field(ge=0)
    skipped_rows: int = Field(default=0, ge=0)
    leaderboard: list[ShadowLeaderboardRow] = Field(default_factory=list[ShadowLeaderboardRow])


class PolicyDocument(BaseModel):
    """Diskteki politika. `live_revision`: daemonun YENİ koşular için kullandığı (bellekteki)
    politikanın revizyonu; `revision`'dan farklıysa dosya elle düzenlenmiş (ya da canlıya geçiş
    başarısız olmuş) demektir — bir sonraki apply/toggle ya da yeniden başlatmada eşitlenir."""

    revision: str
    sha256: str
    text: str
    live_revision: str | None = None


class PolicyRevisionList(BaseModel):
    items: list[PolicyRevision]


class PolicyApplyRequest(BaseModel):
    """K5 a — tek tek onay: istek tam olarak **bir** mutasyon ya da **bir** ``group_id`` grubudur.

    Sözleşme yalnız biçimi denetler (grup yoksa tek kimlik, yinelenen kimlik yok); kimliklerin
    gruptaki mutasyonlarla birebir eşleşmesini ``lab/policy_manager`` (V) rapora bakarak denetler.
    """

    model_config = ConfigDict(extra="forbid")

    report_id: str = Field(min_length=1)
    mutation_ids: list[str] = Field(min_length=1)
    group_id: str | None = Field(default=None, min_length=1)
    base_revision: str
    base_sha256: str = Field(pattern=_SHA256_HEX)

    @model_validator(mode="after")
    def _single_unit(self) -> Self:
        if len(set(self.mutation_ids)) != len(self.mutation_ids):
            raise ValueError("mutation_ids must not repeat")
        if self.group_id is None and len(self.mutation_ids) != 1:
            raise ValueError(
                "an ungrouped apply takes exactly one mutation (K5 a: approve one by one)"
            )
        return self


class ShadowToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    sample_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    max_per_day: int | None = Field(default=None, ge=0, le=50)
    base_revision: str
    base_sha256: str = Field(pattern=_SHA256_HEX)


class AdvisorAnalyzeRequest(BaseModel):
    """``POST /api/lab/advisor/analyze`` gövdesi: danışmanın bakacağı veri penceresi."""

    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    days: int = Field(default=30, ge=1, le=365)
    revision: str | None = None  # None: tüm revizyonlar; POLICY_REVISION_UNKNOWN: bilinmeyenler


class PolicyRollbackRequest(BaseModel):
    """``POST /api/lab/policy/rollback/{revision}`` gövdesi: iyimser kilit zorunludur (D10.8)."""

    model_config = ConfigDict(extra="forbid")

    base_revision: str
    base_sha256: str = Field(pattern=_SHA256_HEX)


class PolicyApplyResponse(BaseModel):
    """Başarılı apply/rollback/toggle yanıtı: yeni revizyon kaydı + yazılan dosyanın görüntüsü."""

    revision: PolicyRevision
    document: PolicyDocument
