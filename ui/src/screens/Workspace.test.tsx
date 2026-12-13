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

describe("DAG görünümü (ADR-005 D12)", () => {
  const rec = (task_id: string, state: RunSnapshot["tasks"][number]["state"], over: Partial<RunSnapshot["tasks"][number]> = {}) => ({
    task_id,
    state,
    attempt: 1,
    fingerprints: [],
    telemetry_event_ids: [],
    ...over,
  });
  const contract = (task_id: string, depends_on: string[] = []) => ({
    task_id,
    title: `başlık ${task_id}`,
    objective: "amaç",
    task_category: "feature",
    assigned_profile: "p",
    allowed_paths: ["src/**"],
    acceptance_criteria: [],
    depends_on,
  });
  const plan = {
    summary: "plan",
    tasks: [contract("W1"), contract("W2", ["W1"]), contract("W3", ["W2"]), contract("W4", ["W3"]), contract("W5")],
  } as unknown as RunSnapshot["plan"];
  const autoEdge = { from_task: "W2", to_task: "W3", patterns: ["src/**"] };

  it("BLOCKED_UPSTREAM rozeti, engelleyen listesi, depends_on ve STAGING görünümü", () => {
    const { ui } = setup(() => json(200, {}));
    const snap = baseSnap({
      plan,
      auto_edges: [autoEdge],
      tasks: [
        rec("W1", "ESCALATED", { escalation_reason: "max_attempts" }),
        rec("W2", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
        rec("W3", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
        rec("W4", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
        rec("W5", "STAGING"),
      ],
    });
    render(ui("A", mkView(snap)));
    // Durum etiketi satırda bir kez (başlıkta); rozet yalnız engelleyenleri gösterir.
    expect(screen.getByTestId("blocked-W2")).toHaveTextContent(/^engelleyen: W1$/);
    expect(screen.getAllByText(/Üst görev bekleniyor/)).toHaveLength(3); // W2, W3, W4
    expect(screen.queryByTestId("blocked-W1")).toBeNull();
    expect(screen.getByTestId("task-deps-W2")).toHaveTextContent("bağımlı: W1");
    // W3'ün W2 bağımlılığı otomatik kenar: asıl bağımlılık olarak görünmez.
    expect(screen.getByTestId("task-deps-W3")).toHaveTextContent("otomatik sıralı: W2");
    expect(screen.getByTestId("task-deps-W3")).not.toHaveTextContent("bağımlı:");
    expect(screen.queryByTestId("task-deps-W5")).toBeNull();
    expect(screen.getByTestId("staging-W5")).toBeInTheDocument();
    expect(screen.getByText(/Staging'e uygulanıyor/)).toBeInTheDocument();
  });

  it("plan onayında otomatik kenarlar işaretlenir (snapshot boşsa plan.proposed yükünden)", () => {
    const { ui } = setup(() => json(200, {}));
    const snap = baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan, auto_edges: [] });
    const proposed: OSEvent = {
      seq_id: 3,
      timestamp: "2026-12-13T10:00:00Z",
      run_id: "A",
      task_id: null,
      event_type: "plan.proposed",
      payload: { auto_edges: [autoEdge] },
    };
    render(ui("A", { ...mkView(snap), events: [proposed] }));
    expect(screen.getByTestId("auto-edges")).toHaveTextContent("otomatik sıralandı: W2 → W3 (ortak dosya: src/**)");
    expect(screen.getByTestId("plan-deps-W3")).toHaveTextContent("otomatik sıralı: W2");
    expect(screen.getByTestId("plan-deps-W3")).not.toHaveTextContent("bağımlı:");
    expect(screen.getByTestId("plan-deps-W2")).toHaveTextContent("bağımlı: W1");
  });

  it("otomatik kenar yoksa işaret bölümü görünmez", () => {
    const { ui } = setup(() => json(200, {}));
    render(ui("A", mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    expect(screen.queryByTestId("auto-edges")).toBeNull();
  });

  it("ESCALATED görevin atlama onayı etkilenecek alt görevleri listeler", () => {
    const confirmFn = vi.fn(() => false);
    vi.stubGlobal("confirm", confirmFn);
    const { ui } = setup(() => json(200, {}));
    const snap = baseSnap({
      plan,
      auto_edges: [autoEdge],
      tasks: [
        rec("W1", "ESCALATED"),
        rec("W2", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
        rec("W3", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
        rec("W4", "SKIPPED"),
        rec("W5", "ESCALATED"),
      ],
    });
    render(ui("A", mkView(snap)));
    const skips = screen.getAllByRole("button", { name: "Atla" });
    fireEvent.click(skips[0] as HTMLElement);
    expect(confirmFn).toHaveBeenLastCalledWith("W1 atlansın mı? Bağımlı görevler de atlanır: W2, W3.");
    fireEvent.click(skips[1] as HTMLElement);
    expect(confirmFn).toHaveBeenLastCalledWith("W5 atlansın mı? Bağımlı görev yok.");
  });

  it("plan yokken (hızlı yol) atlama onayı genel uyarı gösterir", () => {
    const confirmFn = vi.fn(() => false);
    vi.stubGlobal("confirm", confirmFn);
    const { ui } = setup(() => json(200, {}));
    render(ui("A", mkView(baseSnap({ state: "ESCALATED", tasks: [rec("T1", "ESCALATED")] }))));
    fireEvent.click(screen.getByRole("button", { name: "Atla" }));
    expect(confirmFn).toHaveBeenLastCalledWith("T1 atlansın mı? Bu göreve bağlı görevler varsa onlar da atlanır.");
  });

  const finalGate = (passed: boolean, seq = 5): OSEvent => ({
    seq_id: seq,
    timestamp: "2026-12-13T10:00:00Z",
    run_id: "A",
    task_id: null,
    event_type: "gate.completed",
    payload: { scope: "staging", passed },
  });

  it("son kapı kırmızısında ABORT yıkıcılık uyarısı ve kurtarma komutu (ADR-005 D6)", () => {
    const confirmFn = vi.fn(() => false);
    vi.stubGlobal("confirm", confirmFn);
    const { ui } = setup(() => json(200, {}));
    const snap = baseSnap({
      state: "ESCALATED",
      escalation_reason: "integration_gate_failed",
      tasks: [rec("W1", "APPROVED")],
    });
    render(ui("a1", { ...mkView(snap), events: [finalGate(false)] }));
    const warn = screen.getByTestId("final-gate-abort-warning");
    expect(warn).toHaveTextContent("İptal yıkıcıdır");
    expect(warn).toHaveTextContent("git branch kurtarma/a1 aios/a1/_staging");
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    const text = String((confirmFn.mock.lastCall as unknown[] | undefined)?.[0]);
    expect(text).toContain("son kapı kırmızı");
    expect(text).toContain("git branch kurtarma/a1 aios/a1/_staging");
  });

  it("güvensiz biçimli runId'de kurtarma komutu gösterilmez, uyarı komutsuz kalır", () => {
    const confirmFn = vi.fn(() => false);
    vi.stubGlobal("confirm", confirmFn);
    const { ui } = setup(() => json(200, {}));
    const snap = baseSnap({
      state: "ESCALATED",
      escalation_reason: "integration_gate_failed",
      tasks: [rec("W1", "APPROVED")],
    });
    render(ui("x;rm -rf ~", { ...mkView(snap), events: [finalGate(false)] }));
    const warn = screen.getByTestId("final-gate-abort-warning");
    expect(warn).toHaveTextContent("İptal yıkıcıdır");
    expect(warn).toHaveTextContent("elle yedekleyin");
    expect(warn).not.toHaveTextContent("git branch");
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    const text = String((confirmFn.mock.lastCall as unknown[] | undefined)?.[0]);
    expect(text).toContain("son kapı kırmızı");
    expect(text).toContain("elle yedekleyin");
    expect(text).not.toContain("git branch");
  });

  it("son kapı yeşil ya da görev staging kapısı kırmızıyken uyarı yok", () => {
    const confirmFn = vi.fn(() => false);
    vi.stubGlobal("confirm", confirmFn);
    const { ui } = setup(() => json(200, {}));
    const taskGate: OSEvent = { ...finalGate(false, 6), task_id: "W1" };
    const snap = baseSnap({ state: "ESCALATED", tasks: [rec("W1", "ESCALATED")] });
    render(ui("A", { ...mkView(snap), events: [finalGate(true), taskGate] }));
    expect(screen.queryByTestId("final-gate-abort-warning")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    expect(confirmFn).toHaveBeenLastCalledWith("Koşu iptal edilsin mi? Çalışan süreçler sonlandırılır.");
  });
});
