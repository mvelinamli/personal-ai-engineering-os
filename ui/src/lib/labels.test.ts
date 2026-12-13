import { describe, expect, it } from "vitest";
import type { OSEvent } from "../api/types";
import { describeEvent, describeTriage, shortenPaths } from "./labels";

const progress = (payload: Record<string, unknown>, task_id: string | null = null): OSEvent => ({
  seq_id: 1,
  timestamp: "2026-12-13T10:00:00Z",
  run_id: "r",
  task_id,
  event_type: "task.progress",
  payload,
});

describe("describeEvent task.progress", () => {
  it("kept_worktrees uyarısını gösterir", () => {
    expect(describeEvent(progress({ kind: "warning", kept_worktrees: ["/w/a", "/w/b"] }))).toContain("/w/a, /w/b");
  });

  it("summary yoksa pool olayının type/provider/reason'ını kullanır", () => {
    expect(describeEvent(progress({ type: "pool.circuit_opened", provider: "p", reason: "unavailable" }, "T1"))).toBe(
      "Görev T1: pool.circuit_opened · p · unavailable",
    );
    expect(describeEvent(progress({ kind: "warning", summary: "özet" }))).toBe("özet");
  });
});

describe("triage özeti", () => {
  it("ham (kırpılmış, çitli) JSON'u okunur satıra çevirir", () => {
    const raw =
      '```json\n{"category": "bugfix", "complexity": "simple", "fast_path_eligible": true, "estimated_files": 1, "rationale": "uzun gerekç…';
    expect(describeEvent(progress({ role: "triage", kind: "message", summary: raw }))).toBe(
      "Triage: kategori bugfix · karmaşıklık basit · hızlı yol evet",
    );
    expect(describeTriage('{"category":"feature","fast_path_eligible":false}')).toBe(
      "Triage: kategori feature · hızlı yol hayır",
    );
  });

  it("JSON değilse ya da triage değilse ham özet kalır", () => {
    expect(describeEvent(progress({ role: "triage", kind: "thinking", summary: "düşünüyor" }))).toBe("düşünüyor");
    expect(describeEvent(progress({ role: "worker", summary: '{"category":"x"}' }, "T1"))).toBe(
      'Görev T1: {"category":"x"}',
    );
  });
});

describe("shortenPaths", () => {
  it("worktree köküne göreli yazar; en uzun kök önce", () => {
    const roots = ["/h/.aios/worktrees/p/r1/T1", "/h/.aios/worktrees/p/r1/T10/"];
    expect(shortenPaths("Edit /h/.aios/worktrees/p/r1/T1/src/a.py", roots)).toBe("Edit src/a.py");
    expect(shortenPaths("Read /h/.aios/worktrees/p/r1/T10/b.ts", roots)).toBe("Read b.ts");
    expect(shortenPaths("korundu: /h/.aios/worktrees/p/r1/T1", roots)).toBe("korundu: /h/.aios/worktrees/p/r1/T1");
    expect(shortenPaths("değişmez", [])).toBe("değişmez");
  });
});

const ev = (event_type: OSEvent["event_type"], payload: Record<string, unknown>, task_id: string | null = null): OSEvent => ({
  seq_id: 1,
  timestamp: "2026-12-13T10:00:00Z",
  run_id: "r",
  task_id,
  event_type,
  payload,
});

describe("describeEvent Faz 6B (ADR-005)", () => {
  it("BLOCKED_UPSTREAM öz-olayı engelleyen güncellemesi olarak yazılır", () => {
    expect(
      describeEvent(ev("task.state_changed", { from: "BLOCKED_UPSTREAM", to: "BLOCKED_UPSTREAM", blocked_by: ["W1", "W3"] }, "W4")),
    ).toBe("Görev W4: engelleyen güncellendi: W1, W3");
    expect(describeEvent(ev("task.state_changed", { from: "PENDING", to: "BLOCKED_UPSTREAM", blocked_by: ["W1"] }, "W2"))).toBe(
      "Görev W2: PENDING → BLOCKED_UPSTREAM (engelleyen: W1)",
    );
    expect(describeEvent(ev("task.state_changed", { from: "BLOCKED_UPSTREAM", to: "PENDING", blocked_by: [] }, "W2"))).toBe(
      "Görev W2: BLOCKED_UPSTREAM → PENDING",
    );
  });

  it("staging kapısı görevli/son kapı ayrımı; eski integration da son kapı", () => {
    expect(describeEvent(ev("gate.completed", { scope: "staging", passed: true }, "W2"))).toBe("Kapı (staging, W2): geçti");
    expect(describeEvent(ev("gate.completed", { scope: "staging", passed: false, failed_gate: "test" }))).toBe(
      "Son kapı (staging): kırmızı test",
    );
    expect(describeEvent(ev("gate.completed", { scope: "integration", passed: true }))).toBe("Son kapı (entegrasyon): geçti");
    expect(describeEvent(ev("gate.completed", { passed: true }, "W1"))).toBe("Kapı W1: geçti");
  });

  it("gate_modified_tracked uyarısını gösterir (M6)", () => {
    expect(describeEvent(progress({ kind: "warning", gate_modified_tracked: ["a.py", "b/c.ts"] }, "W1"))).toBe(
      "Görev W1: Kapı izlenen dosyaları değiştirdi, geri alındı: a.py, b/c.ts",
    );
    expect(describeEvent(progress({ kind: "warning", gate_modified_tracked: ["a.py"] }))).toBe(
      "Kapı izlenen dosyaları değiştirdi, geri alındı: a.py",
    );
  });
});
