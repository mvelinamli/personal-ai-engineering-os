"""Saf istatistik motoru (ADR-007 D8, A adımı): ``compute(StatsInput) -> LabStatsSnapshot``.

SQL yalnız süzer (``LabStore.fetch_stats_input``: proje, zaman penceresi 7/30/90 gün ya da
``policy_revision``); bütün metrikler burada hesaplanır. Saflık (D12, ``LAB_PURE_MODULES``): I/O,
LLM, saat, rastgelelik, asyncio yok; yalnız ``contracts/`` + izinli stdlib. Aynı girdi → bayt bayt
aynı snapshot (``snapshot_hash`` = sha256(snapshot JSON'u, hash alanı boşken)); snapshot duvar
saatine hiç bağlı değildir (açık kalan devre süreye katılmaz, ``open_since`` ile verilir).

Metrik tanımları:

* **Telemetri dilimi** — anahtar ``(project_lang, task_category, role, provider, model_name,
  profile_name)``; yalnız ``lane="primary"`` satırları (gölge verisi ``experiments``'tadır).
  Boş ``provider``/``model_name`` (sıkıştırıcı istisnası, "uygun aday yok") ``"bilinmiyor"``
  dilimine konur (çağrı sayılır, uydurulmaz).
  ``calls`` satır sayısı; ``schema_reliability`` = ``schema_valid`` / çağrı (her rol);
  ``scope_discipline`` = 1 − ``scope_violation`` / işçi çağrısı (yalnız ``role="worker"``).
  Token: ``tokens_in`` ve ``tokens_out`` ikisi de biliniyorsa "bilinen", aksi "bilinmiyor"
  (tahmin uydurulmaz); ort./medyan yalnız bilinenlerden. Süre: ort./medyan/p90 (en yakın sıra).
* **Görev sonuçları** (``task_outcomes``) — her görev, 1. denemesini üreten işçi çağrısının
  dilimine bağlanır (aynı ``run_id``/``task_id``'nin ``attempt=1`` işçi satırlarından
  ``(started_at, event_id)`` sırasıyla **sonuncusu**: yedeğe geçişte sonucu üreten çağrı). İşçi
  satırı yoksa (pencere dışı / eski kayıt) görev düzeyi dilime düşer: ``role``/``provider``/
  ``model_name`` ``None``, ``profile_name`` = ``assigned_profile``, ``calls=0``. Hiç denenmemiş
  görev (``attempts == 0``, ör. bağımlılığı düştüğü için atlanan) oranlara girmez.
  ``fpy`` = (1. deneme ``first_pass`` ∧ APPROVED ∧ ``staging_failed=0``) / denenen görev;
  ``first_pass`` bilinmeyen eski kayıtta ``attempts == 1`` ∧ APPROVED kullanılır.
  ``success`` = APPROVED / denenen görev; ``retry_amplification`` = APPROVED görevlerde ort.
  ``attempts``.
* **Cross-Family Catch Rate** — ``subject_family`` ve ``blocking_findings`` dolu denetçi satırları;
  ``(subject_family → model_family)`` çiftinde ``blocking_findings > 0`` / denetim.
* **Gölge liderlik tablosu** — yalnız ``status="completed"`` deneyler (``error``/``preempted``/
  ``dropped``/``skipped_quota`` istatistiğe girmez, D6). Anahtar ``(aday sağlayıcı/model,
  birincil sağlayıcı/model, kategori)``; ayrıca kategori ``None`` = tüm kategoriler toplamı.
  Eşleştirme ``is_first_pass`` (K4 b) ile; ``tier_source="candidate"`` çiftleri dahildir.
  ``parity`` = aday ≥ birincil; ``both_failed`` ayrı; McNemar kesin: ``b`` yalnız aday geçti,
  ``c`` yalnız birincil geçti, ``p = min(1, 2·P(X ≤ min(b, c)))``, ``X ~ Bin(b + c, 0.5)``
  (``b + c = 0`` → 1.0). ``median_token_ratio`` = aday (in+out) / birincil (in+out), iki taraf da
  tam biliniyorsa (``token_ratio_n`` = dayandığı deney sayısı). Kademe uyuşmazlıklı deneyler
  eşleştirmeden çıkarılmaz; satırın ``tier_mismatch`` alanında sayılır.
* **Eskalasyon nedenleri** — denenmiş (``attempts > 0``) görevlerde ``escalation_reason``
  dağılımı (anahtar sıralı); ``escalation_by_category`` aynı tanımı kategori başına verir
  (payda: kategorideki denenmiş görev).
* **Kademe kaçırma** — ``first_verify_tier ∈ {skip, light}`` başına: ``staging_failed`` /
  staging'e ulaşan görev (APPROVED ∨ ``staging_failed``); ``tier_miss_by_category`` aynı tanımla
  kategori × kademe.
* **Son N full denetim** (``full_verify``) — kategori başına ``role="verifier"``,
  ``verify_tier="full"``, ``blocking_findings`` bilinen satırlar ``(UTC started_at, event_id)``
  sırasıyla: son ``recent_full_window`` denetimde blocking toplamı ve en yeniden geriye sıfır
  serisi.
* **Sağlayıcı çağrıları** (``provider_calls``) — (profil, sağlayıcı) başına çağrı ve ``none``
  dışı ``failure_tag`` sayıları; ``architect_timeout`` = mimar profili çağrılarında ``timeout``.
* **Devre olayları** — sağlayıcı başına ``to_state="open"`` geçiş sayısı, açılış nedenleri ve
  kapanmış ``open`` aralıklarının toplam süresi; hâlâ açıksa açılış anı ``open_since``.
* **Örnek yeterliliği** — her ``Rate`` Wilson %95 GA taşır; ``n < min_samples_display`` →
  ``insufficient_data=True`` (değer yine verilir).
"""

