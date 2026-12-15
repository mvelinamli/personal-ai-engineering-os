// Alt panel (Aşama 5'te dolacak): Olaylar · Sorunlar sekmeleri; şimdilik boş durum yuvası.
import { useT } from "../i18n";
import { useShell, type PanelTab } from "./shellState";

const TABS: readonly { id: PanelTab; key: "shell.panel.events" | "shell.panel.problems" }[] = [
  { id: "events", key: "shell.panel.events" },
  { id: "problems", key: "shell.panel.problems" },
];

export function BottomPanel() {
  const t = useT();
  const { state, dispatch } = useShell();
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
            className={`border-b-2 px-2 py-1 text-xs ${
              state.panelTab === tab.id ? "border-ink text-ink" : "border-transparent text-ink-3 hover:text-ink"
            }`}
          >
            {t(tab.key)}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="min-h-0 flex-1 overflow-y-auto p-3">
        <p className="text-sm text-ink-3">{t("shell.panel.later")}</p>
      </div>
    </section>
  );
}
