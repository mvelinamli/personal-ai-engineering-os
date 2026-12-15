// Alt panel (⌘J): Olaylar (etkin koşunun canlı akışı) · Sorunlar (kapı hataları, bulgular, yükseltme nedenleri).
// Terminal sekmesi yoktur (ADR-010 D8). Veri `RunViewContext`'ten gelir; yeni istek/WS açılmaz.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OSEvent } from "../api/types";
import { useT, type MessageKey } from "../i18n";
import { ESCALATION_LABEL, describeEvent, fmtTime, shortenPaths } from "../lib/labels";
import { deriveProblems, eventLevel, type Problem } from "../lib/problems";
import { useActiveRunView } from "./runViewContext";
import { useShell, type PanelTab, type RunSubTab } from "./shellState";
import { fileTab, runTab } from "./tabs";

const TABS: readonly { id: PanelTab; key: "shell.panel.events" | "shell.panel.problems" }[] = [
  { id: "events", key: "shell.panel.events" },
  { id: "problems", key: "shell.panel.problems" },
];

type LevelFilter = "all" | "warn" | "error";
const LEVEL_KEY = {
  all: "shell.panel.level.all",
  warn: "shell.panel.level.warn",
  error: "shell.panel.level.error",
} as const satisfies Record<LevelFilter, MessageKey>;
const SEVERITY_KEY = {
  blocker: "shell.panel.severity.blocker",
  major: "shell.panel.severity.major",
  minor: "shell.panel.severity.minor",
  nit: "shell.panel.severity.nit",
} as const satisfies Record<string, MessageKey>;

/** Alt kenara bu kadar piksel yakınsa "dibe sabit" sayılır. */
const PIN_SLACK = 24;

export function BottomPanel() {
  const t = useT();
  const { state, dispatch } = useShell();
  const view = useActiveRunView();
  const hasRun = state.activeRunId !== null;
  const events = useMemo(() => (hasRun && view ? view.events : []), [hasRun, view]);
  const snapshot = hasRun && view ? view.snapshot : null;
  const problems = useMemo(() => deriveProblems(snapshot, events), [snapshot, events]);
  const counts: Record<PanelTab, number> = { events: events.length, problems: problems.length };
  return (
    <section
      aria-label={t("shell.panel.aria")}
      data-region="panel"
      tabIndex={-1}
      className="flex h-[var(--panel-h)] shrink-0 flex-col bg-surface focus:outline-none"
    >
      <div role="tablist" aria-label={t("shell.panel.tabs")} className="flex shrink-0 gap-1 border-b border-line px-2">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={state.panelTab === tab.id}
            onClick={() => dispatch({ type: "setPanelTab", tab: tab.id })}
            className={`flex items-center gap-1.5 border-b-2 px-2 py-1 text-xs ${
              state.panelTab === tab.id ? "border-ink text-ink" : "border-transparent text-ink-3 hover:text-ink"
            }`}
          >
            {t(tab.key)}
            {counts[tab.id] > 0 && (
              <span
                data-testid={`panel-count-${tab.id}`}
                className={`rounded bg-white/10 px-1 text-[10px] ${
                  tab.id === "problems" ? "text-signal-amber" : "text-ink-2"
                }`}
              >
                {counts[tab.id]}
              </span>
            )}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="flex min-h-0 flex-1 flex-col">
        {state.panelTab === "events" ? (
          <EventsTab events={events} hasRun={hasRun} roots={(snapshot?.tasks ?? []).map((x) => x.worktree_path ?? "").filter(Boolean)} />
        ) : (
          <ProblemsTab problems={problems} hasRun={hasRun} />
        )}
      </div>
    </section>
  );
}

