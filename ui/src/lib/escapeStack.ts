// Esc yığını (Faz 8 C1): palet, onay iletişim kutusu ve müfettiş çekmecesi aynı Esc tuşunu
// paylaşır; yalnız EN ÜSTTEKİ katman kapanır. Sıra: önce öncelik (modal > çekmece), eşitse
// sonradan açılan üstte. Tek bir document (capture) dinleyicisi vardır; üstteki katman olayı
// yutar (başka dinleyiciler/üst katmanlar tetiklenmez). Yığın boşsa Esc'e dokunulmaz.
import { useLayoutEffect, useRef } from "react";

/** Modal katmanlar (palet, onay kutusu) çekmecenin üstündedir. */
export const ESC_PRIORITY = { drawer: 1, modal: 2 } as const;

interface Layer {
  priority: number;
  seq: number;
  handler: () => void;
}

const layers: Layer[] = [];
let seqCounter = 0;
let installed = false;

function onKeyDown(e: KeyboardEvent) {
  if (e.key !== "Escape" || e.isComposing) return;
  const top = layers[layers.length - 1];
  if (!top) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  top.handler();
}

/** Katmanı yığına koyar; dönen işlev kaldırır. */
export function pushEscapeLayer(handler: () => void, priority: number = ESC_PRIORITY.modal): () => void {
  const layer: Layer = { priority, seq: seqCounter++, handler };
  layers.push(layer);
  layers.sort((a, b) => a.priority - b.priority || a.seq - b.seq);
  if (!installed) {
    document.addEventListener("keydown", onKeyDown, true);
    installed = true;
  }
  return () => {
    const i = layers.indexOf(layer);
    if (i >= 0) layers.splice(i, 1);
    if (layers.length === 0 && installed) {
      document.removeEventListener("keydown", onKeyDown, true);
      installed = false;
    }
  };
}

/** `active` iken Esc yığınında yer alır; `handler` her render'da yenilenebilir. */
export function useEscapeLayer(active: boolean, handler: () => void, priority: number = ESC_PRIORITY.modal): void {
  const ref = useRef(handler);
  ref.current = handler;
  // Layout efekti: katman, kutunun DOM'a girdiği commit'te yığındadır (pasif efekt gecikirse Esc kaçardı).
  useLayoutEffect(() => {
    if (!active) return;
    return pushEscapeLayer(() => ref.current(), priority);
  }, [active, priority]);
}
