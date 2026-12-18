// AI Lab (Faz 8 C3): yalnız sol alttaki girdiden açılan sakin tam sayfa görünüm. Genel (salt görüntüleme),
// İstatistik, Gölge, Danışman. Genişlik kabuğun 780px tuvalidir; geniş tablolar kendi içinde yatay kayar
// (kabuğu Lab için genişletmek oturum/Build ekranlarının okuma genişliğini bozardı). Renk yalnız sinyal.
import { useCallback, useState } from "react";
import type { LabFilter } from "../api/client";
import { useRegisterCommands, type Command } from "../commands/registry";
import { Button, Empty, ErrorNote, Panel } from "../components/ui";
import { useApi, useLoader } from "../hooks";
import { formatNumber, t as tg, useT } from "../i18n";
import { useOptionalShell, type LabSection } from "../layout/shellState";
import { fmtMs, fmtPct, fmtTime } from "../lib/labels";
import { AdvisorTab } from "./lab/AdvisorTab";
import { ShadowTab } from "./lab/ShadowTab";
import { BenchmarkTab } from "./lab/BenchmarkTab";
import { StatsTab } from "./lab/StatsTab";
import { DAY_OPTIONS, DEFAULT_FILTER, FilterBar } from "./lab/shared";

export const PAGE_SIZE = 50;

const th = "px-2 py-1 text-left font-medium text-ink-2";
const td = "px-2 py-1";

function yesNo(v: boolean | null | undefined): string {
  return v == null ? "—" : v ? tg("lab.yes") : tg("lab.no");
}

type LabTab = LabSection;
const LAB_TABS: { id: LabTab; labelKey: "lab.tab.general" | "lab.tab.stats" | "lab.tab.shadow" | "lab.tab.benchmark" | "lab.tab.advisor" }[] = [
  { id: "general", labelKey: "lab.tab.general" },
  { id: "stats", labelKey: "lab.tab.stats" },
  { id: "shadow", labelKey: "lab.tab.shadow" },
  { id: "benchmark", labelKey: "lab.tab.benchmark" },
  { id: "advisor", labelKey: "lab.tab.advisor" },
];

export const LAB_TAB_ORDER = LAB_TABS.map((x) => x.id);

