// İstatistik sekmesi: GET /api/lab/stats (ADR-007 D8). Örnek sayısı `min_samples_display` altındaki
// dilimlerde sayı gösterilmez ("yetersiz veri").
import type { LabFilter } from "../../api/client";
import type { LabStatsSnapshot, StatsSlice } from "../../api/types";
import { Empty, ErrorNote, Panel } from "../../components/ui";
import { useApi, useLoader } from "../../hooks";
import {
  CATEGORY_LABEL,
  CIRCUIT_REASON_LABEL,
  ESCALATION_LABEL,
  FAILURE_TAG_LABEL,
  fmtOpenDuration,
  fmtPct,
  fmtTime,
  ROLE_LABEL,
  TIER_LABEL,
} from "../../lib/labels";
import { useT } from "../../i18n";
import { Insufficient, RateCell, td, th } from "./shared";

const cat = (c: string | null | undefined) => (c ? (CATEGORY_LABEL[c] ?? c) : "—");

function sliceName(s: StatsSlice): string {
  return [s.project_lang, s.provider && `${s.provider}/${s.model_name ?? "?"}`].filter(Boolean).join(" · ") || "—";
}

function counts(map: Record<string, number> | undefined, labels: Record<string, string>) {
  const entries = Object.entries(map ?? {});
  if (entries.length === 0) return <span className="text-ink-3">—</span>;
  return entries.map(([k, v]) => (
    <span key={k} className="mr-2 whitespace-nowrap">
      {labels[k] ?? k}: <b>{v}</b>
    </span>
  ));
}

export function StatsTab({ filter, refresh = 0 }: { filter: LabFilter; refresh?: number }) {
  const t = useT();
  const api = useApi();
  const stats = useLoader(() => api.labStats(filter), [api, filter], refresh);
  const s = stats.data;
  if (!s) {
    return (
      <div className="space-y-2">
        <ErrorNote text={stats.error} />
        {!stats.error && <Empty>{stats.loading ? t("lab.stats.loading") : t("lab.stats.noData")}</Empty>}
      </div>
    );
  }
  return <StatsView s={s} error={stats.error} />;
}

