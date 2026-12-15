// Küçük yayın kanalı: ajan panelindeki `useSession` defter revizyonu değişince, orta alandaki
// Karar Defteri/spec sekmesi (ayrı bileşen ağacı) haberdar olup HTTP ile tazelenir. Durum tutmaz.
type Listener = (sessionId: string) => void;
const listeners = new Set<Listener>();

export function emitLedgerChanged(sessionId: string): void {
  for (const l of [...listeners]) l(sessionId);
}

export function onLedgerChanged(l: Listener): () => void {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

// Orta alan sekmesinde geri alma (revert) yapılınca ajan panelindeki defter satırı tazelensin diye ayrı kanal
// (`emitLedgerChanged` panelin kendi yayınıdır; aynı kanalı dinlemek döngü yaratırdı).
const revertListeners = new Set<Listener>();

export function emitLedgerReverted(sessionId: string): void {
  for (const l of [...revertListeners]) l(sessionId);
}

export function onLedgerReverted(l: Listener): () => void {
  revertListeners.add(l);
  return () => {
    revertListeners.delete(l);
  };
}
