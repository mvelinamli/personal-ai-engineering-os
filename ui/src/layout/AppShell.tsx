// Uygulama kabuğu (ADR-010): başlık çubuğu 36 · etkinlik çubuğu 48 · sol panel · orta (sekmeler + içerik +
// alt panel) · ajan paneli · durum çubuğu 24. Bölge boyutları CSS değişkenleriyle (CSSOM) uygulanır; JSX'te
// `style=` yoktur (CSP). Dar pencere: < 1200px sol panel gizlenir, < 900px yalnız ajan paneli kalır.
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import { ESC_PRIORITY, useEscapeLayer } from "../lib/escapeStack";
import type { ProviderHealthList } from "../api/types";
import { CircuitPill } from "../components/CircuitPill";
import { QuickOpen } from "../components/QuickOpen";
import { CommandPalette } from "../components/CommandPalette";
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
import { ActivityBar } from "./ActivityBar";
import { BottomPanel } from "./BottomPanel";
import { EditorTabs } from "./EditorTabs";
import { ProjectsContext, type ProjectsCtx } from "./projects";
import { Resizer } from "./Resizer";
import { FOCUS_SEARCH_EVENT } from "./SearchPanel";
import { Sidebar } from "./Sidebar";
import { StatusBar } from "./StatusBar";
import { TitleBar } from "./TitleBar";
import { TopBarSlotContext } from "./topBarSlot";
import { runTab } from "./tabs";
import { clampSize, useShell, type ShellView } from "./shellState";
import { BREAKPOINT_CENTER, BREAKPOINT_SIDEBAR, useViewportWidth } from "./useViewportWidth";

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
  lab: "shell.view.lab",
  settings: "shell.view.settings",
} as const satisfies Record<ShellView, MessageKey>;

const REGION_ORDER = ["sidebar", "center", "panel", "agent"] as const;

/** F6: görünür bölgeler arasında odak döngüsü (sol → orta → alt → sağ); Shift+F6 geriye. */
export function cycleRegionFocus(root: ParentNode, back: boolean): void {
  const regions = REGION_ORDER.map((r) => root.querySelector<HTMLElement>(`[data-region="${r}"]`)).filter(
    (el): el is HTMLElement => el !== null && el.closest(".hidden, [hidden]") === null,
  );
  if (regions.length === 0) return;
  const cur = regions.findIndex((el) => el.contains(document.activeElement));
  const next = cur < 0 ? (back ? regions.length - 1 : 0) : (cur + (back ? -1 : 1) + regions.length) % regions.length;
  regions[next]!.focus();
}

