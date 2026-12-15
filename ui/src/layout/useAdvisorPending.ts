// Sol şerit için "bekleyen Danışman önerisi var mı?" sinyali (Faz 8 C3). Veri: POST /api/lab/advisor/analyze
// (0 token, idempotent; salt okuma niteliğinde, hiçbir şey uygulanmaz). Yoklama seyrektir (>= 60 sn),
// yalnız sayfa görünürken çalışır; görünüm değişince bir kez daha bakılır (Lab'da uygulanan öneri düşsün).
import { useEffect, useState } from "react";
import { useApi, usePageVisible } from "../hooks";

export const ADVISOR_POLL_MS = 60_000;

export function useAdvisorPending(view: string): boolean {
  const api = useApi();
  const visible = usePageVisible();
  const [pending, setPending] = useState(false);
  useEffect(() => {
    if (!visible) return;
    let alive = true;
    const check = () => {
      api
        .labAdvisorAnalyze({ days: 30 })
        .then((r) => {
          if (alive) setPending((r.mutations ?? []).length > 0);
        })
        // Daemon yoksa/hata: nokta durumu değişmez, sessiz kal (hata yüzeyi zaten kabukta).
        .catch(() => {});
    };
    check();
    const t = setInterval(check, ADVISOR_POLL_MS);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [api, visible, view]);
  return pending;
}
