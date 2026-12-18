// P7b: arama paneli (bekletme, eski yanıt koruması, gruplama, vurgu, düğmeler, hatalar, klavye, sekme açma, kaplama kapanışı)
// ve küçük düzeltmeler (FileTree girinti, FileView dil değişiminde yeniden çekmeme, büyük dosyada "daha fazla").
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { ProjectSearch } from "../api/types";
import { ApiContext } from "../hooks";
import { I18nProvider, useLocale } from "../i18n";
import { FileView } from "../screens/files/FileView";
import { expectEnglishUi, useEnglish } from "../test/en";
import { AppShell } from "./AppShell";
import { SearchPanel, splitMatch } from "./SearchPanel";
import { ShellProvider, useShell, type ShellState } from "./shellState";
import { fileTab } from "./tabs";

useEnglish();

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const SEARCH = (over: Partial<ProjectSearch> = {}): ProjectSearch => ({
  query: "foo",
  path: "",
  truncated: false,
  engine: "git",
  matches: [
    { path: "src/a.ts", line: 3, column: 7, text: "const foo = 1;" },
    { path: "src/a.ts", line: 9, column: 1, text: "foo();" },
    { path: "b.md", line: 1, column: 3, text: "a Foo b" },
  ],
  ...over,
});

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

function setup(handler: (url: URL) => Promise<Response> | Response, initial: Partial<ShellState> = { activeProjectId: "p1" }) {
  const urls: URL[] = [];
  const f = vi.fn(async (u: string | URL | Request) => {
    const url = new URL(String(u));
    if (url.pathname.endsWith("/search")) urls.push(url);
    return handler(url);
  });
  const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
  render(
    <ApiContext.Provider value={api}>
      <ShellProvider initial={initial}>
        <SearchPanel />
        <Probe />
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return urls;
}

const input = () => screen.getByLabelText("Search in project");
const type = (v: string) => fireEvent.change(input(), { target: { value: v } });
const tick = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

describe("SearchPanel", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("proje yokken seçim ipucu gösterir ve girdi yok", () => {
    setup(() => json(SEARCH()), {});
    expect(screen.getByText("Select a project to search its files.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Search in project")).toBeNull();
  });

  it("girdiye odaklanır; 300 ms bekletir, tek istek atar; Enter hemen arar", async () => {
    const urls = setup(() => json(SEARCH()));
    expect(input()).toHaveFocus();
    type("f");
    type("fo");
    type("foo");
    await tick(299);
    expect(urls).toHaveLength(0);
    await tick(1);
    expect(urls).toHaveLength(1);
    expect(urls[0]!.searchParams.get("q")).toBe("foo");
    expect(urls[0]!.searchParams.has("regex")).toBe(false);
    type("bar");
    fireEvent.keyDown(input(), { key: "Enter" });
    await tick(0);
    expect(urls).toHaveLength(2);
    await tick(500);
    expect(urls).toHaveLength(2);
  });

  it("boş sorgu istek atmaz ve ipucu gösterir", async () => {
    const urls = setup(() => json(SEARCH()));
    type("   ");
    await tick(400);
    expect(urls).toHaveLength(0);
    expect(screen.getByText("Type to search the project files.")).toBeInTheDocument();
  });

  it("eski yanıt yeni yanıtı ezmez", async () => {
    const pending: Array<(r: Response) => void> = [];
    const urls = setup(() => new Promise<Response>((res) => pending.push(res)));
    type("old");
    await tick(300);
    type("new");
    await tick(300);
    expect(urls).toHaveLength(2);
    await act(async () => pending[1]!(json(SEARCH({ matches: [{ path: "new.ts", line: 1, text: "new" }] }))));
    await act(async () => pending[0]!(json(SEARCH({ matches: [{ path: "old.ts", line: 1, text: "old" }] }))));
    expect(screen.getByText("new.ts (1)")).toBeInTheDocument();
    expect(screen.queryByText("old.ts (1)")).toBeNull();
  });

  it("sonuçlar dosyaya göre gruplanır, sayılar ve özet görünür; grup daraltılır", async () => {
    setup(() => json(SEARCH()));
    type("foo");
    await tick(300);
    expect(screen.getByRole("status")).toHaveTextContent("3 results in 2 files");
    const groups = screen.getAllByTestId("search-group");
    expect(groups).toHaveLength(2);
    expect(within(groups[0]!).getByText("src/a.ts (2)")).toBeInTheDocument();
    expect(within(groups[0]!).getAllByRole("button")).toHaveLength(3);
    fireEvent.click(within(groups[0]!).getByRole("button", { name: /src\/a.ts/ }));
    expect(within(groups[0]!).getAllByRole("button")).toHaveLength(1);
    fireEvent.click(within(groups[0]!).getByRole("button", { name: /src\/a.ts/ }));
    expect(within(groups[0]!).getAllByRole("button")).toHaveLength(3);
  });

  it("eşleşme sütun + sorgu uzunluğuyla vurgulanır (büyük/küçük harf korunur); düzenli ifadede vurgu yok", async () => {
    setup(() => json(SEARCH()));
    type("foo");
    await tick(300);
    const marks = [...document.querySelectorAll("mark")].map((m) => m.textContent);
    expect(marks).toEqual(["foo", "foo", "Foo"]);
    fireEvent.click(screen.getByRole("button", { name: "Use regular expression" }));
    await tick(300);
    expect(document.querySelectorAll("mark")).toHaveLength(0);
  });

  it("splitMatch: sınır ve uyuşmazlık durumları", () => {
    expect(splitMatch("abc", 2, "b", false, true)).toEqual({ before: "a", hit: "b", after: "c" });
    expect(splitMatch("abc", 2, "x", false, true)).toBeNull();
    expect(splitMatch("abc", 3, "cd", false, false)).toBeNull();
    expect(splitMatch("abc", null, "b", false, false)).toBeNull();
    expect(splitMatch("abc", 2, "b", true, false)).toBeNull();
  });

  it("büyük/küçük harf ve regex düğmeleri aria-pressed taşır ve isteğe yansır; klasör kapsamı gönderilir", async () => {
    const urls = setup(() => json(SEARCH()));
    const cs = screen.getByRole("button", { name: "Match case" });
    const rx = screen.getByRole("button", { name: "Use regular expression" });
    expect(cs).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(cs);
    fireEvent.click(rx);
    expect(cs).toHaveAttribute("aria-pressed", "true");
    expect(rx).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByLabelText("Limit to folder or file"), { target: { value: "src" } });
    type("fo.");
    await tick(300);
    const p = urls[urls.length - 1]!.searchParams;
    expect([p.get("q"), p.get("regex"), p.get("case"), p.get("path")]).toEqual(["fo.", "true", "true", "src"]);
  });

  it("kesik sonuç, walk motoru ve boş sonuç bildirimleri", async () => {
    setup(() => json(SEARCH({ truncated: true, engine: "walk" })));
    type("foo");
    await tick(300);
    expect(screen.getByText(/result list was cut/)).toBeInTheDocument();
    expect(screen.getByText(/not a Git repository/)).toBeInTheDocument();
  });

  it("sonuç yoksa 'No results.' gösterir", async () => {
    setup(() => json(SEARCH({ matches: [] })));
    type("zzz");
    await tick(300);
    expect(screen.getByRole("status")).toHaveTextContent("No results.");
  });

  it.each([
    ["regex_unsupported", 400, "Regular expressions are not supported"],
    ["path_hidden", 403, "hidden and cannot be searched"],
    ["invalid_query", 400, "query is not valid"],
    ["invalid_path", 400, "path is not valid"],
    ["symlink_rejected", 400, "Symbolic links"],
    ["not_found", 404, "folder was not found"],
  ])("hata kodu %s çevrilmiş iletiye eşlenir", async (code, status, text) => {
    setup(() => json({ code, message: "raw" }, status));
    type("x");
    await tick(300);
    expect(screen.getByRole("alert")).toHaveTextContent(text);
    expect(screen.getByRole("alert")).not.toHaveTextContent("raw");
  });

  it("bilinmeyen hata genel iletiyle gösterilir", async () => {
    setup(() => json({ code: "boom", message: "kaput" }, 500));
    type("x");
    await tick(300);
    expect(screen.getByRole("alert")).toHaveTextContent("Search failed:");
  });

  it("tek tık ön izleme sekmesini satırla açar; çift tık kalıcı yapar", async () => {
    setup(() => json(SEARCH()));
    type("foo");
    await tick(300);
    const row = screen.getByRole("button", { name: "Line 9: foo();" });
    fireEvent.click(row);
    expect(st.tabs).toHaveLength(1);
    expect(st.tabs[0]).toMatchObject({ kind: "file", preview: true, ref: { projectId: "p1", path: "src/a.ts", line: "9" } });
    fireEvent.doubleClick(row);
    expect(st.tabs[0]!.preview).toBe(false);
  });

  it("klavye: ↓ girdiden sonuçlara, ok tuşları gezinir, Enter kalıcı açar, ↑ girdiye döner", async () => {
    setup(() => json(SEARCH()));
    type("foo");
    await tick(300);
    fireEvent.keyDown(input(), { key: "ArrowDown" });
    const header = screen.getByRole("button", { name: /src\/a.ts/ });
    expect(header).toHaveFocus();
    fireEvent.keyDown(header, { key: "ArrowDown" });
    const first = screen.getByRole("button", { name: "Line 3: const foo = 1;" });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    const second = screen.getByRole("button", { name: "Line 9: foo();" });
    expect(second).toHaveFocus();
    fireEvent.keyDown(second, { key: "Enter" });
    expect(st.tabs[0]).toMatchObject({ preview: false, ref: { line: "9" } });
    fireEvent.keyDown(second, { key: "ArrowUp" });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: "ArrowUp" });
    fireEvent.keyDown(header, { key: "ArrowUp" });
    expect(input()).toHaveFocus();
  });

  it("görünen metin İngilizce ve ham anahtar sızmaz", async () => {
    setup(() => json(SEARCH()));
    type("foo");
    await tick(300);
    expectEnglishUi();
  });
});

