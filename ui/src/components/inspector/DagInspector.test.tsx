import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { OSEvent, RunSnapshot } from "../../api/types";
import type { RunView } from "../../hooks";
import { DagInspector, taskLevels } from "./DagInspector";
import { taskDeps } from "../../lib/dag";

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
const mkView = (snapshot: RunSnapshot | null, events: OSEvent[] = []): RunView => ({
  snapshot,
  events,
  status: "open",
  error: null,
  refresh: () => {},
});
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

describe("DagInspector (ADR-005 D12)", () => {
  it("BLOCKED_UPSTREAM rozeti, engelleyen listesi, depends_on ve STAGING görünümü", () => {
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
    render(<DagInspector view={mkView(snap)} />);
    expect(screen.getByTestId("blocked-W2")).toHaveTextContent(/^engelleyen: W1$/);
    expect(screen.getAllByText(/Üst görev bekleniyor/)).toHaveLength(3);
    expect(screen.queryByTestId("blocked-W1")).toBeNull();
    expect(screen.getByTestId("task-deps-W2")).toHaveTextContent("bağımlı: W1");
    // W3'ün W2 bağımlılığı otomatik kenar: asıl bağımlılık olarak görünmez.
    expect(screen.getByTestId("task-deps-W3")).toHaveTextContent("otomatik sıralı: W2");
    expect(screen.getByTestId("task-deps-W3")).not.toHaveTextContent("bağımlı:");
    expect(screen.queryByTestId("task-deps-W5")).toBeNull();
    expect(screen.getByTestId("staging-W5")).toBeInTheDocument();
    expect(screen.getByText(/Staging'e uygulanıyor/)).toBeInTheDocument();
  });

  it("görevler bağımlılık katmanlarına ayrılır; son işçi adımı ve worktree yolu kısaltması", () => {
    const root = "/Users/u/.aios/worktrees/proj/A/W1";
    const snap = baseSnap({
      plan,
      tasks: [rec("W1", "WORKING", { worktree_path: root }), rec("W2", "PENDING"), rec("W5", "PENDING")],
    });
    const ev: OSEvent = {
      seq_id: 5,
      timestamp: "2026-12-13T10:00:00Z",
      run_id: "A",
      task_id: "W1",
      event_type: "task.progress",
      payload: { role: "worker", kind: "file_change", summary: `Edit ${root}/src/a.py` },
    };
    render(<DagInspector view={mkView(snap, [ev])} />);
    expect(screen.getByText("Katman 1")).toBeInTheDocument();
    expect(screen.getByText("Katman 2")).toBeInTheDocument();
    expect(screen.getByText("Görev W1: Edit src/a.py")).toHaveAttribute("title", `Görev W1: Edit ${root}/src/a.py`);
  });

  it("taskLevels en uzun üst zinciri sayar ve döngüde takılmaz", () => {
    const deps = taskDeps(
      [
        { task_id: "A", depends_on: ["C"] },
        { task_id: "B", depends_on: ["A"] },
        { task_id: "C", depends_on: ["B"] },
        { task_id: "D" },
      ],
      [],
    );
    const lv = taskLevels(["A", "B", "C", "D"], deps);
    expect(lv.get("D")).toBe(0);
    expect(lv.size).toBe(4);
  });

  it("görev yoksa boş durum", () => {
    render(<DagInspector view={mkView(null)} />);
    expect(screen.getByText("Henüz görev yok.")).toBeInTheDocument();
  });
});
