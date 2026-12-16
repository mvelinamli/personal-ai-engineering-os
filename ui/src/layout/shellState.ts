// Kabuk durumu (Faz 8 B1; ADR-010): etkinlik, sekmeler, bölge açık/kapalı + boyutlar, aktif proje,
// mod, komut paleti. Router yok; sonraki paketler bu bağlama (`useShell`) bağlanır.
import {
  createContext,
  createElement,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  type ReactNode,
} from "react";

export type ShellView = "workspace" | "lab" | "settings";

/** Etkinlik çubuğu görünümleri (ADR-010 D2). */
export type ActivityView =
  "explorer" | "search" | "changes" | "runs" | "lab" | "settings";
/** Eski `view` ↔ `activity` uyumluluğu (ADR-010 D11): `view` geçiş sürecinde türetilmiş alandır. */
export function activityToView(a: ActivityView): ShellView {
  return a === "lab" ? "lab" : a === "settings" ? "settings" : "workspace";
}

export type EditorTabKind =
  "file" | "run" | "merge" | "project" | "lab" | "settings" | "spec";
export interface EditorTab {
  /** Örn. "run:r-0142", "file:<proje>:<yol>", "lab:stats". Aynı id ikinci kez açılmaz. */
  id: string;
  kind: EditorTabKind;
  title: string;
  /** runId, path, projectId, section… */
  ref: Record<string, string>;
  /** IDE'deki italik "ön izleme" sekmesi: sonraki ön izleme onu değiştirir. */
  preview?: boolean;
}
const EDITOR_TAB_KINDS: readonly EditorTabKind[] = [
  "file",
  "run",
  "merge",
  "project",
  "lab",
  "settings",
  "spec",
];
/** Projeye bağlı sekmeler: proje değişince (başka projeye ait ya da `ref.projectId`'siz olanlar) kapanır. */
const PROJECT_BOUND_KINDS: readonly EditorTabKind[] = [
  "file",
  "run",
  "merge",
  "project",
  "spec",
];

export type RunSubTab = "graph" | "changes" | "ast" | "ledger";
export const RUN_SUB_TABS: readonly RunSubTab[] = [
  "graph",
  "changes",
  "ast",
  "ledger",
];
export type PanelTab = "events" | "problems";
export type SizeRegion = "sidebar" | "agent" | "panel";
export interface PanelSizes {
  sidebar: number;
  agent: number;
  panel: number;
}
export const SIZE_LIMITS: Record<
  SizeRegion,
  { min: number; max: number; def: number }
> = {
  sidebar: { min: 200, max: 420, def: 260 },
  agent: { min: 320, max: 640, def: 420 },
  panel: { min: 100, max: Number.POSITIVE_INFINITY, def: 170 },
};
export const DEFAULT_SIZES: PanelSizes = {
  sidebar: 260,
  agent: 420,
  panel: 170,
};

/** Boyutu sınırlar; sonlu olmayan değer varsayılana döner. `max` yalnız daraltır (alt panel için pencerenin %50'si). */
export function clampSize(
  region: SizeRegion,
  value: number,
  max?: number,
): number {
  const l = SIZE_LIMITS[region];
  if (!Number.isFinite(value)) return l.def;
  const hi = Math.max(l.min, Math.min(l.max, max ?? Number.POSITIVE_INFINITY));
  return Math.round(Math.min(hi, Math.max(l.min, value)));
}
/** Lab ve Ayarlar bölümleri (sol panelde listelenir, orta alanda gösterilir; ADR-010 D2/P5). */
export type LabSection = "general" | "stats" | "shadow" | "advisor";
export const LAB_SECTIONS: readonly LabSection[] = ["general", "stats", "shadow", "advisor"];
export type SettingsSection = "health" | "providers" | "setup" | "language";
export const SETTINGS_SECTIONS: readonly SettingsSection[] = ["health", "providers", "setup", "language"];
export type ShellMode = "ask" | "design" | "build";

