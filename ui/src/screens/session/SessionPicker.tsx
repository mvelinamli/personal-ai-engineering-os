// Oturum seçici (açılır liste) + süzgeç: ajan panelinin üstünde (K-05: oturum listesi solda değil sağ panelde).
import { useCallback, useState } from "react";
import type { Session, SessionMode } from "../../api/types";
import { useRegisterCommands, type Command } from "../../commands/registry";
import { ErrorNote } from "../../components/ui";
import { useApi, useLoader } from "../../hooks";
import { useT } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { fmtTime } from "../../lib/labels";

/** Akışın üstünde kompakt oturum seçici (Build'deki koşu seçicisi gibi): aktifler, sonra arşiv. */
export function SessionPicker({
  mode,
  selected,
  onSelect,
  refreshKey,
}: {
  mode: SessionMode;
  selected: string | null;
  onSelect: (id: string | null) => void;
  refreshKey: number;
}) {
  const api = useApi();
  const t = useT();
  const [projectId, setProjectId] = useState<string | null>(null);
  const [draftsOnly, setDraftsOnly] = useState(false);
  const drafts = mode === "design" && draftsOnly;
  const filter = {
    mode,
    limit: 100,
    ...(projectId ? { project_id: projectId } : {}),
    ...(drafts ? { drafts_only: true } : {}),
  };
  const active = useLoader(
    () => api.listSessions({ ...filter, status: "active" }),
    [api, mode, refreshKey, projectId, drafts],
  );
  const archived = useLoader(
    () => api.listSessions({ ...filter, status: "archived" }),
    [api, mode, refreshKey, projectId, drafts],
  );
  // Kabuğun paylaştığı proje listesi (çift istek yok, bayat liste yok).
  const projectsCtx = useProjects();
  const projectList = projectsCtx.projects;
  // Kaldırılmış projeye bağlı oturum: liste yüklüyse ham kimlik yerine "kaldırılmış proje" etiketi.
  const projectName = (id: string | null | undefined) =>
    id ? (projectList.find((p) => p.id === id)?.name ?? (projectsCtx.loaded ? t("projects.removedLabel") : id)) : null;
  const activeList = Array.isArray(active.data) ? active.data : [];
  const archivedList = Array.isArray(archived.data) ? archived.data : [];
  const listed =
    !selected || activeList.some((s) => s.session_id === selected) || archivedList.some((s) => s.session_id === selected);
  const label = (s: Session) => {
    const proj = projectName(s.project_id);
    return `${s.title || t("session.untitled")}${proj ? ` — ${proj}` : ""} · ${fmtTime(s.updated_at)}${s.promoted_run_id ? ` · ${t("session.picker.promoted")}` : ""}`;
  };
  const clearFilter = () => {
    setProjectId(null);
    setDraftsOnly(false);
  };
  useRegisterCommands(
    useCallback((): Command[] => {
      const out: Command[] = projectList.map((p) => ({
        id: `session.filter.project.${p.id}`,
        title: t("session.picker.filterBy", { name: p.name }),
        group: t("session.cmd.group"),
        keywords: ["süz", "filtre", "proje", "filter"],
        run: () => setProjectId(p.id),
      }));
      if (projectId || drafts)
        out.push({
          id: "session.filter.clear",
          title: t("session.picker.clearFilter"),
          group: t("session.cmd.group"),
          keywords: ["süz", "filtre", "temizle", "clear"],
          run: clearFilter,
        });
      if (mode === "design")
        out.push({
          id: "session.filter.drafts",
          title: draftsOnly ? t("session.picker.draftsOff") : t("session.picker.draftsOn"),
          group: t("session.cmd.group"),
          keywords: ["taslak", "drafts", "süz", "filtre"],
          run: () => setDraftsOnly((v) => !v),
        });
      return out;
      // clearFilter yalnız kararlı set* çağırır
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [projectList, projectId, drafts, draftsOnly, mode, t]),
  );
  return (
    <header className="space-y-1">
      <div className="flex items-center gap-3">
        <h2 className="text-sm font-medium text-ink">{t(mode === "ask" ? "session.mode.ask" : "session.mode.design")}</h2>
      <select
        aria-label={t("session.picker.session")}
        value={selected ?? ""}
        onChange={(e) => onSelect(e.target.value || null)}
        className="ml-auto max-w-[70%] truncate rounded border border-line bg-canvas px-2 py-1 text-xs text-ink-2"
      >
        <option value="">{activeList.length + archivedList.length === 0 ? t("session.picker.none") : t("session.picker.newOrSelect")}</option>
        {selected && !listed && (
          <option value={selected}>
            {active.data === null || archived.data === null
              ? t("session.picker.loadingSelected")
              : t("session.picker.outsideFilter")}
          </option>
        )}
        {activeList.map((s) => (
          <option key={s.session_id} value={s.session_id}>
            {label(s)}
          </option>
        ))}
        {archivedList.length > 0 && (
          <optgroup label={t("session.picker.archive")}>
            {archivedList.map((s) => (
              <option key={s.session_id} value={s.session_id}>
                {label(s)}
              </option>
            ))}
          </optgroup>
        )}
      </select>
        <ErrorNote text={active.error ?? archived.error} />
      </div>
      {(projectId || drafts) && (
        <p className="flex items-center gap-1 text-xs text-ink-3" data-testid="session-filter">
          <span>
            {t("session.picker.filter", {
              value: [projectId ? projectName(projectId) : null, drafts ? t("session.picker.draftsWord") : null]
                .filter(Boolean)
                .join(" · "),
            })}
          </span>
          <button type="button" aria-label={t("session.picker.clearFilter")} className="hover:text-ink" onClick={clearFilter}>
            ×
          </button>
        </p>
      )}
    </header>
  );
}
