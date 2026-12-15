import { describe, expect, it } from "vitest";
import { applyLocale } from "../i18n";
import * as L from "./labels";
import { fmtElapsed } from "./runInfo";

const TABLES = Object.entries(L).filter(
  ([k, v]) => k.endsWith("_LABEL") && v !== null && typeof v === "object",
) as [string, Record<string, string>][];

describe("labels i18n", () => {
  it("her etiket tablosu iki dilde de dolu ve anahtar yolu sızdırmaz", () => {
    expect(TABLES.length).toBeGreaterThan(15);
    for (const loc of ["en", "tr"] as const) {
      applyLocale(loc, false);
      for (const [name, table] of TABLES) {
        for (const [key, val] of Object.entries(table)) {
          expect(typeof val, `${name}.${key} (${loc})`).toBe("string");
          expect(val.length, `${name}.${key} (${loc})`).toBeGreaterThan(0);
          expect(val.startsWith("build."), `${name}.${key} (${loc})`).toBe(false);
        }
      }
    }
  });

  it("dil değişince tablolar ve biçimlendiriciler izler", () => {
    applyLocale("en", false);
    expect(L.RUN_STATE_LABEL.COMPLETED).toBe("Completed");
    expect(L.fmtPct(0.73)).toBe("73%");
    expect(L.fmtP(0.5)).toBe("0.500");
    expect(L.fmtOpenDuration(10)).toBe("under 1 min");
    expect(fmtElapsed(3700)).toBe("1h 1m");
    applyLocale("tr", false);
    expect(L.RUN_STATE_LABEL.COMPLETED).toBe("Tamamlandı");
    expect(L.fmtPct(0.73)).toBe("%73");
    expect(L.fmtP(0.5)).toBe("0,500");
    expect(fmtElapsed(3700)).toBe("1sa 1d");
  });

  it("describeEvent İngilizce üretir", () => {
    applyLocale("en", false);
    const ev = { event_type: "run.state_changed", payload: { from: "A", to: "B" }, task_id: null } as never;
    expect(L.describeEvent(ev)).toBe("Run: A → B");
  });
});