function EventsTab({ events, hasRun, roots }: { events: readonly OSEvent[]; hasRun: boolean; roots: string[] }) {
  const t = useT();
  const [level, setLevel] = useState<LevelFilter>("all");
  const [pinned, setPinned] = useState(true);
  const boxRef = useRef<HTMLDivElement>(null);
  const rootsKey = roots.join("\n");
  const rootList = useMemo(() => (rootsKey ? rootsKey.split("\n") : []), [rootsKey]);
  const shown = useMemo(
    () =>
      events.filter((ev) => {
        if (level === "all") return true;
        const l = eventLevel(ev);
        return level === "error" ? l === "error" : l !== "info";
      }),
    [events, level],
  );
  const scrollToEnd = useCallback(() => {
    const el = boxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);
  // Yeni olay gelince yalnız dibe sabitken sona kayar; kullanıcı yukarı çıkınca sabitleme çözülür.
  useEffect(() => {
    if (pinned) scrollToEnd();
  }, [shown.length, pinned, scrollToEnd]);
  const onScroll = () => {
    const el = boxRef.current;
    if (el) setPinned(el.scrollHeight - el.scrollTop - el.clientHeight < PIN_SLACK);
  };
  if (!hasRun) return <p className="p-3 text-sm text-ink-3">{t("shell.panel.events.noRun")}</p>;
  return (
    <>
      <div className="flex shrink-0 items-center gap-2 border-b border-line px-3 py-1">
        <select
          aria-label={t("shell.panel.filter")}
          value={level}
          onChange={(e) => setLevel(e.target.value as LevelFilter)}
          className="rounded border border-line bg-canvas px-1.5 py-0.5 text-xs text-ink-2"
        >
          {(Object.keys(LEVEL_KEY) as LevelFilter[]).map((l) => (
            <option key={l} value={l}>
              {t(LEVEL_KEY[l])}
            </option>
          ))}
        </select>
        {!pinned && (
          <button
            type="button"
            onClick={() => {
              setPinned(true);
              scrollToEnd();
            }}
            className="ml-auto rounded px-1.5 py-0.5 text-xs text-ink-2 hover:bg-white/10 hover:text-ink"
          >
            {t("shell.panel.jumpLatest")}
          </button>
        )}
      </div>
      <div ref={boxRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
        {events.length === 0 ? (
          <p className="text-sm text-ink-3">{t("shell.panel.events.waiting")}</p>
        ) : shown.length === 0 ? (
          <p className="text-sm text-ink-3">{t("shell.panel.events.noMatch")}</p>
        ) : (
          <ol aria-label={t("shell.panel.events.list")} className="space-y-0.5 font-mono text-xs">
            {shown.map((ev) => {
              const full = describeEvent(ev);
              const short = shortenPaths(full, rootList);
              const l = eventLevel(ev);
              return (
                <li key={ev.seq_id} data-level={l} className="flex gap-2">
                  <span className="w-36 shrink-0 text-ink-3">{fmtTime(ev.timestamp)}</span>
                  <span
                    className={`min-w-0 break-all ${
                      l === "error" ? "text-signal-red" : l === "warn" ? "text-signal-amber" : "text-ink-2"
                    }`}
                    title={short !== full ? full : undefined}
                  >
                    {short}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </>
  );
}

function ProblemsTab({ problems, hasRun }: { problems: readonly Problem[]; hasRun: boolean }) {
  const t = useT();
  const { state, dispatch } = useShell();
  const { activeProjectId: projectId, activeRunId: runId } = state;
  if (!hasRun) return <p className="p-3 text-sm text-ink-3">{t("shell.panel.problems.noRun")}</p>;
  if (problems.length === 0) return <p className="p-3 text-sm text-ink-3">{t("shell.panel.problems.empty")}</p>;
  const open = (p: Problem) => {
    if (!projectId) return;
    dispatch({ type: "setView", view: "workspace" });
    if (p.kind === "finding" && p.file) {
      dispatch({ type: "openTab", tab: fileTab(projectId, p.file, { preview: true, ...(p.line ? { line: p.line } : {}) }) });
      return;
    }
    const sub: RunSubTab = p.kind === "finding" ? "changes" : "graph";
    if (runId) {
      dispatch({ type: "setRunSubTab", tab: sub });
      dispatch({ type: "openTab", tab: runTab(projectId, runId) });
    }
  };
  return (
    <ul aria-label={t("shell.panel.problems.list")} className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 py-2 text-xs">
      {problems.map((p) => (
        <li key={p.id}>
          <button
            type="button"
            onClick={() => open(p)}
            data-level={p.level}
            className="flex w-full items-baseline gap-2 rounded px-1.5 py-1 text-left hover:bg-white/5"
          >
            <span className={`shrink-0 ${p.level === "error" ? "text-signal-red" : "text-signal-amber"}`} aria-hidden="true">
              ●
            </span>
            <span className="min-w-0 flex-1 break-words text-ink-2">
              {p.severity && <span className="mr-1.5 text-ink-3">{t(SEVERITY_KEY[p.severity])}</span>}
              {problemText(p, t)}
            </span>
            {p.file && (
              <span className="shrink-0 font-mono text-ink-3">
                {p.file}
                {p.line ? `:${p.line}` : ""}
              </span>
            )}
          </button>
        </li>
      ))}
    </ul>
  );
}

function problemText(p: Problem, t: ReturnType<typeof useT>): string {
  if (p.kind === "gate") return [t("shell.panel.problem.gate", { where: p.reason ?? "" }), p.text].filter(Boolean).join(" — ");
  if (p.kind === "escalation") {
    const reason = ESCALATION_LABEL[p.reason as keyof typeof ESCALATION_LABEL] ?? p.reason ?? "";
    const head = p.taskId
      ? t("shell.panel.problem.taskEscalation", { task: p.taskId, reason })
      : t("shell.panel.problem.escalation", { reason });
    return [head, p.text].filter(Boolean).join(" — ");
  }
  return p.text;
}