export interface ShellState {
  /** Türetilmiş uyumluluk alanı (`activityToView`). Aşama 2+ `activity` kullanır. */
  view: ShellView;
  activity: ActivityView;
  tabs: EditorTab[];
  activeTabId: string | null;
  runSubTab: RunSubTab;
  panelOpen: boolean;
  panelTab: PanelTab;
  agentOpen: boolean;
  sizes: PanelSizes;
  activeProjectId: string | null;
  mode: ShellMode;
  sidebarOpen: boolean;
  paletteOpen: boolean;
  /** Mod başına seçili ASK/DESIGN oturumu (mod değişince kaybolmaz). */
  selectedSession: { ask: string | null; design: string | null };
  /** Aktif BUILD koşusu; proje değişince sıfırlanır. */
  activeRunId: string | null;
  /** Cmd+K "Projeyi sil" isteği: Build ekranı bu projeyi onay kutusuyla açar. */
  deleteProjectRequest: string | null;
  /** Kenar çubuğu verisi (projeler/taslaklar) yeniden yüklensin diye artan sayaç. */
  refreshSeq: number;
  /**
   * Lab'da kullanıcının son yaptığı Danışman analizinden türeyen bekleyen öneri sayısı (Faz 8 C3-F).
   * Yalnız bellek içi: uygulama açılışında bayat değerle yanlış nokta yanmaz; analiz uç noktası Lab dışında çağrılmaz.
   */
  advisorPending: { count: number; reportId: string } | null;
  /** "Yeni proje ekle" iletişim kutusu açık mı (Faz 8 C4). */
  newProjectOpen: boolean;
  /** "Dosyaya git" (hızlı açma) iletişim kutusu açık mı (⌘/Ctrl+P). */
  quickOpenOpen: boolean;
  /** Artan sayaç: Ayarlar görünümü her artışta sistem teşhisini yeniden çalıştırır (Cmd+K komutu). */
  doctorSeq: number;
  /** Lab'da seçili bölüm (yalnız bellek içi). */
  labSection: LabSection;
  /** Ayarlar'da seçili bölüm (yalnız bellek içi). */
  settingsSection: SettingsSection;
}

export type ShellAction =
  | { type: "setView"; view: ShellView }
  | { type: "setActivity"; activity: ActivityView }
  /** Sekme aç: aynı id varsa öne gelir; ön izleme sekmesi sonraki ön izlemeyle değiştirilir. */
  | { type: "openTab"; tab: EditorTab }
  | { type: "focusTab"; id: string }
  /** `id` verilmezse etkin sekme kapanır. */
  | { type: "closeTab"; id?: string }
  | { type: "setTabTitle"; id: string; title: string }
  | { type: "setRunSubTab"; tab: RunSubTab }
  | { type: "togglePanel" }
  | { type: "setPanel"; open: boolean }
  | { type: "setPanelTab"; tab: PanelTab }
  | { type: "toggleAgent" }
  | { type: "setAgent"; open: boolean }
  /** `max`: yalnız daraltır (ör. alt panel için pencere yüksekliğinin %50'si). */
  | { type: "setSize"; region: SizeRegion; value: number; max?: number }
  | { type: "setProject"; projectId: string | null }
  | { type: "setRun"; runId: string | null }
  /** Kenar çubuğu proje/taslak listelerini yeniden yükletir. */
  | { type: "refreshSidebar" }
  | { type: "requestDeleteProject"; projectId: string | null }
  | { type: "setMode"; mode: ShellMode }
  | { type: "selectSession"; mode: "ask" | "design"; id: string | null }
  /** Oturumu ajan panelinde aç: panel açılır, mod oturumun modu, seçim ayarlanır. */
  | { type: "openSession"; mode: "ask" | "design"; id: string | null }
  | { type: "toggleSidebar" }
  | { type: "setSidebar"; open: boolean }
  | { type: "setPalette"; open: boolean }
  /** Lab'daki son analizin bekleyen öneri durumu (uygulanan öneriler sayılmaz). */
  | { type: "setNewProject"; open: boolean }
  | { type: "setQuickOpen"; open: boolean }
  /** Proje çalışma ortamından kaldırıldı: sekmeleri (proje/dosya/koşu) kapanır, etkin proje/koşu temizlenir. */
  | { type: "projectRemoved"; projectId: string }
  /** Ayarlar / Sistem Sağlığı'nı açar ve teşhisi çalıştırır. */
  | { type: "requestDoctor" }
  | { type: "setLabSection"; section: LabSection }
  | { type: "setSettingsSection"; section: SettingsSection }
  | {
      type: "setAdvisorPending";
      value: { count: number; reportId: string } | null;
    };

export const SIDEBAR_STORAGE_KEY = "aios.shell.sidebarOpen";

export function readSidebarPref(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_STORAGE_KEY) !== "0";
  } catch {
    return true;
  }
}

export const LAYOUT_STORAGE_KEY = "aios.shell.layout";

/** Kalıcı düzen: yalnız bölge açık/kapalı durumları, boyutlar ve açık sekmeler (id/kind/ref). */
export interface LayoutPref {
  sidebarOpen: boolean;
  panelOpen: boolean;
  agentOpen: boolean;
  sizes: PanelSizes;
  tabs: Pick<EditorTab, "id" | "kind" | "ref">[];
  activeTabId: string | null;
}

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function tabTitleFromId(id: string): string {
  return id.split(":").filter(Boolean).pop() ?? id;
}

