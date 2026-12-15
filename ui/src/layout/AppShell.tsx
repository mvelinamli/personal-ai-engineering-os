// Yeni uygulama kabuğu (Faz 8 B1): gizlenebilir 220px sol şerit (Cmd+B), ince üst çubuk, ortalanmış
// 780px tuval. Kalıcı sağ panel yoktur (müfettiş çekmecesi sonraki pakette; durum `inspectorOpen`).
import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { ProviderHealthList } from "../api/types";
import { CircuitPill } from "../components/CircuitPill";
import { CommandPalette } from "../components/CommandPalette";
import { InspectorContentProvider, InspectorDrawer } from "../components/InspectorDrawer";
import {
  builtinCommands,
  CommandRegistry,
  CommandRegistryContext,
  useRegisterCommands,
  type Command,
  type CommandContext,
} from "../commands/registry";
import { useLocale, useT, type MessageKey } from "../i18n";
import { useApi, useLoader, usePageVisible } from "../hooks";
import { NewProjectDialog } from "../screens/system/NewProjectDialog";
import { LabNavButton } from "./LabNavButton";
import { ProjectsContext, type ProjectsCtx } from "./projects";
import { TopBarSlotContext } from "./topBarSlot";
import { useShell, type ShellView } from "./shellState";

export const SHELL_HEALTH_POLL_MS = 30_000;

/** macOS/iOS mi? (Cmd mi Ctrl mi kısayol değiştiricisi). */
export function detectIsMac(): boolean {
  if (typeof navigator === "undefined") return false;
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  const p = nav.userAgentData?.platform || nav.platform || nav.userAgent || "";
  return /mac|iphone|ipad|ipod/i.test(p);
}

function isEditableTarget(t: EventTarget | null): boolean {
  if (!(t instanceof Element)) return false;
  return t.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])') !== null;
}

const VIEW_TITLE_KEY = {
  workspace: "shell.view.workspace",
  session: "shell.view.session",
  lab: "shell.view.lab",
  settings: "shell.view.settings",
} as const satisfies Record<ShellView, MessageKey>;

