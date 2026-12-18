// Sol panel (260px, ⌘B): etkinliğe göre içerik. Gezgin: projeler (altlarında dosya ağacı) + taslaklar; Koşular: etkin projenin koşuları;
// Ara/Değişiklikler: sonraki aşamada (yer tutucu). Lab/Ayarlar açıkken bölüm listesi görünür (P5).
import { useEffect, useRef, useState } from "react";
import type { ProjectInfo } from "../api/types";
import { useT, type MessageKey } from "../i18n";
import { RUN_STATE_LABEL } from "../lib/labels";
import { ChangesPanel } from "../screens/build/ChangesPanel";
import { useRunList } from "../screens/build/useRunList";
import { ESC_PRIORITY, useEscapeLayer } from "../lib/escapeStack";
import { FileTree } from "./FileTree";
import { SearchPanel } from "./SearchPanel";
import { requestRemoveProject, useProjects } from "./projects";
import { projectTab, runTab } from "./tabs";
import {
  LAB_SECTIONS,
  SETTINGS_SECTIONS,
  useShell,
  type LabSection,
  type SettingsSection,
} from "./shellState";

interface Draft {
  session_id: string;
  title: string;
}

export function Sidebar({ projects, drafts }: { projects: readonly ProjectInfo[]; drafts: readonly Draft[] }) {
  const t = useT();
  const { state } = useShell();
  const a = state.activity;
  return (
    <nav
      aria-label={t("shell.nav.main")}
      data-region="sidebar"
      tabIndex={-1}
      className="flex w-[var(--sidebar-w)] shrink-0 flex-col gap-4 overflow-y-auto bg-surface p-3 focus:outline-none"
    >
      {state.view === "lab" && <LabSections />}
      {state.view === "settings" && <SettingsSections />}
      {state.view === "workspace" && a === "explorer" && <Explorer projects={projects} drafts={drafts} />}
      {state.view === "workspace" && a === "runs" && <RunsList />}
      {state.view === "workspace" && a === "changes" && <ChangesPanel />}
      {state.view === "workspace" && a === "search" && <SearchPanel />}
    </nav>
  );
}

const navCls = (active: boolean) =>
  `block w-full truncate rounded px-2 py-1.5 text-left text-sm ${
    active ? "bg-white/10 text-ink" : "text-ink-2 hover:bg-white/5 hover:text-ink"
  }`;

const EXPANDED_KEY = "aios.shell.expandedProjects";

/** Açık proje düğümleri (kalıcı, `localStorage`; okunamazsa hepsi kapalı). Projeler yüklenince artık
 * olmayan kimlikler budanır (yükleme sürerken/başarısızken dokunulmaz). */
function useExpandedProjects(
  projects: readonly ProjectInfo[],
  loaded: boolean,
): [ReadonlySet<string>, (id: string, open: boolean) => void] {
  const [set, setSet] = useState<ReadonlySet<string>>(() => {
    try {
      const raw: unknown = JSON.parse(localStorage.getItem(EXPANDED_KEY) ?? "[]");
      return new Set(Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : []);
    } catch {
      return new Set();
    }
  });
  const persist = (n: ReadonlySet<string>) => {
    try {
      localStorage.setItem(EXPANDED_KEY, JSON.stringify([...n]));
    } catch {
      /* kalıcılık en iyi çaba */
    }
  };
  const setOf = (id: string, open: boolean) =>
    setSet((prev) => {
      if (prev.has(id) === open) return prev;
      const n = new Set(prev);
      if (open) n.add(id);
      else n.delete(id);
      persist(n);
      return n;
    });
  useEffect(() => {
    if (!loaded) return;
    const live = new Set(projects.map((p) => p.id));
    setSet((prev) => {
      const kept = [...prev].filter((id) => live.has(id));
      if (kept.length === prev.size) return prev;
      const n = new Set(kept);
      persist(n);
      return n;
    });
  }, [projects, loaded]);
  return [set, setOf];
}

