// Orta alan sekme şeridi (36px): `tabs`/`activeTabId`; × ile (ya da orta tuşla) kapanır; ön izleme sekmesi italik.
import { useT } from "../i18n";
import { useProjects } from "./projects";
import { useShell, type EditorTab } from "./shellState";

export function EditorTabs() {
  const t = useT();
  const { state, dispatch } = useShell();
  const { projects } = useProjects();
  const inWorkspace = state.view === "workspace";
  const title = (tab: EditorTab) =>
    tab.kind === "project"
      ? (projects.find((p) => p.id === tab.ref.projectId)?.name ?? tab.title)
      : tab.title;
  const close = (tab: EditorTab) => {
    // Kapanan koşu sekmesi etkin koşuyu da bırakır (orta alan eski koşuda kalmasın).
    if (tab.kind === "run" && tab.ref.runId === state.activeRunId)
      dispatch({ type: "setRun", runId: null });
    dispatch({ type: "closeTab", id: tab.id });
  };
  return (
    <div
      role="tablist"
      aria-label={t("shell.tabs.aria")}
      className="flex h-9 shrink-0 items-stretch overflow-x-auto border-b border-line bg-surface"
    >
      {state.tabs.map((tab) => {
        const active = inWorkspace && tab.id === state.activeTabId;
        const name = title(tab);
        return (
          <div
            key={tab.id}
            className={`group flex shrink-0 items-center border-r border-line ${
              active ? "bg-canvas text-ink" : "text-ink-2 hover:bg-white/5"
            }`}
          >
            <button
              type="button"
              role="tab"
              aria-selected={active}
              data-preview={tab.preview ? "true" : undefined}
              onClick={() => {
                dispatch({ type: "focusTab", id: tab.id });
                if (!inWorkspace) dispatch({ type: "setView", view: "workspace" });
              }}
              onAuxClick={(e) => {
                if (e.button === 1) {
                  e.preventDefault();
                  close(tab);
                }
              }}
              className={`max-w-[12rem] truncate px-3 text-sm ${tab.preview ? "italic" : ""}`}
            >
              {name}
            </button>
            <button
              type="button"
              aria-label={t("shell.tabs.close", { title: name })}
              onClick={() => close(tab)}
              className="mr-1 rounded px-1 text-ink-3 hover:bg-white/10 hover:text-ink"
            >
              ×
            </button>
          </div>
        );
      })}
    </div>
  );
}
