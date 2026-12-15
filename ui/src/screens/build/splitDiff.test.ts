import { describe, expect, it } from "vitest";
import type { DiffLine } from "../../lib/diff";
import { splitRows } from "./splitDiff";

const l = (kind: DiffLine["kind"], text: string): DiffLine => ({ kind, text });

describe("splitRows", () => {
  it("silinen ve eklenen satırları eşler; fazlası boş hücreyle kalır", () => {
    const rows = splitRows([l("hunk", "@@"), l("del", "a"), l("del", "b"), l("add", "c"), l("context", "x")]);
    expect(rows).toHaveLength(4);
    expect(rows[0]).toMatchObject({ kind: "full" });
    expect(rows[1]).toMatchObject({ kind: "pair", left: { text: "a" }, right: { text: "c" } });
    expect(rows[2]).toMatchObject({ kind: "pair", left: { text: "b" }, right: null });
    expect(rows[3]).toMatchObject({ kind: "pair", left: { text: "x" }, right: { text: "x" } });
  });
  it("yalnız eklemeler sağda, dosya başlığı atlanır", () => {
    const rows = splitRows([l("file", "f"), l("add", "n")]);
    expect(rows).toEqual([{ kind: "pair", left: null, right: l("add", "n") }]);
  });
});
