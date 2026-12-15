// P7a: kaplama düzeltmeleri (⇧⌘E/F/G, genişlikle sıfırlama), durum çubuğunda dal, BuildView'de proje özeti/dosya sekmesi/ajan ipucu,
// dosya sekmesi durum kuralları (ön izleme, satır güncelleme, geri yükleme).
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { ProjectInfo } from "../api/types";
import { ApiContext, type RunView } from "../hooks";
import { BuildView } from "../screens/build/BuildView";
import { CommandRegistry, CommandRegistryContext } from "../commands/registry";
import { AppShell } from "./AppShell";
import { ProjectsContext } from "./projects";
import { LAYOUT_STORAGE_KEY, ShellProvider, initialShellState, shellReducer, useShell, type ShellState } from "./shellState";
import { fileTab, projectTab } from "./tabs";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const PROJECT: ProjectInfo = {
  id: "p1",
  name: "demo",
  path: "/tmp/demo",
  added_at: "2026-12-15T10:00:00Z",
  branch: "main",
  clean: false,
  gates: [{ name: "lint", command: "ruff check .", required: true, timeout_sec: 60 }],
};

function makeClient() {
  const f = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects")) return json([PROJECT]);
    if (u.includes("/tree")) return json({ path: "", entries: [], truncated: false });
    if (u.includes("/file?")) return json({ path: "a.ts", size: 3, binary: false, content: "abc", truncated: false });
    if (u.includes("/api/runs?")) return json([]);
    if (u.includes("/api/sessions?")) return json([]);
    if (u.endsWith("/providers/health")) return json({ server_time: "x", providers: [] });
    return json([]);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
}

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}
function setWidth(w: number) {
  act(() => {
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: w });
    window.dispatchEvent(new Event("resize"));
  });
}
const key = (code: string, init: KeyboardEventInit = {}) =>
  fireEvent.keyDown(window, { code, key: code.replace("Key", "").toLowerCase(), metaKey: true, ...init });

function shell(initial?: Partial<ShellState>) {
  return render(
    <ApiContext.Provider value={makeClient()}>
      <ShellProvider {...(initial ? { initial } : {})}>
        <AppShell isMac>
          <Probe />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}

afterEach(() => setWidth(1440));

describe("kaplama düzeltmeleri", () => {
  it("genişlik 900–1200 aralığından çıkınca açık kaplama sıfırlanır; geri dönünce kendiliğinden açılmaz", () => {
    shell();
    setWidth(1100);
    key("KeyB");
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    setWidth(1400);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    setWidth(1100);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
  });

  it.each([
    ["KeyE", "explorer"],
    ["KeyF", "search"],
    ["KeyG", "changes"],
  ])("kaplama aralığında ⇧⌘ %s kaplamayı açar ve etkinliği seçer", (code, activity) => {
    shell();
    setWidth(1100);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    key(code, { shiftKey: true });
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    expect(st.activity).toBe(activity);
  });

  it("geniş pencerede ⇧⌘E sol paneli açar (kaplama yok)", () => {
    shell({ sidebarOpen: false });
    key("KeyE", { shiftKey: true });
    expect(st.sidebarOpen).toBe(true);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
  });
});

describe("durum çubuğu", () => {
  it("etkin projenin dalı ve temiz/değişiklik durumu görünür", () => {
    render(
      <ApiContext.Provider value={makeClient()}>
        <ShellProvider initial={{ activeProjectId: "p1" }}>
          <AppShell isMac>
            <p>x</p>
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    return waitFor(() => expect(screen.getByTestId("status-branch")).toHaveTextContent("Dal main · değişiklik var"));
  });
});

function build(initial: Partial<ShellState>) {
  const view: RunView = { snapshot: null, events: [], status: "stopped", error: null, refresh: vi.fn() };
  const registry = new CommandRegistry();
  return render(
    <ApiContext.Provider value={makeClient()}>
      <CommandRegistryContext.Provider value={registry}>
        <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
          <ShellProvider initial={{ activeProjectId: "p1", ...initial }}>
            <BuildView view={view} />
            <Probe />
          </ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>,
  );
}

describe("BuildView", () => {
  it("proje sekmesi ProjectInfo'dan dal, kirli durumu ve kapıları gösterir", () => {
    build({ tabs: [projectTab(PROJECT)], activeTabId: "project:p1" });
    expect(screen.getByTestId("project-meta")).toHaveTextContent("Dal: main");
    expect(screen.getByTestId("project-meta")).toHaveTextContent("kaydedilmemiş değişiklik");
    expect(screen.getByText("ruff check .")).toBeInTheDocument();
  });

  it("dosya sekmesi FileView gösterir; koşu seçici başlığı gizlenir", async () => {
    const tab = fileTab("p1", "a.ts");
    build({ tabs: [tab], activeTabId: tab.id });
    expect(await screen.findByTestId("file-view")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("ajan ipucu gerçek görünürlüğe bakar: dar pencerede ajan paneli gizliyken ipucu görünür", () => {
    build({ agentOpen: true, activeRunId: null });
    expect(screen.queryByTestId("open-agent-hint")).toBeNull();
    setWidth(800);
    expect(screen.getByTestId("open-agent-hint")).toBeInTheDocument();
    setWidth(1440);
    expect(screen.queryByTestId("open-agent-hint")).toBeNull();
  });
});

describe("dosya sekmesi durumu", () => {
  it("ön izleme sekmesi sonraki ön izlemeyle değişir; kalıcı açım terfi ettirir", () => {
    let s = initialShellState();
    s = shellReducer(s, { type: "openTab", tab: fileTab("p", "a.ts", { preview: true }) });
    s = shellReducer(s, { type: "openTab", tab: fileTab("p", "b.ts", { preview: true }) });
    expect(s.tabs.map((t) => t.id)).toEqual(["file:p:b.ts"]);
    s = shellReducer(s, { type: "openTab", tab: fileTab("p", "b.ts") });
    expect(s.tabs[0]?.preview).toBe(false);
  });

  it("aynı dosya başka satırla açılınca ref.line güncellenir", () => {
    let s = initialShellState();
    s = shellReducer(s, { type: "openTab", tab: fileTab("p", "a.ts", { preview: true, line: 3 }) });
    s = shellReducer(s, { type: "openTab", tab: fileTab("p", "a.ts", { preview: true, line: 9 }) });
    expect(s.tabs).toHaveLength(1);
    expect(s.tabs[0]?.ref.line).toBe("9");
    s = shellReducer(s, { type: "openTab", tab: fileTab("p", "a.ts", { preview: true }) });
    expect(s.tabs[0]?.ref.line).toBeUndefined();
  });

  it("kalıcı dosya sekmesi geri yüklenince başlık yoldan türetilir", () => {
    localStorage.setItem(
      LAYOUT_STORAGE_KEY,
      JSON.stringify({ tabs: [{ id: "file:p:src/ui/App.tsx", kind: "file", ref: { projectId: "p", path: "src/ui/App.tsx" } }], activeTabId: "file:p:src/ui/App.tsx" }),
    );
    expect(initialShellState().tabs[0]?.title).toBe("App.tsx");
    localStorage.removeItem(LAYOUT_STORAGE_KEY);
  });
});
