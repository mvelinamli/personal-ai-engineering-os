import { describe, expect, it } from "vitest";
import type { OSEvent } from "../api/types";
import { deriveProblems, eventLevel } from "./problems";

let seq = 0;
const ev = (event_type: OSEvent["event_type"], payload: Record<string, unknown>, task_id: string | null = null): OSEvent => ({
  event_type,
  payload,
  run_id: "r",
  seq_id: ++seq,
  task_id,
  timestamp: "2026-12-15T10:00:00Z",
});

describe("deriveProblems", () => {
  it("her görevde yalnız son doğrulayıcı bulgularını tutar", () => {
    const f = (issue: string) => ({ severity: "major", file_path: "a.ts", issue, suggested_fix: "" });
    const p = deriveProblems(null, [
      ev("verifier.completed", { findings: [f("eski")] }, "t1"),
      ev("verifier.completed", { findings: [f("yeni")] }, "t1"),
    ]);
    expect(p.map((x) => x.text)).toEqual(["yeni"]);
  });

  it("ready_to_merge minor bulguları, aynı bulgu doğrulayıcıdan geldiyse yinelenmez", () => {
    const f = { severity: "minor", file_path: "a.ts", line_hint: 3, issue: "x", suggested_fix: "" };
    const p = deriveProblems(null, [
      ev("verifier.completed", { findings: [f] }, "t1"),
      ev("run.ready_to_merge", { minor_findings: [{ ...f, task_id: "t1" }, { ...f, issue: "y" }] }),
    ]);
    expect(p.map((x) => x.text)).toEqual(["x", "y"]);
    expect(p[0]).toMatchObject({ level: "warn", severity: "minor", file: "a.ts", line: 3 });
  });

  it("eventLevel: kapı hatası error, reddedilen doğrulama warn, diğerleri info", () => {
    expect(eventLevel(ev("gate.completed", { passed: false }))).toBe("error");
    expect(eventLevel(ev("verifier.completed", { approved: false }))).toBe("warn");
    expect(eventLevel(ev("plan.proposed", {}))).toBe("info");
  });
});
