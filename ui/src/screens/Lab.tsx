// AI Lab (Faz 8 C3): yalnız sol alttaki girdiden açılan sakin tam sayfa görünüm. Genel (salt görüntüleme),
// İstatistik, Gölge, Danışman. Genişlik kabuğun 780px tuvalidir; geniş tablolar kendi içinde yatay kayar
// (kabuğu Lab için genişletmek oturum/Build ekranlarının okuma genişliğini bozardı). Renk yalnız sinyal.
import { useCallback, useState } from "react";
import type { LabFilter } from "../api/client";
import { useRegisterCommands, type Command } from "../commands/registry";
import { Button, Empty, ErrorNote, Panel } from "../components/ui";
import { useApi, useLoader } from "../hooks";
import { useOptionalShell } from "../layout/shellState";
import { fmtMs, fmtTime } from "../lib/labels";
import { AdvisorTab } from "./lab/AdvisorTab";
import { ShadowTab } from "./lab/ShadowTab";
import { StatsTab } from "./lab/StatsTab";
import { DAY_OPTIONS, DEFAULT_FILTER, FilterBar } from "./lab/shared";

export const PAGE_SIZE = 50;

const th = "px-2 py-1 text-left font-medium text-ink-2";
const td = "px-2 py-1";

function yesNo(v: boolean | null | undefined): string {
  return v == null ? "—" : v ? "evet" : "hayır";
}

type LabTab = "general" | "stats" | "shadow" | "advisor";
const LAB_TABS: { id: LabTab; label: string }[] = [
  { id: "general", label: "Genel" },
  { id: "stats", label: "İstatistik" },
  { id: "shadow", label: "Gölge" },
  { id: "advisor", label: "Danışman" },
];

export const LAB_TAB_ORDER = LAB_TABS.map((t) => t.id);

