// Durum çubuğu (24px): sol: proje · etkin koşu; sağ: sağlayıcı sağlığı (devre açıksa).
import type { ReactNode } from "react";
import { useT } from "../i18n";
import { useProjects } from "./projects";
import { useShell } from "./shellState";

export function StatusBar({ children }: { children?: ReactNode }) {
  const t = useT();
  const { state } = useShell();
  const { projects } = useProjects();
  const project = projects.find((p) => p.id === state.activeProjectId);
  return (
    <footer
      aria-label={t("shell.status.aria")}
      className="flex h-6 shrink-0 items-center gap-4 border-t border-line bg-surface px-3 text-xs text-ink-3"
    >
      <span data-testid="status-project" className="truncate">
        {project ? t("shell.status.project", { name: project.name }) : t("shell.status.noProject")}
      </span>
      {project?.branch && (
        <span data-testid="status-branch" className="truncate">
          {t("shell.status.branch", { branch: project.branch })}
          {typeof project.clean === "boolean" && ` · ${project.clean ? t("shell.status.clean") : t("shell.status.dirty")}`}
        </span>
      )}
      {state.activeRunId && <span className="truncate">{t("shell.status.run", { id: state.activeRunId })}</span>}
      <div className="ml-auto flex items-center gap-3">{children}</div>
    </footer>
  );
}
