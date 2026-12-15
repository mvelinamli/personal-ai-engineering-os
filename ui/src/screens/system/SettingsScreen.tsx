// Ayarlar / Sistem Sağlığı görünümü (ADR-009 D9, D11): açılışta doctor; sağlayıcı devre durumu;
// idempotent bootstrap.
import { useState } from "react";
import type { OSEvent } from "../../api/types";
import { ProviderHealthBar } from "../../components/ProviderHealthBar";
import { Button, ErrorNote } from "../../components/ui";
import { useShellState } from "../../layout/shellState";
import { DoctorPanel } from "./DoctorPanel";
import { RESTART_TEXT } from "./systemText";
import { BootstrapSummary, useBootstrap } from "./useBootstrap";

export function SettingsScreen({ events, runId }: { events: OSEvent[]; runId: string | null }) {
  const { doctorSeq } = useShellState();
  const { busy, result, error, run } = useBootstrap();
  // Bootstrap'ten sonra teşhis yeniden çalışsın.
  const [afterBootstrap, setAfterBootstrap] = useState(0);
  return (
    <section aria-label="Ayarlar" className="space-y-8">
      <h2 className="text-base font-semibold text-ink">Ayarlar / Sistem Sağlığı</h2>

      <section aria-label="Sistem teşhisi" className="space-y-3">
        <h3 className="text-sm font-medium text-ink">Sistem teşhisi</h3>
        <DoctorPanel runSeq={doctorSeq * 1000 + afterBootstrap} />
      </section>

      <section aria-label="Kurulum" className="space-y-3">
        <h3 className="text-sm font-medium text-ink">Kurulum</h3>
        <p className="text-xs text-ink-3">
          Eksik <code className="font-mono">~/.aios</code> dosyalarını üretir. Var olan dosyalara dokunmaz; istediğiniz kadar çalıştırabilirsiniz.
        </p>
        <Button
          disabled={busy}
          onClick={() =>
            void run().then((r) => {
              if (r) setAfterBootstrap((n) => n + 1);
            })
          }
        >
          {busy ? "Çalışıyor…" : "Eksik yapıyı oluştur (bootstrap)"}
        </Button>
        <ErrorNote text={error} />
        {result?.restart_required && (
          <p role="status" className="text-sm text-signal-amber">
            {RESTART_TEXT}
          </p>
        )}
        {result && <BootstrapSummary result={result} />}
      </section>

      <section aria-label="Sağlayıcılar" className="space-y-3">
        <h3 className="text-sm font-medium text-ink">Sağlayıcı durumu</h3>
        <ProviderHealthBar events={events} runId={runId} />
      </section>
    </section>
  );
}
