// P3 (ajan paneli) ile P4 (koşu/merge/proje ekranları) entegrasyonu: orta alan yönlendirmesi ve ajan paneli.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "./api/client";
import { Shell } from "./App";
import { ApiContext } from "./hooks";
import { ShellProvider, useShell, type ShellState } from "./layout/shellState";
import { mergeTab, projectTab, runTab } from "./layout/tabs";
import { ledgerTab } from "./screens/session/docTabs";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const PROJECT = { id: "P", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" };
const LEDGER = {
  revision: 1,
  updated_at: "2026-12-15T10:00:00Z",
  based_on_turn_idx: 1,
  decided_items: ["SQLite kullan"],
  rejected_ideas: [],
  open_questions: [],
  revised_decisions: [],
  active_spec_markdown: "# Spec",
};

function client() {
  const f = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects")) return json(200, [PROJECT]);
    if (u.endsWith("/ledger/revisions")) return json(200, []);
    if (u.endsWith("/ledger")) return json(200, LEDGER);
    if (u.includes("/providers/health")) return json(200, { server_time: "x", providers: [] });
    if (u.endsWith("/api/runs/A/snapshot"))
      return json(200, {
        run_id: "A", state: "AWAITING_MERGE_APPROVAL", request: "istek", base_commit: "abc", tasks: [],
        last_seq_id: 1, created_at: "2026-12-13T10:00:00Z", updated_at: "2026-12-13T10:00:00Z",
      });
    if (u.endsWith("/snapshot")) return json(404, { code: "x", message: "x" });
    return json(200, []);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: f as typeof fetch });
}

let st: ShellState;
let send: ReturnType<typeof useShell>["dispatch"];
function Probe() {
  const s = useShell();
  st = s.state;
  send = s.dispatch;
  return null;
}
function setup(initial: Partial<ShellState>) {
  return render(
    <ApiContext.Provider value={client()}>
      <ShellProvider initial={{ view: "workspace", activeProjectId: "P", ...initial }}>
        <Probe />
        <Shell gen={0} />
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

describe("P3+P4 entegrasyonu", () => {
  it("ajan paneli birleşik sohbet panelidir (ADR-012): mod seçici ve BUILD istek kutusu yoktur", async () => {
    setup({ tabs: [projectTab(PROJECT)], activeTabId: "project:P" });
    const agent = within(screen.getByRole("complementary", { name: "Ajan paneli" }));
    expect(await agent.findByTestId("new-chat")).toBeInTheDocument();
    expect(agent.getByRole("textbox", { name: "Mesaj" })).toBeInTheDocument();
    expect(agent.getByRole("button", { name: /^Model:/ })).toHaveAttribute("aria-haspopup", "listbox");
    expect(screen.queryByRole("group", { name: "Çalışma modu" })).toBeNull();
    expect(screen.queryByRole("button", { name: "İnşa" })).toBeNull();
    expect(screen.queryByTestId("build-request-panel")).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Yeni istek" })).toBeNull();
    expect(screen.getByTestId("project-overview")).toBeInTheDocument();
    // Proje sohbete otomatik bağlanır: seçici/çip yok, yönerge etkin projeyi söyler (ADR-013).
    expect(await agent.findByText(/demo projesinde yeni sohbet/)).toBeInTheDocument();
    expect(agent.queryByTestId("project-chip")).toBeNull();
  });

  it("proje sekmesindeki 'Ajan panelini aç' kapalı ajan panelini açar (sohbet korunur)", async () => {
    setup({ tabs: [projectTab(PROJECT)], activeTabId: "project:P", agentOpen: false });
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull();
    fireEvent.click(within(await screen.findByTestId("project-overview")).getByRole("button", { name: "Ajan panelini aç" }));
    expect(st.agentOpen).toBe(true);
    expect(await screen.findByTestId("new-chat")).toBeInTheDocument();
  });

  it("spec sekmesi etkinken proje/koşu/merge yönlendirmesinden önceliklidir", async () => {
    setup({
      tabs: [projectTab(PROJECT), runTab("P", "A"), mergeTab("P", "A", "m"), ledgerTab({ session_id: "s1", title: "T", project_id: "P" })],
      activeTabId: "ledger:s1",
      activeRunId: "A",
    });
    expect(await screen.findByTestId("session-doc-tab")).toBeInTheDocument();
    expect(screen.queryByTestId("project-overview")).toBeNull();
    expect(screen.queryByTestId("merge-view")).toBeNull();
    expect(screen.queryByTestId("run-flow")).toBeNull();
    act(() => send({ type: "focusTab", id: "project:P" }));
    expect(await screen.findByTestId("project-overview")).toBeInTheDocument();
    expect(screen.queryByTestId("session-doc-tab")).toBeNull();
  });

  it("ajan paneli kapalıyken ve etkin koşu yokken orta alan paneli açma ipucu gösterir", async () => {
    setup({ tabs: [], activeTabId: null, agentOpen: false });
    const hint = await screen.findByTestId("open-agent-hint");
    fireEvent.click(within(hint).getByRole("button", { name: "Ajan panelini aç" }));
    expect(st.agentOpen).toBe(true);
    expect(await screen.findByTestId("new-chat")).toBeInTheDocument();
    expect(screen.queryByTestId("open-agent-hint")).toBeNull();
  });

  it("dar pencerede centerFirst ajan panelini söker değil gizler (DOM'da kalır, inert)", async () => {
    setup({ tabs: [runTab("P", "A")], activeTabId: "run:A", activeRunId: "A" });
    const panel = await screen.findByTestId("new-chat");
    const box = panel.querySelector("textarea") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "yarım" } });
    setWidth(850);
    await waitFor(() => expect(screen.getByTestId("center-region")).not.toHaveClass("hidden"));
    const aside = box.closest("aside") as HTMLElement;
    expect(box.isConnected).toBe(true);
    expect(aside).toHaveAttribute("hidden");
    expect(aside).toHaveAttribute("inert");
    setWidth(1440);
    expect((screen.getByTestId("new-chat").querySelector("textarea") as HTMLTextAreaElement).value).toBe("yarım");
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBe(aside);
  });
});
