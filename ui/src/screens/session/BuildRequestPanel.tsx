// BUILD modunda ajan paneli (ADR-010 P3): istek giriş kutusu burada; gönderilen istek yeni koşu
// başlatır ve orta alanda koşu sekmesini açar. Plan onayı, merge onayı ve ESCALATED orta alandaki
// koşu sekmesinde kalır.
import { useState } from "react";
import { Empty } from "../../components/ui";
import { errText, useApi } from "../../hooks";
import { useT } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { useShell } from "../../layout/shellState";
import { runTab } from "../../layout/tabs";
import { Composer } from "./Composer";

export function BuildRequestPanel() {
  const api = useApi();
  const t = useT();
  const { state, dispatch } = useShell();
  const projectId = state.activeProjectId;
  const project = useProjects().projects.find((p) => p.id === projectId) ?? null;
  const [request, setRequest] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const can = !!projectId && !busy && request.trim().length > 0;

  const start = async () => {
    if (!projectId || !can) return;
    const text = request.trim();
    setBusy(true);
    setErr(null);
    try {
      const r = await api.startRun(projectId, text);
      setRequest("");
      dispatch({ type: "setRun", runId: r.run_id });
      dispatch({ type: "openTab", tab: runTab(projectId, r.run_id, text) });
      dispatch({ type: "setView", view: "workspace" });
      dispatch({ type: "refreshSidebar" });
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-w-0 flex-col gap-4" data-testid="build-request-panel">
      <header className="space-y-1">
        <h2 className="truncate text-sm font-medium text-ink" title={project?.path}>
          {project ? t("session.build.project", { name: project.name }) : t("session.build.title")}
        </h2>
        <p className="text-xs text-ink-3" data-testid="agent-build-hint">
          {t("session.build.hint")}
        </p>
      </header>
      {!projectId && <Empty>{t("session.build.noProject")}</Empty>}
      <Composer
        value={request}
        onChange={setRequest}
        onSubmit={() => void start()}
        placeholder={projectId ? t("build.view.requestPlaceholder") : t("build.view.requestNoProject")}
        ariaLabel={t("build.view.requestAria")}
        submitLabel={t("build.view.send")}
        canSubmit={can}
        disabled={!projectId}
        maxLength={20000}
        error={err}
      />
    </div>
  );
}
