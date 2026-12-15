// Bölge ayırıcı: işaretçiyle sürükleme + klavye (ok tuşları, Home/End). Bağımlılık yok.
// Genişlik/yükseklik CSS değişkeniyle uygulanır: `element.style.setProperty` (CSSOM; CSP `style-src 'self'`
// satır içi `style=` özniteliğini engeller, CSSOM'u engellemez).
import { useEffect, useRef, type KeyboardEvent, type RefObject } from "react";
import { clampSize, SIZE_LIMITS, type SizeRegion } from "./shellState";

export const RESIZE_KEY_STEP = 16;

interface Props {
  label: string;
  region: SizeRegion;
  /** `x`: dikey çubuk (yatay sürükleme); `y`: yatay çubuk (dikey sürükleme). */
  axis: "x" | "y";
  /** Pozitif imleç farkının büyüttüğü yön: +1 (sol panel) / -1 (sağ ya da alt panel: sola/yukarı büyür). */
  sign: 1 | -1;
  value: number;
  /** Yalnız daraltan üst sınır (alt panel için pencere yüksekliğinin %50'si). */
  max?: number;
  /** CSS değişkeninin uygulanacağı öğe ve değişken adı. */
  target: RefObject<HTMLElement | null>;
  cssVar: string;
  onChange: (value: number) => void;
}

export function Resizer({
  label,
  region,
  axis,
  sign,
  value,
  max,
  target,
  cssVar,
  onChange,
}: Props) {
  const cleanup = useRef<(() => void) | null>(null);
  useEffect(() => () => cleanup.current?.(), []);

  const apply = (v: number) => {
    const next = clampSize(region, v, max);
    target.current?.style.setProperty(cssVar, `${next}px`);
    onChange(next);
  };

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    cleanup.current?.();
    const start = axis === "x" ? e.clientX : e.clientY;
    const startVal = value;
    const move = (ev: MouseEvent) => {
      const pos = axis === "x" ? ev.clientX : ev.clientY;
      apply(startVal + sign * (pos - start));
    };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      cleanup.current = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
    cleanup.current = stop;
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const grow = axis === "x" ? "ArrowRight" : "ArrowDown";
    const shrink = axis === "x" ? "ArrowLeft" : "ArrowUp";
    let next: number | null = null;
    if (e.key === grow) next = value + sign * RESIZE_KEY_STEP;
    else if (e.key === shrink) next = value - sign * RESIZE_KEY_STEP;
    else if (e.key === "Home") next = SIZE_LIMITS[region].min;
    else if (e.key === "End") next = max ?? SIZE_LIMITS[region].max;
    if (next === null) return;
    e.preventDefault();
    apply(Number.isFinite(next) ? next : SIZE_LIMITS[region].def);
  };

  const hi = Math.max(
    SIZE_LIMITS[region].min,
    Math.min(SIZE_LIMITS[region].max, max ?? Number.POSITIVE_INFINITY),
  );
  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label={label}
      aria-orientation={axis === "x" ? "vertical" : "horizontal"}
      aria-valuenow={value}
      aria-valuemin={SIZE_LIMITS[region].min}
      aria-valuemax={Number.isFinite(hi) ? hi : value}
      data-resizer={region}
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      className={`shrink-0 bg-line hover:bg-ink-3 focus-visible:bg-ink-3 focus-visible:outline-none ${
        axis === "x" ? "w-px cursor-col-resize px-[2px] bg-clip-content" : "h-px cursor-row-resize py-[2px] bg-clip-content"
      }`}
    />
  );
}
