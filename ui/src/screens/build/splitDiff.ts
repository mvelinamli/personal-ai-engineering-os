// Yan yana fark için satır eşleme (saf): silinen/eklenen ardışık satırlar aynı satırda yan yana gelir.
import type { DiffLine } from "../../lib/diff";

export type SplitRow =
  | { kind: "full"; line: DiffLine }
  | { kind: "pair"; left: DiffLine | null; right: DiffLine | null };

export function splitRows(lines: readonly DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let dels: DiffLine[] = [];
  let adds: DiffLine[] = [];
  const flush = () => {
    const n = Math.max(dels.length, adds.length);
    for (let i = 0; i < n; i++) rows.push({ kind: "pair", left: dels[i] ?? null, right: adds[i] ?? null });
    dels = [];
    adds = [];
  };
  for (const l of lines) {
    if (l.kind === "file") continue;
    if (l.kind === "del") dels.push(l);
    else if (l.kind === "add") adds.push(l);
    else {
      flush();
      if (l.kind === "context") rows.push({ kind: "pair", left: l, right: l });
      else rows.push({ kind: "full", line: l });
    }
  }
  flush();
  return rows;
}
