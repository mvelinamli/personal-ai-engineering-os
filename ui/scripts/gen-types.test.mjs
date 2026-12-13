import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Üretilen tiplerin (schema.gen.ts, events.gen.ts) daemon şemalarıyla güncel olduğunu denetler.
// uv + daemon ortamı gerektirir; yavaş olduğundan zaman aşımı geniştir.
describe("gen:types --check", () => {
  it("üretilen dosyalar güncel", () => {
    const ui = resolve(dirname(fileURLToPath(import.meta.url)), "..");
    expect(() => execFileSync("node", ["scripts/gen-types.mjs", "--check"], { cwd: ui, stdio: "pipe" })).not.toThrow();
  }, 120_000);
});