export function AppShell({
  children,
  topBarAction,
  registry: injected,
  isMac: isMacProp,
}: {
  children: ReactNode;
  /** Üst çubuğun sağındaki tek bağlamsal eylem yuvası. */
  topBarAction?: ReactNode;
  registry?: CommandRegistry;
  /** Platform taklidi (test); verilmezse tarayıcıdan algılanır. */
  isMac?: boolean;
}) {
  const api = useApi();
  const t = useT();
  const { locale, setLocale } = useLocale();
  const { state, dispatch } = useShell();
  const [slotEl, setSlotEl] = useState<HTMLElement | null>(null);
  const registry = useMemo(() => injected ?? new CommandRegistry(), [injected]);
  const refreshSeq = state.refreshSeq;
  // refreshSeq yalnız yeniden doğrulatır (revalidateKey): liste yenilenirken eski veri görünür kalır.
  const projects = useLoader(() => api.listProjects(), [api], refreshSeq);
  const drafts = useLoader(
    () => api.listSessions({ mode: "design", drafts_only: true, status: "active", limit: 20 }),
    [api],
    refreshSeq,
  );
  const health = useLoader<ProviderHealthList>(() => api.providersHealth(), [api]);
  const visible = usePageVisible();
  const reloadHealth = health.reload;
  useEffect(() => {
    if (!visible) return;
    const timer = setInterval(reloadHealth, SHELL_HEALTH_POLL_MS);
    return () => clearInterval(timer);
  }, [visible, reloadHealth]);

  const projectList = useMemo(() => (Array.isArray(projects.data) ? projects.data : []), [projects.data]);
  const draftList = Array.isArray(drafts.data) ? drafts.data : [];
  const providers = Array.isArray(health.data?.providers) ? health.data.providers : [];

  const projectsCtx: ProjectsCtx = useMemo(
    () => ({ projects: projectList, loaded: projects.data !== null, error: projects.error }),
    [projectList, projects.data, projects.error],
  );

  const ctx: CommandContext = useMemo(
    () => ({ shell: state, dispatch, projects: projectList, locale, setLocale }),
    [state, dispatch, projectList, locale, setLocale],
  );

  // Yerleşik komutlar kayıt API'siyle eklenir (sonraki paketler aynı yolla genişletir).
  useEffect(() => registry.register(builtinCommands), [registry]);

  const paletteOpen = state.paletteOpen;
  const isMac = isMacProp ?? detectIsMac();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.repeat || e.altKey || e.shiftKey) return;
      // NOT: `e.code` (fiziksel tuş) kullanılır, `e.key` değil: Latin olmayan düzenlerde (ör. Kiril/Arapça)
      // `key` harf değiştirir. Sonuç: Dvorak/Colemak gibi yeniden eşlenmiş Latin düzenlerinde kısayol
      // fiziksel QWERTY konumuna bağlı kalır (K/B/I tuşlarının konumu); bilinçli bir ödünleşimdir.
      // Cmd yalnız macOS'ta, Ctrl diğer platformlarda (Ctrl+B/I/K terminal/metin kısayollarıyla çakışmasın).
      const mod = isMac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
      if (!mod) return;
      if (e.code === "KeyK") {
        e.preventDefault();
        dispatch({ type: "setPalette", open: !paletteOpen });
      } else if (e.code === "KeyB" || e.code === "KeyI") {
        // Palet açıkken ve yazı alanındayken B/I yok sayılır (tarayıcı/editör davranışı korunur).
        if (paletteOpen || isEditableTarget(e.target)) return;
        e.preventDefault();
        dispatch({ type: e.code === "KeyB" ? "toggleSidebar" : "toggleInspector" });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dispatch, paletteOpen, isMac]);

  const commands: Command[] = useMemo(
    () => (paletteOpen ? registry.list(ctx) : []),
    [paletteOpen, registry, ctx],
  );
  const nav = (view: ShellView) => dispatch({ type: "setView", view });
  const navCls = (active: boolean) =>
    `block w-full truncate rounded px-2 py-1.5 text-left text-sm ${
      active ? "bg-white/10 text-ink" : "text-ink-2 hover:bg-white/5 hover:text-ink"
    }`;

  return (
    <CommandRegistryContext.Provider value={registry}>
      <ProjectsContext.Provider value={projectsCtx}>
        <InspectorContentProvider>
          <div className="flex h-full bg-canvas text-ink" inert={state.paletteOpen || state.newProjectOpen}>
            {state.sidebarOpen && (
              <nav
                aria-label={t("shell.nav.main")}
                className="flex w-[220px] shrink-0 flex-col gap-4 overflow-y-auto border-r border-line bg-surface p-3"
              >
                <button
                  type="button"
                  onClick={() => dispatch({ type: "openSession", mode: "design", id: null })}
                  className="rounded border border-line bg-elevated px-2 py-1.5 text-left text-sm text-ink hover:bg-white/10"
                >
                  {t("shell.nav.new")}
                </button>
                <section aria-label={t("shell.nav.projects")} className="min-h-0 space-y-1">
                  <div className="flex items-center justify-between">
                    <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.nav.projects")}</h2>
                    <button
                      type="button"
                      aria-label={t("shell.nav.addProject")}
                      title={t("shell.nav.addProject")}
                      onClick={() => dispatch({ type: "setNewProject", open: true })}
                      className="rounded px-1.5 text-sm text-ink-2 hover:bg-white/10 hover:text-ink"
                    >
                      {t("shell.nav.addProjectBtn")}
                    </button>
                  </div>
                  {projectList.length === 0 && <p className="px-2 text-xs text-ink-3">{t("shell.nav.noProjects")}</p>}
                  {projectList.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      title={p.path}
                      aria-current={state.activeProjectId === p.id ? "true" : undefined}
                      onClick={() => {
                        dispatch({ type: "setProject", projectId: p.id });
                        dispatch({ type: "setMode", mode: "build" });
                        nav("workspace");
                      }}
                      className={navCls(state.activeProjectId === p.id)}
                    >
                      {p.name}
                    </button>
                  ))}
                </section>
                <section aria-label={t("shell.nav.drafts")} className="min-h-0 space-y-1">
                  <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.nav.drafts")}</h2>
                  {draftList.length === 0 && <p className="px-2 text-xs text-ink-3">{t("shell.nav.noDrafts")}</p>}
                  {draftList.map((s) => (
                    <button
                      key={s.session_id}
                      type="button"
                      aria-current={state.selectedSession.design === s.session_id ? "true" : undefined}
                      onClick={() => dispatch({ type: "openSession", mode: "design", id: s.session_id })}
                      className={navCls(state.view === "session" && state.selectedSession.design === s.session_id)}
                    >
                      {s.title}
                    </button>
                  ))}
                </section>
                <div className="mt-auto space-y-1 border-t border-line pt-3">
                  <LabNavButton className={navCls(state.view === "lab")} />
                  <button
                    type="button"
                    aria-current={state.view === "settings" ? "page" : undefined}
                    onClick={() => nav("settings")}
                    className={navCls(state.view === "settings")}
                  >
                    {t("shell.nav.settings")}
                  </button>
                </div>
              </nav>
            )}
            <div className="flex min-w-0 flex-1 flex-col">
              <header className="flex h-10 shrink-0 items-center gap-3 border-b border-line px-4">
                <h1 className="min-w-0 truncate text-sm text-ink-2">{t(VIEW_TITLE_KEY[state.view])}</h1>
                <div className="ml-auto flex items-center gap-3">
                  <CircuitPill providers={providers} onClick={() => nav("settings")} />
                  <div data-testid="topbar-action" ref={setSlotEl}>
                    {topBarAction}
                  </div>
                </div>
              </header>
              <main className="min-h-0 flex-1 overflow-y-auto">
                <TopBarSlotContext.Provider value={slotEl}>
                  <div className="mx-auto max-w-[780px] px-6 py-6">{children}</div>
                </TopBarSlotContext.Provider>
              </main>
            </div>
          </div>
          <InspectorDrawer inert={state.paletteOpen || state.newProjectOpen} />
          {state.newProjectOpen && <NewProjectDialog onClose={() => dispatch({ type: "setNewProject", open: false })} />}
          <CommandPalette
            open={state.paletteOpen}
            commands={commands}
            onClose={() => dispatch({ type: "setPalette", open: false })}
            onRun={(c) => {
              dispatch({ type: "setPalette", open: false });
              c.run(ctx);
            }}
          />
        </InspectorContentProvider>
      </ProjectsContext.Provider>
    </CommandRegistryContext.Provider>
  );
}

export { useRegisterCommands };