/** Depodan düzeni okur; okunamaz/bozuksa `null` (varsayılanlar kullanılır). */
export function readLayoutPref(): Partial<LayoutPref> | null {
  try {
    const raw = localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return null;
    const v: unknown = JSON.parse(raw);
    if (!isRecord(v)) return null;
    const out: Partial<LayoutPref> = {};
    if (typeof v.sidebarOpen === "boolean") out.sidebarOpen = v.sidebarOpen;
    if (typeof v.panelOpen === "boolean") out.panelOpen = v.panelOpen;
    if (typeof v.agentOpen === "boolean") out.agentOpen = v.agentOpen;
    if (isRecord(v.sizes)) {
      const sz = v.sizes;
      out.sizes = {
        sidebar: clampSize("sidebar", Number(sz.sidebar ?? NaN)),
        agent: clampSize("agent", Number(sz.agent ?? NaN)),
        panel: clampSize("panel", Number(sz.panel ?? NaN)),
      };
    }
    if (Array.isArray(v.tabs)) {
      const seen = new Set<string>();
      out.tabs = [];
      for (const t of v.tabs) {
        if (!isRecord(t) || typeof t.id !== "string" || !t.id || seen.has(t.id))
          continue;
        if (
          !EDITOR_TAB_KINDS.includes(t.kind as EditorTabKind) ||
          !isRecord(t.ref)
        )
          continue;
        const ref: Record<string, string> = {};
        for (const [k, val] of Object.entries(t.ref))
          if (typeof val === "string") ref[k] = val;
        seen.add(t.id);
        out.tabs.push({ id: t.id, kind: t.kind as EditorTabKind, ref });
      }
      out.activeTabId =
        typeof v.activeTabId === "string" && seen.has(v.activeTabId)
          ? v.activeTabId
          : (out.tabs[out.tabs.length - 1]?.id ?? null);
    }
    return out;
  } catch {
    return null;
  }
}

export function writeLayoutPref(s: ShellState): void {
  const pref: LayoutPref = {
    sidebarOpen: s.sidebarOpen,
    panelOpen: s.panelOpen,
    agentOpen: s.agentOpen,
    sizes: s.sizes,
    tabs: s.tabs
      .filter((t) => !t.preview)
      .map(({ id, kind, ref }) => ({ id, kind, ref })),
    activeTabId: s.activeTabId,
  };
  // Etkin sekme ön izlemeyse (kalıcı değil) son kalıcı sekmeye düşülür; yoksa null.
  if (
    pref.activeTabId !== null &&
    !pref.tabs.some((t) => t.id === pref.activeTabId)
  )
    pref.activeTabId = pref.tabs[pref.tabs.length - 1]?.id ?? null;
  try {
    localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(pref));
  } catch {
    /* depolama kapalı: yalnız oturum boyunca */
  }
}

export function initialShellState(
  overrides: Partial<ShellState> = {},
): ShellState {
  const pref = readLayoutPref();
  return {
    view: "workspace",
    activity: "explorer",
    tabs: (pref?.tabs ?? []).map((t) => ({
      ...t,
      title: t.kind === "file" && t.ref.path ? (t.ref.path.split("/").pop() ?? t.ref.path) : tabTitleFromId(t.id),
    })),
    activeTabId: pref?.activeTabId ?? null,
    runSubTab: "graph",
    panelOpen: pref?.panelOpen ?? false,
    panelTab: "events",
    agentOpen: pref?.agentOpen ?? true,
    sizes: pref?.sizes ?? { ...DEFAULT_SIZES },
    activeProjectId: null,
    mode: "build",
    sidebarOpen: pref?.sidebarOpen ?? readSidebarPref(),
    paletteOpen: false,
    selectedSession: { ask: null, design: null },
    activeRunId: null,
    deleteProjectRequest: null,
    refreshSeq: 0,
    advisorPending: null,
    newProjectOpen: false,
    quickOpenOpen: false,
    doctorSeq: 0,
    labSection: "general",
    settingsSection: "health",
    ...overrides,
  };
}

/** Build ekranından çıkılınca (başka görünüm ya da Ask/Design) bekleyen "Projeyi sil" isteği düşer:
 *  aksi halde Build'e dönüşte onay kutusu kullanıcı istemeden yeniden açılırdı. */
