// Kabuk durumu (Faz 8 B1): aktif görünüm, aktif proje, mod, kenar çubuğu, müfettiş çekmecesi,
// komut paleti. Router yok; sonraki paketler bu bağlama (`useShell`) bağlanır.
import type { MessageKey } from "../i18n";
import { createContext, createElement, useContext, useEffect, useMemo, useReducer, type ReactNode } from "react";

export type ShellView = "workspace" | "session" | "lab" | "settings";
export type ShellMode = "ask" | "design" | "build";

/** Müfettiş çekmecesi sekmeleri (Faz 8 C1). */
export type InspectorTab = "diff" | "dag" | "ledger" | "ast";
export const INSPECTOR_TABS: readonly { id: InspectorTab; labelKey: MessageKey }[] = [
  { id: "diff", labelKey: "shell.inspector.diff" },
  { id: "dag", labelKey: "shell.inspector.dag" },
  { id: "ledger", labelKey: "shell.inspector.ledger" },
  { id: "ast", labelKey: "shell.inspector.ast" },
];

/** Çekmecenin neye baktığı. `null`: aktif koşu/oturum (kabuk durumundan). */
export type InspectorTarget = { kind: "run"; runId: string } | { kind: "session"; sessionId: string };

export interface ShellState {
  view: ShellView;
  activeProjectId: string | null;
  mode: ShellMode;
  sidebarOpen: boolean;
  inspectorOpen: boolean;
  inspectorTab: InspectorTab;
  inspectorTarget: InspectorTarget | null;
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
  /** Artan sayaç: Ayarlar görünümü her artışta sistem teşhisini yeniden çalıştırır (Cmd+K komutu). */
  doctorSeq: number;
}

export type ShellAction =
  | { type: "setView"; view: ShellView }
  | { type: "setProject"; projectId: string | null }
  | { type: "setRun"; runId: string | null }
  /** Kenar çubuğu proje/taslak listelerini yeniden yükletir. */
  | { type: "refreshSidebar" }
  | { type: "requestDeleteProject"; projectId: string | null }
  | { type: "setMode"; mode: ShellMode }
  | { type: "selectSession"; mode: "ask" | "design"; id: string | null }
  /** Oturumu aç: görünüm `session`, mod oturumun modu, seçim ayarlanır. */
  | { type: "openSession"; mode: "ask" | "design"; id: string | null }
  | { type: "toggleSidebar" }
  | { type: "setSidebar"; open: boolean }
  | { type: "toggleInspector" }
  | { type: "setInspector"; open: boolean }
  /** Çekmeceyi verilen sekmede açar (hedef verilmezse önceki hedef/aktif bağlam kalır). */
  | { type: "openInspector"; tab: InspectorTab; target?: InspectorTarget | null }
  | { type: "setInspectorTab"; tab: InspectorTab }
  | { type: "setPalette"; open: boolean }
  /** Lab'daki son analizin bekleyen öneri durumu (uygulanan öneriler sayılmaz). */
  | { type: "setNewProject"; open: boolean }
  /** Ayarlar / Sistem Sağlığı'nı açar ve teşhisi çalıştırır. */
  | { type: "requestDoctor" }
  | { type: "setAdvisorPending"; value: { count: number; reportId: string } | null };

export const SIDEBAR_STORAGE_KEY = "aios.shell.sidebarOpen";

export function readSidebarPref(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_STORAGE_KEY) !== "0";
  } catch {
    return true;
  }
}

export function initialShellState(overrides: Partial<ShellState> = {}): ShellState {
  return {
    view: "workspace",
    activeProjectId: null,
    mode: "build",
    sidebarOpen: readSidebarPref(),
    inspectorOpen: false,
    inspectorTab: "diff",
    inspectorTarget: null,
    paletteOpen: false,
    selectedSession: { ask: null, design: null },
    activeRunId: null,
    deleteProjectRequest: null,
    refreshSeq: 0,
    advisorPending: null,
    newProjectOpen: false,
    doctorSeq: 0,
    ...overrides,
  };
}

/** Build ekranından çıkılınca (başka görünüm ya da Ask/Design) bekleyen "Projeyi sil" isteği düşer:
 *  aksi halde Build'e dönüşte onay kutusu kullanıcı istemeden yeniden açılırdı. */
function leaveBuildGuard(s: ShellState): ShellState {
  const inBuild = s.view === "workspace" && s.mode === "build";
  return inBuild || s.deleteProjectRequest === null ? s : { ...s, deleteProjectRequest: null };
}

export function shellReducer(s: ShellState, a: ShellAction): ShellState {
  switch (a.type) {
    case "setView":
      return leaveBuildGuard({ ...s, view: a.view });
    case "setProject":
      return a.projectId === s.activeProjectId
        ? s
        : { ...s, activeProjectId: a.projectId, activeRunId: null, inspectorTarget: null, deleteProjectRequest: null };
    case "setRun":
      return { ...s, activeRunId: a.runId };
    case "requestDeleteProject":
      return { ...s, deleteProjectRequest: a.projectId };
    case "refreshSidebar":
      return { ...s, refreshSeq: s.refreshSeq + 1 };
    case "setMode":
      return leaveBuildGuard({ ...s, mode: a.mode, view: s.view === "session" ? "workspace" : s.view });
    case "selectSession":
      return { ...s, selectedSession: { ...s.selectedSession, [a.mode]: a.id } };
    case "openSession":
      return leaveBuildGuard({ ...s, view: "session", mode: a.mode, selectedSession: { ...s.selectedSession, [a.mode]: a.id } });
    case "toggleSidebar":
      return { ...s, sidebarOpen: !s.sidebarOpen };
    case "setSidebar":
      return { ...s, sidebarOpen: a.open };
    case "toggleInspector":
      return { ...s, inspectorOpen: !s.inspectorOpen };
    case "setInspector":
      return { ...s, inspectorOpen: a.open };
    case "openInspector":
      return {
        ...s,
        inspectorOpen: true,
        inspectorTab: a.tab,
        inspectorTarget: a.target === undefined ? s.inspectorTarget : a.target,
      };
    case "setInspectorTab":
      return { ...s, inspectorTab: a.tab };
    case "setPalette":
      return { ...s, paletteOpen: a.open };
    case "setNewProject":
      return { ...s, newProjectOpen: a.open };
    case "requestDoctor":
      return leaveBuildGuard({ ...s, view: "settings", doctorSeq: s.doctorSeq + 1 });
    case "setAdvisorPending": {
      const p = s.advisorPending;
      if (p === a.value || (p && a.value && p.count === a.value.count && p.reportId === a.value.reportId)) return s;
      return { ...s, advisorPending: a.value };
    }
  }
}

interface ShellCtx {
  state: ShellState;
  dispatch: (a: ShellAction) => void;
}

const ShellContext = createContext<ShellCtx | null>(null);

export function ShellProvider({ children, initial }: { children: ReactNode; initial?: Partial<ShellState> }) {
  const [state, dispatch] = useReducer(shellReducer, initial, initialShellState);
  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_STORAGE_KEY, state.sidebarOpen ? "1" : "0");
    } catch {
      /* depolama kapalı: yalnız oturum boyunca */
    }
  }, [state.sidebarOpen]);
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

export function useShellDispatch(): (a: ShellAction) => void {
  return useShell().dispatch;
}
