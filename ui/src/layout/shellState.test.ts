import { describe, expect, it } from "vitest";
import {
  initialShellState,
  shellReducer,
  type ShellAction,
  type ShellState,
} from "./shellState";

const withRequest = (over: Partial<ShellState> = {}) =>
  initialShellState({ deleteProjectRequest: "P", ...over });
const apply = (s: ShellState, ...actions: ShellAction[]) =>
  actions.reduce(shellReducer, s);

describe("shellReducer: bekleyen proje silme isteği", () => {
  it("Build ekranındayken istek korunur (aynı görünüm/mod yeniden ayarlansa da)", () => {
    const s = withRequest();
    expect(
      apply(s, { type: "setMode", mode: "build" }).deleteProjectRequest,
    ).toBe("P");
    expect(
      apply(s, { type: "setView", view: "workspace" }).deleteProjectRequest,
    ).toBe("P");
  });

  it("başka görünüme geçince düşer", () => {
    for (const view of ["lab", "settings"] as const)
      expect(
        apply(withRequest(), { type: "setView", view }).deleteProjectRequest,
      ).toBeNull();
  });

  it("Ask/Design moduna geçince düşer", () => {
    expect(
      apply(withRequest(), { type: "setMode", mode: "ask" })
        .deleteProjectRequest,
    ).toBeNull();
    expect(
      apply(withRequest(), { type: "setMode", mode: "design" })
        .deleteProjectRequest,
    ).toBeNull();
  });

  it("oturum açınca düşer; Cmd+K sırası (görünüm → mod → istek) isteği korur", () => {
    expect(
      apply(withRequest(), { type: "openSession", mode: "design", id: "d1" })
        .deleteProjectRequest,
    ).toBeNull();
    const s = apply(
      initialShellState({ view: "lab", mode: "design" }),
      { type: "setProject", projectId: "P" },
      { type: "setView", view: "workspace" },
      { type: "setMode", mode: "build" },
      { type: "requestDeleteProject", projectId: "P" },
    );
    expect(s.deleteProjectRequest).toBe("P");
  });

  it("istek yokken diğer durum alanlarını değiştirmez (aynı nesne korunur)", () => {
    const s = initialShellState();
    expect(apply(s, { type: "setView", view: "workspace" })).toEqual(s);
  });
});

import { afterEach, beforeEach, vi } from "vitest";
import {
  LAYOUT_STORAGE_KEY,
  clampSize,
  readLayoutPref,
  writeLayoutPref,
  type EditorTab,
} from "./shellState";

const tab = (id: string, over: Partial<EditorTab> = {}): EditorTab => ({
  id,
  kind: "run",
  title: id,
  ref: { projectId: "P", runId: id },
  ...over,
});

