import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import type { OSEvent, ProjectInfo, RunSnapshot, RunSummary } from "../../api/types";
import { CommandRegistry, CommandRegistryContext, builtinCommands, type CommandContext } from "../../commands/registry";
import { ApiContext, type RunView } from "../../hooks";
import { ProjectsContext } from "../../layout/projects";
import { runTab } from "../../layout/tabs";
import { ShellProvider, useShell, type ShellState } from "../../layout/shellState";
import { expectEnglishUi, useEnglish } from "../../test/en";
import { BuildView } from "./BuildView";
import { RUNS_POLL_MS } from "./useRunList";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const PROJECT: ProjectInfo = { id: "P", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" };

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

const mkView = (snapshot: RunSnapshot | null, over: Partial<RunView> = {}): RunView => ({
  snapshot,
  events: [],
  status: "open",
  error: null,
  refresh: vi.fn(),
  ...over,
});

const rec = (task_id: string, state: RunSnapshot["tasks"][number]["state"], over: Partial<RunSnapshot["tasks"][number]> = {}) => ({
  task_id,
  state,
  attempt: 1,
  fingerprints: [],
  telemetry_event_ids: [],
  ...over,
});

const ev = (seq_id: number, event_type: OSEvent["event_type"], payload: Record<string, unknown> = {}, task_id: string | null = null): OSEvent => ({
  seq_id,
  timestamp: "2026-12-13T10:00:00Z",
  run_id: "A",
  task_id,
  event_type,
  payload,
});

interface Call {
  method: string;
  url: string;
  body: unknown;
}

let shellRef: ShellState;
let ctxRef: CommandContext;

function Capture({ registryProjects }: { registryProjects: readonly ProjectInfo[] }) {
  const { state, dispatch } = useShell();
  shellRef = state;
  ctxRef = { shell: state, dispatch, projects: registryProjects };
  return null;
}

function setup(
  fetchImpl: (url: string, init?: RequestInit) => Response | Promise<Response> = () => json(404, { code: "x", message: "x" }),
  opts: { projectId?: string | null; runId?: string | null; projects?: ProjectInfo[]; loaded?: boolean } = {},
) {
  const calls: Call[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    calls.push({ method: init?.method ?? "GET", url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (u.includes("/api/runs?")) return json(200, []);
    return fetchImpl(u, init);
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const registry = new CommandRegistry();
  registry.register(builtinCommands);
  const projects = opts.projects ?? [PROJECT];
  const initial = {
    activeProjectId: opts.projectId === undefined ? "P" : opts.projectId,
    activeRunId: opts.runId === undefined ? "A" : opts.runId,
  };
  const ui = (view: RunView) => (
    <ApiContext.Provider value={client}>
      <CommandRegistryContext.Provider value={registry}>
        <ProjectsContext.Provider value={{ projects, loaded: opts.loaded ?? true, error: null }}>
          <ShellProvider initial={initial}>
            <Capture registryProjects={projects} />
            <BuildView view={view} />
          </ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>
  );
  const runCommand = (id: string) => {
    const c = registry.list(ctxRef).find((x) => x.id === id);
    if (!c) throw new Error(`komut yok: ${id}`);
    act(() => c.run(ctxRef));
  };
  const commandIds = () => registry.list(ctxRef).map((c) => c.id);
  return { calls, ui, runCommand, commandIds };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const dialog = (name: string) => screen.getByRole("dialog", { name });

describe("koşu ayrıntısı (eski Workspace davranışları)", () => {
  it("INTERRUPTED koşuda yalnız iptal ve açıklama gösterilir", () => {
    const { ui } = setup();
    const snap = baseSnap({ state: "INTERRUPTED", tasks: [rec("T1", "ESCALATED")] });
    render(ui(mkView(snap)));
    expect(screen.getByTestId("interrupted-hint")).toHaveTextContent("Daemon yeniden başladı");
    expect(screen.getByRole("button", { name: "İptal et" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Yeniden dene" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Atla" })).toBeNull();
  });

  it("run_not_resumable Türkçe mesaja çevrilir; koşu değişince hata sıfırlanır", async () => {
    const { ui } = setup((u) => (u.endsWith("/abort") ? json(409, { code: "run_not_resumable", message: "run not resumable" }) : json(404, { code: "x", message: "x" })));
    const { rerender } = render(ui(mkView(baseSnap({ state: "ESCALATED" }))));
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    expect(dialog("Koşuyu iptal et")).toHaveTextContent("Koşu iptal edilsin mi?");
    fireEvent.click(within(dialog("Koşuyu iptal et")).getByRole("button", { name: "Koşuyu iptal et" }));
    // hata hem üstteki notta hem kartın içinde görünür
    expect((await screen.findAllByText(/sürdürülemiyor; yalnızca iptal/)).length).toBe(2);
    expect(within(screen.getByTestId("escalation-card")).getByTestId("escalation-action-error")).toHaveTextContent(
      "sürdürülemiyor",
    );
    // başka koşuya geç (kabuk durumu): koşu akışı yeniden kurulur, hata kaybolur
    act(() => ctxRef.dispatch({ type: "setRun", runId: "B" }));
    rerender(ui(mkView(baseSnap({ run_id: "B", state: "ESCALATED" }))));
    expect(screen.queryByText(/sürdürülemiyor; yalnızca iptal/)).toBeNull();
  });

  it("Yeniden dene hatası (409 worktree_missing) kartın içinde butonların yanında gösterilir", async () => {
    const { ui } = setup((u) =>
      u.endsWith("/resolve") ? json(409, { code: "worktree_missing", message: "x" }) : json(404, { code: "x", message: "x" }),
    );
    render(ui(mkView(baseSnap({ state: "ESCALATED", tasks: [rec("T1", "ESCALATED")] }))));
    fireEvent.click(screen.getByRole("button", { name: "Yeniden dene" }));
    const note = await within(screen.getByTestId("escalation-card")).findByTestId("escalation-action-error");
    expect(note).toHaveTextContent("çalışma ağacı diskte yok");
  });

  it("202 sonrası karar butonları snapshot değişene kadar kilitli kalır", async () => {
    const plan = { summary: "plan", tasks: [] } as unknown as RunSnapshot["plan"];
    const snap = baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan });
    const refresh = vi.fn();
    const { ui, calls } = setup(() => json(202, { run_id: "A", action: "approve", accepted: true }));
    const { rerender } = render(ui(mkView(snap, { refresh })));
    fireEvent.click(screen.getByRole("button", { name: "Planı Onayla" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/plan/approve"))).toBe(true);
    expect(screen.getByRole("button", { name: "Planı Onayla" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Revize Et" })).toBeDisabled();
    expect(screen.getByText("karar işleniyor…")).toBeInTheDocument();
    rerender(ui(mkView({ ...snap }, { refresh })));
    expect(screen.getByRole("button", { name: "Planı Onayla" })).toBeDisabled();
    act(() => {
      rerender(ui(mkView({ ...snap, updated_at: "2026-12-13T10:00:05Z", last_seq_id: 2 }, { refresh })));
    });
    await waitFor(() => expect(screen.getByRole("button", { name: "Planı Onayla" })).toBeEnabled());
  });

  it("worktree yolları kısaltılır, tam yol title'da; olaylar kronolojik (eskiden yeniye)", () => {
    const { ui } = setup();
    const root = "/Users/u/.aios/worktrees/proj/A/T1";
    const snap = baseSnap({ tasks: [rec("T1", "WORKING", { worktree_path: root })] });
    const events = [
      ev(4, "plan.proposed"),
      ev(5, "task.progress", { role: "worker", kind: "file_change", summary: `Edit ${root}/src/a.py` }, "T1"),
    ];
    render(ui(mkView(snap, { events })));
    const line = within(screen.getByTestId("run-flow")).getByText("Görev T1: Edit src/a.py");
    expect(line).toHaveAttribute("title", `Görev T1: Edit ${root}/src/a.py`);
    const rows = within(screen.getByRole("list", { name: "Olaylar" })).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("Plan önerildi");
    expect(rows[1]).toHaveTextContent("src/a.py");
  });

  it("plan onayında otomatik kenarlar işaretlenir (snapshot boşsa plan.proposed yükünden)", () => {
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
    const plan = { summary: "plan", tasks: [contract("W1"), contract("W2", ["W1"]), contract("W3", ["W2"])] } as unknown as RunSnapshot["plan"];
    const { ui } = setup();
    const proposed = ev(3, "plan.proposed", { auto_edges: [{ from_task: "W2", to_task: "W3", patterns: ["src/**"] }] });
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan, auto_edges: [] }), { events: [proposed] })));
    expect(screen.getByTestId("auto-edges")).toHaveTextContent("otomatik sıralandı: W2 → W3 (ortak dosya: src/**)");
    expect(screen.getByTestId("plan-deps-W3")).toHaveTextContent("otomatik sıralı: W2");
    expect(screen.getByTestId("plan-deps-W3")).not.toHaveTextContent("bağımlı:");
    expect(screen.getByTestId("plan-deps-W2")).toHaveTextContent("bağımlı: W1");
  });

  it("otomatik kenar yoksa işaret bölümü görünmez", () => {
    const { ui } = setup();
    const plan = { summary: "plan", tasks: [] } as unknown as RunSnapshot["plan"];
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    expect(screen.queryByTestId("auto-edges")).toBeNull();
  });

  describe("ESCALATED görev atlama onayı", () => {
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

    it("etkilenecek alt görevleri listeler; yok ise 'Bağımlı görev yok'", async () => {
      const { ui, calls } = setup(() => json(202, { run_id: "A", action: "x", accepted: true }));
      const snap = baseSnap({
        state: "ESCALATED",
        plan,
        auto_edges: [{ from_task: "W2", to_task: "W3", patterns: ["src/**"] }],
        tasks: [
          rec("W1", "ESCALATED"),
          rec("W2", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
          rec("W3", "BLOCKED_UPSTREAM", { blocked_by: ["W1"] }),
          rec("W4", "SKIPPED"),
          rec("W5", "ESCALATED"),
        ],
      });
      render(ui(mkView(snap)));
      const skips = screen.getAllByRole("button", { name: "Atla" });
      fireEvent.click(skips[0] as HTMLElement);
      expect(dialog("Görevi atla")).toHaveTextContent("W1 atlansın mı? Bağımlı görevler de atlanır: W2, W3.");
      fireEvent.click(within(dialog("Görevi atla")).getByRole("button", { name: "Vazgeç" }));
      expect(screen.queryByRole("dialog")).toBeNull();
      fireEvent.click(screen.getAllByRole("button", { name: "Atla" })[1] as HTMLElement);
      expect(dialog("Görevi atla")).toHaveTextContent("W5 atlansın mı? Bağımlı görev yok.");
      fireEvent.click(within(dialog("Görevi atla")).getByRole("button", { name: "Görevi atla" }));
      await waitFor(() => expect(calls.find((c) => c.url.endsWith("/tasks/W5/resolve"))?.body).toEqual({ action: "skip_task" }));
    });

    it("plan yokken (hızlı yol) genel uyarı gösterir", () => {
      const { ui } = setup();
      render(ui(mkView(baseSnap({ state: "ESCALATED", tasks: [rec("T1", "ESCALATED")] }))));
      fireEvent.click(screen.getByRole("button", { name: "Atla" }));
      expect(dialog("Görevi atla")).toHaveTextContent("T1 atlansın mı? Bu göreve bağlı görevler varsa onlar da atlanır.");
    });

    it("yeniden dene ve profille dene çağrıları", async () => {
      const { ui, calls } = setup(() => json(202, { run_id: "A", action: "x", accepted: true }));
      const snap = baseSnap({ state: "ESCALATED", tasks: [rec("T1", "ESCALATED", { escalation_reason: "max_attempts" })] });
      render(ui(mkView(snap)));
      expect(within(screen.getByTestId("run-flow")).getByText("Deneme hakkı bitti")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Profille dene" })).toBeDisabled();
      fireEvent.click(screen.getByRole("button", { name: "Yeniden dene" }));
      await waitFor(() => expect(calls.find((c) => c.url.endsWith("/tasks/T1/resolve"))?.body).toEqual({ action: "retry_escalated" }));
    });
  });

  const finalGate = (passed: boolean, seq = 5): OSEvent => ev(seq, "gate.completed", { scope: "staging", passed });

  it("son kapı kırmızısında ABORT yıkıcılık uyarısı ve kurtarma komutu (ADR-005 D6)", () => {
    const { ui } = setup(undefined, { runId: "a1" });
    const snap = baseSnap({ run_id: "a1", state: "ESCALATED", escalation_reason: "integration_gate_failed", tasks: [rec("W1", "APPROVED")] });
    render(ui(mkView(snap, { events: [finalGate(false)] })));
    const warn = screen.getByTestId("final-gate-abort-warning");
    expect(warn).toHaveTextContent("İptal yıkıcıdır");
    expect(warn).toHaveTextContent("git branch kurtarma/a1 aios/a1/_staging");
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    const text = dialog("Koşuyu iptal et").textContent ?? "";
    expect(text).toContain("son kapı kırmızı");
    expect(text).toContain("git branch kurtarma/a1 aios/a1/_staging");
  });

  it("güvensiz biçimli runId'de kurtarma komutu gösterilmez, uyarı komutsuz kalır", () => {
    const { ui } = setup(undefined, { runId: "x;rm -rf ~" });
    const snap = baseSnap({ run_id: "x;rm -rf ~", state: "ESCALATED", escalation_reason: "integration_gate_failed", tasks: [rec("W1", "APPROVED")] });
    render(ui(mkView(snap, { events: [finalGate(false)] })));
    const warn = screen.getByTestId("final-gate-abort-warning");
    expect(warn).toHaveTextContent("elle yedekleyin");
    expect(warn).not.toHaveTextContent("git branch");
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    const text = dialog("Koşuyu iptal et").textContent ?? "";
    expect(text).toContain("elle yedekleyin");
    expect(text).not.toContain("git branch");
  });

  it("son kapı yeşil ya da görev staging kapısı kırmızıyken uyarı yok", () => {
    const { ui } = setup();
    const taskGate: OSEvent = { ...finalGate(false, 6), task_id: "W1" };
    const snap = baseSnap({ state: "ESCALATED", tasks: [rec("W1", "ESCALATED")] });
    render(ui(mkView(snap, { events: [finalGate(true), taskGate] })));
    expect(screen.queryByTestId("final-gate-abort-warning")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    expect(dialog("Koşuyu iptal et")).toHaveTextContent("Koşu iptal edilsin mi? Çalışan süreçler sonlandırılır.");
    expect(dialog("Koşuyu iptal et")).not.toHaveTextContent("DİKKAT");
  });

  it("ESCALATED ama görevi ESCALATED olmayan koşuda yalnız iptal açıklaması", () => {
    const { ui } = setup();
    render(ui(mkView(baseSnap({ state: "ESCALATED", escalation_reason: "base_moved", tasks: [rec("T1", "APPROVED")] }), { events: [ev(2, "run.escalation_needed", { reason: "base_moved", detail: "ana dal ilerledi" })] })));
    expect(screen.getByText(/daemon yalnız iptali kabul eder/)).toBeInTheDocument();
    expect(screen.getByText(/Ana dal ilerledi — ana dal ilerledi/)).toBeInTheDocument();
  });
});

describe("akış içi kartlar", () => {
  const contract = (task_id: string) => ({
    task_id,
    title: `başlık ${task_id}`,
    objective: "amaç",
    task_category: "feature",
    assigned_profile: "sonnet",
    allowed_paths: ["src/**"],
    acceptance_criteria: ["geçmeli"],
    depends_on: [],
  });
  const plan = { summary: "özet plan", tasks: [contract("W1"), contract("W2")] } as unknown as RunSnapshot["plan"];
  const accepted = () => json(202, { run_id: "A", action: "x", accepted: true });

  it("Plan Onay Kartı: alt görev listesi; Planı Onayla profil değişikliğiyle çağrılır", async () => {
    const { ui, calls } = setup(accepted);
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    const card = within(screen.getByTestId("plan-card"));
    expect(card.getByText("özet plan")).toBeInTheDocument();
    expect(card.getByText("başlık W1")).toBeInTheDocument();
    expect(card.getAllByText("feature · sonnet")).toHaveLength(2); // nötr gri meta
    fireEvent.change(card.getByLabelText("Profil değiştir"), { target: { value: " opus " } });
    fireEvent.click(card.getByRole("button", { name: "Planı Onayla" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/plan/approve"))?.body).toEqual({ profile_override: "opus" }));
  });

  it("Planı Onayla profilsiz boş gövdeyle çağrılır", async () => {
    const { ui, calls } = setup(accepted);
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    fireEvent.click(screen.getByRole("button", { name: "Planı Onayla" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/plan/approve"))?.body).toEqual({}));
  });

  it("Revize Et: geri bildirim alanı açılır; boşken gönderilemez; revize çağrısı yapılır", async () => {
    const { ui, calls } = setup(accepted);
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    expect(screen.queryByLabelText("Revizyon geri bildirimi")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Revize Et" }));
    const send = screen.getByRole("button", { name: "Revizyonu Gönder" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Revizyon geri bildirimi"), { target: { value: " daha küçük " } });
    fireEvent.click(send);
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/plan/revise"))?.body).toEqual({ feedback: "daha küçük" }));
  });

  it("Planı reddet yalnız Cmd+K komutundadır; onaydan sonra reject çağrılır", async () => {
    const { ui, calls, runCommand, commandIds } = setup(accepted);
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    expect(screen.queryByRole("button", { name: /Reddet|reddet/ })).toBeNull();
    expect(commandIds()).toContain("build.plan.reject");
    runCommand("build.plan.reject");
    expect(dialog("Planı reddet")).toHaveTextContent("Plan reddedilsin mi? Koşu iptal olur.");
    fireEvent.click(within(dialog("Planı reddet")).getByRole("button", { name: "Planı reddet" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/plan/reject"))).toBe(true));
  });

  it("plan onaylandıktan sonra kart tek satırlık özete katlanır", () => {
    const { ui } = setup();
    const { rerender } = render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    expect(screen.getByTestId("plan-card")).toBeInTheDocument();
    rerender(ui(mkView(baseSnap({ state: "EXECUTING_TASKS", plan, last_seq_id: 2 }))));
    expect(screen.queryByTestId("plan-card")).toBeNull();
    expect(screen.getByTestId("plan-folded")).toHaveTextContent("Plan onaylandı · 2 görev");
  });

  describe("Merge Kartı", () => {
    const diffBody = { diff: "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n", files: [{ path: "a.py", added: 12, deleted: 3 }], truncated: false };
    const events = [
      ev(2, "gate.completed", { scope: "staging", passed: true }),
      ev(3, "verifier.completed", { approved: true, findings: [] }, "T1"),
      ev(4, "run.ready_to_merge", {
        head: "abcdef0123456789",
        applied_tasks: ["T1"],
        minor_findings: [{ severity: "minor", file_path: "a.py", issue: "ad", suggested_fix: "x", task_id: "T1" }],
      }),
    ];
    const snap = baseSnap({ state: "AWAITING_MERGE_APPROVAL", tasks: [rec("T1", "APPROVED")] });
    const handler = (u: string) => (u.includes("/diff") ? json(200, diffBody) : u.endsWith("/merge") ? json(202, { run_id: "A", action: "merge", accepted: true }) : json(404, { code: "x", message: "x" }));

    it("test/denetim özeti, +/- satır sayısı ve minor bulgu özeti gösterilir", async () => {
      const { ui } = setup(handler);
      render(ui(mkView(snap, { events })));
      const card = within(screen.getByTestId("merge-card"));
      expect(card.getByText("geçti")).toBeInTheDocument();
      expect(card.getByText(/görev onaylı/)).toHaveTextContent("1/1 görev onaylı");
      expect(await card.findByTestId("merge-lines")).toHaveTextContent("+12 -3 satır");
      expect(card.getByTestId("merge-minors")).toHaveTextContent("1 engellemeyen bulgu");
      expect(card.queryByText("a.py: ad")).toBeNull(); // ayrıntı Değişiklikler alt sekmesinde
    });

    it("Diff İncele koşu sekmesinde Değişiklikler alt sekmesini açar; minor ayrıntısı orada görünür", async () => {
      const { ui } = setup(handler);
      render(ui(mkView(snap, { events })));
      expect(screen.getByRole("tab", { name: "Görev grafiği" })).toHaveAttribute("aria-selected", "true");
      fireEvent.click(screen.getByRole("button", { name: "Diff İncele" }));
      const panel = await screen.findByRole("tabpanel");
      expect(screen.getByRole("tab", { name: "Değişiklikler" })).toHaveAttribute("aria-selected", "true");
      expect(shellRef.runSubTab).toBe("changes");
      expect(await within(panel).findByTestId("minor-findings")).toHaveTextContent("a.py: ad");
      expect(await within(panel).findByTestId("diff-summary")).toHaveTextContent("1 dosya");
    });

    it("Birleştir onay ister; vazgeçince çağrı yok, onaylayınca merge POST edilir", async () => {
      const { ui, calls } = setup(handler);
      render(ui(mkView(snap, { events })));
      fireEvent.click(screen.getByRole("button", { name: "Birleştir" }));
      expect(dialog("Birleştirme onayı")).toHaveTextContent("Değişiklikler ana dala birleştirilsin mi?");
      fireEvent.click(within(dialog("Birleştirme onayı")).getByRole("button", { name: "Vazgeç" }));
      expect(calls.some((c) => c.url.endsWith("/merge"))).toBe(false);
      fireEvent.click(screen.getByRole("button", { name: "Birleştir" }));
      fireEvent.click(within(dialog("Birleştirme onayı")).getByRole("button", { name: "Evet, birleştir" }));
      await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/merge"))).toBe(true));
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("bazı görev diff'leri başarısızsa kısmi toplam (kısmi) ile işaretlenir", async () => {
      const two = baseSnap({ state: "AWAITING_MERGE_APPROVAL", tasks: [rec("T1", "APPROVED"), rec("T2", "APPROVED")] });
      const evs = [...events.slice(0, 2), ev(4, "run.ready_to_merge", { head: "abcdef0123456789", applied_tasks: ["T1", "T2"], minor_findings: [] })];
      const { ui } = setup((u) => (u.includes("/T2/diff") ? json(404, { code: "worktree_not_found", message: "yok" }) : u.includes("/diff") ? json(200, diffBody) : json(404, { code: "x", message: "x" })));
      render(ui(mkView(two, { events: evs })));
      expect(await screen.findByTestId("merge-lines")).toHaveTextContent("+12 -3 satır (kısmi)");
    });

    it("tüm diff'ler alınırsa (kısmi) işareti yoktur", async () => {
      const { ui } = setup(handler);
      render(ui(mkView(snap, { events })));
      expect(await screen.findByTestId("merge-lines")).not.toHaveTextContent("kısmi");
    });

    it("çalışma alanı silinmişse satır sayısı sessizce gösterilmez; tamamlanınca kart katlanır", async () => {
      const { ui } = setup((u) => (u.includes("/diff") ? json(404, { code: "worktree_not_found", message: "yok" }) : json(404, { code: "x", message: "x" })));
      const { rerender } = render(ui(mkView(snap, { events })));
      await waitFor(() => expect(screen.getByTestId("merge-card")).toBeInTheDocument());
      expect(screen.queryByTestId("merge-lines")).toBeNull();
      rerender(ui(mkView({ ...snap, state: "COMPLETED", last_seq_id: 9 }, { events })));
      expect(screen.queryByTestId("merge-card")).toBeNull();
      expect(screen.getByTestId("run-done")).toHaveTextContent("Tamamlandı");
    });
  });

  it("Nabız satırı: N ajan paralel çalışıyor + süre; Detay ▸ Görev grafiği alt sekmesini açar", () => {
    const { ui } = setup();
    const snap = baseSnap({ tasks: [rec("T1", "WORKING"), rec("T2", "VERIFYING"), rec("T3", "APPROVED")] });
    render(ui(mkView(snap)));
    const pulse = screen.getByTestId("pulse-row");
    expect(pulse).toHaveTextContent(/2 ajan paralel çalışıyor/);
    expect(pulse).toHaveTextContent(/•\s*\d+/);
    act(() => ctxRef.dispatch({ type: "setRunSubTab", tab: "ledger" }));
    fireEvent.click(within(pulse).getByRole("button", { name: "Detay ▸" }));
    expect(screen.getByRole("tab", { name: "Görev grafiği" })).toHaveAttribute("aria-selected", "true");
    expect(within(screen.getByRole("tabpanel")).getByTestId("dag")).toHaveTextContent("T1");
  });

  it("ajan yokken nabız satırı koşu durumunu gösterir; terminal koşuda nabız yok", () => {
    const { ui } = setup();
    const { rerender } = render(ui(mkView(baseSnap({ state: "PLANNING" }))));
    expect(screen.getByTestId("pulse-row")).toHaveTextContent("Planlanıyor");
    rerender(ui(mkView(baseSnap({ state: "ABORTED" }))));
    expect(screen.queryByTestId("pulse-row")).toBeNull();
    expect(screen.getByTestId("run-done")).toHaveTextContent("İptal edildi");
  });
});

describe("komutlar (Cmd+K) ve giriş kutusu", () => {
  it("koşu komutları durumla değişir; iptal komutu onay sonrası abort çağırır", async () => {
    const { ui, calls, runCommand, commandIds } = setup(() => json(202, { run_id: "A", action: "abort", accepted: true }));
    const { rerender } = render(ui(mkView(baseSnap())));
    expect(commandIds()).toEqual(expect.arrayContaining(["project.delete.P", "build.runs.refresh", "build.run.refresh", "build.run.abort"]));
    expect(commandIds()).not.toContain("build.plan.reject");
    runCommand("build.run.abort");
    fireEvent.click(within(dialog("Koşuyu iptal et")).getByRole("button", { name: "Koşuyu iptal et" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/abort"))).toBe(true));
    rerender(ui(mkView(baseSnap({ state: "COMPLETED", last_seq_id: 5 }))));
    expect(commandIds()).not.toContain("build.run.abort");
  });

  it("Projeyi sil her proje için komuttur: aktif olmayan projeyi de (önce o projeye geçip) onayla siler", async () => {
    const other: ProjectInfo = { id: "Q", name: "diger", path: "/tmp/diger", added_at: "2026-12-13T10:00:00Z" };
    const { ui, calls, runCommand, commandIds } = setup((_u, init) => (init?.method === "DELETE" ? new Response(null, { status: 204 }) : json(404, { code: "x", message: "x" })), {
      projects: [PROJECT, other],
    });
    render(ui(mkView(null)));
    expect(commandIds()).toEqual(expect.arrayContaining(["project.delete.P", "project.delete.Q"]));
    runCommand("project.delete.Q");
    expect(shellRef.activeProjectId).toBe("Q");
    expect(dialog("Projeyi sil")).toHaveTextContent("“diger” proje kaydı silinsin mi?");
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(within(dialog("Projeyi sil")).getByRole("button", { name: "Kaydı sil" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/api/projects/Q"))).toBe(true));
  });

  it("Koşuyu yenile komutu view.refresh çağırır; koşu listesini yenile listeyi yeniden ister", async () => {
    const refresh = vi.fn();
    const { ui, calls, runCommand } = setup();
    render(ui(mkView(baseSnap(), { refresh })));
    runCommand("build.run.refresh");
    expect(refresh).toHaveBeenCalled();
    const before = calls.filter((c) => c.url.includes("/api/runs?")).length;
    runCommand("build.runs.refresh");
    await waitFor(() => expect(calls.filter((c) => c.url.includes("/api/runs?")).length).toBeGreaterThan(before));
  });

  it("Projeyi sil komutu onay ister; DELETE çağrılır, aktif proje temizlenir", async () => {
    const { ui, calls, runCommand } = setup((_u, init) => (init?.method === "DELETE" ? new Response(null, { status: 204 }) : json(404, { code: "x", message: "x" })));
    render(ui(mkView(null)));
    runCommand("project.delete.P");
    expect(dialog("Projeyi sil")).toHaveTextContent("“demo” proje kaydı silinsin mi?");
    fireEvent.click(within(dialog("Projeyi sil")).getByRole("button", { name: "Kaydı sil" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/api/projects/P"))).toBe(true));
    await waitFor(() => expect(shellRef.activeProjectId).toBeNull());
    expect(shellRef.refreshSeq).toBe(1);
  });

  it("Projeyi sil onayı iptal edilince istek sıfırlanır; yeniden çizimde ya da proje değişince diyalog tekrar açılmaz", async () => {
    const { ui, calls, runCommand } = setup();
    const { rerender } = render(ui(mkView(null)));
    runCommand("project.delete.P");
    expect(shellRef.deleteProjectRequest).toBe("P");
    fireEvent.click(within(dialog("Projeyi sil")).getByRole("button", { name: "Vazgeç" }));
    expect(shellRef.deleteProjectRequest).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    rerender(ui(mkView(baseSnap())));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  });

  it("Projeyi sil onaylanınca (başarıda da hatada da) istek sıfırlanır ve diyalog yeniden açılmaz", async () => {
    const ok = setup((_u, init) => (init?.method === "DELETE" ? new Response(null, { status: 204 }) : json(404, { code: "x", message: "x" })));
    const first = render(ok.ui(mkView(null)));
    ok.runCommand("project.delete.P");
    fireEvent.click(within(dialog("Projeyi sil")).getByRole("button", { name: "Kaydı sil" }));
    await waitFor(() => expect(shellRef.deleteProjectRequest).toBeNull());
    expect(screen.queryByRole("dialog")).toBeNull();
    first.unmount();

    const fail = setup((_u, init) => (init?.method === "DELETE" ? json(500, { code: "x", message: "silinemedi" }) : json(404, { code: "x", message: "x" })));
    render(fail.ui(mkView(null)));
    fail.runCommand("project.delete.P");
    fireEvent.click(within(dialog("Projeyi sil")).getByRole("button", { name: "Kaydı sil" }));
    await waitFor(() => expect(shellRef.deleteProjectRequest).toBeNull());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("Build'den çıkınca (mod ya da görünüm değişince) bekleyen silme isteği düşer; dönünce diyalog açılmaz", () => {
    const { ui, runCommand } = setup();
    render(ui(mkView(null)));
    runCommand("project.delete.P");
    expect(screen.getByRole("dialog", { name: "Projeyi sil" })).toBeInTheDocument();
    act(() => ctxRef.dispatch({ type: "setMode", mode: "ask" }));
    expect(shellRef.deleteProjectRequest).toBeNull();
    act(() => ctxRef.dispatch({ type: "setMode", mode: "build" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    runCommand("project.delete.P");
    act(() => ctxRef.dispatch({ type: "setView", view: "lab" }));
    expect(shellRef.deleteProjectRequest).toBeNull();
    act(() => ctxRef.dispatch({ type: "setView", view: "workspace" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("hiç proje yokken ekleme formu görünür; mevcut API ile eklenir ve proje seçilir", async () => {
    const { ui, calls } = setup((u, init) => (init?.method === "POST" && u.endsWith("/api/projects") ? json(201, { id: "N", name: "yeni", path: "/tmp/yeni", added_at: "2026-12-13T10:00:00Z" }) : json(404, { code: "x", message: "x" })), { projectId: null, runId: null, projects: [] });
    render(ui(mkView(null)));
    fireEvent.change(screen.getByLabelText("Proje yolu"), { target: { value: " /tmp/yeni " } });
    fireEvent.change(screen.getByLabelText("Proje adı"), { target: { value: "yeni" } });
    fireEvent.click(screen.getByRole("button", { name: "Proje ekle" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url.endsWith("/api/projects"))?.body).toEqual({ path: "/tmp/yeni", name: "yeni" }));
    await waitFor(() => expect(shellRef.activeProjectId).toBe("N"));
  });

  it("palette 'Proje ekle' komutunu BuildView tekrar kaydetmez (kabuktaki project.new tek giriş)", () => {
    const { ui, commandIds } = setup(undefined, { projectId: null, runId: null });
    render(ui(mkView(null)));
    expect(commandIds()).not.toContain("build.project.add");
  });

  it("hiç proje yokken ekleme formu kendiliğinden görünür; proje listesi varken proje seçimi sunulur", () => {
    const first = setup(undefined, { projectId: null, runId: null, projects: [] });
    const { unmount } = render(first.ui(mkView(null)));
    expect(screen.getByLabelText("Proje yolu")).toBeInTheDocument();
    unmount();
    const second = setup(undefined, { projectId: null, runId: null });
    render(second.ui(mkView(null)));
    fireEvent.click(screen.getByRole("button", { name: /demo/ }));
    expect(shellRef.activeProjectId).toBe("P");
    expect(screen.getByLabelText("Koşu")).toBeInTheDocument();
  });

  it("görünür düğme sayısı: plan onayı senaryosunda 2 düğme (mod seçici ve istek kutusu ajan panelinde)", () => {
    const plan = { summary: "p", tasks: [] } as unknown as RunSnapshot["plan"];
    const { ui } = setup();
    render(ui(mkView(baseSnap({ state: "AWAITING_PLAN_APPROVAL", plan }))));
    // Orta alanda yalnız Planı Onayla + Revize Et kalır; mod seçici ve istek kutusu ajan panelindedir (ADR-010 P3).
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Planı Onayla", "Revize Et"]);
  });
});

describe("ajan paneli koşu başlatınca liste tazelenir", () => {
  it("kabuk refreshSeq artınca koşu listesi yeniden istenir (ilk çizimde fazladan istek yok)", async () => {
    const { ui, calls } = setup();
    const { rerender } = render(ui(mkView(null)));
    await waitFor(() => expect(calls.filter((c) => c.url.includes("/api/runs?"))).toHaveLength(1));
    act(() => ctxRef.dispatch({ type: "refreshSidebar" }));
    await waitFor(() => expect(calls.filter((c) => c.url.includes("/api/runs?"))).toHaveLength(2));
    rerender(ui(mkView(null)));
    expect(calls.filter((c) => c.url.includes("/api/runs?"))).toHaveLength(2);
  });
});

describe("Esc (ConfirmDialog)", () => {
  it("onay kutusu açıkken Esc kutuyu kapatır; alt sekmeler yerinde kalır", () => {
    const { ui } = setup();
    render(ui(mkView(baseSnap({ state: "ESCALATED" }))));
    fireEvent.click(screen.getByRole("button", { name: "İptal et" }));
    expect(screen.getByRole("dialog", { name: "Koşuyu iptal et" })).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("tablist", { name: "Koşu görünümleri" })).toBeInTheDocument();
  });
});

describe("koşu seçimi sekme açar", () => {
  it("başlıksız (ham koşu kimlikli) açılan koşu sekmesi liste gelince istek metniyle adlanır", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) =>
      String(url).includes("/api/runs?")
        ? json(200, [{ run_id: "R1", project_id: "P", state: "COMPLETED", request: "istek R1", task_count: 0, created_at: "2026-12-13T10:00:00Z" }])
        : json(404, { code: "x", message: "x" }),
    );
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <CommandRegistryContext.Provider value={new CommandRegistry()}>
          <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
            <ShellProvider initial={{ activeProjectId: "P", activeRunId: null }}>
              <Capture registryProjects={[PROJECT]} />
              <BuildView view={mkView(null)} />
            </ShellProvider>
          </ProjectsContext.Provider>
        </CommandRegistryContext.Provider>
      </ApiContext.Provider>,
    );
    act(() => ctxRef.dispatch({ type: "openTab", tab: runTab("P", "R1") }));
    expect(shellRef.tabs[0]?.title).toBe("R1");
    await waitFor(() => expect(shellRef.tabs[0]?.title).toBe("istek R1"));
  });

  it("koşu seçici koşu sekmesi açar (ref.projectId ile) ve koşuyu etkin yapar; boş seçim koşuyu bırakır", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) =>
      String(url).includes("/api/runs?")
        ? json(200, [{ run_id: "R1", project_id: "P", state: "COMPLETED", request: "istek R1", task_count: 0, created_at: "2026-12-13T10:00:00Z" }])
        : json(404, { code: "x", message: "x" }),
    );
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <CommandRegistryContext.Provider value={new CommandRegistry()}>
          <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
            <ShellProvider initial={{ activeProjectId: "P", activeRunId: null }}>
              <Capture registryProjects={[PROJECT]} />
              <BuildView view={mkView(null)} />
            </ShellProvider>
          </ProjectsContext.Provider>
        </CommandRegistryContext.Provider>
      </ApiContext.Provider>,
    );
    expect(shellRef.tabs).toEqual([]);
    await screen.findByTestId("run-item-R1");
    fireEvent.change(screen.getByRole("combobox", { name: "Koşu" }), { target: { value: "R1" } });
    expect(shellRef.activeRunId).toBe("R1");
    expect(shellRef.tabs).toEqual([
      expect.objectContaining({ id: "run:R1", kind: "run", title: "istek R1", ref: { projectId: "P", runId: "R1" } }),
    ]);
    fireEvent.change(screen.getByRole("combobox", { name: "Koşu" }), { target: { value: "" } });
    expect(shellRef.activeRunId).toBeNull();
  });
});

function summary(run_id: string, state: RunSummary["state"]): RunSummary {
  return { run_id, project_id: "P", state, request: `istek ${run_id}`, task_count: 0, created_at: "2026-12-13T10:00:00Z" } as RunSummary;
}

function setupRuns(lists: RunSummary[][]) {
  let call = 0;
  const runCalls: string[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.includes("/api/runs?")) {
      runCalls.push(u);
      return json(200, lists[Math.min(call++, lists.length - 1)]);
    }
    return json(404, { code: "x", message: "x" });
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const ui = (runId: string | null, view: RunView) => (
    <ApiContext.Provider value={client}>
      <CommandRegistryContext.Provider value={new CommandRegistry()}>
        <ProjectsContext.Provider value={{ projects: [PROJECT], loaded: true, error: null }}>
          <ShellProvider initial={{ activeProjectId: "P", activeRunId: runId }}>
            <BuildView view={view} />
          </ShellProvider>
        </ProjectsContext.Provider>
      </CommandRegistryContext.Provider>
    </ApiContext.Provider>
  );
  return { runCalls, ui };
}

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("Koşu seçici canlı güncellenir", () => {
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
    await waitFor(() => expect(runCalls.length).toBeGreaterThan(before));
  });

  it("seçici koşu seçimini kabuğa yazar", async () => {
    const { ui } = setupRuns([[summary("A", "COMPLETED"), summary("B", "COMPLETED")]]);
    render(ui(null, mkView(null)));
    await screen.findByTestId("run-item-B");
    fireEvent.change(screen.getByLabelText("Koşu"), { target: { value: "B" } });
    expect(screen.getByLabelText("Koşu")).toHaveValue("B");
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
    expect(runCalls).toHaveLength(3);
  });
});

describe("İngilizce: Build kartları", () => {
  useEnglish();

  it("Merge kartı İngilizce çizilir; tekil/çoğul bulgu metni", async () => {
    const mk = (n: number) =>
      [
        ev(2, "gate.completed", { scope: "staging", passed: true }),
        ev(3, "verifier.completed", { approved: true, findings: [] }, "T1"),
        ev(4, "run.ready_to_merge", {
          head: "abcdef0123456789",
          applied_tasks: ["T1"],
          minor_findings: Array.from({ length: n }, (_, i) => ({ severity: "minor", file_path: `f${i}.py`, issue: "i", suggested_fix: "x", task_id: "T1" })),
        }),
      ];
    const snap = baseSnap({ state: "AWAITING_MERGE_APPROVAL", tasks: [rec("T1", "APPROVED")] });
    const { ui } = setup((u) => (u.includes("/diff") ? json(200, { diff: "", files: [], truncated: false }) : json(404, { code: "x", message: "x" })));
    const { rerender } = render(ui(mkView(snap, { events: mk(1) })));
    const card = within(screen.getByTestId("merge-card"));
    expect(card.getByTestId("merge-minors")).toHaveTextContent("1 non-blocking finding —");
    rerender(ui(mkView(snap, { events: mk(2) })));
    expect(card.getByTestId("merge-minors")).toHaveTextContent("2 non-blocking findings —");
    expect(card.getByRole("button", { name: "Review diff" })).toBeInTheDocument();
    expectEnglishUi();
  });
});
