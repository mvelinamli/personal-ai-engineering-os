// İlk açılış kurulumu (ADR-009 D8): daemon kısıtlı kurulum modundayken kabuğun yerine tek ekran.
// Tek eylem: "Kurulumu başlat" → bootstrap → sağlık yeniden kontrol → normal kabuk (süreç içi geçiş).
import { useState } from "react";
import { Button, ErrorNote } from "../../components/ui";
import { useApi } from "../../hooks";
import { useT } from "../../i18n";
import { BootstrapSummary, useBootstrap } from "./useBootstrap";
import { ConnectionsPanel } from "./ConnectionsPanel";
import { DoctorPanel } from "./DoctorPanel";
import { restartText } from "./systemText";

export function SetupScreen({ onReady }: { onReady: () => void }) {
  const api = useApi();
  const t = useT();
  const { busy, result, error, run } = useBootstrap();
  const [showDoctor, setShowDoctor] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const [needsRecheck, setNeedsRecheck] = useState(false);
  // Adım 2 (ADR-011): bootstrap sonrası isteğe bağlı "modellerinizi bağlayın"; kabuk yalnız buradan açılır.
  const [connectStep, setConnectStep] = useState(false);

  /** Sağlığı yeniden okur; yalnız mode==="normal" doğrulanırsa true döner (sonraki adım yalnız o zaman açılır). */
  async function recheck(): Promise<boolean> {
    setChecking(true);
    setNote(null);
    try {
      const h = await api.health();
      if (h.mode === "normal") {
        setNeedsRecheck(false);
        setConnectStep(true);
        return true;
      }
      setNote(t("system.setup.stillSetup"));
    } catch {
      setNote(t("system.setup.unreachable"));
    } finally {
      setChecking(false);
    }
    setNeedsRecheck(true);
    return false;
  }

  async function start() {
    const r = await run();
    if (!r || r.restart_required) return;
    if (r.mode !== "normal") {
      // Süreç içi geçiş başarısız: ipucu özette gösterilir; yeniden deneme yolu açık kalır.
      setNote(t("system.setup.stuck"));
      return;
    }
    await recheck();
  }

  const restart = result?.restart_required === true;
  return (
    <main className="mx-auto flex min-h-full max-w-[560px] flex-col justify-center gap-6 px-6 py-16">
      <header className="space-y-2">
        <span aria-hidden="true" className="text-xs font-semibold tracking-wide text-ink-3">
          AIOS
        </span>
        <h1 className="text-xl font-semibold text-ink">{t("system.setup.welcome")}</h1>
        <p className="text-sm text-ink-2">
          {t("system.setup.intro")}
        </p>
      </header>

      <ol aria-label={t("system.setup.stepsAria")} className="space-y-2 rounded-lg border border-line bg-surface p-4 text-sm text-ink-2">
        {(["system.setup.step1", "system.setup.step2", "system.setup.step3"] as const).map((k, i) => (
          <li key={k} className="flex gap-3">
            <span aria-hidden="true" className="flex size-5 shrink-0 items-center justify-center rounded-full border border-line text-xs text-ink-3">
              {i + 1}
            </span>
            <span>{t(k)}</span>
          </li>
        ))}
      </ol>

      <div className="space-y-3">
        <Button tone="primary" onClick={() => void start()} disabled={busy || checking || connectStep}>
          {busy ? t("system.setup.installing") : t("system.setup.start")}
        </Button>
        <ErrorNote text={error} />
        {restart && (
          <p role="status" className="rounded border border-signal-amber/40 bg-signal-amber/10 px-2 py-1 text-sm text-signal-amber">
            {restartText()}
          </p>
        )}
        {note && (
          <p role="status" className="text-xs text-ink-3">
            {note}
          </p>
        )}
        {result && <BootstrapSummary result={result} />}
        {(restart || needsRecheck) && (
          <Button onClick={() => void recheck()} disabled={checking}>
            {t("system.setup.recheck")}
          </Button>
        )}
      </div>

      {connectStep && (
        <section aria-label={t("connections.setup.title")} className="space-y-3 border-t border-line pt-4">
          <h2 className="text-base font-semibold text-ink">{t("connections.setup.title")}</h2>
          <p className="text-xs text-ink-3">{t("connections.setup.skipHelp")}</p>
          <ConnectionsPanel />
          <Button tone="primary" onClick={onReady}>
            {t("system.setup.continue")}
          </Button>
        </section>
      )}

      <section className="space-y-3 border-t border-line pt-4" aria-label={t("system.setup.healthAria")}>
        <p className="text-sm text-ink-2">{t("system.setup.previewHelp")}</p>
        {showDoctor ? (
          <DoctorPanel />
        ) : (
          <Button onClick={() => setShowDoctor(true)}>{t("system.doctor.check")}</Button>
        )}
      </section>
      <p className="text-xs text-ink-3">{t("system.setup.mode")}</p>
    </main>
  );
}
