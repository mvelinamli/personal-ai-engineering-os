// Koşu sekmesinin alt sekmeleri (ADR-010 D11; eski müfettiş çekmecesinin yeri): Görev grafiği · Değişiklikler ·
// AST dilimi · Karar Defteri. Yalnız etkin alt sekme bağlanır (DagInspector istek atmaz, saf türetimdir;
// DiffInspector yalnız "Değişiklikler" açılınca diff ister). Etkin alt sekme kabuk durumundadır (`runSubTab`); ⌘I "Değişiklikler"i açar.
import { useCallback, useId, useRef, type KeyboardEvent } from "react";
import { useT, type MessageKey } from "../i18n";
import type { RunView } from "../hooks";
import { RUN_SUB_TABS, useShell, type RunSubTab } from "../layout/shellState";
import { DagInspector } from "./inspector/DagInspector";
import { useDiffFocus } from "../screens/build/diffFocus";
import { DiffInspector } from "./inspector/DiffInspector";

const LABEL: Record<RunSubTab, MessageKey> = {
  graph: "shell.run.tab.graph",
  changes: "shell.run.tab.changes",
  ast: "shell.run.tab.ast",
  ledger: "shell.run.tab.ledger",
};

export function RunSubTabs({ runId, view }: { runId: string; view: RunView }) {
  const t = useT();
  const { state, dispatch } = useShell();
  const tab = state.runSubTab;
  const focus = useDiffFocus(runId);
  const baseId = useId();
  const refs = useRef<Partial<Record<RunSubTab, HTMLButtonElement | null>>>({});
  const select = useCallback((next: RunSubTab) => dispatch({ type: "setRunSubTab", tab: next }), [dispatch]);

  const onKey = (e: KeyboardEvent<HTMLButtonElement>) => {
    const idx = RUN_SUB_TABS.indexOf(tab);
    let next = idx;
    if (e.key === "ArrowRight") next = (idx + 1) % RUN_SUB_TABS.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + RUN_SUB_TABS.length) % RUN_SUB_TABS.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = RUN_SUB_TABS.length - 1;
    else return;
    e.preventDefault();
    const id = RUN_SUB_TABS[next]!;
    select(id);
    refs.current[id]?.focus();
  };

  return (
    <section aria-label={t("shell.run.tabs")} data-testid="run-subtabs" className="space-y-3 border-t border-line pt-3">
      <div role="tablist" aria-label={t("shell.run.tabs")} className="flex gap-1">
        {RUN_SUB_TABS.map((id) => (
          <button
            key={id}
            ref={(el) => {
              refs.current[id] = el;
            }}
            type="button"
            role="tab"
            id={`${baseId}-tab-${id}`}
            aria-selected={tab === id}
            aria-controls={`${baseId}-panel`}
            tabIndex={tab === id ? 0 : -1}
            onClick={() => select(id)}
            onKeyDown={onKey}
            className={`whitespace-nowrap border-b-2 px-2 py-2 text-sm ${
              tab === id ? "border-ink text-ink" : "border-transparent text-ink-2 hover:text-ink"
            }`}
          >
            {t(LABEL[id])}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${baseId}-panel`} aria-labelledby={`${baseId}-tab-${tab}`}>
        {tab === "graph" && <DagInspector view={view} />}
        {tab === "changes" && <DiffInspector key={runId} runId={runId} view={view} focus={focus} />}
        {tab === "ast" && <p className="text-sm text-ink-3">{t("shell.run.astSoon")}</p>}
        {tab === "ledger" && <p className="text-sm text-ink-3">{t("build.drawer.empty.ledger")}</p>}
      </div>
    </section>
  );
}
