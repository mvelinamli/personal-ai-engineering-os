"""Gölge deney örnekleme ve değerlendirme kuralları — SAF (ADR-007 D1, D5, D6, D12).

I/O yok, LLM yok (0 token), saat/rastgelelik yok, asyncio yok, ``datetime`` yok. Yalnız
``contracts/`` ve izinli stdlib. Aynı girdi → aynı karar: örnekleme ve aday seçimi
``sha256(salt + kimlikler)`` ile deterministiktir (K3).

``choose_verification`` ``core/control_loop``'tadır ve ``lab/`` ``core/``'u import edemez
(D12): gölge çalıştırıcı (``core/shadow_runner``) onu çağırır ve sonucu (``candidate_tier``)
buradaki saf ``evaluation_tier``'a parametre olarak verir.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

from aios_daemon.contracts.blackboard import TaskContract
from aios_daemon.contracts.config import ModelRef, RoutingPolicy
from aios_daemon.contracts.control import VerifyTier
from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.lab import (
    PrimaryFirstAttempt,
    ResolvedVerifier,
    SampleDecision,
    ShadowJob,
    ShadowWinner,
    TierSource,
    VerifierTier,
    compare_first_pass,
    is_first_pass,
)

# Birincilin kademe başına kullandığı denetçi profili (core/agents.AgentRunner.verify ile aynı ad).
TIER_PROFILES: dict[VerifierTier, str] = {"light": "verifier_light", "full": "verifier_full"}
_HASH_SPACE = 2**32


def _hash32(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def sample_fraction(salt: str, run_id: str, task_id: str) -> float:
    """``int(sha256(f"{salt}:{run_id}:{task_id}")[:8], 16) / 2**32`` ∈ [0, 1) (D5)."""
    return _hash32(f"{salt}:{run_id}:{task_id}") / _HASH_SPACE


def pick_candidate(eligible: list[ModelRef], salt: str, run_id: str, task_id: str) -> ModelRef:
    """D1 tek tanım: ``uygunlar[sha256(f"{salt}:{run_id}:{task_id}:candidate")[:8] mod n]``."""
    if not eligible:
        raise ValueError("no eligible candidate")
    return eligible[_hash32(f"{salt}:{run_id}:{task_id}:candidate") % len(eligible)]


def resolve_tier_verifiers(
    policy: RoutingPolicy,
    primary: PrimaryFirstAttempt,
    provider_families: Mapping[str, ModelFamily],
) -> dict[VerifierTier, ResolvedVerifier] | None:
    """Kuyruğa girişte dondurulacak gölge denetçileri (D3.1, D6). ``None`` → çözülemedi.

    - Birincil kademesi ``skip`` → denetçi yok (``{}``).
    - ``light``/``full`` → birincilin 1. deneme denetçisi (aynı profil ve model).
    - Kademe yok (birincil kapıda düştü) → iki kademe için de politika anlık görüntüsündeki
      ``verifier_light``/``verifier_full`` profilinin zincirinden ilk ailesi bilinen model;
      ``require_cross_family`` açıksa birincil işçi ailesi dışlanır (birincilin o kademede
      kullanacağı eşlemeyle aynı kural).
    """
    tier = primary.verify_tier
    if tier == "skip":
        return {}
    if tier is not None:
        ref, profile = primary.verifier, primary.verifier_profile
        if ref is None or not profile:
            return None
        family = provider_families.get(ref.provider)
        if family is None:
            return None
        return {tier: ResolvedVerifier(profile=profile, model=ref, model_family=family)}
    exclude = {primary.model_family} if policy.verification.require_cross_family else set[str]()
    out: dict[VerifierTier, ResolvedVerifier] = {}
    for t, name in TIER_PROFILES.items():
        spec = policy.profiles.get(name)
        if spec is None:
            return None
        found: ResolvedVerifier | None = None
        for ref in spec.chain():
            family = provider_families.get(ref.provider)
            if family is not None and family not in exclude:
                found = ResolvedVerifier(profile=name, model=ref, model_family=family)
                break
        if found is None:
            return None
        out[t] = found
    return out


def _decision(reason: str, candidate: ModelRef | None = None) -> SampleDecision:
    return SampleDecision.model_validate(
        {"sample": reason == "sampled", "reason": reason, "candidate": candidate}
    )


def should_sample(
    policy: RoutingPolicy,
    task: TaskContract,
    primary: PrimaryFirstAttempt,
    today_count: int,
    salt: str,
    provider_families: Mapping[str, ModelFamily],
    *,
    run_id: str,
) -> SampleDecision:
    """Örnekleme kararı (D5; sıra ADR ile aynı). ``policy`` koşunun politika anlık görüntüsü;
    ``today_count`` = bugün (UTC) başlamış ve tavana sayılan deney + kuyrukta bekleyen iş.

    1. ``shadow_enabled`` → ``disabled``
    2. birincilden farklı, ailesi bilinen aday yok ya da değerlendirme denetçisi çözülemedi
       → ``no_candidate``
    3. ``require_cross_family`` ∧ kademe ``skip`` değil: denetçi(ler)le aynı ailedeki adaylar
       elenir; kalmazsa ``cross_family`` (LLM çağrısından önce; bütçe harcanmaz)
    4. kategori ``shadow_categories`` dışı → ``category``
    5. birincil diff > ``shadow_max_changed_lines`` → ``too_large``
    6. birincil 1. deneme precheck'i geçmedi → ``precheck_failed``
    7. ``today_count >= shadow_max_per_day`` → ``daily_cap``
    8. ``sample_fraction >= shadow_sample_rate`` → ``rate``
    """
    lab = policy.lab_experiments
    if not lab.shadow_enabled:
        return _decision("disabled")
    worker = (primary.worker.provider, primary.worker.model)
    eligible = [
        c
        for c in lab.candidates
        if (c.provider, c.model) != worker and c.provider in provider_families
    ]
    if not eligible:
        return _decision("no_candidate")
    verifiers = resolve_tier_verifiers(policy, primary, provider_families)
    if verifiers is None:
        return _decision("no_candidate")
    if policy.verification.require_cross_family and primary.verify_tier != "skip":
        families = {v.model_family for v in verifiers.values()}
        eligible = [c for c in eligible if provider_families[c.provider] not in families]
        if not eligible:
            return _decision("cross_family")
    if task.task_category not in lab.shadow_categories:
        return _decision("category")
    if primary.lines_changed > lab.shadow_max_changed_lines:
        return _decision("too_large")
    if not primary.precheck_passed:
        return _decision("precheck_failed")
    if today_count >= lab.shadow_max_per_day:
        return _decision("daily_cap")
    if sample_fraction(salt, run_id, task.task_id) >= lab.shadow_sample_rate:
        return _decision("rate")
    return _decision("sampled", pick_candidate(eligible, salt, run_id, task.task_id))


# --- değerlendirme (D6) -------------------------------------------------------------------------


@dataclass(frozen=True)
class EvalTier:
    """Adayın değerlendirildiği kademe ve denetçi (``ShadowExperimentRecord`` kademe alanları).

    ``verifier`` yalnız ``verify_tier`` ``light``/``full`` iken doludur; ``verify_tier`` ve
    ``tier_source`` birlikte ``None`` olabilir (iki taraf da kapıda düştü / aday kapıya
    ulaşmadı ve birincilin kademesi yok)."""

    verify_tier: VerifyTier | None
    tier_source: TierSource | None
    candidate_tier_would_be: VerifyTier | None
    verifier: ResolvedVerifier | None

    @property
    def needs_verifier(self) -> bool:
        return self.verifier is not None


def evaluation_tier(
    job: ShadowJob, *, candidate_gate_passed: bool | None, candidate_tier: VerifyTier | None
) -> EvalTier:
    """Kademe temsili (D6, ``tier_source``):

    - Birincil 1. deneme kapıyı geçtiyse (``job.primary.verify_tier`` dolu) değerlendirme kademesi
      **her zaman** birincilinkidir (``tier_source="primary"``) — aday kapıda düşse ya da kapıya
      ulaşmasa da. Denetçi ``job.tier_verifiers[kademe]`` (birincilin aynı denetçisi).
    - Birincil kapıda düştüyse ve aday kapıyı geçtiyse kademe adayın diff'inden
      ``choose_verification`` ile seçilendir (``candidate_tier``; ``tier_source="candidate"``).
    - İkisi de geçmediyse kademe yok.

    ``candidate_tier`` (adayın kendi kademesi) yalnız aday kapıyı geçtiyse kaydedilir
    (``candidate_tier_would_be``); değerlendirme kademesinden farklıysa kayıt ``tier_mismatch``
    taşır (``ShadowExperimentRecord.tier_mismatch``)."""
    passed = candidate_gate_passed is True
    if passed and candidate_tier is None:
        raise ValueError(
            "the choose_verification tier must be given for a candidate that passed the gate"
        )
    would_be = candidate_tier if passed else None
    primary_tier = job.primary.verify_tier
    tier: VerifyTier | None
    source: TierSource | None
    if primary_tier is not None:
        tier, source = primary_tier, "primary"
    elif passed:
        tier, source = candidate_tier, "candidate"
    else:
        tier, source = None, None
    verifier = job.tier_verifiers.get(tier) if tier in ("light", "full") else None
    if tier in ("light", "full") and verifier is None:
        raise ValueError(f"no frozen verifier for the {tier} tier")
    return EvalTier(tier, source, would_be, verifier)


def candidate_first_pass(
    *,
    precheck_passed: bool,
    gate_passed: bool | None,
    verify_tier: VerifyTier | None,
    blocking_findings: int | None,
) -> bool:
    """Aday için "ilk denemede geçti" — birincil ile aynı tanım (``contracts.lab.is_first_pass``):
    precheck ∧ kapı ∧ (kademe ``skip`` ∨ blocker/major yok)."""
    return is_first_pass(
        precheck_passed=precheck_passed,
        gate_passed=gate_passed,
        verify_tier=verify_tier,
        blocking_findings=blocking_findings,
    )


def compare(primary_first_pass: bool, candidate_first_pass_: bool) -> ShadowWinner:
    """Kazanan yalnız kaliteye göre (D6)."""
    return compare_first_pass(primary_first_pass, candidate_first_pass_)
