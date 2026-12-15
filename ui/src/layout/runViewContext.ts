// Etkin koşunun görünümü (snapshot + canlı olaylar): `Shell` (App.tsx) sağlar, alt panel tüketir.
// Sağlayıcı yoksa (yalıtılmış kabuk testleri) `null`: alt panel "etkin koşu yok" gösterir.
import { createContext, useContext } from "react";
import type { RunView } from "../hooks";

export const RunViewContext = createContext<RunView | null>(null);

export function useActiveRunView(): RunView | null {
  return useContext(RunViewContext);
}
