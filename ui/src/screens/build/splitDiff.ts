// Yan yana fark için satır eşleme (saf): silinen/eklenen ardışık satırlar aynı satırda yan yana gelir.
import type { DiffLine } from "../../lib/diff";

export type SplitRow =
  | { kind: "full"; line: DiffLine }
  | { kind: "pair"; left: DiffLine | null; right: DiffLine | null };

export function splitRows(lines: readonly DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let dels: DiffLine[] = [];
  let adds: DiffLine[] = [];
  let notes: DiffLine[] = [];
  const flush = () => {
    const n = Math.max(dels.length, adds.length);
    for (let i = 0; i < n; i++) rows.push({ kind: "pair", left: dels[i] ?? null, right: adds[i] ?? null });
    for (const n of notes) rows.push({ kind: "full", line: n });
    dels = [];
    adds = [];
    notes = [];
  };
  for (const l of lines) {
    if (l.kind === "file") continue;
    if (l.kind === "del") dels.push(l);
    else if (l.kind === "add") adds.push(l);
    // `\ No newline at end of file` silme/ekleme eşlemesini bölmez; çiftlerden sonra gösterilir.
    else if (l.kind === "note" && (dels.length > 0 || adds.length > 0)) notes.push(l);
    else {
      flush();
      if (l.kind === "context") rows.push({ kind: "pair", left: l, right: l });
      else rows.push({ kind: "full", line: l });
    }
  }
  flush();
  return rows;
}