from __future__ import annotations

import hashlib
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable
from fractions import Fraction

from aios_daemon.contracts.config import ARCHITECT_PROFILE, POLICY_REVISION_UNKNOWN
from aios_daemon.contracts.lab import (
    CategoryEscalation,
    CircuitEvent,
    CircuitSummary,
    CrossFamilyRate,
    FullVerifyStreak,
    LabStatsSnapshot,
    ProviderCallStats,
    Rate,
    ShadowExperimentRecord,
    ShadowLeaderboardRow,
    StatsInput,
    StatsParams,
    StatsSlice,
    TaskOutcome,
    TierMissByCategory,
)
from aios_daemon.contracts.run import TaskState
from aios_daemon.contracts.telemetry import ExecutionTelemetry

# "bilinmiyor" dilimi (ADR-007 D7/A): revizyonu ya da profili bilinmeyen eski satırlar.
UNKNOWN_LABEL = "unknown"
ALL_REVISIONS_LABEL = "all revisions"
# Kademe kaçırma yalnız denetimin seyreldiği kademelerde ölçülür (ADR-001 "Sonuçlar").
TIER_MISS_TIERS = ("skip", "light")

SliceKey = tuple[str | None, str | None, str | None, str | None, str | None, str | None]
LeaderKey = tuple[str, str, str, str, str | None]


# --- temel istatistik -----------------------------------------------------------------------------


def wilson(k: int, n: int, z: float) -> tuple[float, float]:
    """Wilson skor aralığı (n > 0). ``z`` tek kaynaktan (``StatsParams.z``) gelir. Sınırlar
    [0, 1]'e kırpılır; k = 0 → alt 0, k = n → üst 1."""
    if n <= 0:
        raise ValueError("n must be > 0")
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    lo = 0.0 if k == 0 else max(0.0, center - half)
    hi = 1.0 if k == n else min(1.0, center + half)
    return lo, hi


def rate(k: int, n: int, params: StatsParams) -> Rate:
    """k/n + Wilson GA; ``n < min_samples_display`` → yetersiz örnek işareti."""
    insufficient = n < params.min_samples_display
    if n == 0:
        return Rate(k=0, n=0, insufficient_data=insufficient)
    lo, hi = wilson(k, n, params.z)
    return Rate(k=k, n=n, value=k / n, ci_low=lo, ci_high=hi, insufficient_data=insufficient)


def mcnemar_exact(b: int, c: int) -> float:
    """Eşleştirilmiş kesin işaret testi (çift yönlü): ``min(1, 2·P(X ≤ min(b, c)))``,
    ``X ~ Bin(b + c, 0.5)``. Kesin kesirle hesaplanır (``math.comb``)."""
    if b < 0 or c < 0:
        raise ValueError("b and c must be >= 0")
    m = b + c
    if m == 0:
        return 1.0
    tail = sum(math.comb(m, i) for i in range(min(b, c) + 1))
    return float(min(Fraction(1), Fraction(2 * tail, 2**m)))


