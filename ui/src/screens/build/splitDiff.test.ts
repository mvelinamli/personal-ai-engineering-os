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
  it("boş girdi boş döner", () => {
    expect(splitRows([])).toEqual([]);
  });
  it("yalnız silme: sağ hücre boş", () => {
    const rows = splitRows([l("del", "a"), l("del", "b")]);
    expect(rows).toEqual([
      { kind: "pair", left: l("del", "a"), right: null },
      { kind: "pair", left: l("del", "b"), right: null },
    ]);
  });
  it("yeni satır notu silme/ekleme eşlemesini bölmez", () => {
    const note = l("note", "\\ No newline at end of file");
    const rows = splitRows([l("del", "a"), note, l("add", "b"), note]);
    expect(rows).toEqual([
      { kind: "pair", left: l("del", "a"), right: l("add", "b") },
      { kind: "full", line: note },
      { kind: "full", line: note },
    ]);
  });
  it("bağlam sonrası not tek başına tam satırdır; parçalar (hunk) eşlemeyi sıfırlar", () => {
    const note = l("note", "\\ No newline at end of file");
    const rows = splitRows([l("context", "x"), note, l("hunk", "@@"), l("del", "a"), l("hunk", "@@"), l("add", "b")]);
    expect(rows.map((r) => r.kind)).toEqual(["pair", "full", "full", "pair", "full", "pair"]);
    expect(rows[3]).toMatchObject({ left: { text: "a" }, right: null });
    expect(rows[5]).toMatchObject({ left: null, right: { text: "b" } });
  });
});