function StatsView({ s, error }: { s: LabStatsSnapshot; error: string | null }) {
  const t = useT();
  const min = s.params?.min_samples_display ?? 10;
  const slices = s.slices ?? [];
  const empty = slices.length === 0 && (s.provider_calls ?? []).length === 0;
  return (
    <div className="space-y-4">
      <ErrorNote text={error} />
      <p className="text-xs text-ink-3">
        {s.project ? t("lab.stats.project", { name: s.project }) : t("lab.stats.allProjects")}
        {s.window_days ? t("lab.stats.lastDays", { n: s.window_days }) : t("lab.stats.allTime")}
        {s.policy_revision && t("lab.stats.policy", { rev: s.policy_revision })}
        {t("lab.stats.minNote", { min })}
        {s.skipped_rows > 0 && t("lab.stats.skipped", { n: s.skipped_rows })}
      </p>
      {empty && <Empty>{t("lab.stats.empty")}</Empty>}

      <Panel title={t("lab.stats.fpyPanel")}>
        {slices.length === 0 ? (
          <Empty>{t("lab.stats.noSlices")}</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr>
                  <th className={th}>{t("lab.stats.col.taskType")}</th>
                  <th className={th}>{t("lab.general.col.role")}</th>
                  <th className={th}>{t("lab.general.col.model")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.calls")}</th>
                  <th className={th}>{t("lab.stats.col.fpy")}</th>
                  <th className={th}>{t("lab.general.col.success")}</th>
                </tr>
              </thead>
              <tbody>
                {slices.map((sl, i) => {
                  const low = sl.calls < min;
                  return (
                    <tr key={i} className={`border-t border-line ${low ? "opacity-60" : ""}`} data-testid="slice-row">
                      <td className={td}>{cat(sl.task_category)}</td>
                      <td className={td}>{sl.role ? (ROLE_LABEL[sl.role] ?? sl.role) : "—"}</td>
                      <td className={td}>{sliceName(sl)}</td>
                      <td className={`${td} text-right`}>{low ? "—" : sl.calls}</td>
                      <td className={td}>{low ? <Insufficient n={sl.calls} /> : <RateCell rate={sl.fpy} min={min} />}</td>
                      <td className={td}>{low ? <Insufficient /> : <RateCell rate={sl.success} min={min} />}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel title={t("lab.stats.tierMissPanel")}>
        <p className="mb-2 text-xs text-ink-3">
          {t("lab.stats.tierMissNote")}
        </p>
        {Object.keys(s.tier_miss ?? {}).length === 0 && (s.tier_miss_by_category ?? []).length === 0 ? (
          <Empty>{t("lab.stats.noData")}</Empty>
        ) : (
          <table className="w-full text-xs">
            <thead>
              <tr>
                <th className={th}>{t("lab.stats.col.tier")}</th>
                <th className={th}>{t("lab.stats.col.taskType")}</th>
                <th className={th}>{t("lab.stats.col.miss")}</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(s.tier_miss ?? {}).map(([tier, r]) => (
                <tr key={`t-${tier}`} className="border-t border-line">
                  <td className={td}>{TIER_LABEL[tier] ?? tier}</td>
                  <td className={td}>{t("lab.stats.all")}</td>
                  <td className={td}>
                    <RateCell rate={r} min={min} />
                  </td>
                </tr>
              ))}
              {(s.tier_miss_by_category ?? []).map((r) => (
                <tr key={`${r.tier}-${r.task_category}`} className="border-t border-line">
                  <td className={td}>{TIER_LABEL[r.tier] ?? r.tier}</td>
                  <td className={td}>{cat(r.task_category)}</td>
                  <td className={td}>
                    <RateCell rate={r.miss} min={min} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title={t("lab.stats.escPanel")}>
        <div className="text-sm">{counts(s.escalation_reasons, ESCALATION_LABEL)}</div>
        {(s.escalation_by_category ?? []).length > 0 && (
          <table className="mt-2 w-full text-xs">
            <thead>
              <tr>
                <th className={th}>{t("lab.stats.col.taskType")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.attempted")}</th>
                <th className={th}>{t("lab.stats.col.reasons")}</th>
              </tr>
            </thead>
            <tbody>
              {(s.escalation_by_category ?? []).map((c) => (
                <tr key={c.task_category} className="border-t border-line">
                  <td className={td}>{cat(c.task_category)}</td>
                  <td className={`${td} text-right`}>{c.attempted}</td>
                  <td className={td}>
                    {c.attempted < min ? <Insufficient n={c.attempted} /> : counts(c.by_reason, ESCALATION_LABEL)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title={t("lab.stats.providerPanel")}>
        {(s.provider_calls ?? []).length === 0 ? (
          <Empty>{t("lab.stats.noData")}</Empty>
        ) : (
          <table className="w-full text-xs">
            <thead>
              <tr>
                <th className={th}>{t("lab.stats.col.providerProfile")}</th>
                <th className={`${th} text-right`}>{t("lab.general.col.calls")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.errorRate")}</th>
                <th className={th}>{t("lab.stats.col.breakdown")}</th>
              </tr>
            </thead>
            <tbody>
              {(s.provider_calls ?? []).map((p, i) => {
                const failed = Object.entries(p.failure_tags ?? {})
                  .filter(([k]) => k !== "none")
                  .reduce((a, [, v]) => a + v, 0);
                const low = p.calls < min;
                return (
                  <tr key={i} className={`border-t border-line ${low ? "opacity-60" : ""}`}>
                    <td className={td}>
                      {p.provider}
                      {p.profile_name && <span className="text-ink-3"> ({p.profile_name})</span>}
                    </td>
                    <td className={`${td} text-right`}>{p.calls}</td>
                    <td className={`${td} text-right`}>
                      {low ? <Insufficient /> : p.calls > 0 ? fmtPct(failed / p.calls) : "—"}
                    </td>
                    <td className={td}>{counts(p.failure_tags, FAILURE_TAG_LABEL)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title={t("lab.stats.circuitPanel")}>
        {(s.circuit ?? []).length === 0 ? (
          <Empty>{t("lab.stats.noCircuit")}</Empty>
        ) : (
          <table className="w-full text-xs">
            <thead>
              <tr>
                <th className={th}>{t("lab.general.col.provider")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.opened")}</th>
                <th className={th}>{t("lab.stats.col.reasons")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.openFor")}</th>
                <th className={th}>{t("lab.stats.col.now")}</th>
              </tr>
            </thead>
            <tbody>
              {(s.circuit ?? []).map((c) => (
                <tr key={c.provider} className="border-t border-line">
                  <td className={td}>{c.provider}</td>
                  <td className={`${td} text-right`}>{c.opened}</td>
                  <td className={td}>{counts(c.by_reason, CIRCUIT_REASON_LABEL)}</td>
                  <td className={`${td} text-right`}>{fmtOpenDuration(c.open_seconds)}</td>
                  <td className={td}>{c.open_since ? t("lab.stats.openSince", { time: fmtTime(c.open_since) }) : t("lab.stats.closed")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title={t("lab.stats.fullPanel")}>
        {(s.full_verify ?? []).length === 0 ? (
          <Empty>{t("lab.stats.noFull")}</Empty>
        ) : (
          <table className="w-full text-xs">
            <thead>
              <tr>
                <th className={th}>{t("lab.stats.col.taskType")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.fullVerif")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.recentBlocking")}</th>
                <th className={`${th} text-right`}>{t("lab.stats.col.zeroStreak")}</th>
              </tr>
            </thead>
            <tbody>
              {(s.full_verify ?? []).map((f) => (
                <tr key={f.task_category} className="border-t border-line">
                  <td className={td}>{cat(f.task_category)}</td>
                  <td className={`${td} text-right`}>{f.full_verifications}</td>
                  <td className={`${td} text-right`}>
                    {t("lab.stats.recent", { n: f.recent_n, blocking: f.recent_blocking })}
                  </td>
                  <td className={`${td} text-right`}>{f.zero_streak}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title={t("lab.stats.architectTimeout")}>
        <RateCell rate={s.architect_timeout} min={min} />
      </Panel>
    </div>
  );
}
