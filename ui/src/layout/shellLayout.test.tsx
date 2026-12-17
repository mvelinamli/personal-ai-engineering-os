// IDE düzeni kabuk iskeleti (ADR-010, Aşama 2): bölgeler, açma/kapama, kırılımlar, boyutlandırma,
// kısayollar (⇧⌘ dahil, ⌘W yok), F6 odak döngüsü, sekmeler ve etkinlik çubuğu.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { AppShell } from "./AppShell";
import { SIZE_LIMITS, ShellProvider, useShell, type ShellAction, type ShellState } from "./shellState";
import { projectTab, runTab } from "./tabs";

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

function makeClient() {
  const fetchFn = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects"))
      return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
    if (u.includes("/api/runs?"))
      return json([
        { run_id: "r1", project_id: "p1", state: "COMPLETED", request: "ilk istek", task_count: 0, created_at: "2026-12-13T10:00:00Z" },
      ]);
    if (u.includes("/api/sessions?")) return json([]);
    if (u.endsWith("/providers/health")) return json({ server_time: "x", providers: [] });
    return json([]);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
}

let st: ShellState;
let send: (a: ShellAction) => void = () => {};
function Probe() {
  const { state, dispatch } = useShell();
  st = state;
  send = dispatch;
  return <p data-testid="probe">{`${state.view}|${state.activity}|${state.activeProjectId ?? "-"}|${state.activeRunId ?? "-"}`}</p>;
}

function setup(initial?: Partial<ShellState>, isMac = true) {
  return render(
    <ApiContext.Provider value={makeClient()}>
      <ShellProvider {...(initial ? { initial } : {})}>
        <AppShell isMac={isMac} agent={<p>ajan içeriği</p>}>
          <Probe />
          <input aria-label="alan" />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}

function setWidth(w: number) {
  act(() => {
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: w });
    window.dispatchEvent(new Event("resize"));
  });
}

const key = (code: string, init: KeyboardEventInit = {}) =>
  fireEvent.keyDown(window, { code, key: code.replace("Key", "").toLowerCase(), metaKey: true, ...init });

const root = () => screen.getByRole("banner").parentElement as HTMLElement;