describe("SearchPanel proje değişimi", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());
  function Switch() {
    const { dispatch } = useShell();
    return <button onClick={() => dispatch({ type: "setProject", projectId: "p2" })}>switch</button>;
  }
  function mountSwitch(initial: Partial<ShellState>) {
    const f = vi.fn(async () => json(SEARCH()));
    const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
    render(
      <ApiContext.Provider value={api}>
        <ShellProvider initial={initial}>
          <SearchPanel />
          <Switch />
          <Probe />
        </ShellProvider>
      </ApiContext.Provider>,
    );
  }

  it("proje değişince sonuçlar ve bekleyen arama sıfırlanır", async () => {
    mountSwitch({ activeProjectId: "p1" });
    type("foo");
    await tick(300);
    expect(screen.getAllByTestId("search-group").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText("switch"));
    expect(screen.queryAllByTestId("search-group")).toHaveLength(0);
    expect(screen.getByRole("status")).toHaveTextContent("Type to search");
  });

  it("proje sonradan gelince girdi odak alır", () => {
    mountSwitch({});
    expect(screen.queryByLabelText("Search in project")).toBeNull();
    fireEvent.click(screen.getByText("switch"));
    expect(input()).toHaveFocus();
  });
});

describe("kaplama kapanışı", () => {
  beforeEach(() => {
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 1000 });
  });
  afterEach(() => {
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 1440 });
  });

  function overlayShell(activity: "search" | "explorer" | "runs" | "changes") {
    localStorage.setItem("aios.shell.expandedProjects", JSON.stringify(["p1"])); // dosya ağacı proje altında
    const f = vi.fn(async (u: string | URL | Request) => {
      const url = String(u);
      if (url.includes("/search")) return json(SEARCH());
      if (url.includes("/diff"))
        return json({ diff: "", files: [{ path: "src/a.ts", added: 1, deleted: 1 }], truncated: false });
      if (url.endsWith("/snapshot"))
        return json({
          run_id: "A",
          state: "AWAITING_MERGE_APPROVAL",
          request: "r",
          base_commit: "abc",
          tasks: [{ task_id: "T1", state: "APPROVED", attempt: 1, fingerprints: [], telemetry_event_ids: [] }],
          last_seq_id: 1,
          created_at: "2026-12-13T10:00:00Z",
          updated_at: "2026-12-13T10:00:00Z",
        });
      if (url.includes("/api/runs?"))
        return json([
          { run_id: "A", project_id: "p1", state: "COMPLETED", request: "ilk istek", task_count: 1, created_at: "2026-12-13T10:00:00Z", updated_at: "2026-12-13T10:00:00Z" },
        ]);
      if (url.endsWith("/api/projects"))
        return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      if (url.includes("/tree"))
        return json({ path: "", entries: [{ name: "a.ts", path: "a.ts", kind: "file" }], truncated: false });
      return json([]);
    });
    const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
    render(
      <ApiContext.Provider value={api}>
        <ShellProvider initial={{ activeProjectId: "p1", activeRunId: "A", activity }}>
          <AppShell isMac>
            <Probe />
          </AppShell>
        </ShellProvider>
      </ApiContext.Provider>,
    );
    act(() => void window.dispatchEvent(new Event("resize")));
    const code = { search: "KeyF", explorer: "KeyE", changes: "KeyG", runs: "KeyE" }[activity];
    fireEvent.keyDown(window, { code, key: "f", metaKey: true, shiftKey: true });
  }

  it("arama sonucuna tıklamak kaplamayı kapatır ve sekmeyi açar", async () => {
    overlayShell("search");
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    fireEvent.change(input(), { target: { value: "foo" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    fireEvent.click(await screen.findByRole("button", { name: "Line 3: const foo = 1;" }));
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    expect(st.tabs[0]).toMatchObject({ kind: "file", ref: { line: "3" } });
  });

  it("arama sonucunda Enter kaplamayı kapatır", async () => {
    overlayShell("search");
    fireEvent.change(input(), { target: { value: "foo" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    fireEvent.keyDown(await screen.findByRole("button", { name: "Line 3: const foo = 1;" }), { key: "Enter" });
    await waitFor(() => expect(screen.queryByTestId("sidebar-overlay")).toBeNull());
  });

  it("dosya ağacı satırına tıklamak (div) kaplamayı kapatır; klasör kapatmaz", async () => {
    overlayShell("explorer");
    fireEvent.click(await screen.findByText("a.ts"));
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    expect(st.tabs[0]).toMatchObject({ kind: "file", ref: { path: "a.ts" } });
  });

  it("dosya ağacında Enter kaplamayı kapatır", async () => {
    overlayShell("explorer");
    const item = await screen.findByRole("treeitem");
    item.focus();
    fireEvent.keyDown(item, { key: "Enter" });
    await waitFor(() => expect(screen.queryByTestId("sidebar-overlay")).toBeNull());
  });

  it("düğmede Boşluk: keydown/keyup kaplamayı sökmez, tıklama eylemi yapar ve kapatır", async () => {
    overlayShell("runs");
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Runs" })));
    const btn = await screen.findByRole("button", { name: /ilk istek/ });
    fireEvent.keyDown(btn, { key: " ", code: "Space" });
    await act(async () => void (await new Promise((r) => setTimeout(r, 10))));
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    expect(btn.isConnected).toBe(true);
    fireEvent.keyUp(btn, { key: " ", code: "Space" });
    fireEvent.click(btn);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    expect(st.activeRunId).toBe("A");
  });

  it("düğmede Enter: keydown sonrası düğme yerinde kalır, tıklama kaplamayı kapatır", async () => {
    overlayShell("runs");
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Runs" })));
    const btn = await screen.findByRole("button", { name: /ilk istek/ });
    fireEvent.keyDown(btn, { key: "Enter", code: "Enter" });
    await act(async () => void (await new Promise((r) => setTimeout(r, 10))));
    expect(btn.isConnected).toBe(true);
    fireEvent.click(btn);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
  });

  it("arama anahtarları ve grup başlığı kaplamayı kapatmaz", async () => {
    overlayShell("search");
    fireEvent.change(input(), { target: { value: "foo" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Match case" }));
    fireEvent.click(screen.getByRole("button", { name: "Use regular expression" }));
    const header = await screen.findByRole("button", { name: /src\/a\.ts/ });
    fireEvent.click(header);
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
  });

  it("koşu öğesi kaplamayı kapatır", async () => {
    overlayShell("runs");
    // "runs" etkinliği ⇧⌘E ile seçilemez; etkinliği doğrudan seç.
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Runs" })));
    fireEvent.click(await screen.findByRole("button", { name: /ilk istek/ }));
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
  });

  it("değişiklikler öğesi kaplamayı kapatır", async () => {
    overlayShell("changes");
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /src\/a\.ts/ }));
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
  });

  it("⇧⌘F ile açılınca arama girdisi odak alır", async () => {
    vi.useFakeTimers();
    try {
      overlayShell("search");
      await act(async () => void (await vi.advanceTimersByTimeAsync(10)));
      expect(input()).toHaveFocus();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("FileView küçük düzeltmeleri", () => {
  function LocaleBtn() {
    const { setLocale } = useLocale();
    return <button onClick={() => setLocale("tr")}>tr</button>;
  }
  function mount(content: string) {
    const tab = fileTab("p1", "a.txt");
    const urls: string[] = [];
    const f = vi.fn(async (u: string | URL | Request) => {
      urls.push(String(u));
      return json({ path: "a.txt", size: content.length, binary: false, content, truncated: false });
    });
    const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
    render(
      <I18nProvider>
        <ApiContext.Provider value={api}>
          <ShellProvider initial={{ tabs: [tab], activeTabId: tab.id }}>
            <LocaleBtn />
            <FileView tab={tab} />
          </ShellProvider>
        </ApiContext.Provider>
      </I18nProvider>,
    );
    return urls;
  }

  it("dil değişince dosya yeniden çekilmez", async () => {
    const urls = mount("x\ny");
    await screen.findByTestId("file-view");
    await waitFor(() => expect(document.querySelectorAll("[data-line]")).toHaveLength(2));
    fireEvent.click(screen.getByText("tr"));
    await waitFor(() => expect(screen.getByText("Salt okunur")).toBeInTheDocument());
    expect(urls).toHaveLength(1);
  });

  it("hata iletisi dil değişince yeniden çekmeden güncellenir", async () => {
    const tab = fileTab("p1", "gone.txt");
    const f = vi.fn(async () => json({ code: "not_found", message: "x" }, 404));
    const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
    render(
      <I18nProvider>
        <ApiContext.Provider value={api}>
          <ShellProvider initial={{ tabs: [tab], activeTabId: tab.id }}>
            <LocaleBtn />
            <FileView tab={tab} />
          </ShellProvider>
        </ApiContext.Provider>
      </I18nProvider>,
    );
    expect(await screen.findByText(/was not found/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("tr"));
    expect(await screen.findByText(/Dosya bulunamadı/)).toBeInTheDocument();
    expect(f).toHaveBeenCalledTimes(1);
  });

  it("çok büyük dosyada ilk çizim sınırlıdır; 'daha fazla' devamını gösterir", async () => {
    mount(Array.from({ length: 5000 }, (_, i) => `l${i + 1}`).join("\n"));
    await waitFor(() => expect(document.querySelectorAll("[data-line]").length).toBe(2000));
    fireEvent.click(screen.getByRole("button", { name: "Show more lines (3000 left)" }));
    expect(document.querySelectorAll("[data-line]").length).toBe(4000);
    fireEvent.click(screen.getByRole("button", { name: "Show more lines (1000 left)" }));
    expect(document.querySelectorAll("[data-line]").length).toBe(5000);
    expect(screen.queryByRole("button", { name: /Show more/ })).toBeNull();
  });
});
