// ADR-010 Ek (2026-12-18): proje düğümü altında dosya ağacı (ayrı "Dosyalar" bölümü yok) ve başlık çubuğu panel düğmeleri.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { useEnglish } from "../test/en";
import { AppShell } from "./AppShell";
import { ShellProvider, useShell, type ShellState } from "./shellState";

useEnglish();

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

function makeClient() {
  const f = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects"))
      return json([
        { id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" },
        { id: "p2", name: "other", path: "/tmp/other", added_at: "2026-12-13T10:00:00Z" },
      ]);
    if (u.includes("/api/projects/p1/tree"))
      return json({ path: "", entries: [{ name: "a.ts", path: "a.ts", kind: "file" }], truncated: false });
    if (u.includes("/api/projects/p2/tree"))
      return json({ path: "", entries: [{ name: "z.ts", path: "z.ts", kind: "file" }], truncated: false });
    return json([]);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
}

let st: ShellState;
function Probe() {
  st = useShell().state;
  return null;
}
function setup(initial: Partial<ShellState> = {}) {
  return render(
    <ApiContext.Provider value={makeClient()}>
      <ShellProvider initial={initial}>
        <AppShell isMac agent={<p>agent</p>}>
          <Probe />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}
const key = (code: string) => fireEvent.keyDown(window, { code, key: code.slice(3).toLowerCase(), metaKey: true });

describe("proje altında dosya ağacı", () => {
  it("ayrı Files bölümü yok; proje düğümü başta kapalı, chevron açıp kapatır", async () => {
    setup();
    await screen.findByText("demo");
    expect(screen.queryByRole("heading", { name: "Files" })).toBeNull();
    expect(screen.queryByText("Select a project to see its files.")).toBeNull();
    const chevron = screen.getByRole("button", { name: "Expand demo" });
    expect(chevron).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("tree")).toBeNull();
    fireEvent.click(chevron);
    const node = screen.getByTestId("project-node-p1");
    expect(await within(node).findByRole("tree", { name: "Project files" })).toBeInTheDocument();
    expect(within(node).getByText("a.ts")).toBeInTheDocument();
    expect(within(node).getByRole("button", { name: "Collapse demo" })).toHaveAttribute("aria-expanded", "true");
    expect(st.activeProjectId).toBeNull(); // chevron yalnız aç/kapa yapar
    fireEvent.click(within(node).getByRole("button", { name: "Collapse demo" }));
    expect(screen.queryByRole("tree")).toBeNull();
  });

  it("proje adına tıklamak projeyi etkin yapar ve düğümü açar; durum kalıcıdır", async () => {
    const first = setup();
    fireEvent.click(await screen.findByRole("button", { name: "other" }));
    expect(st.activeProjectId).toBe("p2");
    const node = screen.getByTestId("project-node-p2");
    expect(await within(node).findByText("z.ts")).toBeInTheDocument();
    expect(screen.queryByText("a.ts")).toBeNull(); // diğer proje kapalı
    expect(JSON.parse(localStorage.getItem("aios.shell.expandedProjects") ?? "[]")).toEqual(["p2"]);
    first.unmount();
    setup();
    expect(await screen.findByText("z.ts")).toBeInTheDocument();
  });

  it("dosyaya tıklamak orta alanda sekme açar", async () => {
    setup();
    fireEvent.click(await screen.findByRole("button", { name: "Expand demo" }));
    fireEvent.click(await screen.findByText("a.ts"));
    expect(st.tabs[0]).toMatchObject({ kind: "file", ref: { path: "a.ts" } });
  });
});

describe("başlık çubuğu panel düğmeleri", () => {
  const btn = (n: string) => screen.getByRole("button", { name: n });

  it("her düğme kendi paneli açıp kapatır; aria-pressed ve tooltip kısayolu gösterir", () => {
    setup();
    expect(btn("Toggle sidebar")).toHaveAttribute("title", "Toggle sidebar (⌘B)");
    expect(btn("Toggle bottom panel")).toHaveAttribute("title", "Toggle bottom panel (⌘J)");
    expect(btn("Toggle agent panel")).toHaveAttribute("title", "Toggle agent panel (⌘L)");
    expect(btn("Toggle bottom panel")).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(btn("Toggle bottom panel"));
    expect(btn("Toggle bottom panel")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("region", { name: "Bottom panel" })).toBeInTheDocument();
    fireEvent.click(btn("Toggle sidebar"));
    expect(btn("Toggle sidebar")).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
    fireEvent.click(btn("Toggle sidebar")); // kapalı panel her zaman geri açılır
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
    fireEvent.click(btn("Toggle agent panel"));
    expect(btn("Toggle agent panel")).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("complementary", { name: "Agent panel" })).toBeNull();
  });

  it("kısayol düğme durumunu eş tutar", async () => {
    setup();
    key("KeyB");
    await waitFor(() => expect(btn("Toggle sidebar")).toHaveAttribute("aria-pressed", "false"));
    key("KeyJ");
    expect(btn("Toggle bottom panel")).toHaveAttribute("aria-pressed", "true");
    key("KeyL");
    expect(btn("Toggle agent panel")).toHaveAttribute("aria-pressed", "false");
    key("KeyL");
    expect(btn("Toggle agent panel")).toHaveAttribute("aria-pressed", "true");
  });
});
