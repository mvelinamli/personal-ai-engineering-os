// Kenar çubuğundan proje kaldırma (× + sağ tık menüsü), kaldırma sonrası sekme temizliği ve ⌘/Ctrl+P hızlı açma.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { expectEnglishUi, useEnglish } from "../test/en";
import { AppShell } from "./AppShell";
import { BuildView } from "../screens/build/BuildView";
import { ShellProvider, useShell, type ShellState } from "./shellState";
import { fileTab, projectTab, runTab } from "./tabs";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const P1 = { id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" };
const P2 = { id: "p2", name: "other", path: "/tmp/other", added_at: "2026-12-13T10:00:00Z" };

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}

function setup(over: { deleteStatus?: number; initial?: Partial<ShellState> } = {}) {
  let projects = [P1, P2];
  const calls: { method: string; url: string }[] = [];
  const f = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ method, url: u });
    if (method === "DELETE" && u.endsWith("/api/projects/p1")) {
      if (over.deleteStatus && over.deleteStatus !== 204)
        return json(over.deleteStatus, { code: "project_busy", message: "project has active runs: r1" });
      projects = [P2];
      return new Response(null, { status: 204 });
    }
    if (u.endsWith("/api/projects")) return json(200, projects);
    if (u.includes("/files")) return json(200, { paths: ["src/app.ts"], truncated: false });
    if (u.includes("/api/runs?") || u.includes("/api/sessions?")) return json(200, []);
    if (u.endsWith("/providers/health")) return json(200, { server_time: "x", providers: [] });
    return json(200, []);
  });
  const api = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
  render(
    <ApiContext.Provider value={api}>
      <ShellProvider initial={{ activeProjectId: "p1", ...over.initial }}>
        <AppShell isMac={false} agent={<p>ajan</p>}>
          <Probe />
          <BuildView view={{ snapshot: null, events: [], status: "open", error: null, refresh: vi.fn() }} />
          <input aria-label="alan" />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
  return { calls };
}

const ctrl = (code: string) => fireEvent.keyDown(window, { code, key: code.slice(-1).toLowerCase(), ctrlKey: true });

describe("kenar çubuğundan proje kaldırma", () => {
  it("× düğmesi erişilebilir ad taşır ve mevcut silme onayını açar; onay metni dosyaların silinmediğini söyler", async () => {
    setup();
    const btn = await screen.findByRole("button", { name: "other projesini çalışma ortamından kaldır" });
    fireEvent.click(btn);
    expect(st.activeProjectId).toBe("p2");
    expect(st.deleteProjectRequest).toBe("p2");
    const dlg = await screen.findByRole("dialog", { name: "Projeyi sil" });
    expect(dlg).toHaveTextContent("Dosyalarınız, git geçmişiniz ve koşu geçmişiniz silinmez");
  });

  it("sağ tık menüsü 'Çalışma ortamından kaldır' öğesi sunar; Esc menüyü kapatır", async () => {
    setup();
    const row = await screen.findByTestId("project-row-p2");
    fireEvent.contextMenu(row);
    expect(within(row).getByRole("menu")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(within(row).queryByRole("menu")).toBeNull();
    fireEvent.contextMenu(row);
    fireEvent.click(within(row).getByRole("menuitem", { name: "Çalışma ortamından kaldır" }));
    expect(st.deleteProjectRequest).toBe("p2");
    expect(within(row).queryByRole("menu")).toBeNull();
  });

  it("onaylayınca projenin sekmeleri kapanır, etkin proje/koşu temizlenir, liste yenilenir", async () => {
    const { calls } = setup({
      initial: {
        activeRunId: "r1",
        tabs: [projectTab(P1), fileTab("p1", "a.ts"), runTab("p1", "r1", "x"), projectTab(P2)],
        activeTabId: "run:r1",
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "demo projesini çalışma ortamından kaldır" }));
    const dlg = await screen.findByRole("dialog", { name: "Projeyi sil" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Kaydı sil" }));
    // Kalan sekme (p2) öne gelir: kabuk etkin projeyi ona uyarlar; kaldırılan projenin koşusu bırakılır.
    await waitFor(() => expect(st.tabs.map((t) => t.id)).toEqual(["project:p2"]));
    await waitFor(() => expect(st.activeProjectId).toBe("p2"));
    expect(st.activeRunId).toBeNull();
    expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/api/projects/p1"))).toBe(true);
    await waitFor(() => expect(screen.queryByTestId("project-row-p1")).toBeNull());
    expect(screen.getByTestId("project-row-p2")).toBeInTheDocument();
  });

  it("etkin koşu varsa (409 project_busy) kutu açık kalır ve ne yapılacağını anlatır", async () => {
    setup({ deleteStatus: 409 });
    fireEvent.click(await screen.findByRole("button", { name: "demo projesini çalışma ortamından kaldır" }));
    const dlg = await screen.findByRole("dialog", { name: "Projeyi sil" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Kaydı sil" }));
    expect(await within(dlg).findByRole("alert")).toHaveTextContent("etkin koşuları var");
    expect(st.activeProjectId).toBe("p1");
    expect(screen.getByTestId("project-row-p1")).toBeInTheDocument();
  });

  it("kaldırılmış projenin kimliği etkin kalırsa 'kaldırılmış proje' notu gösterilir", async () => {
    setup({ initial: { activeProjectId: "gone" } });
    expect(await screen.findByText("Bu proje çalışma ortamından kaldırıldı.")).toBeInTheDocument();
  });
});

describe("kenar çubuğu proje kaldırma (EN)", () => {
  useEnglish();
  it("İngilizce metinler", async () => {
    setup();
    fireEvent.click(await screen.findByRole("button", { name: "Remove other from workspace" }));
    const dlg = await screen.findByRole("dialog", { name: "Delete project" });
    expect(dlg).toHaveTextContent("only removes the project from the workspace list");
    expectEnglishUi();
  });
});

describe("Ctrl+P hızlı açma", () => {
  it("açar, dosyayı sekme olarak açar; yazı alanındayken de çalışır; ikinci basış kapatır", async () => {
    setup();
    await screen.findByTestId("project-row-p1");
    screen.getByLabelText("alan").focus();
    ctrl("KeyP");
    const dlg = await screen.findByTestId("quick-open");
    fireEvent.click(await within(dlg).findByRole("option", { name: /app\.ts/ }));
    expect(st.tabs.map((t) => t.id)).toContain("file:p1:src/app.ts");
    expect(screen.queryByTestId("quick-open")).toBeNull();
    ctrl("KeyP");
    await screen.findByTestId("quick-open");
    ctrl("KeyP");
    expect(screen.queryByTestId("quick-open")).toBeNull();
  });

  it("'Yeni proje' kutusu açıkken Ctrl+P hızlı açmayı açmaz", async () => {
    setup({ initial: { newProjectOpen: true } });
    await screen.findByTestId("project-row-p1");
    ctrl("KeyP");
    expect(screen.queryByTestId("quick-open")).toBeNull();
    expect(st.quickOpenOpen).toBe(false);
  });

  it("komut paletinde 'Dosyaya git…' vardır ve hızlı açmayı açar", async () => {
    setup();
    await screen.findByTestId("project-row-p1");
    ctrl("KeyK");
    const pal = await screen.findByRole("dialog");
    fireEvent.click(await within(pal).findByText("Dosyaya git…"));
    await screen.findByTestId("quick-open");
    act(() => {});
  });
});