function Explorer({ projects, drafts }: { projects: readonly ProjectInfo[]; drafts: readonly Draft[] }) {
  const t = useT();
  const { state, dispatch } = useShell();
  const { loaded } = useProjects();
  const [expanded, setExpandedOf] = useExpandedProjects(projects, loaded);
  return (
    <>
      <button
        type="button"
        data-closes-overlay=""
        onClick={() => dispatch({ type: "newChat" })}
        className="rounded border border-line bg-elevated px-2 py-1.5 text-left text-sm text-ink hover:bg-white/10"
      >
        {t("shell.nav.new")}
      </button>
      <section aria-label={t("shell.nav.projects")} className="min-h-0 space-y-1">
        <div className="flex items-center justify-between">
          <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.nav.projects")}</h2>
          <button
            type="button"
            data-closes-overlay=""
            aria-label={t("shell.nav.addProject")}
            title={t("shell.nav.addProject")}
            onClick={() => dispatch({ type: "setNewProject", open: true })}
            className="rounded px-1.5 text-sm text-ink-2 hover:bg-white/10 hover:text-ink"
          >
            {t("shell.nav.addProjectBtn")}
          </button>
        </div>
        {projects.length === 0 && <p className="px-2 text-xs text-ink-3">{t("shell.nav.noProjects")}</p>}
        {projects.map((p) => (
          <ProjectRow key={p.id} project={p} expanded={expanded.has(p.id)} onExpand={setExpandedOf} />
        ))}
      </section>
      <section aria-label={t("shell.nav.drafts")} className="min-h-0 space-y-1">
        <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.nav.drafts")}</h2>
        {drafts.length === 0 && <p className="px-2 text-xs text-ink-3">{t("shell.nav.noDrafts")}</p>}
        {drafts.map((s) => (
          <button
            key={s.session_id}
            type="button"
            data-closes-overlay=""
            aria-current={state.selectedSession === s.session_id ? "true" : undefined}
            onClick={() => dispatch({ type: "openSession", id: s.session_id })}
            className={navCls(state.selectedSession === s.session_id)}
          >
            {s.title}
          </button>
        ))}
      </section>
    </>
  );
}

