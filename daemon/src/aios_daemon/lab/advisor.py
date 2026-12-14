"""Lab Danışmanı (ADR-007 D9, K3 a): kural tabanlı öneri motoru — 0 token, deterministik.

Saf modül (D12): I/O, LLM, saat, rastgelelik, asyncio yok; yalnız ``contracts/`` + saf lab
kardeşi ``policy_patch`` + izinli stdlib. Aynı girdi → aynı rapor; ``report_id`` =
``sha256(snapshot_hash + policy_revision)[:16]``.

Girdi: ``LabStatsSnapshot`` (saf ``lab/stats.compute`` çıktısı) + güncel ``RoutingPolicy``.
Snapshot'ta bulunmayan ham ölçümler (R2 son-N ``full`` denetim bulguları, R3 sağlayıcı başına
``quota_limit``/``timeout`` oranı, R4 kategori bazında eskalasyon payı ve mimar zaman aşımı) için
aynı pencerenin ``StatsInput``'u isteğe bağlı ``inp`` olarak verilir; verilmezse bu kurallar
çalışmaz (öneri uydurulmaz).

Kurallar (eşikler ``AdvisorParams``):
- **R1** gölge: aday ``n ≥ min``, McNemar ``p < r1_max_p``, aday FPY ≥ birincil FPY +
  ``r1_min_fpy_gain`` → ``routing_rules.by_category.<kat>`` adayı birincil yapan profile; yoksa
  yeni ``profiles.lab_<kat>_<model>`` + yönlendirme (tek ``group_id``).
- **R1b** eşit kalite, daha ucuz: parity ≥ ``r1b_min_parity`` ∧ medyan token oranı ≤
  ``r1b_max_token_ratio`` → aynı mutasyon, beklenen etki "kota tasarrufu".
- **R2** denetim eşikleri: son ``r2_quiet_window`` ``full`` denetimde 0 blocker/major →
  kategoriyi ``light_categories``'e ekle; ``skip``/``light`` kaçırma oranı > ``r2_max_miss_rate``
  → eşiği yarıya indir (+ kategori bazında aşan kategoriyi listeden çıkar); kaçırma 0 ∧
  ``n ≥ r2_raise_min_n`` → eşiği ×``r2_raise_factor`` (tavan ``r2_*_ceiling``).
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

``ContextSuggestion`` (aynı ``allowed_paths`` deseninde iki aile art arda başarısız) için gereken
``allowed_paths`` bilgisi bugün ne snapshot'ta ne ``StatsInput``'ta var; bu fazda boş döner.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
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
    StatsInput,
)
from aios_daemon.contracts.run import EscalationReason, TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry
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


def report_id_for(snapshot_hash: str, policy_revision: str) -> str:
    return hashlib.sha256((snapshot_hash + policy_revision).encode("utf-8")).hexdigest()[:16]


# --- biçim yardımcıları -------------------------------------------------------------------------


def _pct(x: float | None) -> str:
    return "?" if x is None else f"%{round(x * 100)}"


def _rate_text(r: Rate) -> str:
    ci = ""
    if r.ci_low is not None and r.ci_high is not None:
        ci = f", %95 GA {round(r.ci_low * 100)}–{round(r.ci_high * 100)}"
    return f"{r.k}/{r.n} ({_pct(r.value)}{ci})"


def _ratio(k: int, n: int) -> float:
    return k / n if n else 0.0


def _window(snapshot: LabStatsSnapshot) -> str:
    if snapshot.policy_revision is not None:
        base = f"revizyon {snapshot.policy_revision}"
    elif snapshot.window_days is not None:
        base = f"son {snapshot.window_days} gün"
    else:
        base = "tüm kayıtlar"
    return f"{base} · proje {snapshot.project}" if snapshot.project else base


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
        f"{row.primary_model}→{row.candidate_model} gölge ({row.task_category}): aday FPY "
        f"{_rate_text(row.candidate_fpy)} vs birincil {_rate_text(row.primary_fpy)}; parity "
        f"{_pct(row.parity.value)}; McNemar p={p}; medyan token oranı {ratio}; n={row.n}"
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
        and row.median_token_ratio is not None
        and row.median_token_ratio <= prm.r1b_max_token_ratio
    ):
        return "R1b"
    return None


def _rule_r1(ctx: _Ctx) -> list[PolicyMutation]:
    out: list[PolicyMutation] = []
    policy = ctx.policy
    rows = sorted(
        (r for r in ctx.snapshot.shadow if r.task_category is not None),
        key=lambda r: (r.task_category or "", r.candidate_provider, r.candidate_model),
    )
    routes: dict[str, str] = {str(k): v for k, v in policy.routing_rules.by_category.items()}
    handled: set[str] = set()  # kategori başına en çok bir öneri (aynı yol çakışmasın)
    for row in rows:
        cat = row.task_category or ""
        if cat in handled or cat not in routes:
            continue
        rule = _r1_rule(ctx, row)
        if rule is None:
            continue
        current_name = routes[cat]
        current = policy.profiles.get(current_name)
        if current is None or current.primary is None:
            continue
        cand = ModelRef(provider=row.candidate_provider, model=row.candidate_model)
        cur_p = current.primary
        # Deney güncel birincile karşı değilse (politika değişmiş) öneri yok.
        if (cur_p.provider, cur_p.model) != (row.primary_provider, row.primary_model):
            continue
        handled.add(cat)
        metric = _shadow_metric(row)
        impact = (
            f"{cat} görevlerinde ilk deneme başarısı artar "
            f"(aday FPY {_pct(row.candidate_fpy.value)})"
            if rule == "R1"
            else f"kota tasarrufu: eşit kalite (parity {_pct(row.parity.value)}), medyan token "
            f"oranı {row.median_token_ratio:.2f}"
        )
        route_path = f"routing_rules.by_category.{cat}"
        rollback = f"{route_path} değerini '{current_name}' yapın ya da önceki revizyona dönün"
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
                    risk=f"'{target}' profilinin yedek zinciri farklı olabilir; tek kategoride "
                    "gölge ölçümüne dayanır",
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
            f"yeni '{name}' profili eklenir (yedek zinciri '{current_name}' profilinden); aday "
            "tek kategoride gölge ölçümüne dayanır"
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
                rollback_hint=f"önceki revizyona dönün (profil '{name}' ve yönlendirme birlikte)",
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


def _quiet_full_categories(ctx: _Ctx, inp: StatsInput) -> list[tuple[str, int]]:
    """Son ``r2_quiet_window`` (ve en az ``min_n``) ``full`` denetimi 0 blocker/major olan
    kategoriler (yalnız ``light_categories``'te olmayanlar)."""
    window = max(ctx.params.r2_quiet_window, ctx.min_n)
    light = set(ctx.policy.verification.light_categories)
    by_cat: dict[str, list[ExecutionTelemetry]] = defaultdict(list)
    for t in inp.telemetry:
        if (
            t.lane == "primary"
            and t.role == "verifier"
            and t.verify_tier == "full"
            and t.blocking_findings is not None
        ):
            by_cat[t.task_category].append(t)
    out: list[tuple[str, int]] = []
    for cat in sorted(by_cat):
        if cat in light or cat not in policy_patch.TASK_CATEGORIES:
            continue
        rows = sorted(by_cat[cat], key=lambda t: (t.started_at, t.event_id))[-window:]
        if len(rows) >= window and sum(t.blocking_findings or 0 for t in rows) == 0:
            out.append((cat, len(rows)))
    return out


def _miss_rates(
    ctx: _Ctx, inp: StatsInput | None
) -> tuple[dict[str, tuple[int, int]], dict[tuple[str, str], tuple[int, int]]]:
    """Kademe kaçırma (D8): ``first_verify_tier ∈ {skip, light}`` ∧ ``staging_failed``.
    Dönüş: kademe → (k, n) ve (kademe, kategori) → (k, n). ``inp`` yoksa snapshot'ın
    ``tier_miss`` kademe anahtarları (``skip``/``light``) kullanılır."""
    tiers: dict[str, tuple[int, int]] = {}
    per_cat: dict[tuple[str, str], tuple[int, int]] = {}
    if inp is None:
        for tier in ("skip", "light"):
            r = ctx.snapshot.tier_miss.get(tier)
            if r is not None:
                tiers[tier] = (r.k, r.n)
        return tiers, per_cat
    t_count: Counter[str] = Counter()
    t_miss: Counter[str] = Counter()
    c_count: Counter[tuple[str, str]] = Counter()
    c_miss: Counter[tuple[str, str]] = Counter()
    for o in inp.outcomes:
        tier = o.first_verify_tier
        if tier not in ("skip", "light"):
            continue
        t_count[tier] += 1
        c_count[(tier, o.task_category)] += 1
        if o.staging_failed:
            t_miss[tier] += 1
            c_miss[(tier, o.task_category)] += 1
    tiers = {t: (t_miss[t], t_count[t]) for t in sorted(t_count)}
    per_cat = {key: (c_miss[key], c_count[key]) for key in sorted(c_count)}
    return tiers, per_cat


def _rule_r2(ctx: _Ctx, inp: StatsInput | None) -> list[PolicyMutation]:
    out: list[PolicyMutation] = []
    prm, ver = ctx.params, ctx.policy.verification
    lists = {"skip": ver.skip_categories, "light": ver.light_categories}
    # Liste değişiklikleri yol başına tek mutasyonda birleşir (aynı yol iki kez önerilmez).
    adds: dict[str, list[tuple[str, str]]] = {"skip": [], "light": []}
    removes: dict[str, list[tuple[str, str]]] = {"skip": [], "light": []}
    if inp is not None:
        for cat, n in _quiet_full_categories(ctx, inp):
            adds["light"].append((cat, f"{cat}: son {n} full denetimde blocker/major 0"))
    tiers, per_cat = _miss_rates(ctx, inp)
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
        metric = f"{tier} kademesinde staging kaçırma {k}/{n} ({_pct(rate)})"
        new: int | None = None
        if rate > prm.r2_max_miss_rate:
            new = max(1, cur // 2)
            for (t, cat), (ck, cn) in per_cat.items():
                if t != tier or cat not in lists[tier] or cn < ctx.min_n:
                    continue
                if _ratio(ck, cn) > prm.r2_max_miss_rate:
                    note = f"{cat}: {tier} kaçırma {ck}/{cn} ({_pct(_ratio(ck, cn))})"
                    removes[tier].append((cat, note))
            impact = f"{tier} kademesine daha az görev düşer; kaçırma azalır"
            risk = "daha çok görev üst kademede denetlenir (token artar)"
        elif k == 0 and n >= max(prm.r2_raise_min_n, ctx.min_n):
            new = min(ceilings[tier], math.floor(cur * prm.r2_raise_factor))
            impact = f"daha büyük diff'ler {tier} kademesinde denetlenir (token tasarrufu)"
            risk = "denetim seyrekleşir"
        else:
            continue
        if new != cur:
            out.append(
                _mutation(
                    ctx,
                    rule_id="R2",
                    yaml_path=path,
                    new_value=new,
                    supporting_metric=metric,
                    expected_impact=impact,
                    risk=risk,
                    rollback_hint=f"{path} değerini {cur} yapın",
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
            impacts.append(f"{', '.join(added)} küçük diff'lerde {tier} denetimle geçer")
            hints.append(f"{', '.join(added)} kategorisini çıkarın")
        if gone:
            impacts.append(f"{', '.join(sorted(gone))} artık {tier} kademesine düşmez")
            hints.append(f"{', '.join(sorted(gone))} kategorisini geri ekleyin")
        out.append(
            _mutation(
                ctx,
                rule_id="R2",
                yaml_path=list_path,
                new_value=new_list,
                supporting_metric="; ".join(n for _, n in [*adds[tier], *removes[tier]]),
                expected_impact="; ".join(impacts),
                risk="eklenen kategorilerde denetim seyrekleşir; çıkarılanlarda maliyet artar",
                rollback_hint=f"{list_path}: " + "; ".join(hints),
            )
        )
    return out


# --- R3: yedek sırası ----------------------------------------------------------------------------


def _fail_rates(inp: StatsInput) -> dict[tuple[str, str], tuple[int, int]]:
    """(profil, sağlayıcı) → (quota_limit/timeout çağrı sayısı, çağrı sayısı)."""
    fails: Counter[tuple[str, str]] = Counter()
    calls: Counter[tuple[str, str]] = Counter()
    for t in inp.telemetry:
        if t.lane != "primary" or t.profile_name is None:
            continue
        key = (t.profile_name, t.provider)
        calls[key] += 1
        if t.failure_tag in R3_FAIL_TAGS:
            fails[key] += 1
    return {key: (fails[key], calls[key]) for key in sorted(calls)}


def _rule_r3(ctx: _Ctx, inp: StatsInput | None) -> list[PolicyMutation]:
    if inp is None:
        return []
    out: list[PolicyMutation] = []
    rates = _fail_rates(inp)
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
                    expected_impact="ilk çağrı sağlıklı sağlayıcıya gider; bekleme/yeniden "
                    "deneme azalır",
                    risk="yedek sağlayıcının kalite/maliyet profili farklı olabilir",
                    rollback_hint=f"profiles.{name} primary ile fallback[0]'ı yeniden yer "
                    "değiştirin",
                    group_id=gid,
                )
            )
    return out


# --- R4: uyarılar (mutasyon yok) ------------------------------------------------------------------


def _rule_r4(ctx: _Ctx, inp: StatsInput | None) -> list[AdvisorWarning]:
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
                    message=f"{who}: şema güvenilirliği düşük",
                    metric=f"schema_valid {_rate_text(r)} < {_pct(prm.r4_min_schema_reliability)}",
                )
            )
    known: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    for s in ctx.snapshot.slices:
        key = s.provider or "bilinmiyor"
        known[key] += s.tokens_known
        unknown[key] += s.tokens_unknown
    for prov in sorted(set(known) | set(unknown)):
        n = known[prov] + unknown[prov]
        if n >= ctx.min_n and _ratio(unknown[prov], n) > prm.r4_unknown_tokens_rate:
            out.append(
                AdvisorWarning(
                    rule_id="R4",
                    message=f"{prov}: token ölçümü güvenilmez (çağrıların çoğunda bilinmiyor)",
                    metric=f"bilinmeyen token {unknown[prov]}/{n} "
                    f"({_pct(_ratio(unknown[prov], n))})",
                )
            )
    if inp is None:
        return out
    by_cat: dict[str, list[EscalationReason | None]] = defaultdict(list)
    for o in inp.outcomes:
        by_cat[o.task_category].append(
            o.escalation_reason if o.final_state == TaskState.ESCALATED else None
        )
    for cat in sorted(by_cat):
        items = by_cat[cat]
        if len(items) < ctx.min_n:
            continue
        counts = Counter(r.value for r in items if r is not None)
        for reason, k in sorted(counts.items()):
            share = _ratio(k, len(items))
            if share <= prm.r4_escalation_share:
                continue
            msg = f"{cat}: '{reason}' eskalasyonu tekrarlıyor"
            if reason == EscalationReason.MAX_ATTEMPTS.value:
                msg += (
                    f" (verification.max_attempts={ctx.policy.verification.max_attempts} sert "
                    "tavandır, danışman değiştirmez — ADR-001; görev bölme/bağlam iyileştirin)"
                )
            out.append(
                AdvisorWarning(
                    rule_id="R4", message=msg, metric=f"{k}/{len(items)} ({_pct(share)})"
                )
            )
    arch = [t for t in inp.telemetry if t.lane == "primary" and t.profile_name == ARCHITECT_PROFILE]
    if len(arch) >= ctx.min_n:
        k = sum(1 for t in arch if t.failure_tag == "timeout")
        if _ratio(k, len(arch)) > prm.r4_architect_timeout_rate:
            out.append(
                AdvisorWarning(
                    rule_id="R4",
                    message=f"{ARCHITECT_PROFILE}: zaman aşımı sık (ADR-006 D10 'izlenecek')",
                    metric=f"timeout {k}/{len(arch)} ({_pct(_ratio(k, len(arch)))})",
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
        raise policy_patch.PolicyPatchError("bad_path", "raporda aynı yol iki kez önerildi")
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
        parts.append(f"{units} öneri ({len(mutations)} değişiklik; kurallar: {rules}).")
    else:
        parts.append("Uygulanabilir öneri yok.")
    if warnings:
        parts.append(f"{len(warnings)} uyarı.")
    if insufficient:
        parts.append(
            f"{insufficient} dilim yetersiz veri (n < {min_n}); bunlardan öneri üretilmedi."
        )
    parts.append("Öneriler yalnız açık onayla, tek tek uygulanır.")
    return " ".join(parts)


def advise(
    snapshot: LabStatsSnapshot,
    policy: RoutingPolicy,
    params: AdvisorParams | None = None,
    *,
    inp: StatsInput | None = None,
) -> AdvisorReport:
    """Kural tabanlı danışman raporu (0 token, deterministik). ``inp`` snapshot'ın üretildiği
    ham girdidir (isteğe bağlı; R2 son-N, R3, R4 eskalasyon/mimar kuralları için)."""
    prm = params or AdvisorParams()
    min_n = effective_min_samples(snapshot, policy, prm)
    doc = cast("dict[str, object]", policy_patch.to_plain(policy.model_dump(mode="json")))
    ctx = _Ctx(
        snapshot=snapshot, policy=policy, params=prm, min_n=min_n, window=_window(snapshot), doc=doc
    )
    mutations = [*_rule_r1(ctx), *_rule_r2(ctx, inp), *_rule_r3(ctx, inp)]
    _assert_safe(ctx, mutations)
    warnings = _rule_r4(ctx, inp)
    insufficient = sum(1 for s in snapshot.slices if s.calls < min_n) + sum(
        1 for r in snapshot.shadow if r.n < min_n
    )
    return AdvisorReport(
        report_id=report_id_for(snapshot.snapshot_hash, policy.policy_revision),
        based_on_policy_revision=policy.policy_revision,
        snapshot_hash=snapshot.snapshot_hash,
        executive_summary=_summary(mutations, warnings, insufficient, min_n),
        mutations=mutations,
        context_suggestions=[],
        warnings=warnings,
        insufficient_data_slices=insufficient,
    )
