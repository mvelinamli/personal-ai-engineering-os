// Kabuk durumu (Faz 8 B1): aktif görünüm, aktif proje, mod, kenar çubuğu, müfettiş çekmecesi,
// komut paleti. Router yok; sonraki paketler bu bağlama (`useShell`) bağlanır.
import { createContext, createElement, useContext, useEffect, useMemo, useReducer, type ReactNode } from "react";

/** `audit` geçiş dönemine aittir (eski Denetim/Diff ekranı); sonraki paketlerde kalkar. */
export type ShellView = "workspace" | "session" | "lab" | "settings" | "audit";
export type ShellMode = "ask" | "design" | "build";

export interface ShellState {
  view: ShellView;
  activeProjectId: string | null;
  mode: ShellMode;
  sidebarOpen: boolean;
  inspectorOpen: boolean;
  paletteOpen: boolean;
  /** Mod başına seçili ASK/DESIGN oturumu (mod değişince kaybolmaz). */
  selectedSession: { ask: string | null; design: string | null };
  /** Aktif BUILD koşusu; proje değişince sıfırlanır. */
  activeRunId: string | null;
  /** Kenar çubuğu verisi (projeler/taslaklar) yeniden yüklensin diye artan sayaç. */
  refreshSeq: number;
}

export type ShellAction =
  | { type: "setView"; view: ShellView }
  | { type: "setProject"; projectId: string | null }
  | { type: "setRun"; runId: string | null }
  /** Kenar çubuğu proje/taslak listelerini yeniden yükletir. */
  | { type: "refreshSidebar" }
  | { type: "setMode"; mode: ShellMode }
  | { type: "selectSession"; mode: "ask" | "design"; id: string | null }
  /** Oturumu aç: görünüm `session`, mod oturumun modu, seçim ayarlanır. */
  | { type: "openSession"; mode: "ask" | "design"; id: string | null }
  | { type: "toggleSidebar" }
  | { type: "setSidebar"; open: boolean }
  | { type: "toggleInspector" }
  | { type: "setInspector"; open: boolean }
  | { type: "setPalette"; open: boolean };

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
    paletteOpen: false,
    selectedSession: { ask: null, design: null },
    activeRunId: null,
    refreshSeq: 0,
    ...overrides,
  };
}

export function shellReducer(s: ShellState, a: ShellAction): ShellState {
  switch (a.type) {
    case "setView":
      return { ...s, view: a.view };
    case "setProject":
      return a.projectId === s.activeProjectId
        ? s
        : { ...s, activeProjectId: a.projectId, activeRunId: null };
    case "setRun":
      return { ...s, activeRunId: a.runId };
    case "refreshSidebar":
      return { ...s, refreshSeq: s.refreshSeq + 1 };
    case "setMode":
      return { ...s, mode: a.mode, view: s.view === "session" ? "workspace" : s.view };
    case "selectSession":
      return { ...s, selectedSession: { ...s.selectedSession, [a.mode]: a.id } };
    case "openSession":
      return { ...s, view: "session", mode: a.mode, selectedSession: { ...s.selectedSession, [a.mode]: a.id } };
    case "toggleSidebar":
      return { ...s, sidebarOpen: !s.sidebarOpen };
    case "setSidebar":
      return { ...s, sidebarOpen: a.open };
    case "toggleInspector":
      return { ...s, inspectorOpen: !s.inspectorOpen };
    case "setInspector":
      return { ...s, inspectorOpen: a.open };
    case "setPalette":
      return { ...s, paletteOpen: a.open };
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

export function useShellState(): ShellState {
  return useShell().state;
}

export function useShellDispatch(): (a: ShellAction) => void {
  return useShell().dispatch;
}
