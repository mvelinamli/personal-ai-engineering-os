import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { OSEvent, RunSnapshot, RunSummary } from "../api/types";
import { ApiContext, type RunView } from "../hooks";
import { RUNS_POLL_MS, Workspace } from "./Workspace";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const baseSnap = (over: Partial<RunSnapshot> = {}): RunSnapshot => ({
  run_id: "A",
  state: "EXECUTING_TASKS",
  request: "istek",
  base_commit: "abc",
  tasks: [],
  last_seq_id: 1,
  created_at: "2026-12-13T10:00:00Z",
  updated_at: "2026-12-13T10:00:00Z",
  ...over,
});

const mkView = (snapshot: RunSnapshot, refresh = vi.fn()): RunView => ({
  snapshot,
  events: [],
  status: "open",
  error: null,
  refresh,
});

function setup(fetchImpl: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    if (u.endsWith("/api/projects")) return json(200, []);
    return fetchImpl(u, init);
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const ui = (runId: string, view: RunView) => (
    <ApiContext.Provider value={client}>
      <Workspace projectId={null} onProject={() => {}} runId={runId} onRun={() => {}} view={view} />
    </ApiContext.Provider>
  );
  return { fetchFn, ui };
}

afterEach(() => vi.unstubAllGlobals());

describe("Workspace koşu ayrıntısı", () => {
  it("INTERRUPTED koşuda yalnız iptal ve açıklama gösterilir", () => {
    const { ui } = setup(() => json(200, {}));
    const snap = baseSnap({
      state: "INTERRUPTED",
      tasks: [{ task_id: "T1", state: "ESCALATED", attempt: 1, fingerprints: [], telemetry_event_ids: [] }],
    });
    render(ui("A", mkView(snap)));
    expect(screen.getByTestId("interrupted-hint")).toHaveTextContent("Daemon yeniden başladı");
    expect(screen.getByRole("button", { name: "İptal et" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Yeniden dene" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Atla" })).toBeNull();
  });

  it("run_not_resumable Türkçe mesaja çevrilir; koşu değişince hata sıfırlanır", async () => {
    vi.stubGlobal("confirm", () => true);
    const { ui } = setup(() => json(409, { code: "run_not_resumable", message: "run not resumable" }));
    const { rerender } = render(ui("A", mkView(baseSnap())));
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    expect(await screen.findByText(/sürdürülemiyor; yalnızca iptal/)).toBeInTheDocument();
    rerender(ui("B", mkView(baseSnap({ run_id: "B" }))));
    expect(screen.queryByText(/sürdürülemiyor; yalnızca iptal/)).toBeNull();
  });

  it("202 sonrası karar butonları snapshot değişene kadar kilitli kalır", async () => {
    const plan = { summary: "plan", tasks: [] } as unknown as RunSnapshot["plan"];
    const snap = baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan });
    const refresh = vi.fn();
    const { ui } = setup(() => json(202, { run_id: "A", action: "approve", accepted: true }));
    const { rerender } = render(ui("A", mkView(snap, refresh)));
    const approve = screen.getByRole("button", { name: "Planı onayla" });
    fireEvent.click(approve);
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Planı onayla" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reddet" })).toBeDisabled();
    // aynı snapshot yeniden geldi: hâlâ kilitli
    rerender(ui("A", mkView({ ...snap }, refresh)));
    expect(screen.getByRole("button", { name: "Planı onayla" })).toBeDisabled();
    // daemon durumu ilerletti
    act(() => {
      rerender(ui("A", mkView({ ...snap, updated_at: "2026-12-13T10:00:05Z", last_seq_id: 2 }, refresh)));
    });
    await waitFor(() => expect(screen.getByRole("button", { name: "Planı onayla" })).toBeEnabled());
  });
});

const summary = (run_id: string, state: RunSummary["state"]): RunSummary => ({
  run_id,
  project_id: "P",
  state,
  request: `istek ${run_id}`,
  task_count: 0,
  created_at: "2026-12-13T10:00:00Z",
} as RunSummary);

