// Oturum seçici (açılır liste) + süzgeç + "yeni sohbet": ajan panelinin üstünde (K-05: oturum listesi solda
// değil sağ panelde). ADR-012: tüm modlar tek listede; eski ask/design oturumları küçük etiketle (R9).
import { useCallback, useState } from "react";
import type { Session } from "../../api/types";
import { useRegisterCommands, type Command } from "../../commands/registry";
import { ErrorNote } from "../../components/ui";
import { useApi, useLoader } from "../../hooks";
import { useT } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { fmtTime } from "../../lib/labels";

/** Akışın üstünde kompakt oturum seçici (Build'deki koşu seçicisi gibi): aktifler, sonra arşiv. */
export function SessionPicker({
  selected,
  onSelect,
  refreshKey,
  onNew,
}: {
  selected: string | null;
  onSelect: (id: string | null) => void;
  refreshKey: number;
  /** "Yeni sohbet" düğmesi (seçimi temizler, yazma alanına odaklanır). */
  onNew?: () => void;
}) {
  const api = useApi();
  const t = useT();
  const [projectId, setProjectId] = useState<string | null>(null);
  const [draftsOnly, setDraftsOnly] = useState(false);
  const drafts = draftsOnly;
  const filter = {
    limit: 100,
    ...(projectId ? { project_id: projectId } : {}),
    ...(drafts ? { drafts_only: true } : {}),
  };
  const active = useLoader(
    () => api.listSessions({ ...filter, status: "active" }),
    [api, refreshKey, projectId, drafts],
  );
  const archived = useLoader(
    () => api.listSessions({ ...filter, status: "archived" }),
    [api, refreshKey, projectId, drafts],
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
    const legacy = s.mode === "ask" ? t("session.legacy.ask") : s.mode === "design" ? t("session.legacy.design") : null;
    return `${legacy ? `[${legacy}] ` : ""}${s.title || t("session.untitled")}${proj ? ` — ${proj}` : ""} · ${fmtTime(s.updated_at)}${s.promoted_run_id ? ` · ${t("session.picker.promoted")}` : ""}`;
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
    }, [projectList, projectId, drafts, draftsOnly, t]),
  );
  return (
    <header className="space-y-1">
      <div className="flex items-center gap-3">
        <h2 className="text-sm font-medium text-ink">{t("session.picker.title")}</h2>
        {onNew && (
          <button
            type="button"
            onClick={onNew}
            title={t("session.picker.newChatHint")}
            className="shrink-0 rounded border border-line px-1.5 py-0.5 text-xs text-ink-2 hover:bg-white/10 hover:text-ink"
          >
            {t("session.picker.newChat")}
          </button>
        )}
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