function leaveBuildGuard(s: ShellState): ShellState {
  const inBuild = s.view === "workspace" && s.mode === "build";
  return inBuild || s.deleteProjectRequest === null
    ? s
    : { ...s, deleteProjectRequest: null };
}

/** `view` değişimini `activity` ile tutarlı uygular (ADR-010 D11): `workspace` mevcut çalışma alanı etkinliğini korur. */
function withView(s: ShellState, view: ShellView): ShellState {
  const activity: ActivityView =
    view === "lab"
      ? "lab"
      : view === "settings"
        ? "settings"
        : activityToView(s.activity) === "workspace"
          ? s.activity
          : "explorer";
  return { ...s, view, activity };
}

function openTab(s: ShellState, tab: EditorTab): ShellState {
  const at = s.tabs.findIndex((t) => t.id === tab.id);
  if (at >= 0) {
    // Aynı sekme: öne gelir; ön izleme sekmesi kalıcı açılırsa terfi eder, kalıcı sekme ön izleme olmaz.
    const cur = s.tabs[at]!;
    const promote = cur.preview && !tab.preview;
    // Dosya sekmesi başka bir satırla yeniden açılırsa `ref.line` güncellenir (Sorunlar → dosya:satır).
    const lineChanged = tab.kind === "file" && tab.ref.line !== cur.ref.line;
    if (!promote && !lineChanged && s.activeTabId === tab.id) return s;
    const patch = (t: EditorTab): EditorTab => {
      const next = promote ? { ...t, preview: false } : t;
      if (!lineChanged) return next;
      const rest = Object.fromEntries(Object.entries(next.ref).filter(([k]) => k !== "line"));
      return { ...next, ref: tab.ref.line ? { ...rest, line: tab.ref.line } : rest };
    };
    return {
      ...s,
      activeTabId: tab.id,
      tabs: promote || lineChanged ? s.tabs.map((t, i) => (i === at ? patch(t) : t)) : s.tabs,
    };
  }
  const next: EditorTab = { ...tab, preview: tab.preview === true };
  const prev = next.preview ? s.tabs.findIndex((t) => t.preview) : -1;
  const tabs =
    prev >= 0
      ? s.tabs.map((t, i) => (i === prev ? next : t))
      : [...s.tabs, next];
  return { ...s, tabs, activeTabId: next.id };
}

function closeTab(s: ShellState, id: string | undefined): ShellState {
  const target = id ?? s.activeTabId;
  const at = s.tabs.findIndex((t) => t.id === target);
  if (target === null || at < 0) return s;
  const tabs = s.tabs.filter((t) => t.id !== target);
  const activeTabId =
    s.activeTabId === target
      ? (tabs[Math.min(at, tabs.length - 1)]?.id ?? null)
      : s.activeTabId;
  return { ...s, tabs, activeTabId };
}