function setupRuns(lists: RunSummary[][]) {
  let call = 0;
  const runCalls: string[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects")) return json(200, []);
    if (u.includes("/api/runs?")) {
      runCalls.push(u);
      return json(200, lists[Math.min(call++, lists.length - 1)]);
    }
    return json(404, { code: "x", message: "x" });
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const ui = (runId: string | null, view: RunView) => (
    <ApiContext.Provider value={client}>
      <Workspace projectId="P" onProject={() => {}} runId={runId} onRun={() => {}} view={view} />
    </ApiContext.Provider>
  );
  return { runCalls, ui };
}

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("Koşular listesi canlı güncellenir", () => {
  afterEach(() => {
    vi.useRealTimers();
    setVisibility("visible");
  });

  it("seçili koşunun WS/snapshot durumu listedeki etiketi günceller", async () => {
    const { ui, runCalls } = setupRuns([[summary("A", "AWAITING_MERGE_APPROVAL")]]);
    const snap = baseSnap({ state: "AWAITING_MERGE_APPROVAL" });
    const { rerender } = render(ui("A", mkView(snap)));
    const item = await screen.findByTestId("run-item-A");
    expect(item).toHaveTextContent("Merge onayı bekliyor");
    const before = runCalls.length;
    rerender(ui("A", mkView({ ...snap, state: "COMPLETED", last_seq_id: 9 })));
    expect(screen.getByTestId("run-item-A")).toHaveTextContent("Tamamlandı");
    // durum değişimi listeyi de tazeler
    await waitFor(() => expect(runCalls.length).toBeGreaterThan(before));
  });

  it("etkin koşu varken periyodik yeniler; sekme gizliyken ve hepsi bitince durur", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { ui, runCalls } = setupRuns([
      [summary("A", "EXECUTING_TASKS"), summary("B", "COMPLETED")],
      [summary("A", "EXECUTING_TASKS"), summary("B", "COMPLETED")],
      [summary("A", "COMPLETED"), summary("B", "COMPLETED")],
    ]);
    render(ui(null, { snapshot: null, events: [], status: "stopped", error: null, refresh: vi.fn() }));
    await screen.findByTestId("run-item-A");
    expect(runCalls).toHaveLength(1);

    act(() => setVisibility("hidden"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RUNS_POLL_MS * 3);
    });
    expect(runCalls).toHaveLength(1);

    act(() => setVisibility("visible"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RUNS_POLL_MS);
    });
    expect(runCalls).toHaveLength(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RUNS_POLL_MS);
    });
    expect(runCalls).toHaveLength(3);
    await waitFor(() => expect(screen.getByTestId("run-item-A")).toHaveTextContent("Tamamlandı"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RUNS_POLL_MS * 3);
    });
    expect(runCalls).toHaveLength(3); // terminal liste: yoklama durdu
  });
});

describe("Zaman çizelgesi ve yerleşim", () => {
  it("worktree yolları kısaltılır, tam yol title'da; ana sütun taşmaz", () => {
    const { ui } = setup(() => json(200, {}));
    const root = "/Users/u/.aios/worktrees/proj/A/T1";
    const snap = baseSnap({
      tasks: [
        { task_id: "T1", state: "WORKING", attempt: 1, fingerprints: [], telemetry_event_ids: [], worktree_path: root },
      ],
    });
    const ev: OSEvent = {
      seq_id: 5,
      timestamp: "2026-12-13T10:00:00Z",
      run_id: "A",
      task_id: "T1",
      event_type: "task.progress",
      payload: { role: "worker", kind: "file_change", summary: `Edit ${root}/src/a.py` },
    };
    const { container } = render(ui("A", { ...mkView(snap), events: [ev] }));
    const line = screen.getByText("Görev T1: Edit src/a.py");
    expect(line).toHaveAttribute("title", `Görev T1: Edit ${root}/src/a.py`);
    const grid = container.firstElementChild as HTMLElement;
    expect(grid.className).toContain("lg:grid-cols-[22rem_minmax(0,1fr)]");
    expect(screen.getByRole("button", { name: "İptal et" }).className).toContain("shrink-0");
  });
});
