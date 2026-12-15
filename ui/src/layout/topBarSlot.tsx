// Üst çubuk bağlamsal eylem yuvası (Faz 8 C2): ekranlar kendi durumuna bağlı tekil eylemi
// `<TopBarAction>` ile yuvaya portal eder (AppShell'in `topBarAction` prop'u statik düğüm içindir).
import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";

export const TopBarSlotContext = createContext<HTMLElement | null>(null);

/** Çocuklarını üst çubuğun sağ yuvasına çizer; yuva yoksa (yalıtılmış test) hiçbir şey çizmez. */
export function TopBarAction({ children }: { children: ReactNode }) {
  const slot = useContext(TopBarSlotContext);
  return slot ? createPortal(children, slot) : null;
}