def percentile_nearest_rank(values: list[int] | list[float], q: float) -> float | None:
    """En yakın sıra yöntemi (enterpolasyonsuz, deterministik); boş liste → None."""
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, math.ceil(q * len(ordered)) - 1)
    return float(ordered[idx])


def _mean(values: list[int] | list[float]) -> float | None:
    return float(statistics.fmean(values)) if values else None


def _median(values: list[int] | list[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def policy_revision_label(revision: str | None) -> str:
    """Gösterim etiketi: işaret → ``"bilinmiyor"``, ``None`` (süzgeç yok) → tüm revizyonlar."""
    if revision == POLICY_REVISION_UNKNOWN:
        return UNKNOWN_LABEL
    return ALL_REVISIONS_LABEL if revision is None else revision


def _sort_key(key: Iterable[str | None]) -> tuple[tuple[int, str], ...]:
    """None'lar en sonda; aynı girdi → aynı sıra."""
    return tuple((1, "") if v is None else (0, v) for v in key)


# --- görev sonuçları --------------------------------------------------------------------------


def outcome_first_pass(o: TaskOutcome) -> bool:
    """FPY payı: 1. deneme ilk denemede geçti ∧ onaylandı ∧ staging'de düşmedi (D8)."""
    approved = o.final_state == TaskState.APPROVED
    first = o.first_pass if o.first_pass is not None else (o.attempts == 1 and approved)
    return first and approved and not o.staging_failed


def _attempted(o: TaskOutcome) -> bool:
    return o.attempts > 0


# --- dilimler ---------------------------------------------------------------------------------


def _provider(t: ExecutionTelemetry) -> str:
    """Boş sağlayıcı (sıkıştırıcı istisnası / "uygun aday yok" satırı) → ``"bilinmiyor"``."""
    return t.provider or UNKNOWN_LABEL


def _tel_key(t: ExecutionTelemetry) -> SliceKey:
    model = t.model_name or UNKNOWN_LABEL
    return (t.project_lang, t.task_category, t.role, _provider(t), model, t.profile_name)


def _utc_iso(t: ExecutionTelemetry) -> str:
    """Saat dilimi farkından bağımsız sıralama anahtarı (naive → UTC kabul; yerel saat okunmaz)."""
    dt = t.started_at
    off = dt.utcoffset()
    naive = dt.replace(tzinfo=None)
    return (naive - off if off is not None else naive).isoformat()


def _first_worker_keys(rows: list[ExecutionTelemetry]) -> dict[tuple[str, str], SliceKey]:
    """(run_id, task_id) → 1. denemeyi üreten (son) işçi çağrısının dilim anahtarı."""
    firsts: dict[tuple[str, str], tuple[tuple[str, str], SliceKey]] = {}
    for t in rows:
        if t.role != "worker" or t.attempt != 1 or t.task_id is None:
            continue
        order = (_utc_iso(t), t.event_id)
        ident = (t.run_id, t.task_id)
        prev = firsts.get(ident)
        if prev is None or order > prev[0]:
            firsts[ident] = (order, _tel_key(t))
    return {k: v[1] for k, v in firsts.items()}


def _slices(
    telemetry: list[ExecutionTelemetry], outcomes: list[TaskOutcome], params: StatsParams
) -> list[StatsSlice]:
    groups: dict[SliceKey, list[ExecutionTelemetry]] = defaultdict(list)
    for t in telemetry:
        groups[_tel_key(t)].append(t)
    owners = _first_worker_keys(telemetry)
    by_slice: dict[SliceKey, list[TaskOutcome]] = defaultdict(list)
    for o in outcomes:
        key = owners.get((o.run_id, o.task_id))
        if key is None:
            key = (o.project_lang, o.task_category, None, None, None, o.assigned_profile)
        by_slice[key].append(o)

    out: list[StatsSlice] = []
    for key in sorted(set(groups) | set(by_slice), key=_sort_key):
        rows = groups.get(key, [])
        tasks = [o for o in by_slice.get(key, []) if _attempted(o)]
        if not rows and not tasks:
            continue  # yalnız hiç denenmemiş görevler: boş dilim üretilmez
        lang, cat, role, provider, model, profile = key
        calls = len(rows)
        fields: dict[str, object] = {}
        if rows:
            fields["schema_reliability"] = rate(sum(t.schema_valid for t in rows), calls, params)
            if role == "worker":
                bad = sum(t.failure_tag == "scope_violation" for t in rows)
                fields["scope_discipline"] = rate(calls - bad, calls, params)
            known = [t for t in rows if t.tokens_in is not None and t.tokens_out is not None]
            t_in = [t.tokens_in for t in known if t.tokens_in is not None]
            t_out = [t.tokens_out for t in known if t.tokens_out is not None]
            durations = [t.duration_ms for t in rows]
            fields |= {
                "tokens_known": len(known),
                "tokens_unknown": calls - len(known),
                "avg_tokens_in": _mean(t_in),
                "median_tokens_in": _median(t_in),
                "avg_tokens_out": _mean(t_out),
                "median_tokens_out": _median(t_out),
                "avg_prompt_chars": _mean([t.prompt_chars for t in rows]),
                "avg_duration_ms": _mean(durations),
                "median_duration_ms": _median(durations),
                "p90_duration_ms": percentile_nearest_rank(durations, 0.9),
            }
        fpy: Rate | None = None
        if tasks:
            approved = [o for o in tasks if o.final_state == TaskState.APPROVED]
            fpy = rate(sum(outcome_first_pass(o) for o in tasks), len(tasks), params)
            fields["fpy"] = fpy
            fields["success"] = rate(len(approved), len(tasks), params)
            fields["retry_amplification"] = _mean([o.attempts for o in approved])
        insufficient = calls < params.min_samples_display and (fpy is None or fpy.insufficient_data)
        out.append(
            StatsSlice.model_validate(
                {
                    "project_lang": lang,
                    "task_category": cat,
                    "role": role,
                    "provider": provider,
                    "model_name": model,
                    "profile_name": profile,
                    "calls": calls,
                    "insufficient_data": insufficient,
                    **fields,
                }
            )
        )
    return out


def _cross_family(
    telemetry: list[ExecutionTelemetry], params: StatsParams
) -> list[CrossFamilyRate]:
    counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for t in telemetry:
        if t.role != "verifier" or t.subject_family is None or t.blocking_findings is None:
            continue
        c = counts[(t.subject_family, t.model_family)]
        c[0] += t.blocking_findings > 0
        c[1] += 1
    return [
        CrossFamilyRate(worker_family=w, verifier_family=v, catch_rate=rate(k, n, params))
        for (w, v), (k, n) in sorted(counts.items())
    ]


# --- gölge liderlik tablosu -------------------------------------------------------------------


def _leader_keys(e: ShadowExperimentRecord) -> tuple[LeaderKey, LeaderKey]:
    base = (e.candidate_provider, e.candidate_model, e.primary_provider, e.primary_model)
    return (*base, e.task_category), (*base, None)


def _completed(experiments: list[ShadowExperimentRecord]) -> list[ShadowExperimentRecord]:
    return [
        e for e in experiments if e.status == "completed" and e.candidate_first_pass is not None
    ]


def _group_experiments(
    experiments: list[ShadowExperimentRecord],
) -> dict[LeaderKey, list[ShadowExperimentRecord]]:
    groups: dict[LeaderKey, list[ShadowExperimentRecord]] = defaultdict(list)
    for e in _completed(experiments):
        for key in _leader_keys(e):
            groups[key].append(e)
    return groups


def _token_total(tokens_in: int | None, tokens_out: int | None) -> int | None:
    if tokens_in is None or tokens_out is None:
        return None
    return tokens_in + tokens_out


def _leaderboard(
    experiments: list[ShadowExperimentRecord], params: StatsParams
) -> list[ShadowLeaderboardRow]:
    out: list[ShadowLeaderboardRow] = []
    groups = _group_experiments(experiments)
    for key in sorted(groups, key=_sort_key):
        rows = groups[key]
        n = len(rows)
        cand = [bool(e.candidate_first_pass) for e in rows]
        prim = [e.primary_first_pass for e in rows]
        b = sum(c and not p for c, p in zip(cand, prim, strict=True))
        c_ = sum(p and not c for c, p in zip(cand, prim, strict=True))
        both_failed = sum(not c and not p for c, p in zip(cand, prim, strict=True))
        parity = sum(c >= p for c, p in zip(cand, prim, strict=True))
        ratios: list[float] = []
        for e in rows:
            ct = _token_total(e.candidate_tokens_in, e.candidate_tokens_out)
            pt = _token_total(e.primary_tokens_in, e.primary_tokens_out)
            if ct is not None and pt is not None and pt > 0:
                ratios.append(ct / pt)
        cp, cm, pp, pm, cat = key
        out.append(
            ShadowLeaderboardRow(
                candidate_provider=cp,
                candidate_model=cm,
                primary_provider=pp,
                primary_model=pm,
                task_category=cat,
                n=n,
                parity=rate(parity, n, params),
                candidate_fpy=rate(sum(cand), n, params),
                primary_fpy=rate(sum(prim), n, params),
                both_failed=both_failed,
                discordant_candidate=b,
                discordant_primary=c_,
                mcnemar_p=mcnemar_exact(b, c_),
                median_token_ratio=_median(ratios),
                token_ratio_n=len(ratios),
                tier_mismatch=sum(e.tier_mismatch for e in rows),
                insufficient_data=n < params.min_samples_display,
            )
        )
    return out


# --- görev düzeyi dağılımlar ------------------------------------------------------------------


def _escalation_reason(o: TaskOutcome) -> str | None:
    """Eskalasyon nedeni (tek tanım): yalnız denenmiş görevlerde (``attempts > 0``)."""
    if not _attempted(o) or o.escalation_reason is None:
        return None
    return str(o.escalation_reason.value)


def _escalation_reasons(outcomes: list[TaskOutcome]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for o in outcomes:
        reason = _escalation_reason(o)
        if reason is not None:
            counts[reason] += 1
    return dict(sorted(counts.items()))


def _escalation_by_category(outcomes: list[TaskOutcome]) -> list[CategoryEscalation]:
    attempted: dict[str, int] = defaultdict(int)
    reasons: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for o in outcomes:
        if not _attempted(o):
            continue
        attempted[o.task_category] += 1
        reason = _escalation_reason(o)
        if reason is not None:
            reasons[o.task_category][reason] += 1
    return [
        CategoryEscalation(
            task_category=cat,
            attempted=attempted[cat],
            by_reason=dict(sorted(reasons[cat].items())),
        )
        for cat in sorted(attempted)
    ]


def _reached_staging(o: TaskOutcome) -> bool:
    return o.final_state == TaskState.APPROVED or o.staging_failed


def _tier_miss(outcomes: list[TaskOutcome], params: StatsParams) -> dict[str, Rate]:
    out: dict[str, Rate] = {}
    for tier in TIER_MISS_TIERS:
        reached = [o for o in outcomes if o.first_verify_tier == tier and _reached_staging(o)]
        out[tier] = rate(sum(o.staging_failed for o in reached), len(reached), params)
    return out


def _tier_miss_by_category(
    outcomes: list[TaskOutcome], params: StatsParams
) -> list[TierMissByCategory]:
    """Kategori × kademe kaçırma; ``_tier_miss`` ile aynı pay/payda (staging'e ulaşan)."""
    counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for o in outcomes:
        tier = o.first_verify_tier
        if tier not in TIER_MISS_TIERS or not _reached_staging(o):
            continue
        c = counts[(tier, o.task_category)]
        c[0] += o.staging_failed
        c[1] += 1
    order = {t: i for i, t in enumerate(TIER_MISS_TIERS)}
    return [
        TierMissByCategory.model_validate(
            {"tier": tier, "task_category": cat, "miss": rate(k, n, params)}
        )
        for (tier, cat), (k, n) in sorted(
            counts.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])
        )
    ]


def _full_verify(
    telemetry: list[ExecutionTelemetry], params: StatsParams
) -> list[FullVerifyStreak]:
    by_cat: dict[str, list[ExecutionTelemetry]] = defaultdict(list)
    for t in telemetry:
        if t.role == "verifier" and t.verify_tier == "full" and t.blocking_findings is not None:
            by_cat[t.task_category].append(t)
    window = params.recent_full_window
    out: list[FullVerifyStreak] = []
    for cat in sorted(by_cat):
        rows = sorted(by_cat[cat], key=lambda t: (_utc_iso(t), t.event_id))
        blocking = [t.blocking_findings or 0 for t in rows]
        recent = blocking[-window:]
        streak = 0
        for b in reversed(blocking):
            if b:
                break
            streak += 1
        out.append(
            FullVerifyStreak(
                task_category=cat,
                full_verifications=len(rows),
                recent_window=window,
                recent_n=len(recent),
                recent_blocking=sum(recent),
                zero_streak=streak,
            )
        )
    return out


def _provider_calls(telemetry: list[ExecutionTelemetry]) -> list[ProviderCallStats]:
    calls: dict[tuple[str | None, str], int] = defaultdict(int)
    tags: dict[tuple[str | None, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in telemetry:
        key = (t.profile_name, _provider(t))
        calls[key] += 1
        if t.failure_tag != "none":
            tags[key][t.failure_tag] += 1
    return [
        ProviderCallStats(
            profile_name=profile,
            provider=provider,
            calls=calls[(profile, provider)],
            failure_tags=dict(sorted(tags[(profile, provider)].items())),
        )
        for profile, provider in sorted(calls, key=_sort_key)
    ]


def _architect_timeout(telemetry: list[ExecutionTelemetry], params: StatsParams) -> Rate:
    rows = [t for t in telemetry if t.profile_name == ARCHITECT_PROFILE]
    return rate(sum(t.failure_tag == "timeout" for t in rows), len(rows), params)


def _circuit(events: list[CircuitEvent]) -> list[CircuitSummary]:
    """Duvar saati okunmaz: yalnız kapanmış açık aralıklar süreye girer; açık kalan devrenin
    açılış anı ``open_since`` (snapshot yalnız girdiye bağlı kalır, D8)."""
    by_provider: dict[str, list[CircuitEvent]] = defaultdict(list)
    for ev in events:
        by_provider[ev.provider].append(ev)
    out: list[CircuitSummary] = []
    for provider in sorted(by_provider):
        evs = sorted(by_provider[provider], key=lambda e: (e.at.timestamp(), e.id or 0))
        opened = 0
        reasons: dict[str, int] = defaultdict(int)
        seconds = 0.0
        open_since: CircuitEvent | None = None
        for ev in evs:
            if ev.to_state == "open":
                opened += 1
                reasons[ev.reason] += 1
                if open_since is None:
                    open_since = ev
            elif open_since is not None:
                seconds += max(0.0, ev.at.timestamp() - open_since.at.timestamp())
                open_since = None
        out.append(
            CircuitSummary(
                provider=provider,
                opened=opened,
                by_reason=dict(sorted(reasons.items())),
                open_seconds=seconds,
                open_since=None if open_since is None else open_since.at,
            )
        )
    return out


# --- giriş noktası ----------------------------------------------------------------------------


def snapshot_hash(snapshot: LabStatsSnapshot) -> str:
    """``snapshot_hash`` alanı boşken JSON'un sha256'sı (anahtar sırası sözleşme sırasıdır)."""
    body = snapshot.model_copy(update={"snapshot_hash": ""}).model_dump_json()
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def compute(inp: StatsInput, params: StatsParams | None = None) -> LabStatsSnapshot:
    """Tüm metrikler (D8). Aynı girdi + parametre → bayt bayt aynı snapshot (duvar saati yok)."""
    params = params or StatsParams()
    telemetry = [t for t in inp.telemetry if t.lane == "primary"]
    snap = LabStatsSnapshot(
        project=inp.project,
        window_days=inp.window_days,
        policy_revision=inp.policy_revision,
        params=params,
        slices=_slices(telemetry, inp.outcomes, params),
        cross_family=_cross_family(telemetry, params),
        shadow=_leaderboard(inp.experiments, params),
        escalation_reasons=_escalation_reasons(inp.outcomes),
        tier_miss=_tier_miss(inp.outcomes, params),
        circuit=_circuit(inp.circuit_events),
        tier_miss_by_category=_tier_miss_by_category(inp.outcomes, params),
        full_verify=_full_verify(telemetry, params),
        provider_calls=_provider_calls(telemetry),
        escalation_by_category=_escalation_by_category(inp.outcomes),
        architect_timeout=_architect_timeout(telemetry, params),
        skipped_rows=inp.skipped_rows,
    )
    return snap.model_copy(update={"snapshot_hash": snapshot_hash(snap)})
