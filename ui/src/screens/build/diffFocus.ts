// Değişiklikler paneli (kenar çubuğu) → koşu "Değişiklikler" alt sekmesi: hangi görev/dosyaya odaklanılacağı.
// Kabuk durumuna eklenmez (kalıcı değil, geçici bir istek); `nonce` aynı dosyaya tekrar tıklamayı da yeniler.
import { useSyncExternalStore } from "react";

export interface DiffFocus {
  runId: string;
  taskId: string;
  path: string;
  nonce: number;
}

let current: DiffFocus | null = null;
let seq = 0;
const listeners = new Set<() => void>();

export function setDiffFocus(f: Omit<DiffFocus, "nonce">): void {
  current = { ...f, nonce: ++seq };
  listeners.forEach((l) => l());
}

export function clearDiffFocus(): void {
  current = null;
  listeners.forEach((l) => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

/** Yalnız verilen koşuya ait odak döner. */
export function useDiffFocus(runId: string | null): DiffFocus | null {
  const f = useSyncExternalStore(subscribe, () => current);
  return f && f.runId === runId ? f : null;
}
