// Proje sekmesi (Gezgin'den açılır): ad, yol, yeni Build isteği (ajan panelini açar), son koşular ve hızlı eylemler.
import type { GateSpec, ProjectInfo } from "../../api/types";
import { Button, Empty, ErrorNote } from "../../components/ui";
import { useT } from "../../i18n";
import { RUN_STATE_LABEL, fmtTime } from "../../lib/labels";
import { runTab } from "../../layout/tabs";
import { useShell } from "../../layout/shellState";
import { useRunList } from "./useRunList";

/** `ProjectInfo`'dan gelen dal / temiz durumu / algılanan kapılar (daemon bilemezse null). */
export interface ProjectMeta {
  branch?: string | null;
  clean?: boolean | null;
  gates?: readonly GateSpec[] | null;
}

export function ProjectOverview({
  project,
  meta,
  error = null,
}: {
  project: ProjectInfo;
  meta?: ProjectMeta | undefined;
  error?: string | null;
}) {
  const t = useT();
  const { state, dispatch } = useShell();
  const runs = useRunList(project.id, state.activeRunId, null);
  const openRun = (id: string, request: string) => {
    dispatch({ type: "setRun", runId: id });
    dispatch({ type: "openTab", tab: runTab(project.id, id, request) });
  };
  return (
    <div data-testid="project-overview" className="space-y-6">
      <header className="space-y-1">
        <h2 className="text-lg font-semibold text-ink">{project.name}</h2>
        <p className="text-xs text-ink-3">
          <span className="sr-only">{t("build.project.path")}: </span>
          <code>{project.path}</code>
        </p>
        {meta?.branch && (
          <p className="flex flex-wrap items-center gap-2 text-xs text-ink-2" data-testid="project-meta">
            <span>
              {t("build.project.branch")}: <code className="text-ink">{meta.branch}</code>
            </span>
            {typeof meta.clean === "boolean" && (
              <span
                className={`rounded border px-1.5 ${
                  meta.clean ? "border-signal-green/40 text-signal-green" : "border-signal-amber/40 text-signal-amber"
                }`}
              >
                {meta.clean ? t("build.project.clean") : t("build.project.dirty")}
              </span>
            )}
          </p>
        )}
      </header>
      <ErrorNote text={error ?? runs.error} />
      <section aria-label={t("build.project.requestTitle")} className="space-y-1">
        <h3 className="text-sm font-medium text-ink">{t("build.project.requestTitle")}</h3>
        <p className="text-xs text-ink-3">{t("build.project.requestHint")}</p>
        <Button
          onClick={() => {
            dispatch({ type: "setMode", mode: "build" });
            dispatch({ type: "setAgent", open: true });
          }}
        >
          {t("build.project.openAgent")}
        </Button>
      </section>
      <section aria-label={t("build.project.recentRuns")} className="space-y-2">
        <h3 className="text-sm font-medium text-ink">{t("build.project.recentRuns")}</h3>
        {runs.items.length === 0 ? (
          <Empty>{t("build.project.noRuns")}</Empty>
        ) : (
          <table className="w-full text-left text-xs">
            <thead className="text-ink-3">
              <tr>
                <th className="py-1 font-normal">{t("build.project.colRun")}</th>
                <th className="py-1 font-normal">{t("build.project.colRequest")}</th>
                <th className="py-1 font-normal">{t("build.project.colTasks")}</th>
                <th className="py-1 font-normal">{t("build.project.colResult")}</th>
                <th className="py-1 font-normal">{t("build.project.colTime")}</th>
              </tr>
            </thead>
            <tbody>
              {runs.items.slice(0, 10).map((r) => (
                <tr key={r.run_id} className="border-t border-line text-ink-2">
                  <td className="py-1 pr-2">
                    <button type="button" onClick={() => openRun(r.run_id, r.request)} className="font-mono text-ink hover:underline">
                      {r.run_id}
                    </button>
                  </td>
                  <td className="max-w-0 truncate py-1 pr-2" title={r.request}>
                    {r.request}
                  </td>
                  <td className="py-1 pr-2">{r.task_count}</td>
                  <td className="py-1 pr-2">{RUN_STATE_LABEL[r.state] ?? r.state}</td>
                  <td className="py-1">{r.created_at ? fmtTime(r.created_at) : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      {meta?.gates && meta.gates.length > 0 && (
        <section aria-label={t("build.project.gates")} className="space-y-1">
          <h3 className="text-sm font-medium text-ink">{t("build.project.gates")}</h3>
          <ul className="space-y-0.5 text-xs text-ink-2">
            {meta.gates.map((g) => (
              <li key={`${g.name}:${g.command}`}>
                <span className="text-ink">{g.name}</span> <code className="text-ink-3">{g.command}</code>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-label={t("build.project.actions")} className="flex flex-wrap items-start gap-6">
        <div className="space-y-1">
          <h3 className="text-sm font-medium text-ink">{t("build.project.actions")}</h3>
          <Button onClick={() => dispatch({ type: "setView", view: "settings" })}>{t("build.project.diagnose")}</Button>
        </div>
        <div className="max-w-sm space-y-1 rounded border border-signal-red/40 p-3">
          <h3 className="text-sm font-medium text-ink">{t("build.project.danger")}</h3>
          <p className="text-xs text-ink-3">{t("build.project.dangerText")}</p>
          <Button tone="danger" onClick={() => dispatch({ type: "requestDeleteProject", projectId: project.id })}>
            {t("build.project.delete")}
          </Button>
        </div>
      </section>
    </div>
  );
}
