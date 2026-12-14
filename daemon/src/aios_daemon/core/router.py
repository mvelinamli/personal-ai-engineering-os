"""Saf yönlendirme kararları (ARCHITECTURE.md §9, §8b). I/O, LLM, saat, rastgelelik yok."""

from typing import Literal

from aios_daemon.contracts.config import ARCHITECT_PROFILE, RoutingPolicy
from aios_daemon.contracts.drivers import ModelFamily
from aios_daemon.contracts.run import TriageResult

Role = Literal[
    "triage", "planner", "architect", "worker", "verifier_light", "verifier_full", "err_compressor"
]

# Kategoriden bağımsız rollerin sabit profil adları (routing.yaml şablonu).
ROLE_PROFILES: dict[str, str] = {
    "triage": "triage",
    "planner": "planner_default",
    # Geniş bağlamlı planlayıcı (ADR-006 D10): ayrı ajan türü değil, planlayıcının yerine geçer.
    "architect": ARCHITECT_PROFILE,
    "verifier_light": "verifier_light",
    "verifier_full": "verifier_full",
    "err_compressor": "err_compressor",
}

DEFAULT_WORKER_PROFILE = "coder_standard"


class UnknownProfile(Exception):
    """Seçilen profil politikada tanımlı değil."""


def select_profile(policy: RoutingPolicy, category: str, role: Role) -> str:
    """Rol (ve worker için kategori) için profil adı; kategori eşleşmezse varsayılan."""
    if role == "worker":
        by_category: dict[str, str] = {k: v for k, v in policy.routing_rules.by_category.items()}
        name = by_category.get(category)
        if name is None:
            name = (
                DEFAULT_WORKER_PROFILE
                if DEFAULT_WORKER_PROFILE in policy.profiles
                else next(iter(by_category.values()), DEFAULT_WORKER_PROFILE)
            )
    else:
        name = ROLE_PROFILES[role]
    if name not in policy.profiles:
        raise UnknownProfile(f"profil tanımlı değil: {name}")
    return name


def select_planner_profile(policy: RoutingPolicy, triage: TriageResult) -> str:
    """Planlama adımının profili (ADR-006 D10, K6 a).

    `complex` triage ya da tahmini dosya sayısı `architect_min_files`'tan **büyükse** ve
    `architect_wide_context` profili tanımlıysa mimar profili; aksi halde `planner_default`.
    Planlayıcı profili tanımsız olsa bile adı döner (çağrı "profil bulunamadı" ile düşer).
    """
    wide = (
        triage.complexity == "complex"
        or triage.estimated_files > policy.routing_rules.architect_min_files
    )
    if wide and ROLE_PROFILES["architect"] in policy.profiles:
        return ROLE_PROFILES["architect"]
    return ROLE_PROFILES["planner"]


def should_fast_path(triage: TriageResult, policy: RoutingPolicy) -> bool:
    """Triage uygun bulmuş, dosya sayısı eşiği aşmıyor ve karmaşıklık trivial/simple."""
    return (
        triage.fast_path_eligible
        and triage.estimated_files <= policy.routing_rules.fast_path_max_files
        and triage.complexity in ("trivial", "simple")
    )


def verifier_exclusions(
    worker_family: ModelFamily, policy: RoutingPolicy
) -> frozenset[ModelFamily]:
    """Çapraz aile zorunluysa işçinin ailesi denetleyiciden dışlanır."""
    if policy.verification.require_cross_family:
        return frozenset({worker_family})
    return frozenset()
