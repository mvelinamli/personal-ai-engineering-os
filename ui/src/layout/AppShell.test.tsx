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
      {s.view}|{s.selectedSession ?? "new"}|{s.activeProjectId ?? "-"}|{s.panelOpen ? "panel" : "nopanel"}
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
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    fireEvent.click(within(bar).getByRole("button", { name: "AI Lab" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("lab|new");
    fireEvent.click(within(bar).getByRole("button", { name: "Ayarlar" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("settings|");
    // Lab/Ayarlar açıkken sol panel bölüm listesini gösterir; projeler Gezgin'e dönünce erişilir.
    fireEvent.click(within(bar).getByRole("button", { name: "Gezgin" }));
    fireEvent.click(within(nav).getByRole("button", { name: "demo" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("workspace|new|p1");
    fireEvent.click(within(nav).getByRole("button", { name: "Fikir A" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("workspace|d1|p1");
    fireEvent.click(within(nav).getByRole("button", { name: "+ Yeni sohbet" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("workspace|new|p1");
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
  });

  it("kabuk render edilirken ve görünüm değişirken Danışman analizi (Lab dışı) hiç çağrılmaz", async () => {
    const client = makeClient();
    const spy = vi.spyOn(client, "labAdvisorAnalyze");
    setup(client);
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    fireEvent.click(within(bar).getByRole("button", { name: "AI Lab" }));
    fireEvent.click(within(bar).getByRole("button", { name: "Ayarlar" }));
    await act(async () => {});
    expect(spy).not.toHaveBeenCalled();
  });

  it("üst çubukta eylem yuvası vardır (topBarAction korunur)", () => {
    setup();
    expect(within(screen.getByTestId("topbar-action")).getByRole("button", { name: "Eylem" })).toBeInTheDocument();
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
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("nopanel");
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", ctrlKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|panel");
    unmount();
    localStorage.clear(); // düzen kalıcıdır: ikinci kurulum temiz başlasın
    setup(makeClient(), true);
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", ctrlKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("nopanel");
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|panel");
  });

  it("kısayollar e.code ile çalışır (Latin olmayan düzen), isComposing/repeat yok sayılır", () => {
    setup();
    fireEvent.keyDown(window, { key: "о", code: "KeyJ", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|panel");
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", metaKey: true, isComposing: true });
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", metaKey: true, repeat: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|panel");
  });

  it("yazı alanında Cmd+B/J/L tetiklenmez ve engellenmez; Cmd+K tetiklenir", () => {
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
      fireEvent.keyDown(el, { key: "j", code: "KeyJ", metaKey: true });
      fireEvent.keyDown(el, { key: "l", code: "KeyL", metaKey: true });
      expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
      expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
      expect(screen.getByTestId("probe")).toHaveTextContent("nopanel");
    }
    fireEvent.keyDown(screen.getByLabelText("alan"), { key: "k", code: "KeyK", metaKey: true });
    expect(screen.getByRole("dialog", { name: "Komut paleti" })).toBeInTheDocument();
  });

  it("Cmd+K paleti açar, Esc kapatır ve odak tetikleyiciye döner; açıkken B/J çalışmaz ve arka plan inert", async () => {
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
    fireEvent.keyDown(window, { key: "j", code: "KeyJ", metaKey: true });
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(screen.getByTestId("probe")).toHaveTextContent("nopanel");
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

describe("AppShell · yenileme", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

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