export function shellReducer(s: ShellState, a: ShellAction): ShellState {
  switch (a.type) {
    case "setView":
      return leaveBuildGuard(withView(s, a.view));
    case "setActivity":
      return leaveBuildGuard({
        ...s,
        activity: a.activity,
        view: activityToView(a.activity),
      });
    case "openTab":
      return openTab(s, a.tab);
    case "focusTab":
      return s.activeTabId !== a.id && s.tabs.some((t) => t.id === a.id)
        ? { ...s, activeTabId: a.id }
        : s;
    case "closeTab":
      return closeTab(s, a.id);
    case "setTabTitle":
      return s.tabs.some((t) => t.id === a.id && t.title !== a.title)
        ? {
            ...s,
            tabs: s.tabs.map((t) =>
              t.id === a.id ? { ...t, title: a.title } : t,
            ),
          }
        : s;
    case "setRunSubTab":
      return s.runSubTab === a.tab ? s : { ...s, runSubTab: a.tab };
    case "togglePanel":
      return { ...s, panelOpen: !s.panelOpen };
    case "setPanel":
      return s.panelOpen === a.open ? s : { ...s, panelOpen: a.open };
    case "setPanelTab":
      return s.panelTab === a.tab ? s : { ...s, panelTab: a.tab };
    case "toggleAgent":
      return { ...s, agentOpen: !s.agentOpen };
    case "setAgent":
      return s.agentOpen === a.open ? s : { ...s, agentOpen: a.open };
    case "setSize": {
      const v = clampSize(a.region, a.value, a.max);
      return s.sizes[a.region] === v
        ? s
        : { ...s, sizes: { ...s.sizes, [a.region]: v } };
    }
    case "setProject": {
      if (a.projectId === s.activeProjectId) return s;
      // Projeye bağlı sekmeler kapanır (yeni projeye ait olduğu `ref.projectId` ile belli olanlar kalır).
      const tabs = s.tabs.filter(
        (t) =>
          !PROJECT_BOUND_KINDS.includes(t.kind) ||
          (a.projectId !== null && t.ref.projectId === a.projectId),
      );
      const activeTabId = tabs.some((t) => t.id === s.activeTabId)
        ? s.activeTabId
        : (tabs[tabs.length - 1]?.id ?? null);
      return {
        ...s,
        tabs,
        activeTabId,
        activeProjectId: a.projectId,
        activeRunId: null,
        deleteProjectRequest: null,
      };
    }
    case "setRun":
      return { ...s, activeRunId: a.runId };
    case "requestDeleteProject":
      return { ...s, deleteProjectRequest: a.projectId };
    case "refreshSidebar":
      return { ...s, refreshSeq: s.refreshSeq + 1 };
    case "setMode":
      // Ask/Design oturumları ajan panelinde yaşar: moda geçmek paneli de açar.
      return leaveBuildGuard({
        ...s,
        mode: a.mode,
        agentOpen: a.mode === "build" ? s.agentOpen : true,
      });
    case "selectSession":
      return {
        ...s,
        selectedSession: { ...s.selectedSession, [a.mode]: a.id },
      };
    case "openSession":
      return leaveBuildGuard({
        ...s,
        agentOpen: true,
        mode: a.mode,
        selectedSession: { ...s.selectedSession, [a.mode]: a.id },
      });
    case "toggleSidebar":
      return { ...s, sidebarOpen: !s.sidebarOpen };
    case "setSidebar":
      return { ...s, sidebarOpen: a.open };
    case "setPalette":
      return { ...s, paletteOpen: a.open };
    case "setNewProject":
      return { ...s, newProjectOpen: a.open };
    case "setQuickOpen":
      return s.quickOpenOpen === a.open ? s : { ...s, quickOpenOpen: a.open };
    case "projectRemoved": {
      const tabs = s.tabs.filter((t) => t.ref.projectId !== a.projectId);
      const activeTabId = tabs.some((t) => t.id === s.activeTabId)
        ? s.activeTabId
        : (tabs[tabs.length - 1]?.id ?? null);
      const hit = s.activeProjectId === a.projectId;
      return {
        ...s,
        tabs,
        activeTabId,
        activeProjectId: hit ? null : s.activeProjectId,
        activeRunId: hit ? null : s.activeRunId,
        deleteProjectRequest: null,
      };
    }
    case "requestDoctor":
      return leaveBuildGuard(
        withView({ ...s, doctorSeq: s.doctorSeq + 1, settingsSection: "health" }, "settings"),
      );
    case "setLabSection":
      return s.labSection === a.section ? s : { ...s, labSection: a.section };
    case "setSettingsSection":
      return s.settingsSection === a.section ? s : { ...s, settingsSection: a.section };
    case "setAdvisorPending": {
      const p = s.advisorPending;
      if (
        p === a.value ||
        (p &&
          a.value &&
          p.count === a.value.count &&
          p.reportId === a.value.reportId)
      )
        return s;
      return { ...s, advisorPending: a.value };
    }
  }
}

interface ShellCtx {
  state: ShellState;
  dispatch: (a: ShellAction) => void;
}

const ShellContext = createContext<ShellCtx | null>(null);

export function ShellProvider({
  children,
  initial,
}: {
  children: ReactNode;
  initial?: Partial<ShellState>;
}) {
  const [state, dispatch] = useReducer(
    shellReducer,
    initial,
    initialShellState,
  );
  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_STORAGE_KEY, state.sidebarOpen ? "1" : "0");
    } catch {
      /* depolama kapalı: yalnız oturum boyunca */
    }
  }, [state.sidebarOpen]);
  useEffect(() => {
    writeLayoutPref(state);
  }, [
    state.sidebarOpen,
    state.panelOpen,
    state.agentOpen,
    state.sizes,
    state.tabs,
    state.activeTabId,
  ]);
  const value = useMemo(() => ({ state, dispatch }), [state]);
  return createElement(ShellContext.Provider, { value }, children);
}

export function useShell(): ShellCtx {
  const c = useContext(ShellContext);
  if (!c) throw new Error("ShellProvider yok");
  return c;
}

/** Kabuk dışında (ör. yalıtılmış ekran testleri) `null` döner. */
export function useOptionalShell(): ShellCtx | null {
  return useContext(ShellContext);
}

export function useShellState(): ShellState {
  return useShell().state;
}