describe("shellReducer: sekmeler", () => {
  it("sekme açar ve etkin yapar; aynı id ikinci kez açılmaz, öne gelir", () => {
    let s = apply(
      initialShellState(),
      { type: "openTab", tab: tab("a") },
      { type: "openTab", tab: tab("b") },
    );
    expect(s.tabs.map((t) => t.id)).toEqual(["a", "b"]);
    expect(s.activeTabId).toBe("b");
    s = apply(s, { type: "openTab", tab: tab("a") });
    expect(s.tabs).toHaveLength(2);
    expect(s.activeTabId).toBe("a");
    s = apply(s, { type: "focusTab", id: "b" });
    expect(s.activeTabId).toBe("b");
    expect(apply(s, { type: "focusTab", id: "yok" })).toBe(s);
  });

  it("ön izleme sekmesi sonraki ön izlemeyle değiştirilir; kalıcı açılınca terfi eder", () => {
    let s = apply(
      initialShellState(),
      { type: "openTab", tab: tab("a") },
      { type: "openTab", tab: tab("p1", { preview: true }) },
      { type: "openTab", tab: tab("p2", { preview: true }) },
    );
    expect(s.tabs.map((t) => t.id)).toEqual(["a", "p2"]);
    expect(s.activeTabId).toBe("p2");
    s = apply(s, { type: "openTab", tab: tab("p2") });
    expect(s.tabs.find((t) => t.id === "p2")?.preview).toBe(false);
    s = apply(s, { type: "openTab", tab: tab("p3", { preview: true }) });
    expect(s.tabs.map((t) => t.id)).toEqual(["a", "p2", "p3"]);
    // kalıcı sekme ön izleme isteğiyle ön izlemeye düşmez
    expect(
      apply(s, { type: "openTab", tab: tab("a", { preview: true }) }).tabs[0]
        ?.preview,
    ).toBe(false);
  });

  it("etkin sekme kapanınca komşusu etkin olur; son sekme kapanınca null", () => {
    let s = apply(
      initialShellState(),
      ...["a", "b", "c"].map(
        (id) => ({ type: "openTab", tab: tab(id) }) as ShellAction,
      ),
    );
    s = apply(s, { type: "focusTab", id: "b" }, { type: "closeTab" });
    expect(s.tabs.map((t) => t.id)).toEqual(["a", "c"]);
    expect(s.activeTabId).toBe("c");
    s = apply(s, { type: "closeTab", id: "a" });
    expect(s.activeTabId).toBe("c");
    s = apply(s, { type: "closeTab", id: "c" });
    expect(s.tabs).toEqual([]);
    expect(s.activeTabId).toBeNull();
    expect(apply(s, { type: "closeTab" })).toBe(s);
  });

  it("setProject: projeye bağlı sekmeler ve etkin koşu kapanır; Lab/Ayarlar kalır", () => {
    let s = apply(
      initialShellState({ activeProjectId: "P", activeRunId: "r1" }),
      { type: "openTab", tab: tab("run:r1") },
      {
        type: "openTab",
        tab: tab("file:Q", {
          kind: "file",
          ref: { projectId: "Q", path: "x" },
        }),
      },
      {
        type: "openTab",
        tab: tab("lab:stats", { kind: "lab", ref: { section: "stats" } }),
      },
      { type: "openTab", tab: tab("legacy", { kind: "project", ref: {} }) },
    );
    s = apply(s, { type: "setProject", projectId: "Q" });
    expect(s.tabs.map((t) => t.id)).toEqual(["file:Q", "lab:stats"]);
    expect(s.activeRunId).toBeNull();
    expect(s.activeTabId).toBe("lab:stats");
    s = apply(s, { type: "setProject", projectId: null });
    expect(s.tabs.map((t) => t.id)).toEqual(["lab:stats"]);
  });

  it("setTabTitle başlığı günceller", () => {
    const s = apply(
      initialShellState(),
      { type: "openTab", tab: tab("a") },
      { type: "setTabTitle", id: "a", title: "Yeni" },
    );
    expect(s.tabs[0]?.title).toBe("Yeni");
  });
});

describe("shellReducer: paneller, alt sekmeler, boyutlar", () => {
  it("panel/ajan aç-kapa ve panelTab/runSubTab", () => {
    const s0 = initialShellState();
    expect(s0.panelOpen).toBe(false);
    expect(s0.agentOpen).toBe(true);
    const s = apply(
      s0,
      { type: "togglePanel" },
      { type: "toggleAgent" },
      { type: "setPanelTab", tab: "problems" },
      { type: "setRunSubTab", tab: "ledger" },
    );
    expect([s.panelOpen, s.agentOpen, s.panelTab, s.runSubTab]).toEqual([
      true,
      false,
      "problems",
      "ledger",
    ]);
    expect(apply(s, { type: "setPanel", open: true })).toBe(s);
    expect(apply(s, { type: "setAgent", open: true }).agentOpen).toBe(true);
  });

  it("boyutlar sınırlanır; sonsuz/NaN varsayılana döner; max yalnız daraltır", () => {
    expect(clampSize("sidebar", 10)).toBe(200);
    expect(clampSize("sidebar", 9999)).toBe(420);
    expect(clampSize("agent", 100)).toBe(320);
    expect(clampSize("agent", 9999)).toBe(640);
    expect(clampSize("panel", 5)).toBe(100);
    expect(clampSize("panel", 5000)).toBe(5000);
    expect(clampSize("panel", 5000, 300)).toBe(300);
    expect(clampSize("panel", 50, 60)).toBe(100);
    expect(clampSize("sidebar", Number.NaN)).toBe(260);
    expect(initialShellState().sizes).toEqual({
      sidebar: 260,
      agent: 420,
      panel: 170,
    });
    const s = apply(initialShellState(), {
      type: "setSize",
      region: "sidebar",
      value: 1000,
    });
    expect(s.sizes.sidebar).toBe(420);
    expect(apply(s, { type: "setSize", region: "sidebar", value: 420 })).toBe(
      s,
    );
  });
});

