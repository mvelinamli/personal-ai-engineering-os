import { describe, expect, it } from "vitest";
import type { OSEvent, RunSnapshot } from "../api/types";
import {
  autoEdgesOf,
  describeAutoEdge,
  downstreamOf,
  finalGateRed,
  isFinalGate,
  stagingRecoveryCommand,
  taskDeps,
} from "./dag";

const edge = { from_task: "W2", to_task: "W3", patterns: ["src/**"] };

describe("dag yardımcıları", () => {
  it("otomatik kenar asıl bağımlılıktan ayrılır (depends_on'a yazılmışsa da)", () => {
    const deps = taskDeps(
      [
        { task_id: "W1", depends_on: [] },
        { task_id: "W2", depends_on: ["W1"] },
        { task_id: "W3", depends_on: ["W1", "W2"] },
      ],
      [edge],
    );
    expect(deps.get("W3")).toEqual({ explicit: ["W1"], auto: [edge] });
    expect(deps.get("W2")).toEqual({ explicit: ["W1"], auto: [] });
    expect(describeAutoEdge(edge)).toBe("W2 → W3 (ortak dosya: src/**)");
  });

  it("alt görevler geçişli ve görev sırasında; otomatik kenarlar da sayılır", () => {
    const deps = taskDeps(
      [
        { task_id: "W1" },
        { task_id: "W2", depends_on: ["W1"] },
        { task_id: "W3" },
        { task_id: "W4", depends_on: ["W3"] },
        { task_id: "W5" },
      ],
      [edge],
    );
    const order = ["W1", "W2", "W3", "W4", "W5"];
    expect(downstreamOf("W1", deps, order)).toEqual(["W2", "W3", "W4"]);
    expect(downstreamOf("W5", deps, order)).toEqual([]);
  });

  it("auto_edges önce snapshot'tan, yoksa son plan.proposed yükünden okunur", () => {
    const snap = { auto_edges: [] } as unknown as RunSnapshot;
    const proposed: OSEvent = {
      seq_id: 2,
      timestamp: "t",
      run_id: "r",
      task_id: null,
      event_type: "plan.proposed",
      payload: { auto_edges: [edge, { bozuk: true }] },
    };
    expect(autoEdgesOf(snap, [proposed])).toEqual([edge]);
    expect(autoEdgesOf({ auto_edges: [{ from_task: "A", to_task: "B" }] } as unknown as RunSnapshot, [proposed])).toEqual([
      { from_task: "A", to_task: "B", patterns: [] },
    ]);
    expect(autoEdgesOf(null, [])).toEqual([]);
  });

  it("isFinalGate: staging+task_id yok ya da eski integration", () => {
    const g = (task_id: string | null, scope?: string): OSEvent => ({
      seq_id: 1,
      timestamp: "t",
      run_id: "r",
      task_id,
      event_type: "gate.completed",
      payload: { scope, passed: true },
    });
    expect(isFinalGate(g(null, "staging"))).toBe(true);
    expect(isFinalGate(g(null, "integration"))).toBe(true);
    expect(isFinalGate(g("W1", "staging"))).toBe(false);
    expect(isFinalGate(g("W1"))).toBe(false);
  });

  it("finalGateRed: yalnız ESCALATED koşu ve en son son-kapı olayı kırmızıyken", () => {
    const g = (seq: number, passed: boolean, task_id: string | null = null, scope = "staging"): OSEvent => ({
      seq_id: seq,
      timestamp: "t",
      run_id: "r",
      task_id,
      event_type: "gate.completed",
      payload: { scope, passed },
    });
    const snap = (state: RunSnapshot["state"]) => ({ state }) as RunSnapshot;
    expect(finalGateRed(snap("ESCALATED"), [g(1, false)])).toBe(true);
    expect(finalGateRed(snap("ESCALATED"), [g(1, false, null, "integration")])).toBe(true);
    expect(finalGateRed(snap("ESCALATED"), [g(1, false), g(2, true)])).toBe(false);
    expect(finalGateRed(snap("ESCALATED"), [g(1, false, "W1")])).toBe(false); // görev staging kapısı
    expect(finalGateRed(snap("ABORTED"), [g(1, false)])).toBe(false);
    expect(finalGateRed(null, [g(1, false)])).toBe(false);
    expect(stagingRecoveryCommand("abc")).toBe("git branch kurtarma/abc aios/abc/_staging");
  });

  it("stagingRecoveryCommand yalnız güvenli runId biçiminde komut üretir", () => {
    expect(stagingRecoveryCommand("0f3a_b-c")).toBe("git branch kurtarma/0f3a_b-c aios/0f3a_b-c/_staging");
    expect(stagingRecoveryCommand("a".repeat(64))).not.toBeNull();
    for (const bad of ["", "A", "-x", "_x", "a b", "a;rm -rf ~", "a$(id)", "a/b", "a".repeat(65), "a\n"]) {
      expect(stagingRecoveryCommand(bad)).toBeNull();
    }
  });
});