describe("kabuk bölgeleri", () => {
  it("beş bölge ve çubuklar çizilir; alt panel varsayılan olarak kapalı", () => {
    setup();
    expect(screen.getByRole("banner", { name: "Başlık çubuğu" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Etkinlik çubuğu" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(screen.getByRole("tablist", { name: "Açık sekmeler" })).toBeInTheDocument();
    expect(within(screen.getByRole("main", { name: "Çalışma alanı" })).getByTestId("probe")).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toHaveTextContent("ajan içeriği");
    expect(screen.getByRole("contentinfo", { name: "Durum çubuğu" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Alt panel" })).toBeNull();
    expect(screen.getByTestId("topbar-action")).toBeInTheDocument();
  });

  it("varsayılan boyutlar CSS değişkeni olarak CSSOM ile uygulanır (JSX style= yok)", () => {
    setup();
    expect(root().style.getPropertyValue("--sidebar-w")).toBe("260px");
    expect(root().style.getPropertyValue("--agent-w")).toBe("420px");
    expect(root().style.getPropertyValue("--panel-h")).toBe("170px");
    for (const el of Array.from(document.body.querySelectorAll("[style]")))
      expect(el).toBe(root()); // yalnız kök, CSSOM değişkenleriyle
  });

  it("⌘B/⌘J/⌘L sol paneli, alt paneli ve ajan panelini açıp kapatır", () => {
    setup();
    key("KeyB");
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    key("KeyB");
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    key("KeyJ");
    expect(screen.getByRole("region", { name: "Alt panel" })).toBeInTheDocument();
    key("KeyJ");
    expect(screen.queryByRole("region", { name: "Alt panel" })).toBeNull();
    key("KeyL");
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull();
    key("KeyL");
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
  });

  it("başlık çubuğu düğmeleri aynı bölgeleri değiştirir (aria-pressed)", () => {
    setup();
    const panel = screen.getByRole("button", { name: "Alt paneli aç/kapat" });
    expect(panel).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(panel);
    expect(panel).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("region", { name: "Alt panel" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ajan panelini aç/kapat" }));
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Sol paneli aç/kapat" }));
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Ara ya da komut çalıştır/ }));
    expect(screen.getByRole("dialog", { name: "Komut paleti" })).toBeInTheDocument();
  });

  it("alt panel sekmeleri durumu değiştirir ve boş durum gösterir", () => {
    setup({ panelOpen: true });
    const panel = screen.getByRole("region", { name: "Alt panel" });
    fireEvent.click(within(panel).getByRole("tab", { name: "Sorunlar" }));
    expect(st.panelTab).toBe("problems");
    expect(within(panel).getByRole("tab", { name: "Sorunlar" })).toHaveAttribute("aria-selected", "true");
    expect(panel).toHaveTextContent("Etkin koşu yok. Sorunlar bir koşu seçilince görünür.");
  });
});

describe("dar pencere kırılımları", () => {
  afterEach(() => setWidth(1440));

  it("< 1200px sol panel gizlenir (etkinlik çubuğu kalır); geniş pencerede geri gelir", () => {
    setup();
    setWidth(1100);
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    expect(screen.getByRole("navigation", { name: "Etkinlik çubuğu" })).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
    expect(screen.getByTestId("center-region")).not.toHaveClass("hidden");
    setWidth(1200);
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
  });

  it("900–1200px: Cmd+B sol paneli kaplama olarak açar/kapatır; aria-pressed gerçek görünürlüğü yansıtır", () => {
    setup();
    setWidth(1100);
    const toggle = screen.getByRole("button", { name: "Sol paneli aç/kapat" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    key("KeyB");
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(toggle);
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(within(screen.getByRole("navigation", { name: "Etkinlik çubuğu" })).getByRole("button", { name: "Koşular" }));
    expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("sidebar-overlay"), { key: "Escape" });
    expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
  });

  describe("sol panel kaplaması (dar pencere)", () => {
    const actBar = () => screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    const openViaActivity = () => {
      const b = within(actBar()).getByRole("button", { name: "Koşular" });
      b.focus();
      fireEvent.click(b);
      return b;
    };
    beforeEach(() => {
      setup();
      setWidth(1100);
    });

    it("Esc belge genelinde kapatır (odak başka yerdeyken de)", () => {
      key("KeyB");
      expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
      screen.getByLabelText("alan").focus();
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    });

    it("dış tıklama kapatır; içeri, etkinlik çubuğu ve başlık düğmesi çift geçiş yapmaz", () => {
      key("KeyB");
      fireEvent.pointerDown(screen.getByTestId("sidebar-overlay"));
      expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
      const toggle = screen.getByRole("button", { name: "Sol paneli aç/kapat" });
      fireEvent.pointerDown(toggle);
      fireEvent.click(toggle);
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull(); // tek geçiş: kapandı
      key("KeyB");
      fireEvent.pointerDown(screen.getByLabelText("alan"));
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    });

    it("etkin etkinliğe yeniden tıklamak kapatır, farklısına tıklamak açık bırakır", () => {
      openViaActivity();
      expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
      fireEvent.click(within(actBar()).getByRole("button", { name: "Koşular" }));
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
      openViaActivity();
      fireEvent.click(within(actBar()).getByRole("button", { name: "Ara" }));
      expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
    });

    it("kaplamadan gezinmek (proje, bölüm) kaplamayı kapatır", async () => {
      key("KeyB");
      fireEvent.click(await screen.findByRole("button", { name: /^demo$/ }));
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
      expect(st.activeProjectId).toBe("p1");
      act(() => send({ type: "setView", view: "settings" }));
      key("KeyB");
      const overlay = screen.getByTestId("sidebar-overlay");
      fireEvent.click(within(overlay).getAllByRole("button")[0]!);
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    });

    it("açılınca odak sol panele girer, kapanınca açan düğmeye döner; rol/etiket doğru", () => {
      const opener = openViaActivity();
      const overlay = screen.getByRole("dialog", { name: "Sol panel (kaplama)" });
      expect(overlay).toHaveAttribute("aria-modal", "false");
      expect(within(overlay).getByRole("navigation", { name: "Ana gezinme" })).toHaveFocus();
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
      expect(opener).toHaveFocus();
    });

    it("F6 kaplama açıkken bölgeler arasında döner", () => {
      key("KeyB");
      const sidebar = screen.getByRole("navigation", { name: "Ana gezinme" });
      expect(sidebar).toHaveFocus();
      fireEvent.keyDown(window, { key: "F6", code: "F6" });
      expect(screen.getByRole("main", { name: "Çalışma alanı" })).toHaveFocus();
      fireEvent.keyDown(window, { key: "F6", code: "F6", shiftKey: true });
      expect(sidebar).toHaveFocus();
    });

    it("palet açıkken Esc önce paleti kapatır, kaplamayı değil", () => {
      key("KeyB");
      key("KeyK");
      expect(screen.getByRole("dialog", { name: "Komut paleti" })).toBeInTheDocument();
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByRole("dialog", { name: "Komut paleti" })).toBeNull();
      expect(screen.getByTestId("sidebar-overlay")).toBeInTheDocument();
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByTestId("sidebar-overlay")).toBeNull();
    });
  });

  it("< 900px orta alan gizlenir, yalnız ajan paneli kalır (kapalı olsa da)", () => {
    setup({ agentOpen: false });
    setWidth(850);
    expect(screen.getByTestId("center-region")).toHaveClass("hidden");
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    const agent = screen.getByRole("complementary", { name: "Ajan paneli" });
    expect(agent).toHaveClass("flex-1");
    expect(screen.queryByRole("separator", { name: "Ajan panelini yeniden boyutlandır" })).toBeNull();
    setWidth(1000);
    expect(screen.getByTestId("center-region")).not.toHaveClass("hidden");
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull(); // kendi tercihi kapalı
  });
});

describe("Resizer", () => {
  const drag = (name: string, from: number, to: number) => {
    const sep = screen.getByRole("separator", { name });
    fireEvent.pointerDown(sep, { clientX: from, clientY: from, button: 0 });
    act(() => {
      window.dispatchEvent(new MouseEvent("pointermove", { clientX: to, clientY: to }));
    });
    act(() => {
      window.dispatchEvent(new MouseEvent("pointerup"));
    });
  };

  it("sol panel: sağa sürükleme büyütür; sınırlara kenetlenir; CSS değişkeni güncellenir", () => {
    setup();
    drag("Sol paneli yeniden boyutlandır", 260, 300);
    expect(st.sizes.sidebar).toBe(300);
    expect(root().style.getPropertyValue("--sidebar-w")).toBe("300px");
    drag("Sol paneli yeniden boyutlandır", 300, 5000);
    expect(st.sizes.sidebar).toBe(SIZE_LIMITS.sidebar.max);
    drag("Sol paneli yeniden boyutlandır", 420, -5000);
    expect(st.sizes.sidebar).toBe(SIZE_LIMITS.sidebar.min);
  });

  it("ajan paneli: sola sürükleme büyütür, 320–640 arasında kalır", () => {
    setup();
    drag("Ajan panelini yeniden boyutlandır", 1000, 900);
    expect(st.sizes.agent).toBe(520);
    drag("Ajan panelini yeniden boyutlandır", 1000, 0);
    expect(st.sizes.agent).toBe(640);
    drag("Ajan panelini yeniden boyutlandır", 0, 5000);
    expect(st.sizes.agent).toBe(320);
  });

  it("alt panel: yukarı sürükleme büyütür; en çok pencere yüksekliğinin %50'si, en az 100", () => {
    setup({ panelOpen: true });
    drag("Alt paneli yeniden boyutlandır", 500, 450);
    expect(st.sizes.panel).toBe(220);
    drag("Alt paneli yeniden boyutlandır", 500, -9000);
    expect(st.sizes.panel).toBe(450); // 900 * 0.5
    expect(root().style.getPropertyValue("--panel-h")).toBe("450px");
    drag("Alt paneli yeniden boyutlandır", 0, 9000);
    expect(st.sizes.panel).toBe(100);
  });

  it("sürükleme bitince (pointerup) pencere dinleyicileri düşer", () => {
    setup();
    drag("Sol paneli yeniden boyutlandır", 260, 280);
    act(() => {
      window.dispatchEvent(new MouseEvent("pointermove", { clientX: 900 }));
    });
    expect(st.sizes.sidebar).toBe(280);
  });

  it("klavye: ok tuşları 16px, Home/End uçlar; odaklanabilir ve aria değerleri taşır", () => {
    setup();
    const sep = screen.getByRole("separator", { name: "Ajan panelini yeniden boyutlandır" });
    expect(sep).toHaveAttribute("tabindex", "0");
    expect(sep).toHaveAttribute("aria-orientation", "vertical");
    expect(sep).toHaveAttribute("aria-valuenow", "420");
    expect(sep).toHaveAttribute("aria-valuemin", "320");
    expect(sep).toHaveAttribute("aria-valuemax", "640");
    fireEvent.keyDown(sep, { key: "ArrowLeft" });
    expect(st.sizes.agent).toBe(436);
    fireEvent.keyDown(sep, { key: "ArrowRight" });
    fireEvent.keyDown(sep, { key: "ArrowRight" });
    expect(st.sizes.agent).toBe(404);
    fireEvent.keyDown(sep, { key: "Home" });
    expect(st.sizes.agent).toBe(320);
    fireEvent.keyDown(sep, { key: "End" });
    expect(st.sizes.agent).toBe(640);
    const side = screen.getByRole("separator", { name: "Sol paneli yeniden boyutlandır" });
    fireEvent.keyDown(side, { key: "ArrowRight" });
    expect(st.sizes.sidebar).toBe(276);
    expect(fireEvent.keyDown(side, { key: "a" })).toBe(true); // ilgisiz tuş engellenmez
  });

  it("alt panel ayırıcısı dikey eksende: ArrowUp büyütür, End pencere sınırına gider", () => {
    setup({ panelOpen: true });
    const sep = screen.getByRole("separator", { name: "Alt paneli yeniden boyutlandır" });
    expect(sep).toHaveAttribute("aria-orientation", "horizontal");
    fireEvent.keyDown(sep, { key: "ArrowUp" });
    expect(st.sizes.panel).toBe(186);
    fireEvent.keyDown(sep, { key: "End" });
    expect(st.sizes.panel).toBe(450);
  });
});

describe("kısayollar (ADR-010 D9)", () => {
  it("⇧⌘E / ⇧⌘F / ⇧⌘G etkinliği değiştirir ve sol paneli açar", () => {
    setup({ sidebarOpen: false });
    key("KeyF", { shiftKey: true });
    expect(st.activity).toBe("search");
    expect(st.sidebarOpen).toBe(true);
    key("KeyG", { shiftKey: true });
    expect(st.activity).toBe("changes");
    key("KeyE", { shiftKey: true });
    expect(st.activity).toBe("explorer");
  });

  it("⇧⌘ kombinasyonları yazı alanında ve palet açıkken yok sayılır; ⇧⌘K/B/J paleti/bölgeleri değiştirmez", () => {
    setup();
    const input = screen.getByLabelText("alan");
    input.focus();
    fireEvent.keyDown(input, { code: "KeyF", key: "f", metaKey: true, shiftKey: true });
    expect(st.activity).toBe("explorer");
    key("KeyK", { shiftKey: true });
    key("KeyB", { shiftKey: true });
    key("KeyJ", { shiftKey: true });
    expect(st.paletteOpen).toBe(false);
    expect(st.sidebarOpen).toBe(true);
    expect(st.panelOpen).toBe(false);
    key("KeyK");
    expect(st.paletteOpen).toBe(true);
    key("KeyG", { shiftKey: true });
    expect(st.activity).toBe("explorer");
  });

  it("non-mac: ⇧Ctrl+F çalışır, ⇧⌘F çalışmaz", () => {
    setup(undefined, false);
    key("KeyF", { shiftKey: true });
    expect(st.activity).toBe("explorer");
    key("KeyF", { shiftKey: true, metaKey: false, ctrlKey: true });
    expect(st.activity).toBe("search");
  });

  it("Alt ile birlikte hiçbir kısayol tetiklenmez", () => {
    setup();
    key("KeyJ", { altKey: true });
    key("KeyF", { altKey: true, shiftKey: true });
    expect(st.panelOpen).toBe(false);
    expect(st.activity).toBe("explorer");
  });

  it("⌘N ajan panelinde yeni sohbet açar (kapalı paneli açar, seçimi temizler; mod yok)", () => {
    setup({ agentOpen: false, selectedSession: "s1" });
    key("KeyN");
    expect(st.agentOpen).toBe(true);
    expect(st.selectedSession).toBeNull();
    expect(st.newChatSeq).toBe(1);
    expect("mode" in st).toBe(false);
    key("KeyN");
    expect(st.newChatSeq).toBe(2);
  });

  it("⌘W bilinçli olarak bağlı değildir: hiçbir durum değişmez ve olay engellenmez", () => {
    setup({ tabs: [runTab("p1", "r1")], activeTabId: "run:r1" });
    const before = st;
    expect(fireEvent.keyDown(window, { code: "KeyW", key: "w", metaKey: true })).toBe(true);
    expect(fireEvent.keyDown(window, { code: "KeyW", key: "w", ctrlKey: true })).toBe(true);
    expect(st.tabs).toEqual(before.tabs);
    expect(st.activeTabId).toBe("run:r1");
  });

  it("⌘I: etkin koşunun Değişiklikler alt sekmesini koşu sekmesinde açar", () => {
    setup({ activeProjectId: "p1", activeRunId: "r1", view: "settings", activity: "settings" });
    key("KeyI");
    expect(st.runSubTab).toBe("changes");
    expect(st.view).toBe("workspace");
    expect(st.tabs.map((t) => t.id)).toEqual(["run:r1"]);
    expect(st.tabs[0]?.ref).toEqual({ projectId: "p1", runId: "r1" });
    expect(st.activeTabId).toBe("run:r1");
  });

  it("⌘I etkin koşu yokken yalnız alt sekmeyi ayarlar (sekme açmaz)", () => {
    setup();
    key("KeyI");
    expect(st.runSubTab).toBe("changes");
    expect(st.tabs).toEqual([]);
  });

  it("palet açıkken B/J/L/N/I yok sayılır, ⌘K kapatır", () => {
    setup();
    key("KeyK");
    for (const c of ["KeyB", "KeyJ", "KeyL", "KeyN", "KeyI"]) key(c);
    expect(st.sidebarOpen && st.agentOpen && !st.panelOpen).toBe(true);
    expect(st.runSubTab).toBe("graph");
    key("KeyK");
    expect(st.paletteOpen).toBe(false);
  });
});

describe("F6 odak döngüsü", () => {
  const f6 = (shiftKey = false) => fireEvent.keyDown(window, { code: "F6", key: "F6", shiftKey });
  const focusedRegion = () => document.activeElement?.getAttribute("data-region");

  it("sol → orta → ajan (alt panel kapalıyken) → sol; Shift+F6 geriye", () => {
    setup();
    f6();
    expect(focusedRegion()).toBe("sidebar");
    f6();
    expect(focusedRegion()).toBe("center");
    f6();
    expect(focusedRegion()).toBe("agent");
    f6();
    expect(focusedRegion()).toBe("sidebar");
    f6(true);
    expect(focusedRegion()).toBe("agent");
    f6(true);
    expect(focusedRegion()).toBe("center");
  });

  it("alt panel açıkken orta ile ajan arasında alt panel de gezilir", () => {
    setup({ panelOpen: true });
    f6();
    f6();
    f6();
    expect(focusedRegion()).toBe("panel");
    f6();
    expect(focusedRegion()).toBe("agent");
  });

  it("kapalı/gizli bölgeler atlanır; palet açıkken F6 işlem yapmaz", () => {
    setup({ sidebarOpen: false });
    f6();
    expect(focusedRegion()).toBe("center");
    key("KeyK");
    const focused = document.activeElement;
    f6();
    expect(document.activeElement).toBe(focused);
    expect(focused?.getAttribute("data-region")).toBeNull();
  });

  it("odak bölge içindeki bir öğedeyse bir sonraki bölgeye geçer", () => {
    setup();
    screen.getByLabelText("alan").focus();
    f6();
    expect(focusedRegion()).toBe("agent");
  });

  it("dar pencerede gizli orta alan atlanır", () => {
    setup();
    setWidth(850);
    f6();
    expect(focusedRegion()).toBe("agent");
    f6();
    expect(focusedRegion()).toBe("agent");
    setWidth(1440);
  });
});

describe("etkinlik çubuğu", () => {
  it("altı girdi (Lab ve Ayarlar altta); etkin olan aria-current taşır; tıklama etkinliği ve sol paneli ayarlar", () => {
    setup({ sidebarOpen: false });
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    expect(within(bar).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual([
      "Gezgin",
      "Ara",
      "Değişiklikler",
      "Koşular",
      "AI Lab",
      "Ayarlar",
    ]);
    expect(within(bar).getByRole("button", { name: "Gezgin" })).toHaveAttribute("aria-current", "page");
    fireEvent.click(within(bar).getByRole("button", { name: "Koşular" }));
    expect(st.activity).toBe("runs");
    expect(st.sidebarOpen).toBe(true);
    expect(within(bar).getByRole("button", { name: "Koşular" })).toHaveAttribute("aria-current", "page");
    expect(within(bar).getByRole("button", { name: "Gezgin" })).not.toHaveAttribute("aria-current");
  });

  it("AI Lab girdisi Danışman bildirim noktasını taşır", () => {
    setup({ advisorPending: { count: 2, reportId: "x" } });
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    expect(within(bar).getByRole("button", { name: "AI Lab — yeni öneri var" })).toBeInTheDocument();
    expect(within(bar).getByTestId("lab-pending-dot")).toBeInTheDocument();
  });

  it("Lab ve Ayarlar ekranları orta alana geçer; sol panel bölüm listesini gösterir", async () => {
    setup();
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    fireEvent.click(within(bar).getByRole("button", { name: "AI Lab" }));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("AI Lab");
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    expect(within(nav).getByRole("button", { name: /İstatistik/ })).toBeInTheDocument();
    expect(within(nav).queryByRole("button", { name: "demo" })).toBeNull();
    fireEvent.click(within(bar).getByRole("button", { name: "Ayarlar" }));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Ayarlar");
    expect(within(nav).getByRole("button", { name: "Sistem sağlığı" })).toHaveAttribute("aria-current", "true");
  });

  it("Lab bölümleri sol panelden seçilir ve kabuk durumuyla eşleşir", async () => {
    setup();
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    fireEvent.click(within(bar).getByRole("button", { name: "AI Lab" }));
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    fireEvent.click(within(nav).getByRole("button", { name: /Gölge/ }));
    expect(st.labSection).toBe("shadow");
    expect(within(nav).getByRole("button", { name: /Gölge/ })).toHaveAttribute("aria-current", "true");
    act(() => send({ type: "setLabSection", section: "advisor" }));
    expect(within(nav).getByRole("button", { name: /Danışman/ })).toHaveAttribute("aria-current", "true");
  });

  it("Ara sol panelde arama paneli (projesiz ipucu), Değişiklikler koşusuz boş durum gösterir", () => {
    setup();
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    fireEvent.click(within(bar).getByRole("button", { name: "Ara" }));
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toHaveTextContent("Dosyalarında aramak için bir proje seçin.");
    fireEvent.click(within(bar).getByRole("button", { name: "Değişiklikler" }));
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toHaveTextContent("Değişen dosyalarını görmek için bir koşu açın.");
  });

  it("Koşular: proje yokken ipucu; projeyle koşu listesi; tıklama koşu sekmesi açar (ref.projectId)", async () => {
    setup();
    const bar = screen.getByRole("navigation", { name: "Etkinlik çubuğu" });
    fireEvent.click(within(bar).getByRole("button", { name: "Koşular" }));
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    expect(nav).toHaveTextContent("Koşuları görmek için bir proje seçin.");
    act(() => send({ type: "setProject", projectId: "p1" }));
    fireEvent.click(await within(nav).findByRole("button", { name: /ilk istek/ }));
    expect(st.activeRunId).toBe("r1");
    expect(st.tabs).toEqual([expect.objectContaining({ id: "run:r1", kind: "run", ref: { projectId: "p1", runId: "r1" } })]);
    expect(screen.getByRole("tab", { name: "ilk istek" })).toHaveAttribute("aria-selected", "true");
  });
});

describe("sekme şeridi", () => {
  beforeEach(() => localStorage.clear());

  it("proje sekmesi Gezgin'den açılır; başlık proje adıdır ve ref.projectId taşır", async () => {
    setup();
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    fireEvent.click(await within(nav).findByRole("button", { name: "demo" }));
    expect(st.tabs).toEqual([expect.objectContaining({ id: "project:p1", kind: "project", ref: { projectId: "p1" } })]);
    expect(within(screen.getByRole("tablist", { name: "Açık sekmeler" })).getByRole("tab", { name: "demo" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("× sekmeyi kapatır; orta tuş da kapatır; kapanan koşu sekmesi etkin koşuyu bırakır", () => {
    setup({
      activeProjectId: "p1",
      activeRunId: "r1",
      tabs: [projectTab({ id: "p1", name: "demo" }), runTab("p1", "r1", "ilk istek")],
      activeTabId: "run:r1",
    });
    expect(st.activeRunId).toBe("r1");
    fireEvent.click(screen.getByRole("button", { name: "ilk istek sekmesini kapat" }));
    expect(st.tabs.map((t) => t.id)).toEqual(["project:p1"]);
    expect(st.activeRunId).toBeNull();
    expect(st.activeTabId).toBe("project:p1");
    fireEvent(screen.getByRole("tab", { name: "demo" }), new MouseEvent("auxclick", { bubbles: true, button: 1 }));
    expect(st.tabs).toEqual([]);
  });

  it("ön izleme sekmesi italik; sekmeye tıklamak öne getirir ve Lab/Ayarlar'dan çalışma alanına döner", () => {
    setup({
      activeProjectId: "p1",
      tabs: [projectTab({ id: "p1", name: "demo" }), { ...runTab("p1", "r1", "ön"), preview: true }],
      activeTabId: "project:p1",
      view: "lab",
      activity: "lab",
    });
    const preview = screen.getByRole("tab", { name: "ön" });
    expect(preview).toHaveClass("italic");
    expect(screen.getByRole("tab", { name: "demo" })).not.toHaveClass("italic");
    // Lab açıkken hiçbir sekme seçili görünmez
    expect(screen.getAllByRole("tab").every((tb) => tb.getAttribute("aria-selected") === "false")).toBe(true);
    fireEvent.click(preview);
    expect(st.view).toBe("workspace");
    expect(st.activeTabId).toBe("run:r1");
    expect(preview).toHaveAttribute("aria-selected", "true");
  });

  it("etkin sekme koşu sekmesiyse proje ve koşu ona uyarlanır (kalıcı sekmelerden geri yükleme)", async () => {
    setup({ tabs: [runTab("p1", "r1", "ilk")], activeTabId: "run:r1" });
    await waitFor(() => expect(st.activeProjectId).toBe("p1"));
    await waitFor(() => expect(st.activeRunId).toBe("r1"));
    expect(screen.getByTestId("probe")).toHaveTextContent("workspace|explorer|p1|r1");
  });

  it("proje sekmesi etkinleşince açık koşu bırakılır", async () => {
    setup({
      activeProjectId: "p1",
      activeRunId: "r1",
      tabs: [runTab("p1", "r1"), projectTab({ id: "p1", name: "demo" })],
      activeTabId: "run:r1",
    });
    act(() => send({ type: "focusTab", id: "project:p1" }));
    await waitFor(() => expect(st.activeRunId).toBeNull());
  });

  it("projeye bağlı sekmeler başka projeye geçişte kapanır (ref.projectId'siz olanlar dahil)", () => {
    setup({
      activeProjectId: "p1",
      tabs: [runTab("p1", "r1"), { id: "run:x", kind: "run", title: "x", ref: { runId: "x" } }],
      activeTabId: "run:r1",
    });
    act(() => send({ type: "setProject", projectId: "p2" }));
    expect(st.tabs).toEqual([]);
  });
});

describe("durum çubuğu ve başlık çubuğu", () => {
  it("durum çubuğu etkin projeyi ve koşuyu gösterir", () => {
    setup();
    expect(screen.getByTestId("status-project")).toHaveTextContent("Proje yok");
    act(() => send({ type: "setProject", projectId: "p1" }));
    act(() => send({ type: "setRun", runId: "r9" }));
    expect(screen.getByRole("contentinfo")).toHaveTextContent("Koşu r9");
  });

  it("başlık çubuğu görünüm başlığını ve platforma göre ⌘K ipucunu gösterir", () => {
    const { unmount } = setup();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Çalışma Alanı");
    expect(screen.getByRole("banner")).toHaveTextContent("⌘K");
    unmount();
    setup(undefined, false);
    expect(screen.getByRole("banner")).toHaveTextContent("Ctrl K");
  });
});