/** Proje satırı: tıklayınca açar; üzerine gelince/odakta "×" ve sağ tık menüsüyle çalışma ortamından kaldırır. */
function ProjectRow({
  project: p,
  expanded,
  onExpand,
}: {
  project: ProjectInfo;
  expanded: boolean;
  onExpand: (id: string, open: boolean) => void;
}) {
  const t = useT();
  const { state, dispatch } = useShell();
  const [menu, setMenu] = useState(false);
  const rowRef = useRef<HTMLDivElement>(null);
  const closeMenu = () => setMenu(false);
  useEscapeLayer(menu, closeMenu, ESC_PRIORITY.drawer);
  useEffect(() => {
    if (!menu) return;
    const onDown = (e: Event) => {
      if (e.target instanceof Node && rowRef.current?.contains(e.target)) return;
      setMenu(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [menu]);
  const remove = () => {
    setMenu(false);
    requestRemoveProject(dispatch, p.id);
  };
  const active = state.activeProjectId === p.id;
  const treeId = `project-files-${p.id}`;
  return (
    <div data-testid={`project-node-${p.id}`}>
      <div
        ref={rowRef}
        data-testid={`project-row-${p.id}`}
        className="group relative flex items-center"
        onContextMenu={(e) => {
          e.preventDefault();
          setMenu(true);
        }}
      >
        <button
          type="button"
          aria-label={t(expanded ? "shell.nav.collapse" : "shell.nav.expand", { name: p.name })}
          aria-expanded={expanded}
          {...(expanded ? { "aria-controls": treeId } : {})}
          onClick={() => onExpand(p.id, !expanded)}
          className="absolute left-0 z-10 flex size-6 items-center justify-center rounded text-ink-3 hover:bg-white/10 hover:text-ink"
        >
          <span aria-hidden="true">{expanded ? "▾" : "▸"}</span>
        </button>
        <button
          type="button"
          data-closes-overlay=""
          title={p.path}
          aria-current={active ? "true" : undefined}
          onClick={() => {
            dispatch({ type: "setProject", projectId: p.id });
            dispatch({ type: "setView", view: "workspace" });
            dispatch({ type: "openTab", tab: projectTab(p) });
            onExpand(p.id, true);
          }}
          className={`${navCls(active)} pl-6 pr-7`}
        >
          {p.name}
        </button>
        <button
          type="button"
          data-closes-overlay=""
          aria-label={t("projects.removeAria", { name: p.name })}
          title={t("projects.remove")}
          onClick={remove}
          className="absolute right-1 rounded px-1.5 text-sm text-ink-3 opacity-0 hover:bg-white/10 hover:text-ink focus:opacity-100 group-hover:opacity-100"
        >
          ×
        </button>
        {menu && (
          <div
            role="menu"
            aria-label={t("projects.menu")}
            className="absolute right-1 top-full z-20 mt-0.5 rounded border border-line bg-elevated p-1 shadow-xl"
          >
            <button
              type="button"
              role="menuitem"
              autoFocus
              data-closes-overlay=""
              onClick={remove}
              className="block w-full whitespace-nowrap rounded px-2 py-1 text-left text-sm text-signal-red hover:bg-white/10"
            >
              {t("projects.remove")}
            </button>
          </div>
        )}
      </div>
      {expanded && (
        <div id={treeId} className="pl-3">
          <FileTree projectId={p.id} projectName={p.name} />
        </div>
      )}
    </div>
  );
}

function RunsList() {
  const t = useT();
  const { state, dispatch } = useShell();
  const projectId = state.activeProjectId;
  const runs = useRunList(projectId, state.activeRunId, null);
  return (
    <section aria-label={t("shell.sidebar.runs")} className="min-h-0 space-y-1">
      <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.sidebar.runs")}</h2>
      {!projectId && <p className="px-2 text-xs text-ink-3">{t("shell.sidebar.pickProject")}</p>}
      {projectId && runs.items.length === 0 && <p className="px-2 text-xs text-ink-3">{t("shell.sidebar.noRuns")}</p>}
      {projectId &&
        runs.items.map((r) => (
          <button
            key={r.run_id}
            type="button"
            data-closes-overlay=""
            title={r.request}
            aria-current={state.activeRunId === r.run_id ? "true" : undefined}
            onClick={() => {
              dispatch({ type: "setRun", runId: r.run_id });
              dispatch({ type: "setView", view: "workspace" });
              dispatch({ type: "openTab", tab: runTab(projectId, r.run_id, r.request) });
            }}
            className={navCls(state.activeRunId === r.run_id)}
          >
            <span className="text-ink-3">{RUN_STATE_LABEL[r.state] ?? r.state}</span> · {r.request}
          </button>
        ))}
    </section>
  );
}

const LAB_LABEL = {
  general: "lab.tab.general",
  stats: "lab.tab.stats",
  shadow: "lab.tab.shadow",
  benchmark: "lab.tab.benchmark",
  advisor: "lab.tab.advisor",
} as const satisfies Record<LabSection, MessageKey>;
const LAB_HINT = {
  general: "lab.section.general.hint",
  stats: "lab.section.stats.hint",
  shadow: "lab.section.shadow.hint",
  benchmark: "lab.section.benchmark.hint",
  advisor: "lab.section.advisor.hint",
} as const satisfies Record<LabSection, MessageKey>;
const SETTINGS_LABEL = {
  health: "system.section.health",
  providers: "system.section.providers",
  setup: "system.section.setup",
  language: "system.section.language",
} as const satisfies Record<SettingsSection, MessageKey>;

function LabSections() {
  const t = useT();
  const { state, dispatch } = useShell();
  return (
    <section aria-label={t("lab.sections")} className="space-y-1">
      <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("lab.sections")}</h2>
      {LAB_SECTIONS.map((id) => (
        <button
          key={id}
          type="button"
          data-closes-overlay=""
          aria-current={state.labSection === id ? "true" : undefined}
          onClick={() => dispatch({ type: "setLabSection", section: id })}
          className={navCls(state.labSection === id)}
        >
          <span className="block">
            {t(LAB_LABEL[id])}
            {id === "advisor" && state.advisorPending && state.advisorPending.count > 0 && (
              <span className="ml-2 text-xs text-signal-amber">
                {t("lab.section.advisorPending", { n: state.advisorPending.count })}
              </span>
            )}
          </span>
          <span className="block truncate text-xs text-ink-3">{t(LAB_HINT[id])}</span>
        </button>
      ))}
    </section>
  );
}

function SettingsSections() {
  const t = useT();
  const { state, dispatch } = useShell();
  return (
    <section aria-label={t("system.sections")} className="space-y-1">
      <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("system.sections")}</h2>
      {SETTINGS_SECTIONS.map((id) => (
        <button
          key={id}
          type="button"
          data-closes-overlay=""
          aria-current={state.settingsSection === id ? "true" : undefined}
          onClick={() => dispatch({ type: "setSettingsSection", section: id })}
          className={navCls(state.settingsSection === id)}
        >
          {t(SETTINGS_LABEL[id])}
        </button>
      ))}
    </section>
  );
}
