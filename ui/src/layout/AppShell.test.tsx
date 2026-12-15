import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { AppShell } from "./AppShell";
import { ShellProvider, SIDEBAR_STORAGE_KEY, shellReducer, initialShellState, useShell, useShellState } from "./shellState";

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

const SESSION = {
  session_id: "d1",
  mode: "design",
  title: "Fikir A",
  project_id: null,
  status: "active",
};

function makeClient(health: unknown = { server_time: "2026-12-15T10:00:00Z", providers: [] }) {
  const fetchFn = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects"))
      return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
    if (u.includes("/api/sessions?")) return json([SESSION]);
    if (u.endsWith("/providers/health")) return json(health);
    return json([]);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
}

function Probe() {
  const s = useShellState();
  return (
    <p data-testid="probe">
      {s.view}|{s.mode}|{s.activeProjectId ?? "-"}|{s.inspectorOpen ? "insp" : "noinsp"}
    </p>
  );
}

function setup(client = makeClient(), isMac = true) {
  return render(
    <ApiContext.Provider value={client}>
      <ShellProvider>
        <AppShell isMac={isMac} topBarAction={<button>Eylem</button>}>
          <Probe />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}

describe("AppShell", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it("Cmd+B kenar çubuğunu gizler ve gösterir; durum localStorage'da tutulur", async () => {
    setup();
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "b", code: "KeyB", metaKey: true });
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    await waitFor(() => expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("0"));
    fireEvent.keyDown(window, { key: "b", code: "KeyB", metaKey: true });
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("1");
  });

  it("kayıtlı tercih kapalıysa kenar çubuğu kapalı açılır", () => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, "0");
    setup();
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
  });

  it("projeler ve taslaklar listelenir; görünüm geçişi ve proje seçimi shell state'i günceller", async () => {
    setup();
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    expect(await within(nav).findByRole("button", { name: "demo" })).toBeInTheDocument();
    expect(await within(nav).findByRole("button", { name: "Fikir A" })).toBeInTheDocument();
    fireEvent.click(within(nav).getByRole("button", { name: "AI Lab" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("lab|build");
    fireEvent.click(within(nav).getByRole("button", { name: "Ayarlar / Sağlık" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("settings|");
    fireEvent.click(within(nav).getByRole("button", { name: "demo" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("workspace|build|p1");
    fireEvent.click(within(nav).getByRole("button", { name: "Fikir A" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("session|design|p1");
    fireEvent.click(within(nav).getByRole("button", { name: "+ Yeni" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("session|design");
  });

  it("kabuk render edilirken ve görünüm değişirken Danışman analizi (Lab dışı) hiç çağrılmaz", async () => {
    const client = makeClient();
    const spy = vi.spyOn(client, "labAdvisorAnalyze");
    setup(client);
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    fireEvent.click(within(nav).getByRole("button", { name: "AI Lab" }));
    fireEvent.click(within(nav).getByRole("button", { name: "Ayarlar / Sağlık" }));
    await act(async () => {});
    expect(spy).not.toHaveBeenCalled();
  });

  it("Cmd+I müfettiş bayrağını değiştirir; üst çubukta eylem yuvası vardır", () => {
    setup();
    expect(within(screen.getByTestId("topbar-action")).getByRole("button", { name: "Eylem" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|insp");
  });

  it("CircuitPill yalnız bir devre OPEN iken görünür", async () => {
    const closed = { provider: "claude", state: "closed" };
    const { unmount } = setup(makeClient({ server_time: "x", providers: [closed] }));
    await act(async () => {});
    expect(screen.queryByRole("button", { name: /Devre açık/ })).toBeNull();
    unmount();

    setup(makeClient({ server_time: "x", providers: [closed, { provider: "codex", state: "open" }] }));
    const pill = await screen.findByRole("button", { name: "Devre açık · codex" });
    fireEvent.click(pill);
    expect(screen.getByTestId("probe")).toHaveTextContent("settings|");
    expect(screen.getAllByRole("button", { name: /Devre açık/ })).toHaveLength(1);
  });

  it("Ctrl yalnız mac dışında, Cmd yalnız mac'te kabul edilir", () => {
    const { unmount } = setup(makeClient(), false);
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("noinsp");
    fireEvent.keyDown(window, { key: "i", code: "KeyI", ctrlKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|insp");
    unmount();
    setup(makeClient(), true);
    fireEvent.keyDown(window, { key: "i", code: "KeyI", ctrlKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("noinsp");
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|insp");
  });

  it("kısayollar e.code ile çalışır (Latin olmayan düzen), isComposing/repeat yok sayılır", () => {
    setup();
    fireEvent.keyDown(window, { key: "и", code: "KeyI", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|insp");
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true, isComposing: true });
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true, repeat: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|insp");
  });

  it("yazı alanında Cmd+B/I tetiklenmez ve engellenmez; Cmd+K tetiklenir", () => {
    render(
      <ApiContext.Provider value={makeClient()}>
        <ShellProvider>
          <AppShell isMac>
            <Probe />
            <input aria-label="alan" />
            <textarea aria-label="metin" />
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    for (const name of ["alan", "metin"]) {
      const el = screen.getByLabelText(name);
      el.focus();
      expect(fireEvent.keyDown(el, { key: "b", code: "KeyB", metaKey: true })).toBe(true); // preventDefault yok
      fireEvent.keyDown(el, { key: "i", code: "KeyI", metaKey: true });
      expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
      expect(screen.getByTestId("probe")).toHaveTextContent("noinsp");
    }
    fireEvent.keyDown(screen.getByLabelText("alan"), { key: "k", code: "KeyK", metaKey: true });
    expect(screen.getByRole("dialog", { name: "Komut paleti" })).toBeInTheDocument();
  });

  it("Cmd+K paleti açar, Esc kapatır ve odak tetikleyiciye döner; açıkken B/I çalışmaz ve arka plan inert", async () => {
    render(
      <ApiContext.Provider value={makeClient()}>
        <ShellProvider>
          <AppShell isMac>
            <Probe />
            <button>tetik</button>
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    const trigger = screen.getByRole("button", { name: "tetik" });
    trigger.focus();
    fireEvent.keyDown(window, { key: "k", code: "KeyK", metaKey: true });
    const input = screen.getByRole("combobox", { name: "Komut ara" });
    expect(input).toHaveFocus();
    expect(trigger.closest("[inert]")).not.toBeNull();
    fireEvent.keyDown(window, { key: "b", code: "KeyB", metaKey: true });
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true });
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(screen.getByTestId("probe")).toHaveTextContent("noinsp");
    // Tab odağı girişte tutar
    fireEvent.keyDown(input, { key: "Tab" });
    expect(input).toHaveFocus();
    // Esc diyalog dışına düşen odakta da kapatır
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();
    expect(trigger.closest("[inert]")).toBeNull();
  });

  it("palette komut çalıştırınca kapanır ve dispatch edilir", async () => {
    setup();
    fireEvent.keyDown(window, { key: "k", code: "KeyK", metaKey: true });
    fireEvent.click(await screen.findByRole("option", { name: /AI Lab/ }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByTestId("probe")).toHaveTextContent("lab|");
  });

  it("localStorage okuma/yazma hata verse de kabuk çalışır", () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("kapalı");
    });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("kapalı");
    });
    try {
      setup();
      expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
      fireEvent.keyDown(window, { key: "b", code: "KeyB", metaKey: true });
      expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    } finally {
      get.mockRestore();
      set.mockRestore();
    }
  });

  it("refreshSidebar kenar çubuğu verisini yeniden yükler", async () => {
    let names = ["demo"];
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.endsWith("/api/projects"))
        return json(names.map((n) => ({ id: n, name: n, path: `/tmp/${n}`, added_at: "2026-12-13T10:00:00Z" })));
      if (u.includes("/api/sessions?")) return json([]);
      return json({ server_time: "x", providers: [] });
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    function Refresher() {
      const { dispatch } = useShell();
      return <button onClick={() => dispatch({ type: "refreshSidebar" })}>yenile</button>;
    }
    render(
      <ApiContext.Provider value={client}>
        <ShellProvider>
          <AppShell>
            <Refresher />
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    expect(await within(nav).findByRole("button", { name: "demo" })).toBeInTheDocument();
    names = ["demo", "yeni"];
    fireEvent.click(screen.getByRole("button", { name: "yenile" }));
    expect(await within(nav).findByRole("button", { name: "yeni" })).toBeInTheDocument();
  });
});

describe("AppShell · çekmece, Esc yığını ve yenileme", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it("Cmd+I çekmeceyi açar/kapar (DOM'da yalnız açıkken var); palet çekmecenin üstünde Esc ile önce kapanır", async () => {
    setup();
    expect(screen.queryByRole("complementary", { name: "Müfettiş çekmecesi" })).toBeNull();
    fireEvent.keyDown(window, { key: "i", code: "KeyI", metaKey: true });
    const drawer = screen.getByRole("complementary", { name: "Müfettiş çekmecesi" });
    fireEvent.keyDown(window, { key: "k", code: "KeyK", metaKey: true });
    expect(await screen.findByRole("dialog", { name: "Komut paleti" })).toBeInTheDocument();
    expect(drawer).toHaveAttribute("inert"); // palet açıkken çekmece de etkisiz
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Komut paleti" })).toBeNull();
    expect(screen.getByRole("complementary", { name: "Müfettiş çekmecesi" })).not.toHaveAttribute("inert");
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("complementary", { name: "Müfettiş çekmecesi" })).toBeNull();
    expect(screen.getByTestId("probe")).toHaveTextContent("noinsp");
  });

  it("palet komutları: müfettiş sekmeleri çekmeceyi ilgili sekmede açar", async () => {
    setup();
    for (const [name, tab] of [
      [/DAG'ı aç/, "DAG"],
      [/Karar Defteri'ni aç/, "Karar Defteri"],
      [/AST Dilimi'ni aç/, "AST Dilimi"],
      [/Diff'i aç/, "Diff"],
    ] as const) {
      fireEvent.keyDown(window, { key: "k", code: "KeyK", metaKey: true });
      fireEvent.click(await screen.findByRole("option", { name }));
      expect(screen.getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
    }
  });

  it("refreshSidebar yenilemede eski liste görünür kalır (stale-while-revalidate, yanıp sönme yok)", async () => {
    let release: (() => void) | null = null;
    let calls = 0;
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.endsWith("/api/projects")) {
        calls++;
        if (calls === 2) await new Promise<void>((r) => (release = r));
        return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      }
      if (u.includes("/api/sessions?")) return json([]);
      return json({ server_time: "x", providers: [] });
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    function Refresher() {
      const { dispatch } = useShell();
      return <button onClick={() => dispatch({ type: "refreshSidebar" })}>yenile</button>;
    }
    render(
      <ApiContext.Provider value={client}>
        <ShellProvider>
          <AppShell>
            <Refresher />
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    expect(await within(nav).findByRole("button", { name: "demo" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "yenile" }));
    await waitFor(() => expect(calls).toBe(2));
    // ikinci istek hâlâ havada: liste silinmedi, "Proje yok." da görünmedi
    expect(within(nav).getByRole("button", { name: "demo" })).toBeInTheDocument();
    expect(within(nav).queryByText("Proje yok.")).toBeNull();
    await act(async () => release?.());
    expect(within(nav).getByRole("button", { name: "demo" })).toBeInTheDocument();
  });
});

describe("shellReducer", () => {
  it("openInspector açar, sekmeyi/hedefi ayarlar (hedef verilmezse korur); proje değişince hedef sıfırlanır", () => {
    let s = initialShellState({ activeProjectId: "p1" });
    expect(s.inspectorOpen).toBe(false);
    expect(s.inspectorTab).toBe("diff");
    s = shellReducer(s, { type: "openInspector", tab: "dag", target: { kind: "run", runId: "r1" } });
    expect(s).toMatchObject({ inspectorOpen: true, inspectorTab: "dag", inspectorTarget: { kind: "run", runId: "r1" } });
    s = shellReducer(s, { type: "openInspector", tab: "ledger" });
    expect(s.inspectorTarget).toEqual({ kind: "run", runId: "r1" });
    s = shellReducer(s, { type: "openInspector", tab: "ledger", target: { kind: "session", sessionId: "s1" } });
    expect(s.inspectorTarget).toEqual({ kind: "session", sessionId: "s1" });
    s = shellReducer(s, { type: "setInspectorTab", tab: "ast" });
    expect(s.inspectorTab).toBe("ast");
    s = shellReducer(s, { type: "setProject", projectId: "p2" });
    expect(s.inspectorTarget).toBeNull();
  });

  it("proje değişince aktif koşu sıfırlanır; aynı proje koşuyu korur; refreshSidebar sayacı artar", () => {
    let s = initialShellState({ activeProjectId: "p1", activeRunId: "r1" });
    s = shellReducer(s, { type: "setProject", projectId: "p1" });
    expect(s.activeRunId).toBe("r1");
    s = shellReducer(s, { type: "setProject", projectId: "p2" });
    expect(s.activeRunId).toBeNull();
    s = shellReducer(s, { type: "setRun", runId: "r9" });
    expect(s.activeRunId).toBe("r9");
    expect(shellReducer(s, { type: "refreshSidebar" }).refreshSeq).toBe(s.refreshSeq + 1);
  });

  it("sidebar'dan ve palette'ten proje değiştirmek koşuyu sıfırlar", async () => {
    function RunProbe() {
      const { state, dispatch } = useShell();
      return (
        <>
          <p data-testid="run">{state.activeRunId ?? "-"}</p>
          <button onClick={() => dispatch({ type: "setRun", runId: "r1" })}>koşu</button>
        </>
      );
    }
    render(
      <ApiContext.Provider value={makeClient()}>
        <ShellProvider>
          <AppShell isMac>
            <RunProbe />
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    fireEvent.click(screen.getByRole("button", { name: "koşu" }));
    expect(screen.getByTestId("run")).toHaveTextContent("r1");
    fireEvent.click(await within(nav).findByRole("button", { name: "demo" }));
    expect(screen.getByTestId("run")).toHaveTextContent("-");
  });
});
