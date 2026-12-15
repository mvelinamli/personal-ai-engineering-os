// Sol panel · Değişiklikler (⇧⌘G): etkin koşunun görevlerinin değiştirdiği dosyalar (görev başına diff ucu;
// daemon değişikliği yok). Dosyaya tıklamak koşu sekmesinin "Değişiklikler" alt sekmesini o dosyada açar.
import { useApi, useLoader } from "../../hooks";
import { useT } from "../../i18n";
import { runTab } from "../../layout/tabs";
import { useShell } from "../../layout/shellState";
import { setDiffFocus } from "./diffFocus";
import { diffableTaskIds, useRunChanges } from "./useRunChanges";

export function ChangesPanel() {
  const api = useApi();
  const t = useT();
  const { state, dispatch } = useShell();
  const runId = state.activeRunId;
  const projectId = state.activeProjectId;
  const snap = useLoader(() => (runId ? api.snapshot(runId) : Promise.resolve(null)), [api, runId]);
  const ids = diffableTaskIds(snap.data);
  const changes = useRunChanges(runId, ids);
  const groups = changes.data ?? [];
  const total = groups.reduce((n, g) => n + g.stats.length, 0);
  const loading = snap.loading || changes.loading;
  const loadErr = snap.error ?? changes.error;
  const taskErrs = groups.filter((g) => g.error);

  const open = (taskId: string, path: string) => {
    if (!runId || !projectId) return;
    setDiffFocus({ runId, taskId, path });
    dispatch({ type: "setView", view: "workspace" });
    dispatch({ type: "openTab", tab: runTab(projectId, runId) });
    dispatch({ type: "setRunSubTab", tab: "changes" });
  };

  return (
    <section aria-label={t("build.changes.files")} data-testid="changes-panel" className="min-h-0 space-y-2">
      <div className="flex items-baseline justify-between px-2">
        <h2 className="text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.activity.changes")}</h2>
        {runId && <span className="truncate text-xs text-ink-3">{t("build.changes.run", { id: runId })}</span>}
      </div>
      {!runId && <p className="px-2 text-xs text-ink-3">{t("build.changes.noRun")}</p>}
      {runId && loading && groups.length === 0 && <p className="px-2 text-xs text-ink-3">{t("build.changes.loading")}</p>}
      {runId && loadErr && (
        <p role="alert" className="px-2 text-xs text-signal-red">
          {t("build.changes.error", { error: loadErr })}
        </p>
      )}
      {runId &&
        taskErrs.map((g) => (
          <p key={g.taskId} role="alert" className="px-2 text-xs text-signal-red">
            {t("build.changes.taskError", { id: g.taskId, error: g.error ?? "" })}
          </p>
        ))}
      {runId && !loading && !loadErr && taskErrs.length === 0 && total === 0 && (
        <p className="px-2 text-xs text-ink-3">
          {groups.length > 0 && groups.every((g) => g.cleaned) ? t("build.changes.cleaned") : t("build.changes.none")}
        </p>
      )}
      {groups.map((g) =>
        g.stats.length === 0 ? null : (
          <div key={g.taskId} className="space-y-0.5">
            <p className="px-2 text-xs text-ink-3">{t("build.changes.task", { id: g.taskId })}</p>
            {g.stats.map((f) => (
              <button
                key={f.path}
                type="button"
                data-closes-overlay=""
                title={f.path}
                onClick={() => open(g.taskId, f.path)}
                className="flex w-full items-center justify-between gap-2 rounded px-2 py-1 text-left text-sm text-ink-2 hover:bg-white/5 hover:text-ink"
              >
                <span className="min-w-0 truncate">{f.path}</span>
                <span className="shrink-0 text-xs">
                  <span className="text-signal-green">+{f.added}</span> <span className="text-signal-red">-{f.deleted}</span>
                </span>
              </button>
            ))}
          </div>
        ),
      )}
    </section>
  );
}
