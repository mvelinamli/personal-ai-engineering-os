import { describe, expect, it } from "vitest";
import { resolveSessionProject } from "./chatPrefs";

const A = { id: "a", name: "A" };
const B = { id: "b", name: "B" };

describe("resolveSessionProject (ADR-013 D4)", () => {
  it("etkin proje kayıtlıysa o", () => expect(resolveSessionProject("b", [A, B])).toBe(B));
  it("etkin proje yoksa ilk kayıtlı proje", () => {
    expect(resolveSessionProject(null, [A, B])).toBe(A);
    expect(resolveSessionProject(undefined, [A, B])).toBe(A);
  });
  it("etkin proje kayıtlı değilse ilk proje", () => expect(resolveSessionProject("silinmis", [A, B])).toBe(A));
  it("hiç proje yoksa null (düz sohbet)", () => expect(resolveSessionProject("a", [])).toBeNull());
});
