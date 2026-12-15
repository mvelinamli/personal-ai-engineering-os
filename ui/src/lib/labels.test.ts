import { describe, expect, it } from "vitest";
import type { OSEvent } from "../api/types";
import { circuitReason, describeEvent, describeTriage, fmtCountdown, fmtOpenDuration, fmtP, fmtRatio, shortenPaths } from "./labels";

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
      "Görev T1: Sağlayıcı devresi açıldı · p · ulaşılamıyor",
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

describe("sağlayıcı sağlığı etiketleri", () => {
  it("geri sayımı m:ss / s:mm:ss biçimler, negatifi 0 sayar", () => {
    expect(fmtCountdown(59.2)).toBe("1:00");
    expect(fmtCountdown(5)).toBe("0:05");
    expect(fmtCountdown(3700)).toBe("1:01:40");
    expect(fmtCountdown(-3)).toBe("0:00");
  });

  it("kota nedeni türüyle, diğerleri hata türüyle yazılır", () => {
    expect(circuitReason("quota_limit", "rate")).toBe("oran sınırı");
    expect(circuitReason("quota_limit", "window")).toBe("kota penceresi");
    expect(circuitReason("quota_limit", null)).toBe("kota");
    expect(circuitReason("auth_error", null)).toBe("giriş gerekli");
    expect(circuitReason("yeni_tur", null)).toBe("yeni_tur");
  });

  it("bilinmeyen pool türü ham yazılır", () => {
    expect(describeEvent(progress({ type: "pool.circuit_closed", provider: "g", reason: "none" }))).toBe(
      "Sağlayıcı devresi kapandı · g · —",
    );
    expect(describeEvent(progress({ type: "pool.yeni", provider: "g" }))).toBe("pool.yeni · g");
  });
});

describe("pool.shadow_no_fallback", () => {
  it("olay etiketi gösterilir", () => {
    expect(describeEvent(progress({ type: "pool.shadow_no_fallback", provider: "p", reason: "timeout" }, "T1"))).toBe(
      "Görev T1: Gölge çağrısı yedek sağlayıcıya geçirilmedi · p · zaman aşımı",
    );
  });
});

describe("lab sayı biçimleri", () => {
  it("fmtP, fmtRatio, fmtOpenDuration", () => {
    expect(fmtP(0.0321)).toBe("0,032");
    expect(fmtP(0.0001)).toBe("< 0,001");
    expect(fmtP(null)).toBe("—");
    expect(fmtRatio(1.25)).toBe("1,25×");
    expect(fmtOpenDuration(30)).toBe("1 dk'dan az");
    expect(fmtOpenDuration(600)).toBe("10 dk");
  });
});

describe("oturum hata kodları", () => {
  it("API hata kodlarını Türkçe mesaja eşler", async () => {
    const { ERROR_CODE_LABEL, sessionErrorKindLabel } = await import("./labels");
    for (const code of [
      "turn_in_progress",
      "critique_in_progress",
      "session_deleting",
      "no_cross_family",
      "already_promoted",
      "message_too_large",
      "too_many_turns",
      "shutting_down",
    ]) {
      expect(ERROR_CODE_LABEL[code], code).toMatch(/\S/);
    }
    expect(ERROR_CODE_LABEL.turn_in_progress).toContain("üretiliyor");
    expect(ERROR_CODE_LABEL.no_cross_family).toContain("model ailesi");
    expect(sessionErrorKindLabel("quota_limit")).toContain("kota");
    expect(sessionErrorKindLabel("daemon_restart")).toContain("yeniden başladı");
    expect(sessionErrorKindLabel("tuhaf")).toContain("tuhaf");
    expect(sessionErrorKindLabel(null)).toMatch(/başarısız/);
  });

  it("errText kodu eşleyip köşeli parantezle gösterir", async () => {
    const { errText } = await import("../hooks");
    const { ApiRequestError } = await import("../api/client");
    expect(errText(new ApiRequestError(409, "turn_in_progress", "x"))).toBe(
      "Bu oturumda bir yanıt hâlâ üretiliyor; bitmesini bekleyin ya da iptal edin. [turn_in_progress]",
    );
    expect(errText(new ApiRequestError(413, "message_too_large", "x"))).toContain("Mesaj çok uzun");
    expect(errText(new ApiRequestError(500, "bilinmeyen_kod", "ham"))).toBe("ham [bilinmeyen_kod]");
  });
});