export function Lab() {
  const [tab, setTab] = useState<LabTab>("general");
  const [filter, setFilter] = useState<LabFilter>(DEFAULT_FILTER);
  // Cmd+K komutları bu sayaç/bayrakla sekmeleri yeniden yükletir / analizi çalıştırır.
  const [refresh, setRefresh] = useState(0);
  const [analyzeRequested, setAnalyzeRequested] = useState(false);
  // Sol şerit noktası: Danışman analiz/uygulama sonucu kabuğa yazılır (kabuk yoksa sessizce atlanır).
  const shell = useOptionalShell();
  const shellDispatch = shell?.dispatch;
  const reportPending = useCallback(
    (value: { count: number; reportId: string } | null) => shellDispatch?.({ type: "setAdvisorPending", value }),
    [shellDispatch],
  );

  // İkincil eylemler (yenile, dönem, süzgeç temizle, sekme geçişi) yalnız Cmd+K'dedir; yalnız Lab açıkken listelenir.
  useRegisterCommands(({ shell }) => {
    if (shell.view !== "lab") return [];
    const cmds: Command[] = [
      { id: "lab.refresh", title: "Lab: Verileri yenile", group: "AI Lab", keywords: ["yenile", "refresh", "lab"], run: () => setRefresh((n) => n + 1) },
      {
        id: "lab.filter.clear",
        title: "Lab: Süzgeci temizle",
        group: "AI Lab",
        keywords: ["süzgeç", "filtre", "temizle", "lab"],
        run: () => setFilter({ ...DEFAULT_FILTER }),
      },
      ...DAY_OPTIONS.map<Command>((d) => ({
        id: `lab.days.${d}`,
        title: `Lab: Son ${d} gün`,
        group: "AI Lab",
        keywords: ["dönem", "gün", "süzgeç", "lab"],
        run: () => setFilter((f) => ({ ...f, days: d })),
      })),
      ...LAB_TABS.map<Command>((t) => ({
        id: `lab.tab.${t.id}`,
        title: `Lab: ${t.label} bölümüne git`,
        group: "AI Lab",
        keywords: ["sekme", "bölüm", "lab", t.label],
        run: () => setTab(t.id),
      })),
      {
        id: "lab.advisor.analyze",
        title: "Lab: Danışman analizini çalıştır",
        group: "AI Lab",
        keywords: ["danışman", "analiz", "öneri", "advisor"],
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
        Ölçümler, gölge karşılaştırmalar ve politika önerileri. Hiçbir değişiklik sizin onayınız olmadan uygulanmaz.
        Yenileme, dönem ve bölüm geçişleri için <kbd className="rounded border border-line px-1">Cmd+K</kbd>.
      </p>
      <div role="tablist" aria-label="Lab bölümleri" className="flex gap-1 border-b border-line">
        {LAB_TABS.map((t, i) => (
          <button
            key={t.id}
            id={`lab-tab-${t.id}`}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            aria-controls={`lab-panel-${t.id}`}
            tabIndex={tab === t.id ? 0 : -1}
            onClick={() => setTab(t.id)}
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
            className={`-mb-px px-3 py-1.5 text-sm ${tab === t.id ? "border-b-2 border-ink text-ink" : "text-ink-2 hover:text-ink"}`}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`lab-panel-${tab}`} aria-labelledby={`lab-tab-${tab}`} tabIndex={0} className="space-y-4">
        {tab !== "general" && <FilterBar key={JSON.stringify(filter)} value={filter} onApply={setFilter} />}
        {tab === "general" && <LabGeneral refresh={refresh} />}
        {tab === "stats" && <StatsTab filter={filter} refresh={refresh} />}
        {tab === "shadow" && <ShadowTab filter={filter} refresh={refresh} />}
        {tab === "advisor" && <AdvisorTab filter={filter} refresh={refresh} analyzeRequested={analyzeRequested} onAnalyzeHandled={() => setAnalyzeRequested(false)} onPendingChange={reportPending} />}
      </div>
    </div>
  );
}

function LabGeneral({ refresh }: { refresh: number }) {
  const api = useApi();
  const models = useLoader(() => api.labModels(), [api], refresh);
  const [offset, setOffset] = useState(0);
  const execs = useLoader(() => api.labExecutions({ limit: PAGE_SIZE, offset }), [api, offset], refresh);
  const items = execs.data?.items ?? [];
  const total = execs.data?.total;
  const hasNext = total !== undefined && offset + PAGE_SIZE < total;

  return (
    <div className="space-y-4">
      <Panel title="Model istatistikleri">
        <ErrorNote text={models.error} />
        {models.data?.length === 0 && <Empty>Henüz telemetri yok.</Empty>}
        {(models.data?.length ?? 0) > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr>
                  <th className={th}>Rol</th>
                  <th className={th}>Sağlayıcı</th>
                  <th className={th}>Model</th>
                  <th className={`${th} text-right`}>Çağrı</th>
                  <th className={`${th} text-right`}>Başarı</th>
                  <th className={`${th} text-right`}>Ort. süre</th>
                  <th className={`${th} text-right`}>Medyan süre</th>
                  <th className={`${th} text-right`}>Token (gir/çık)</th>
                  <th className={th}>Denetim kademesi (skip/light/full)</th>
                </tr>
              </thead>
              <tbody>
                {(models.data ?? []).map((m) => (
                  <tr key={`${m.role}|${m.provider}|${m.model_name}`} className="border-t border-line">
                    <td className={td}>{m.role}</td>
                    <td className={td}>{m.provider}</td>
                    <td className={td}>{m.model_name}</td>
                    <td className={`${td} text-right`}>{m.calls}</td>
                    <td className={`${td} text-right`}>{(m.success_rate * 100).toFixed(0)}%</td>
                    <td className={`${td} text-right`}>{fmtMs(m.avg_duration_ms)}</td>
                    <td className={`${td} text-right`}>{fmtMs(m.median_duration_ms)}</td>
                    <td className={`${td} text-right`}>
                      {m.tokens_in.toLocaleString("tr-TR")} / {m.tokens_out.toLocaleString("tr-TR")}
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
        title="Çalıştırmalar"
        actions={
          <div className="flex items-center gap-2 text-xs text-ink-2">
            <span>
              {items.length > 0 ? `${offset + 1}–${offset + items.length}` : "0"}
              {total !== undefined && ` / ${total}`}
            </span>
            <Button disabled={offset === 0 || execs.loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
              Önceki
            </Button>
            <Button disabled={!hasNext || execs.loading} onClick={() => setOffset(offset + PAGE_SIZE)}>
              Sonraki
            </Button>
          </div>
        }
      >
        <ErrorNote text={execs.error} />
        {!execs.loading && items.length === 0 && <Empty>Kayıt yok.</Empty>}
        {items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr>
                  <th className={th}>Zaman</th>
                  <th className={th}>Proje</th>
                  <th className={th}>Koşu / görev</th>
                  <th className={th}>Rol (profil)</th>
                  <th className={th}>Model</th>
                  <th className={`${th} text-right`}>Deneme</th>
                  <th className={`${th} text-right`}>Süre</th>
                  <th className={`${th} text-right`}>+/−</th>
                  <th className={th}>Kapı</th>
                  <th className={th}>Denetim</th>
                  <th className={th}>Hata</th>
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
                        <span className="text-ink-3" title="Rota profili">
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