export function AppShell({
  children,
  agent,
  topBarAction,
  centerFirst = false,
  registry: injected,
  isMac: isMacProp,
}: {
  /** Orta alan içeriği. */
  children: ReactNode;
  /** Ajan paneli içeriği (ASK/DESIGN oturumları). */
  agent?: ReactNode;
  /** Üst çubuğun sağındaki tek bağlamsal eylem yuvası. */
  topBarAction?: ReactNode;
  /** < 900px'te orta alan, ajan panelinin yerine görünür (BUILD'de karar bekleyen koşu: plan/merge onayı, ESCALATED). */
  centerFirst?: boolean;
  registry?: CommandRegistry;
  /** Platform taklidi (test); verilmezse tarayıcıdan algılanır. */
  isMac?: boolean;
}) {
  const api = useApi();
  const t = useT();
  const { locale, setLocale } = useLocale();
  const { state, dispatch } = useShell();
  const [slotEl, setSlotEl] = useState<HTMLElement | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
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

  // --- kırılımlar ve boyutlar -------------------------------------------------------------------
  const width = useViewportWidth();
  const narrowSidebar = width < BREAKPOINT_SIDEBAR;
  const narrowCenter = width < BREAKPOINT_CENTER;
  const showSidebar = state.sidebarOpen && !narrowSidebar && !narrowCenter;
  // 900–1200px: sol panel yerleşimde yer almaz; ⌘B / başlık düğmesi / etkinlik tıklaması onu kaplama olarak açar.
  const [overlayOpen, setOverlayOpen] = useState(false);
  const overlayMode = narrowSidebar && !narrowCenter;
  const showOverlay = overlayMode && overlayOpen;
  const sidebarVisible = showSidebar || showOverlay;
  const overlayModeRef = useRef(overlayMode);
  overlayModeRef.current = overlayMode;
  // Genişlik 900–1200 aralığından çıkınca kaplama durumu sıfırlanır (geri dönünce eski açık hâl kendiliğinden belirmesin).
  useEffect(() => {
    if (!overlayMode) setOverlayOpen(false);
  }, [overlayMode]);
  const toggleSidebar = useCallback(() => {
    if (overlayModeRef.current) setOverlayOpen((o) => !o);
    else dispatch({ type: "toggleSidebar" });
  }, [dispatch]);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const activityWrapRef = useRef<HTMLDivElement | null>(null);
  const closeOverlay = useCallback(() => setOverlayOpen(false), []);
  // Esc belge genelinde kapatır; palet/iletişim kutusu (modal) çekmece önceliğinin üstündedir.
  useEscapeLayer(showOverlay, closeOverlay, ESC_PRIORITY.drawer);
  // Dış tıklama: kaplama, etkinlik çubuğu ve başlık çubuğu düğmesi dışına basış kapatır (onlar kendi geçişlerini yapar).
  useEffect(() => {
    if (!showOverlay) return;
    const onDown = (e: Event) => {
      const el = e.target instanceof Element ? e.target : null;
      if (!el) return;
      if (overlayRef.current?.contains(el) || activityWrapRef.current?.contains(el)) return;
      if (el.closest("[data-sidebar-toggle]")) return;
      setOverlayOpen(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [showOverlay]);
  // Odak: açılınca sol panele girer; kapanınca (odak boşta kaldıysa) açan öğeye döner.
  useEffect(() => {
    if (!showOverlay) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    overlayRef.current?.querySelector<HTMLElement>('[data-region="sidebar"]')?.focus();
    return () => {
      const a = document.activeElement;
      if ((!a || a === document.body) && opener && opener !== document.body && opener.isConnected) opener.focus();
    };
  }, [showOverlay]);
  const onActivityClick = (e: ReactMouseEvent) => {
    if (!overlayMode) return;
    const btn = e.target instanceof Element ? e.target.closest("button") : null;
    if (!btn) return;
    // Zaten etkin etkinliğe yeniden tıklamak açık kaplamayı kapatır; aksi halde açar.
    setOverlayOpen(!(showOverlay && btn.getAttribute("aria-current") === "page"));
  };
  const centerHidden = narrowCenter && !centerFirst;
  const showAgent = narrowCenter ? !centerFirst : state.agentOpen;
  const panelMax = Math.floor((typeof window === "undefined" ? 800 : window.innerHeight) * 0.5);
  const sizes = state.sizes;
  useLayoutEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    el.style.setProperty("--sidebar-w", `${sizes.sidebar}px`);
    el.style.setProperty("--agent-w", `${sizes.agent}px`);
    el.style.setProperty("--panel-h", `${clampSize("panel", sizes.panel, panelMax)}px`);
  }, [sizes, panelMax]);
  const setSize = useCallback(
    (region: "sidebar" | "agent" | "panel", value: number, max?: number) =>
      dispatch({ type: "setSize", region, value, ...(max !== undefined ? { max } : {}) }),
    [dispatch],
  );

  // --- sekme ↔ proje/koşu eşlemesi ----------------------------------------------------------------
  // Etkin sekme proje/koşu sekmesiyse BuildView'in beklediği `activeProjectId`/`activeRunId` ona uyarlanır.
  const activeTab = state.tabs.find((tab) => tab.id === state.activeTabId) ?? null;
  const activeRunId = state.activeRunId;
  const activeProjectId = state.activeProjectId;
  const inWorkspace = state.view === "workspace";
  useEffect(() => {
    if (!activeTab || !inWorkspace) return;
    const pid = activeTab.ref.projectId;
    if (pid && pid !== activeProjectId) {
      dispatch({ type: "setProject", projectId: pid });
      return;
    }
    if ((activeTab.kind === "run" || activeTab.kind === "merge") && activeTab.ref.runId && activeTab.ref.runId !== activeRunId)
      dispatch({ type: "setRun", runId: activeTab.ref.runId });
    else if (activeTab.kind === "project" && activeRunId !== null) dispatch({ type: "setRun", runId: null });
    // Yalnız sekme/proje değişimine tepki verir: BuildView'de elle koşu bırakmak sekmeyi geri çağırmaz.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.activeTabId, activeProjectId, inWorkspace, dispatch]);

  const paletteOpen = state.paletteOpen;
  const isMac = isMacProp ?? detectIsMac();
  const stateRef = useRef(state);
  stateRef.current = state;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.repeat || e.altKey) return;
      if (e.code === "F6" || e.key === "F6") {
        if (paletteOpen) return;
        e.preventDefault();
        cycleRegionFocus(rootRef.current ?? document, e.shiftKey);
        return;
      }
      // NOT: `e.code` (fiziksel tuş) kullanılır, `e.key` değil: Latin olmayan düzenlerde (ör. Kiril/Arapça)
      // `key` harf değiştirir. Sonuç: Dvorak/Colemak gibi yeniden eşlenmiş Latin düzenlerinde kısayol
      // fiziksel QWERTY konumuna bağlı kalır; bilinçli bir ödünleşimdir.
      // Cmd yalnız macOS'ta, Ctrl diğer platformlarda. ⌘W bilinçli olarak YOK (Tauri'de pencereyi gizler).
      const mod = isMac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
      if (!mod) return;
      if (e.shiftKey) {
        // Shift'li istisnalar (ADR-010 D9): ⇧⌘E Gezgin · ⇧⌘F Ara · ⇧⌘G Değişiklikler.
        const activity =
          e.code === "KeyE" ? "explorer" : e.code === "KeyF" ? "search" : e.code === "KeyG" ? "changes" : null;
        if (!activity || paletteOpen || isEditableTarget(e.target)) return;
        e.preventDefault();
        dispatch({ type: "setActivity", activity });
        // 900–1200px: sol panel yerleşimde değil, kaplama olarak açılır.
        if (overlayModeRef.current) setOverlayOpen(true);
        else dispatch({ type: "setSidebar", open: true });
        // Ara: panel (yeni bağlandıysa kendi odaklanır) açıldıktan sonra girdiye odak.
        if (activity === "search") setTimeout(() => window.dispatchEvent(new Event(FOCUS_SEARCH_EVENT)), 0);
        return;
      }
      // ⌘/Ctrl+P: "Dosyaya git" (hızlı açma); yazı alanındayken de çalışır, palet açıksa yok sayılır.
      if (e.code === "KeyP") {
        // Palet ya da "Yeni proje" kutusu açıkken yok sayılır (üst üste modal olmasın).
        if (paletteOpen || stateRef.current.newProjectOpen) return;
        e.preventDefault();
        dispatch({ type: "setQuickOpen", open: !stateRef.current.quickOpenOpen });
        return;
      }
      if (e.code === "KeyK") {
        e.preventDefault();
        if (stateRef.current.quickOpenOpen) dispatch({ type: "setQuickOpen", open: false });
        dispatch({ type: "setPalette", open: !paletteOpen });
        return;
      }
      // Palet açıkken ve yazı alanındayken B/J/L/I/N yok sayılır (tarayıcı/editör davranışı korunur).
      if (paletteOpen || isEditableTarget(e.target)) return;
      const st = stateRef.current;
      switch (e.code) {
        case "KeyB":
          e.preventDefault();
          toggleSidebar();
          break;
        case "KeyJ":
          e.preventDefault();
          dispatch({ type: "togglePanel" });
          break;
        case "KeyL":
          e.preventDefault();
          dispatch({ type: "toggleAgent" });
          break;
        case "KeyN":
          e.preventDefault();
          dispatch({ type: "openSession", mode: st.mode === "ask" ? "ask" : "design", id: null });
          break;
        case "KeyI": {
          e.preventDefault();
          // Etkin koşunun Değişiklikler alt sekmesi.
          dispatch({ type: "setRunSubTab", tab: "changes" });
          if (st.activeRunId && st.activeProjectId) {
            dispatch({ type: "setView", view: "workspace" });
            dispatch({ type: "openTab", tab: runTab(st.activeProjectId, st.activeRunId) });
          }
          break;
        }
        default:
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dispatch, paletteOpen, isMac, toggleSidebar]);

  const commands: Command[] = useMemo(
    () => (paletteOpen ? registry.list(ctx) : []),
    [paletteOpen, registry, ctx],
  );
  const inert = state.paletteOpen || state.newProjectOpen || state.quickOpenOpen;

  return (
    <CommandRegistryContext.Provider value={registry}>
      <ProjectsContext.Provider value={projectsCtx}>
        <div ref={rootRef} className="flex h-full flex-col bg-canvas text-ink" inert={inert}>
          <TitleBar
            title={t(VIEW_TITLE_KEY[state.view])}
            isMac={isMac}
            slotRef={setSlotEl}
            action={topBarAction}
            sidebarVisible={sidebarVisible}
            onToggleSidebar={toggleSidebar}
          />
          <div className="relative flex min-h-0 flex-1">
            <div ref={activityWrapRef} className="contents" onClick={onActivityClick}>
              <ActivityBar />
            </div>
            {showOverlay && (
              <div
                ref={overlayRef}
                data-testid="sidebar-overlay"
                role="dialog"
                aria-modal="false"
                aria-label={t("shell.sidebar.overlay.aria")}
                className="absolute inset-y-0 left-12 z-30 flex border-r border-line shadow-xl"
                onClick={(e) => {
                  // Yalnız açıkça işaretli gezinme öğeleri (`data-closes-overlay`) kaplamayı kapatır; anahtar/grup başlığı kapatmaz.
                  if (e.target instanceof Element && e.target.closest("[data-closes-overlay]")) setOverlayOpen(false);
                }}
                onKeyDownCapture={(e) => {
                  // Düğmelerde Enter/Boşluk zaten tıklama üretir (Boşluk keyup'ta) ve kapanışı tıklama yapar; keydown'da
                  // sökmek düğmeyi tıklamadan önce yok ederdi. Öğenin kendi tuş işleyicisi eylemi yapıp varsayılanı
                  // engellediyse (ağaç satırı, arama sonucu: tıklama gelmez) olay bitince kapat.
                  if ((e.key === "Enter" || e.key === " ") && e.target instanceof Element && e.target.closest("[data-closes-overlay]")) {
                    const native = e.nativeEvent;
                    setTimeout(() => {
                      if (native.defaultPrevented) setOverlayOpen(false);
                    }, 0);
                  }
                }}
              >
                <Sidebar projects={projectList} drafts={draftList} />
              </div>
            )}
            {showSidebar && (
              <>
                <Sidebar projects={projectList} drafts={draftList} />
                <Resizer
                  label={t("shell.resize.sidebar")}
                  region="sidebar"
                  axis="x"
                  sign={1}
                  value={sizes.sidebar}
                  target={rootRef}
                  cssVar="--sidebar-w"
                  onChange={(v) => setSize("sidebar", v)}
                />
              </>
            )}
            <div
              data-testid="center-region"
              className={centerHidden ? "hidden" : "flex min-w-0 flex-1 flex-col"}
            >
              <EditorTabs />
              <main
                aria-label={t("shell.center.aria")}
                data-region="center"
                tabIndex={-1}
                className="min-h-0 flex-1 overflow-y-auto focus:outline-none"
              >
                <TopBarSlotContext.Provider value={slotEl}>
                  <div className="px-6 py-6">{children}</div>
                </TopBarSlotContext.Provider>
              </main>
              {state.panelOpen && (
                <>
                  <Resizer
                    label={t("shell.resize.panel")}
                    region="panel"
                    axis="y"
                    sign={-1}
                    value={clampSize("panel", sizes.panel, panelMax)}
                    max={panelMax}
                    target={rootRef}
                    cssVar="--panel-h"
                    onChange={(v) => setSize("panel", v, panelMax)}
                  />
                  <BottomPanel />
                </>
              )}
            </div>
            {showAgent && !narrowCenter && (
              <Resizer
                label={t("shell.resize.agent")}
                region="agent"
                axis="x"
                sign={-1}
                value={sizes.agent}
                target={rootRef}
                cssVar="--agent-w"
                onChange={(v) => setSize("agent", v)}
              />
            )}
            {/* Ajan paneli kapalıyken DOM'da kalır (gizli + inert): yazılmakta olan mesaj ve WebSocket korunur. */}
            <aside
              aria-label={t("shell.agent.aria")}
              data-region="agent"
              tabIndex={-1}
              hidden={!showAgent}
              inert={!showAgent}
              className={`min-h-0 min-w-0 overflow-y-auto overflow-x-hidden bg-surface p-4 focus:outline-none ${
                narrowCenter ? "min-w-0 flex-1" : "w-[var(--agent-w)] shrink-0"
              }`}
            >
              <TopBarSlotContext.Provider value={showAgent ? slotEl : null}>{agent}</TopBarSlotContext.Provider>
            </aside>
          </div>
          <StatusBar>
            <CircuitPill providers={providers} onClick={() => dispatch({ type: "setView", view: "settings" })} />
          </StatusBar>
        </div>
        {state.quickOpenOpen && <QuickOpen onClose={() => dispatch({ type: "setQuickOpen", open: false })} />}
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
      </ProjectsContext.Provider>
    </CommandRegistryContext.Provider>
  );
}

export { useRegisterCommands };