describe("shellReducer: view ↔ activity uyumluluğu", () => {
  it("setActivity view'u türetir; setView activity'yi tutarlı kılar", () => {
    let s = apply(initialShellState(), {
      type: "setActivity",
      activity: "lab",
    });
    expect([s.view, s.activity]).toEqual(["lab", "lab"]);
    s = apply(s, { type: "setActivity", activity: "runs" });
    expect([s.view, s.activity]).toEqual(["workspace", "runs"]);
    s = apply(s, { type: "setView", view: "settings" });
    expect([s.view, s.activity]).toEqual(["settings", "settings"]);
    s = apply(s, { type: "setView", view: "workspace" });
    expect([s.view, s.activity]).toEqual(["workspace", "explorer"]);
    s = apply(
      s,
      { type: "setActivity", activity: "changes" },
      { type: "setView", view: "workspace" },
    );
    expect(s.activity).toBe("changes");
    s = apply(s, { type: "openSession", mode: "ask", id: null });
    // Oturumlar ajan panelinde: görünüm/etkinlik değişmez, panel açılır.
    expect([s.view, s.activity]).toEqual(["workspace", "changes"]);
    expect([s.mode, s.agentOpen]).toEqual(["ask", true]);
  });

  it("openSession/setMode(ask|design) kapalı ajan panelini açar; setMode(build) açmaz", () => {
    const closed = initialShellState({ agentOpen: false });
    expect(apply(closed, { type: "setMode", mode: "build" }).agentOpen).toBe(false);
    expect(apply(closed, { type: "setMode", mode: "design" }).agentOpen).toBe(true);
    expect(apply(closed, { type: "openSession", mode: "ask", id: "s" }).agentOpen).toBe(true);
  });

  it("setActivity de bekleyen silme isteğini Build dışında düşürür", () => {
    expect(
      apply(withRequest(), { type: "setActivity", activity: "lab" })
        .deleteProjectRequest,
    ).toBeNull();
    expect(
      apply(withRequest(), { type: "setActivity", activity: "runs" })
        .deleteProjectRequest,
    ).toBe("P");
  });
});

describe("shellReducer: etkin olmayan sekmeyi kapatma", () => {
  it("etkin olmayan sekme kapanınca etkin sekme değişmez; olmayan id yok sayılır", () => {
    const s = apply(
      initialShellState(),
      { type: "openTab", tab: tab("a") },
      { type: "openTab", tab: tab("b") },
      { type: "openTab", tab: tab("c") },
      { type: "focusTab", id: "b" },
    );
    const closed = apply(s, { type: "closeTab", id: "a" });
    expect(closed.tabs.map((t) => t.id)).toEqual(["b", "c"]);
    expect(closed.activeTabId).toBe("b");
    expect(apply(s, { type: "closeTab", id: "yok" })).toBe(s);
  });
});

