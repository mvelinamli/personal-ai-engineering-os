"""Lab Danışmanı (ADR-007 D9, K3 a): kural tabanlı öneri motoru — 0 token, deterministik.

Saf modül (D12): I/O, LLM, saat, rastgelelik, asyncio yok; yalnız ``contracts/`` + saf lab
kardeşi ``policy_patch`` + izinli stdlib. Aynı snapshot + politika + parametre → aynı rapor;
``report_id`` = ``sha256(snapshot_hash + policy_revision + sha256(params JSON))[:16]``.

Girdi yalnız ``advise(snapshot, policy, params)``: ``LabStatsSnapshot`` (saf
``lab/stats.compute`` çıktısı) + güncel ``RoutingPolicy``. Kuralların ihtiyaç duyduğu bütün
toplamlar (kategori × kademe kaçırma, son-N ``full`` denetim sıfır serisi, (profil, sağlayıcı)
``failure_tag`` sayıları, kategori × eskalasyon nedeni, mimar zaman aşımı) snapshot'tadır;
metrik tanımı tek yerdedir (``lab/stats.py``, D8). Danışman ham satır okumaz.

Kurallar (eşikler ``AdvisorParams``):
- **R1** gölge: aday ``n ≥ min``, McNemar ``p < r1_max_p``, aday FPY ≥ birincil FPY +
  ``r1_min_fpy_gain`` → ``routing_rules.by_category.<kat>`` adayı birincil yapan profile; yoksa
  yeni ``profiles.lab_<kat>_<model>`` + yönlendirme (tek ``group_id``). Kategori başına tek
  öneri: uygun adaylardan R1 önce, sonra en düşük p, eşitlikte en yüksek FPY farkı, sonra ad.
- **R1b** eşit kalite, daha ucuz: parity ≥ ``r1b_min_parity`` ∧ medyan token oranı ≤
  ``r1b_max_token_ratio`` (oran ``token_ratio_n ≥ min`` deneye dayanmalı) → aynı mutasyon,
  beklenen etki "kota tasarrufu".
- **R2** denetim eşikleri: son ``r2_quiet_window`` ``full`` denetimde 0 blocker/major →
  kategoriyi ``light_categories``'e ekle; ``skip``/``light`` kaçırma oranı > ``r2_max_miss_rate``
  → eşiği yarıya indir (+ kategori bazında aşan kategoriyi listeden çıkar); kaçırma 0 ∧
  ``n ≥ r2_raise_min_n`` → eşiği ×``r2_raise_factor`` (tavan ``r2_*_ceiling``; yeni değer
  güncelden büyük değilse öneri yok).
- **R3** yedek sırası: profilin birincil sağlayıcısında ``quota_limit``/``timeout`` oranı >
  ``r3_primary_fail_rate`` (n ≥ min) ∧ yedekte < ``r3_fallback_ok_rate`` (n ≥
  ``min_samples_display``) → ``primary``/``fallback[0]`` yer değiştirme (tek grup).
- **R4** yalnız uyarı: şema güvenilirliği, kategori bazında tekrarlayan eskalasyon nedeni
  (``max_attempts`` dahil — danışman ``max_attempts``'ı asla değiştirmez), mimar zaman aşımı,
  bilinmeyen token oranı.

Danışman ``n < min_samples_advise`` (en az 20; ``AdvisorParams``, ``StatsParams`` ve
``lab_experiments.min_samples_advise``'ın en büyüğü) dilimlerden mutasyon üretmez. Üretilen her
mutasyon ``policy_patch`` izin listesinden ve şema doğrulamasından geçirilir (izin listesi
dışı → ``PolicyPatchError``; programlama hatası).

``insufficient_data_slices``: ``0 < calls < min`` telemetri dilimleri + ``n < min`` gölge satırları
(``calls == 0`` görev düzeyi dilimler sayılmaz).

``ContextSuggestion`` (aynı ``allowed_paths`` deseninde iki aile art arda başarısız) için gereken
``allowed_paths`` bilgisi bugün snapshot'ta yok; bu fazda boş döner.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import cast

from aios_daemon.contracts.config import ARCHITECT_PROFILE, ModelRef, Profile, RoutingPolicy
from aios_daemon.contracts.lab import (
    AdvisorParams,
    AdvisorReport,
    AdvisorRuleId,
    AdvisorWarning,
    LabStatsSnapshot,
    PolicyMutation,
    Rate,
    ShadowLeaderboardRow,
)
from aios_daemon.contracts.run import EscalationReason
from aios_daemon.lab import policy_patch

R3_FAIL_TAGS: frozenset[str] = frozenset({"quota_limit", "timeout"})
_MODEL_SLUG_RE = re.compile(r"[^a-z0-9]+")


def effective_min_samples(
    snapshot: LabStatsSnapshot, policy: RoutingPolicy, params: AdvisorParams
) -> int:
    """Öneri için gereken en az örnek: üç kaynağın en büyüğü (K8 b; kod düzeyinde süzgeç)."""
    return max(
        params.min_samples_advise,
        snapshot.params.min_samples_advise,
        policy.lab_experiments.min_samples_advise,
    )


def params_digest(params: AdvisorParams) -> str:
    """``AdvisorParams`` özeti (sözleşme alan sırasıyla JSON'un sha256'sı)."""
    return hashlib.sha256(params.model_dump_json().encode("utf-8")).hexdigest()


def report_id_for(snapshot_hash: str, policy_revision: str, params: AdvisorParams) -> str:
    """Aynı snapshot + politika + parametre → aynı ``report_id`` (D9/D11 idempotent analiz)."""
    key = snapshot_hash + policy_revision + params_digest(params)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


# --- biçim yardımcıları -------------------------------------------------------------------------


def _pct(x: float | None) -> str:
    return "?" if x is None else f"%{round(x * 100)}"


def _rate_text(r: Rate) -> str:
    ci = ""
    if r.ci_low is not None and r.ci_high is not None:
        ci = f", 95% CI {round(r.ci_low * 100)}–{round(r.ci_high * 100)}"
    return f"{r.k}/{r.n} ({_pct(r.value)}{ci})"


def _ratio(k: int, n: int) -> float:
    return k / n if n else 0.0


def _window(snapshot: LabStatsSnapshot) -> str:
    if snapshot.policy_revision is not None:
        base = f"revision {snapshot.policy_revision}"
    elif snapshot.window_days is not None:
        base = f"last {snapshot.window_days} days"
    else:
        base = "all records"
    return f"{base} · project {snapshot.project}" if snapshot.project else base


def _ref(provider: str, model: str) -> dict[str, object]:
    return {"provider": provider, "model": model}


def _ref_dump(ref: ModelRef) -> dict[str, object]:
    return _ref(ref.provider, ref.model)


def _model_slug(model: str) -> str:
    return _MODEL_SLUG_RE.sub("_", model.lower()).strip("_") or "model"


# --- mutasyon kurucu -----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Ctx:
    snapshot: LabStatsSnapshot
    policy: RoutingPolicy
    params: AdvisorParams
    min_n: int
    window: str
    doc: dict[str, object]  # politikanın düz belgesi (yol/eski değer kaynağı)


def _mutation(
    ctx: _Ctx,
    *,
    rule_id: AdvisorRuleId,
    yaml_path: str,
    new_value: object,
    supporting_metric: str,
    expected_impact: str,
    risk: str,
    rollback_hint: str,
    group_id: str | None = None,
) -> PolicyMutation:
    found, current = policy_patch.get_value(ctx.doc, yaml_path)
    old_text = policy_patch.dump_value(current) if found else None
    new_text = policy_patch.dump_value(new_value)
    key = f"{rule_id}|{yaml_path}|{old_text}|{new_text}|{group_id}"
    mid = "m-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return PolicyMutation(
        mutation_id=mid,
        group_id=group_id,
        rule_id=rule_id,
        yaml_path=yaml_path,
        old_value=old_text,
        new_value=new_text,
        supporting_metric=supporting_metric,
        window=ctx.window,
        based_on_policy_revision=ctx.policy.policy_revision,
        expected_impact=expected_impact,
        risk=risk,
        rollback_hint=rollback_hint,
    )


def _group_id(rule_id: str, *parts: str) -> str:
    key = "|".join((rule_id, *parts))
    return "g-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


# --- R1 / R1b: gölge sonucuna göre model/profil ---------------------------------------------------


def _profile_with_primary(policy: RoutingPolicy, ref: ModelRef) -> str | None:
    """Adayı birincil yapan profil: önce yönlendirmede kullanılan (işçi) profiller, sonra
    ``lab_*`` profilleri; ad sırasıyla (deterministik)."""
    routed = set(policy.routing_rules.by_category.values())
    names = sorted(
        n for n in policy.profiles if n in routed or n.startswith(policy_patch.LAB_PROFILE_PREFIX)
    )
    for name in sorted(names, key=lambda n: (n not in routed, n)):
        p = policy.profiles[name].primary
        if p is not None and (p.provider, p.model) == (ref.provider, ref.model):
            return name
    return None


def _shadow_metric(row: ShadowLeaderboardRow) -> str:
    p = f"{row.mcnemar_p:.3f}" if row.mcnemar_p is not None else "?"
    ratio = f"{row.median_token_ratio:.2f}" if row.median_token_ratio is not None else "?"
    return (
        f"{row.primary_model}→{row.candidate_model} shadow ({row.task_category}): candidate FPY "
        f"{_rate_text(row.candidate_fpy)} vs primary {_rate_text(row.primary_fpy)}; parity "
        f"{_pct(row.parity.value)}; McNemar p={p}; median token ratio {ratio}; n={row.n}"
    )


def _r1_rule(ctx: _Ctx, row: ShadowLeaderboardRow) -> AdvisorRuleId | None:
    prm = ctx.params
    if row.n < ctx.min_n:
        return None
    cand, prim = row.candidate_fpy.value, row.primary_fpy.value
    if (
        row.mcnemar_p is not None
        and row.mcnemar_p < prm.r1_max_p
        and cand is not None
        and prim is not None
        and cand - prim >= prm.r1_min_fpy_gain - 1e-12
    ):
        return "R1"
    if (
        row.parity.value is not None
        and row.parity.value >= prm.r1b_min_parity
        and row.token_ratio_n >= ctx.min_n
        and row.median_token_ratio is not None
        and row.median_token_ratio <= prm.r1b_max_token_ratio
    ):
        return "R1b"
    return None


def _fpy_gain(row: ShadowLeaderboardRow) -> float:
    cand, prim = row.candidate_fpy.value, row.primary_fpy.value
    return 0.0 if cand is None or prim is None else cand - prim


_RankKey = tuple[bool, float, float, str, str]


def _best_candidates(ctx: _Ctx) -> list[tuple[ShadowLeaderboardRow, AdvisorRuleId]]:
    """Kategori başına en iyi uygun aday (aynı yol iki kez önerilmez): R1 önce, sonra en düşük
    p, eşitlikte en yüksek FPY farkı, sonra sağlayıcı/model adı."""
    routes: dict[str, str] = {str(k): v for k, v in ctx.policy.routing_rules.by_category.items()}
    best: dict[str, tuple[_RankKey, ShadowLeaderboardRow, AdvisorRuleId]] = {}
    for row in ctx.snapshot.shadow:
        cat = row.task_category
        if cat is None or cat not in routes:
            continue
        current = ctx.policy.profiles.get(routes[cat])
        if current is None or current.primary is None:
            continue
        # Deney güncel birincile karşı değilse (politika değişmiş) öneri yok.
        cur_p = current.primary
        if (cur_p.provider, cur_p.model) != (row.primary_provider, row.primary_model):
            continue
        rule = _r1_rule(ctx, row)
        if rule is None:
            continue
        p = row.mcnemar_p if row.mcnemar_p is not None else 1.0
        key: _RankKey = (
            rule != "R1",
            p,
            -_fpy_gain(row),
            row.candidate_provider,
            row.candidate_model,
        )
        prev = best.get(cat)
        if prev is None or key < prev[0]:
            best[cat] = (key, row, rule)
    return [(best[cat][1], best[cat][2]) for cat in sorted(best)]


def _rule_r1(ctx: _Ctx) -> list[PolicyMutation]:
    out: list[PolicyMutation] = []
    policy = ctx.policy
    routes: dict[str, str] = {str(k): v for k, v in policy.routing_rules.by_category.items()}
    for row, rule in _best_candidates(ctx):
        cat = row.task_category or ""
        current_name = routes[cat]
        current = policy.profiles[current_name]
        cand = ModelRef(provider=row.candidate_provider, model=row.candidate_model)
        metric = _shadow_metric(row)
        impact = (
            f"first-attempt success rises for {cat} tasks "
            f"(candidate FPY {_pct(row.candidate_fpy.value)})"
            if rule == "R1"
            else f"quota savings: equal quality (parity {_pct(row.parity.value)}), median token "
            f"ratio {row.median_token_ratio:.2f}"
        )
        route_path = f"routing_rules.by_category.{cat}"
        rollback = f"set {route_path} back to '{current_name}' or revert to the previous revision"
        target = _profile_with_primary(policy, cand)
        if target is not None:
            out.append(
                _mutation(
                    ctx,
                    rule_id=rule,
                    yaml_path=route_path,
                    new_value=target,
                    supporting_metric=metric,
                    expected_impact=impact,
                    risk=f"the fallback chain of profile '{target}' may differ; based on shadow "
                    "measurement in a single category",
                    rollback_hint=rollback,
                )
            )
            continue
        base = f"{policy_patch.LAB_PROFILE_PREFIX}{cat}_{_model_slug(cand.model)}"
        name, i = base, 2
        while name in policy.profiles:
            name, i = f"{base}_{i}", i + 1
        fallback = [
            _ref_dump(r)
            for r in current.fallback
            if (r.provider, r.model) != (cand.provider, cand.model)
        ]
        new_profile: dict[str, object] = {"primary": _ref_dump(cand), "fallback": fallback}
        gid = _group_id(rule, cat, name)
        risk = (
            f"new profile '{name}' is added (fallback chain from profile '{current_name}'); the "
            "candidate is based on shadow measurement in a single category"
        )
        out.append(
            _mutation(
                ctx,
                rule_id=rule,
                yaml_path=f"profiles.{name}",
                new_value=new_profile,
                supporting_metric=metric,
                expected_impact=impact,
                risk=risk,
                rollback_hint=(
                    f"revert to the previous revision (profile '{name}' and routing together)"
                ),
                group_id=gid,
            )
        )
        out.append(
            _mutation(
                ctx,
                rule_id=rule,
                yaml_path=route_path,
                new_value=name,
                supporting_metric=metric,
                expected_impact=impact,
                risk=risk,
                rollback_hint=rollback,
                group_id=gid,
            )
        )
    return out


# --- R2: denetim eşikleri ------------------------------------------------------------------------


def _quiet_full_categories(ctx: _Ctx) -> list[tuple[str, int]]:
    """En yeni ``max(r2_quiet_window, min_n)`` ``full`` denetimi 0 blocker/major olan kategoriler
    (snapshot ``full_verify.zero_streak``; yalnız ``light_categories``'te olmayanlar)."""
    window = max(ctx.params.r2_quiet_window, ctx.min_n)
    light = set(ctx.policy.verification.light_categories)
    out: list[tuple[str, int]] = []
    for fv in sorted(ctx.snapshot.full_verify, key=lambda f: f.task_category):
        cat = fv.task_category
        if cat in light or cat not in policy_patch.TASK_CATEGORIES:
            continue
        if fv.zero_streak >= window:
            out.append((cat, window))
    return out


def _miss_rates(
    ctx: _Ctx,
) -> tuple[dict[str, tuple[int, int]], dict[tuple[str, str], tuple[int, int]]]:
    """Kademe kaçırma (D8, snapshot): kademe → (k, n) ve (kademe, kategori) → (k, n); payda
    staging'e ulaşan görev (``lab/stats`` tanımı)."""
    tiers: dict[str, tuple[int, int]] = {}
    for tier in ("skip", "light"):
        r = ctx.snapshot.tier_miss.get(tier)
        if r is not None:
            tiers[tier] = (r.k, r.n)
    per_cat = {
        (row.tier, row.task_category): (row.miss.k, row.miss.n)
        for row in ctx.snapshot.tier_miss_by_category
    }
    return tiers, per_cat


def _rule_r2(ctx: _Ctx) -> list[PolicyMutation]:
    out: list[PolicyMutation] = []
    prm, ver = ctx.params, ctx.policy.verification
    lists = {"skip": ver.skip_categories, "light": ver.light_categories}
    # Liste değişiklikleri yol başına tek mutasyonda birleşir (aynı yol iki kez önerilmez).
    adds: dict[str, list[tuple[str, str]]] = {"skip": [], "light": []}
    removes: dict[str, list[tuple[str, str]]] = {"skip": [], "light": []}
    for cat, n in _quiet_full_categories(ctx):
        adds["light"].append((cat, f"{cat}: son {n} full denetimde blocker/major 0"))
    tiers, per_cat = _miss_rates(ctx)
    ceilings = {"skip": prm.r2_skip_ceiling, "light": prm.r2_light_ceiling}
    thresholds = {"skip": ver.skip_max_changed_lines, "light": ver.light_max_changed_lines}
    for tier in ("skip", "light"):
        if tier not in tiers:
            continue
        k, n = tiers[tier]
        if n < ctx.min_n:
            continue
        path = f"verification.{tier}_max_changed_lines"
        cur = thresholds[tier]
        rate = _ratio(k, n)
        metric = f"{tier} tier staging misses {k}/{n} ({_pct(rate)})"
        new: int | None = None
        if rate > prm.r2_max_miss_rate:
            new = max(1, cur // 2)
            for (t, cat), (ck, cn) in sorted(per_cat.items()):
                if t != tier or cat not in lists[tier] or cn < ctx.min_n:
                    continue
                if _ratio(ck, cn) > prm.r2_max_miss_rate:
                    note = f"{cat}: {tier} misses {ck}/{cn} ({_pct(_ratio(ck, cn))})"
                    removes[tier].append((cat, note))
            impact = f"fewer tasks fall into the {tier} tier; misses decrease"
            risk = "more tasks are verified at a higher tier (token usage rises)"
            if new >= cur:
                new = None  # zaten en küçük eşik: düşürme önerisi yok
        elif k == 0 and n >= max(prm.r2_raise_min_n, ctx.min_n):
            new = min(ceilings[tier], math.floor(cur * prm.r2_raise_factor))
            impact = f"larger diffs are verified at the {tier} tier (token savings)"
            risk = "verification becomes sparser"
            if new <= cur:
                new = None  # tavanda ya da üstünde: "artır" önerisi düşüş olamaz
        else:
            continue
        if new is not None:
            out.append(
                _mutation(
                    ctx,
                    rule_id="R2",
                    yaml_path=path,
                    new_value=new,
                    supporting_metric=metric,
                    expected_impact=impact,
                    risk=risk,
                    rollback_hint=f"set {path} back to {cur}",
                )
            )
    for tier in ("skip", "light"):
        if not adds[tier] and not removes[tier]:
            continue
        gone = {c for c, _ in removes[tier]}
        added = [c for c, _ in adds[tier] if c not in gone]
        new_list = [c for c in lists[tier] if c not in gone] + added
        list_path = f"verification.{tier}_categories"
        impacts: list[str] = []
        hints: list[str] = []
        if added:
            impacts.append(f"{', '.join(added)} pass with {tier} verification on small diffs")
            hints.append(f"remove {', '.join(added)} from the list")
        if gone:
            impacts.append(f"{', '.join(sorted(gone))} no longer fall into the {tier} tier")
            hints.append(f"add {', '.join(sorted(gone))} back to the list")
        out.append(
            _mutation(
                ctx,
                rule_id="R2",
                yaml_path=list_path,
                new_value=new_list,
                supporting_metric="; ".join(n for _, n in [*adds[tier], *removes[tier]]),
                expected_impact="; ".join(impacts),
                risk=(
                    "verification becomes sparser for added categories; cost rises for removed ones"
                ),
                rollback_hint=f"{list_path}: " + "; ".join(hints),
            )
        )
    return out


# --- R3: yedek sırası ----------------------------------------------------------------------------


def _fail_rates(ctx: _Ctx) -> dict[tuple[str, str], tuple[int, int]]:
    """(profil, sağlayıcı) → (quota_limit/timeout çağrı sayısı, çağrı sayısı); snapshot
    ``provider_calls``'tan (profili bilinmeyen satırlar R3'e girmez)."""
    out: dict[tuple[str, str], tuple[int, int]] = {}
    for row in ctx.snapshot.provider_calls:
        if row.profile_name is None:
            continue
        fails = sum(row.failure_tags.get(tag, 0) for tag in sorted(R3_FAIL_TAGS))
        out[(row.profile_name, row.provider)] = (fails, row.calls)
    return out


def _rule_r3(ctx: _Ctx) -> list[PolicyMutation]:
    out: list[PolicyMutation] = []
    rates = _fail_rates(ctx)
    min_fb = ctx.snapshot.params.min_samples_display
    for name in sorted(ctx.policy.profiles):
        prof: Profile = ctx.policy.profiles[name]
        if prof.primary is None or not prof.fallback:
            continue
        prim, fb = prof.primary, prof.fallback[0]
        if prim.provider == fb.provider:
            continue  # oran sağlayıcı başınadır; aynı sağlayıcıda ayırt edilemez
        pk, pn = rates.get((name, prim.provider), (0, 0))
        fk, fn = rates.get((name, fb.provider), (0, 0))
        if pn < ctx.min_n or fn < min_fb:
            continue
        if not (
            _ratio(pk, pn) > ctx.params.r3_primary_fail_rate
            and _ratio(fk, fn) < ctx.params.r3_fallback_ok_rate
        ):
            continue
        metric = (
            f"{name}: birincil {prim.provider} quota_limit/timeout {pk}/{pn} "
            f"({_pct(_ratio(pk, pn))}), yedek {fb.provider} {fk}/{fn} ({_pct(_ratio(fk, fn))})"
        )
        gid = _group_id("R3", name)
        new_values: list[tuple[str, object]] = [
            (f"profiles.{name}.primary", _ref_dump(fb)),
            (
                f"profiles.{name}.fallback",
                [_ref_dump(prim), *(_ref_dump(r) for r in prof.fallback[1:])],
            ),
        ]
        for path, value in new_values:
            out.append(
                _mutation(
                    ctx,
                    rule_id="R3",
                    yaml_path=path,
                    new_value=value,
                    supporting_metric=metric,
                    expected_impact=(
                        "the first call goes to the healthy provider; waiting/retries decrease"
                    ),
                    risk="the fallback provider may have a different quality/cost profile",
                    rollback_hint=f"swap primary and fallback[0] of profiles.{name} back",
                    group_id=gid,
                )
            )
    return out


# --- R4: uyarılar (mutasyon yok) ------------------------------------------------------------------


def _rule_r4(ctx: _Ctx) -> list[AdvisorWarning]:
    prm = ctx.params
    out: list[AdvisorWarning] = []
    for s in ctx.snapshot.slices:
        r = s.schema_reliability
        if r is None or r.value is None or r.n < ctx.min_n:
            continue
        if r.value < prm.r4_min_schema_reliability:
            who = f"{s.role}/{s.provider}/{s.model_name} ({s.task_category})"
            out.append(
                AdvisorWarning(
                    rule_id="R4",
                    message=f"{who}: low schema reliability",
                    metric=f"schema_valid {_rate_text(r)} < {_pct(prm.r4_min_schema_reliability)}",
                )
            )
    known: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    for s in ctx.snapshot.slices:
        key = s.provider or "unknown"
        known[key] += s.tokens_known
        unknown[key] += s.tokens_unknown
    for prov in sorted(set(known) | set(unknown)):
        n = known[prov] + unknown[prov]
        if n >= ctx.min_n and _ratio(unknown[prov], n) > prm.r4_unknown_tokens_rate:
            out.append(
                AdvisorWarning(
                    rule_id="R4",
                    message=f"{prov}: token measurement is unreliable (unknown for most calls)",
                    metric=f"unknown tokens {unknown[prov]}/{n} ({_pct(_ratio(unknown[prov], n))})",
                )
            )
    for esc in sorted(ctx.snapshot.escalation_by_category, key=lambda e: e.task_category):
        cat, n = esc.task_category, esc.attempted
        if n < ctx.min_n:
            continue
        for reason, k in sorted(esc.by_reason.items()):
            share = _ratio(k, n)
            if share <= prm.r4_escalation_share:
                continue
            msg = f"{cat}: '{reason}' escalation keeps recurring"
            if reason == EscalationReason.MAX_ATTEMPTS.value:
                msg += (
                    f" (verification.max_attempts={ctx.policy.verification.max_attempts} is a hard "
                    "cap the advisor does not change — ADR-001; split tasks/improve context)"
                )
            out.append(AdvisorWarning(rule_id="R4", message=msg, metric=f"{k}/{n} ({_pct(share)})"))
    arch = ctx.snapshot.architect_timeout
    if arch.n >= ctx.min_n and _ratio(arch.k, arch.n) > prm.r4_architect_timeout_rate:
        out.append(
            AdvisorWarning(
                rule_id="R4",
                message=(
                    f"{ARCHITECT_PROFILE}: timeouts are frequent (ADR-006 D10 'to be monitored')"
                ),
                metric=f"timeout {_rate_text(arch)}",
            )
        )
    return out


# --- güvence ve rapor ----------------------------------------------------------------------------


def _groups(mutations: Iterable[PolicyMutation]) -> list[list[PolicyMutation]]:
    units: dict[str, list[PolicyMutation]] = {}
    for m in mutations:
        units.setdefault(m.group_id or m.mutation_id, []).append(m)
    return list(units.values())


def _assert_safe(ctx: _Ctx, mutations: Sequence[PolicyMutation]) -> None:
    """Her uygulama birimi (tek mutasyon ya da grup) izin listesinden geçer ve şemaya uyan bir
    politika üretir; aksi programlama hatasıdır (``PolicyPatchError``)."""
    paths = [m.yaml_path for m in mutations]
    if len(paths) != len(set(paths)):
        raise policy_patch.PolicyPatchError(
            "bad_path", "the same path was proposed twice in the report"
        )
    for unit in _groups(mutations):
        policy_patch.validate(policy_patch.apply(ctx.doc, unit))


def _summary(
    mutations: Sequence[PolicyMutation],
    warnings: Sequence[AdvisorWarning],
    insufficient: int,
    min_n: int,
) -> str:
    parts: list[str] = []
    if mutations:
        rules = ", ".join(sorted({m.rule_id for m in mutations}))
        units = len(_groups(mutations))
        parts.append(f"{units} suggestions ({len(mutations)} changes; rules: {rules}).")
    else:
        parts.append("No applicable suggestions.")
    if warnings:
        parts.append(f"{len(warnings)} warnings.")
    if insufficient:
        parts.append(
            f"{insufficient} slices have insufficient data (n < {min_n}); "
            "no suggestions were produced from them."
        )
    parts.append("Suggestions are applied one at a time, only with explicit approval.")
    return " ".join(parts)


def advise(
    snapshot: LabStatsSnapshot,
    policy: RoutingPolicy,
    params: AdvisorParams | None = None,
) -> AdvisorReport:
    """Kural tabanlı danışman raporu (0 token, deterministik; D9). Tek girdi snapshot'tır."""
    prm = params or AdvisorParams()
    min_n = effective_min_samples(snapshot, policy, prm)
    doc = cast("dict[str, object]", policy_patch.to_plain(policy.model_dump(mode="json")))
    ctx = _Ctx(
        snapshot=snapshot, policy=policy, params=prm, min_n=min_n, window=_window(snapshot), doc=doc
    )
    mutations = [*_rule_r1(ctx), *_rule_r2(ctx), *_rule_r3(ctx)]
    _assert_safe(ctx, mutations)
    warnings = _rule_r4(ctx)
    # calls == 0 görev düzeyi dilimler (işçi telemetrisi pencere dışında) yetersiz sayılmaz.
    insufficient = sum(1 for s in snapshot.slices if 0 < s.calls < min_n) + sum(
        1 for r in snapshot.shadow if r.n < min_n
    )
    return AdvisorReport(
        report_id=report_id_for(snapshot.snapshot_hash, policy.policy_revision, prm),
        based_on_policy_revision=policy.policy_revision,
        snapshot_hash=snapshot.snapshot_hash,
        executive_summary=_summary(mutations, warnings, insufficient, min_n),
        mutations=mutations,
        context_suggestions=[],
        warnings=warnings,
        insufficient_data_slices=insufficient,
    )
