// Pencere genişliği (kırılımlar için): `resize` dinler. Test ortamında `window.innerWidth` taklit edilir.
import { useEffect, useState } from "react";

export const BREAKPOINT_SIDEBAR = 1200;
export const BREAKPOINT_CENTER = 900;

export function useViewportWidth(): number {
  const [w, setW] = useState(() =>
    typeof window === "undefined" ? 1440 : window.innerWidth,
  );
  useEffect(() => {
    const on = () => setW(window.innerWidth);
    on();
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return w;
}