export function Lab() {
  const t = useT();
  // Bölüm kabukta tutulur (sol panel aynı bölümü listeler); kabuk yoksa yerel durum kullanılır.
  const shell = useOptionalShell();
  const shellDispatch = shell?.dispatch;
  const [localTab, setLocalTab] = useState<LabTab>("general");
  const tab: LabTab = shell?.state.labSection ?? localTab;
  const setTab = useCallback(
    (x: LabTab) => (shellDispatch ? shellDispatch({ type: "setLabSection", section: x }) : setLocalTab(x)),
    [shellDispatch],
  );
  const [filter, setFilter] = useState<LabFilter>(DEFAULT_FILTER);
  // Cmd+K komutları bu sayaç/bayrakla sekmeleri yeniden yükletir / analizi çalıştırır.
  const [refresh, setRefresh] = useState(0);
  const [analyzeRequested, setAnalyzeRequested] = useState(false);
  // Sol şerit noktası: Danışman analiz/uygulama sonucu kabuğa yazılır (kabuk yoksa sessizce atlanır).
  const reportPending = useCallback(
    (value: { count: number; reportId: string } | null) => shellDispatch?.({ type: "setAdvisorPending", value }),
    [shellDispatch],
  );

  // İkincil eylemler (yenile, dönem, süzgeç temizle, sekme geçişi) yalnız Cmd+K'dedir; yalnız Lab açıkken listelenir.
  useRegisterCommands(({ shell }) => {
    if (shell.view !== "lab") return [];
    const cmds: Command[] = [
      { id: "lab.refresh", title: t("lab.cmd.refresh"), group: t("lab.cmd.group"), keywords: t("lab.cmd.refresh.kw").split(" "), run: () => setRefresh((n) => n + 1) },
      {
        id: "lab.filter.clear",
        title: t("lab.cmd.filterClear"),
        group: t("lab.cmd.group"),
        keywords: t("lab.cmd.filterClear.kw").split(" "),
        run: () => setFilter({ ...DEFAULT_FILTER }),
      },
      ...DAY_OPTIONS.map<Command>((d) => ({
        id: `lab.days.${d}`,
        title: t("lab.cmd.days", { d }),
        group: t("lab.cmd.group"),
        keywords: t("lab.cmd.days.kw").split(" "),
        run: () => setFilter((f) => ({ ...f, days: d })),
      })),
      ...LAB_TABS.map<Command>((x) => ({
        id: `lab.tab.${x.id}`,
        title: t("lab.cmd.tab", { label: t(x.labelKey) }),
        group: t("lab.cmd.group"),
        keywords: [...t("lab.cmd.tab.kw").split(" "), t(x.labelKey)],
        run: () => setTab(x.id),
      })),
      {
        id: "lab.advisor.analyze",
        title: t("lab.cmd.analyze"),
        group: t("lab.cmd.group"),
        keywords: t("lab.cmd.analyze.kw").split(" "),
        run: () => {
          setTab("advisor");
          setAnalyzeRequested(true);
        },
      },
    ];
    return cmds;
  });

  return (
    <div className="space-y-5">
      <p className="text-sm text-ink-3">
        {t("lab.intro").split("{kbd}")[0]}
        <kbd className="rounded border border-line px-1">Cmd+K</kbd>
        {t("lab.intro").split("{kbd}")[1]}
      </p>
      <div role="tablist" aria-label={t("lab.tablist")} className="flex flex-wrap gap-1 border-b border-line">
        {LAB_TABS.map((x, i) => (
          <button
            key={x.id}
            id={`lab-tab-${x.id}`}
            type="button"
            role="tab"
            aria-selected={tab === x.id}
            aria-controls={`lab-panel-${x.id}`}
            tabIndex={tab === x.id ? 0 : -1}
            onClick={() => setTab(x.id)}
            onKeyDown={(e) => {
              if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
              e.preventDefault();
              const idx =
                e.key === "Home"
                  ? 0
                  : e.key === "End"
                    ? LAB_TABS.length - 1
                    : (i + (e.key === "ArrowRight" ? 1 : LAB_TABS.length - 1)) % LAB_TABS.length;
              const next = LAB_TABS[idx];
              if (!next) return;
              setTab(next.id);
              document.getElementById(`lab-tab-${next.id}`)?.focus();
            }}
            className={`-mb-px px-3 py-1.5 text-sm ${tab === x.id ? "border-b-2 border-ink text-ink" : "text-ink-2 hover:text-ink"}`}
          >
            {t(x.labelKey)}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`lab-panel-${tab}`} aria-labelledby={`lab-tab-${tab}`} tabIndex={0} className="space-y-4">
        {tab === "benchmark" && <BenchmarkTab refresh={refresh} />}
        {tab !== "general" && tab !== "benchmark" && <FilterBar key={JSON.stringify(filter)} value={filter} onApply={setFilter} />}
        {tab === "general" && <LabGeneral refresh={refresh} />}
        {tab === "stats" && <StatsTab filter={filter} refresh={refresh} />}
        {tab === "shadow" && <ShadowTab filter={filter} refresh={refresh} />}
        {tab === "advisor" && <AdvisorTab filter={filter} refresh={refresh} analyzeRequested={analyzeRequested} onAnalyzeHandled={() => setAnalyzeRequested(false)} onPendingChange={reportPending} />}
      </div>
    </div>
  );
}

function LabGeneral({ refresh }: { refresh: number }) {
  const t = useT();
  const api = useApi();
  const models = useLoader(() => api.labModels(), [api], refresh);
  const [offset, setOffset] = useState(0);
  const execs = useLoader(() => api.labExecutions({ limit: PAGE_SIZE, offset }), [api, offset], refresh);
  const items = execs.data?.items ?? [];
  const total = execs.data?.total;
  const hasNext = total !== undefined && offset + PAGE_SIZE < total;

  return (
    <div className="space-y-4">
      <Panel title={t("lab.general.modelStats")}>
        <ErrorNote text={models.error} />
        {models.data?.length === 0 && <Empty>{t("lab.general.noTelemetry")}</Empty>}
        {(models.data?.length ?? 0) > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr>
                  <th className={th}>{t("lab.general.col.role")}</th>
                  <th className={th}>{t("lab.general.col.provider")}</th>
                  <th className={th}>{t("lab.general.col.model")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.calls")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.success")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.avgTime")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.medianTime")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.tokens")}</th>
                  <th className={th}>{t("lab.general.col.tiers")}</th>
                </tr>
              </thead>
              <tbody>
                {(models.data ?? []).map((m) => (
                  <tr key={`${m.role}|${m.provider}|${m.model_name}`} className="border-t border-line">
                    <td className={td}>{m.role}</td>
                    <td className={td}>{m.provider}</td>
                    <td className={td}>{m.model_name}</td>
                    <td className={`${td} text-right`}>{m.calls}</td>
                    <td className={`${td} text-right`}>{fmtPct(m.success_rate)}</td>
                    <td className={`${td} text-right`}>{fmtMs(m.avg_duration_ms)}</td>
                    <td className={`${td} text-right`}>{fmtMs(m.median_duration_ms)}</td>
                    <td className={`${td} text-right`}>
                      {formatNumber(m.tokens_in)} / {formatNumber(m.tokens_out)}
                    </td>
                    <td className={td}>
                      {m.verify_tiers.skip} / {m.verify_tiers.light} / {m.verify_tiers.full}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel
        title={t("lab.general.runs")}
        actions={
          <div className="flex items-center gap-2 text-xs text-ink-2">
            <span>
              {items.length > 0 ? `${offset + 1}–${offset + items.length}` : "0"}
              {total !== undefined && ` / ${total}`}
            </span>
            <Button disabled={offset === 0 || execs.loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
              {t("lab.general.prev")}
            </Button>
            <Button disabled={!hasNext || execs.loading} onClick={() => setOffset(offset + PAGE_SIZE)}>
              {t("lab.general.next")}
            </Button>
          </div>
        }
      >
        <ErrorNote text={execs.error} />
        {!execs.loading && items.length === 0 && <Empty>{t("lab.general.noRecords")}</Empty>}
        {items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr>
                  <th className={th}>{t("lab.general.col.time")}</th>
                  <th className={th}>{t("lab.general.col.project")}</th>
                  <th className={th}>{t("lab.general.col.runTask")}</th>
                  <th className={th}>{t("lab.general.col.roleProfile")}</th>
                  <th className={th}>{t("lab.general.col.model")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.attempt")}</th>
                  <th className={`${th} text-right`}>{t("lab.general.col.duration")}</th>
                  <th className={`${th} text-right`}>+/−</th>
                  <th className={th}>{t("lab.general.col.gate")}</th>
                  <th className={th}>{t("lab.general.col.verification")}</th>
                  <th className={th}>{t("lab.general.col.error")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((e) => (
                  <tr key={e.event_id} className="border-t border-line">
                    <td className={td}>{fmtTime(e.started_at)}</td>
                    <td className={td}>{e.project_name}</td>
                    <td className={td}>
                      <code title={e.run_id}>{e.run_id.slice(0, 8)}</code>
                      {e.task_id && <code className="text-ink-3"> / {e.task_id}</code>}
                    </td>
                    <td className={td}>
                      {e.role}
                      {/* Hangi rota profili (ör. architect_wide_context ile planlayıcı ayrımı, ADR-006 D10). */}
                      {e.profile_name && (
                        <span className="text-ink-3" title={t("lab.general.routeProfile")}>
                          {" "}
                          ({e.profile_name})
                        </span>
                      )}
                    </td>
                    <td className={td}>
                      {e.provider}/{e.model_name}
                    </td>
                    <td className={`${td} text-right`}>{e.attempt}</td>
                    <td className={`${td} text-right`}>{fmtMs(e.duration_ms)}</td>
                    <td className={`${td} text-right`}>
                      +{e.lines_added} <span className="text-ink-3">−{e.lines_deleted}</span>
                    </td>
                    <td className={td}>{yesNo(e.gate_passed)}</td>
                    <td className={td}>{yesNo(e.verifier_approved)}</td>
                    <td className={`${td} ${e.failure_tag === "none" ? "text-ink-3" : "text-signal-red"}`}>
                      {e.failure_tag}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
