// Kurulum kapısı: `GET /api/health` `mode: "setup"` ise kabuk yerine kurulum ekranı; aksi hâlde çocuklar.
// Sağlık okunamazsa kısa, sınırlı yeniden denemeden sonra sakin bir hata durumu ve "Yeniden dene" gösterilir.
import { useEffect, useState, type ReactNode } from "react";
import { Button } from "../../components/ui";
import { useApi } from "../../hooks";
import { useT } from "../../i18n";
import { SetupScreen } from "./SetupScreen";

type Phase = "checking" | "setup" | "ready" | "unreachable";
const MAX_TRIES = 3;
const BACKOFF_MS = [400, 1200];

export function SetupGate({ children }: { children: ReactNode }) {
  const api = useApi();
  const t = useT();
  const [phase, setPhase] = useState<Phase>("checking");
  const [attempt, setAttempt] = useState(0); // elle yeniden deneme sayacı
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setPhase("checking");
    const tryOnce = (n: number) => {
      api
        .health()
        .then((h) => alive && setPhase(h?.mode === "setup" ? "setup" : "ready"))
        .catch(() => {
          if (!alive) return;
          if (n + 1 < MAX_TRIES) timer = setTimeout(() => tryOnce(n + 1), BACKOFF_MS[n] ?? 1200);
          else setPhase("unreachable");
        });
    };
    tryOnce(0);
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [api, attempt]);
  if (phase === "unreachable")
    return (
      <main className="mx-auto flex min-h-full max-w-[560px] flex-col justify-center gap-3 px-6 py-16">
        <p role="status" className="text-sm text-ink-2">
          {t("system.gate.unreachable")}
        </p>
        <div>
          <Button onClick={() => setAttempt((a) => a + 1)}>{t("system.gate.retry")}</Button>
        </div>
      </main>
    );
  if (phase === "checking")
    return (
      <p role="status" className="p-6 text-sm text-ink-3">
        {t("system.gate.connecting")}
      </p>
    );
  if (phase === "setup") return <SetupScreen onReady={() => setPhase("ready")} />;
  return <>{children}</>;
}
