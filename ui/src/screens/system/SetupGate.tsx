// Kurulum kapısı: `GET /api/health` `mode: "setup"` ise kabuk yerine kurulum ekranı; aksi hâlde çocuklar.
// Sağlık okunamazsa (ağ/eski daemon) normal kabuğa düşülür: kabuk kendi hatalarını gösterir.
import { useEffect, useState, type ReactNode } from "react";
import { useApi } from "../../hooks";
import { SetupScreen } from "./SetupScreen";

type Phase = "checking" | "setup" | "ready";

export function SetupGate({ children }: { children: ReactNode }) {
  const api = useApi();
  const [phase, setPhase] = useState<Phase>("checking");
  useEffect(() => {
    let alive = true;
    api
      .health()
      .then((h) => alive && setPhase(h?.mode === "setup" ? "setup" : "ready"))
      .catch(() => alive && setPhase("ready"));
    return () => {
      alive = false;
    };
  }, [api]);
  if (phase === "checking")
    return (
      <p role="status" className="p-6 text-sm text-ink-3">
        Daemon'a bağlanılıyor…
      </p>
    );
  if (phase === "setup") return <SetupScreen onReady={() => setPhase("ready")} />;
  return <>{children}</>;
}