describe("kalıcılık", () => {
  beforeEach(() => localStorage.removeItem(LAYOUT_STORAGE_KEY));
  afterEach(() => vi.restoreAllMocks());

  it("yazar ve okur: yalnız id/kind/ref; ön izleme sekmesi saklanmaz", () => {
    const s = apply(
      initialShellState(),
      { type: "openTab", tab: tab("a") },
      { type: "openTab", tab: tab("p", { preview: true }) },
      { type: "setSize", region: "agent", value: 500 },
      { type: "togglePanel" },
      { type: "toggleAgent" },
      { type: "toggleSidebar" },
    );
    writeLayoutPref(s);
    const raw = JSON.parse(localStorage.getItem(LAYOUT_STORAGE_KEY) ?? "{}");
    expect(raw.tabs).toEqual([
      { id: "a", kind: "run", ref: { projectId: "P", runId: "a" } },
    ]);
    // Etkin sekme ön izlemeydi (saklanmaz): son kalıcı sekmeye düşülür, null olmaz.
    expect(raw.activeTabId).toBe("a");
    const back = initialShellState();
    expect(back.sizes.agent).toBe(500);
    expect([back.panelOpen, back.agentOpen, back.sidebarOpen]).toEqual([
      true,
      false,
      false,
    ]);
    expect(back.tabs.map((t) => t.id)).toEqual(["a"]);
    expect(back.tabs[0]?.title).toBe("a");
  });

  it("bozuk/aralık dışı veri varsayılana ya da sınıra düşer", () => {
    localStorage.setItem(LAYOUT_STORAGE_KEY, "{bozuk");
    expect(readLayoutPref()).toBeNull();
    expect(initialShellState().sizes).toEqual({
      sidebar: 260,
      agent: 420,
      panel: 170,
    });
    localStorage.setItem(
      LAYOUT_STORAGE_KEY,
      JSON.stringify({
        sizes: { sidebar: 5, agent: "x", panel: 1 },
        tabs: [
          { id: "a", kind: "yok", ref: {} },
          { id: "b", kind: "lab", ref: { s: 1 } },
          3,
        ],
        activeTabId: "zz",
      }),
    );
    const s = initialShellState();
    expect(s.sizes).toEqual({ sidebar: 200, agent: 420, panel: 100 });
    expect(s.tabs.map((t) => t.id)).toEqual(["b"]);
    expect(s.activeTabId).toBe("b"); // "zz" yok → son kalıcı sekme
  });

  it("etkin sekme kalıcı listede yoksa son kalıcı sekmeye; hiç sekme yoksa null", () => {
    localStorage.setItem(
      LAYOUT_STORAGE_KEY,
      JSON.stringify({
        tabs: [
          { id: "a", kind: "lab", ref: {} },
          { id: "b", kind: "lab", ref: {} },
        ],
        activeTabId: "kayip",
      }),
    );
    expect(initialShellState().activeTabId).toBe("b");
    localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify({ tabs: [], activeTabId: "kayip" }));
    expect(initialShellState().activeTabId).toBeNull();
    // yalnız ön izleme açıkken yazılan düzen: etkin sekme null
    const onlyPreview = apply(initialShellState(), { type: "openTab", tab: tab("p", { preview: true }) });
    writeLayoutPref(onlyPreview);
    expect(JSON.parse(localStorage.getItem(LAYOUT_STORAGE_KEY) ?? "{}").activeTabId).toBeNull();
  });

  it("localStorage hata fırlatsa da okuma/yazma çökmez", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("kapalı");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("kapalı");
    });
    expect(readLayoutPref()).toBeNull();
    expect(() => writeLayoutPref(initialShellState())).not.toThrow();
    expect(initialShellState().panelOpen).toBe(false);
  });
});

describe("shellReducer: projectRemoved ve hızlı açma", () => {
  const tab = (id: string, kind: "file" | "run" | "project", projectId: string) => ({
    id,
    kind,
    title: id,
    ref: { projectId },
  });
  const base = () =>
    initialShellState({
      activeProjectId: "A",
      activeRunId: "r1",
      deleteProjectRequest: "A",
      tabs: [
        tab("project:A", "project", "A"),
        tab("file:A:x", "file", "A"),
        tab("run:r1", "run", "A"),
        tab("project:B", "project", "B"),
      ],
      activeTabId: "run:r1",
    });

  it("projenin tüm sekmelerini kapatır, etkin proje/koşuyu ve silme isteğini temizler", () => {
    const s = shellReducer(base(), { type: "projectRemoved", projectId: "A" });
    expect(s.tabs.map((t) => t.id)).toEqual(["project:B"]);
    expect(s.activeTabId).toBe("project:B");
    expect(s.activeProjectId).toBeNull();
    expect(s.activeRunId).toBeNull();
    expect(s.deleteProjectRequest).toBeNull();
  });

  it("başka projenin sekmelerine ve etkin projesine dokunmaz", () => {
    const s = shellReducer(base(), { type: "projectRemoved", projectId: "B" });
    expect(s.tabs.map((t) => t.id)).toEqual(["project:A", "file:A:x", "run:r1"]);
    expect(s.activeTabId).toBe("run:r1");
    expect(s.activeProjectId).toBe("A");
    expect(s.activeRunId).toBe("r1");
  });

  it("setQuickOpen açar/kapatır", () => {
    const s = initialShellState();
    expect(s.quickOpenOpen).toBe(false);
    expect(shellReducer(s, { type: "setQuickOpen", open: true }).quickOpenOpen).toBe(true);
  });
});
