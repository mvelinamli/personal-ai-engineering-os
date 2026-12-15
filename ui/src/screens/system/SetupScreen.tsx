// İlk açılış kurulumu (ADR-009 D8): daemon kısıtlı kurulum modundayken kabuğun yerine tek ekran.
// Tek eylem: "Kurulumu başlat" → bootstrap → sağlık yeniden kontrol → normal kabuk (süreç içi geçiş).
import { useState } from "react";
import { Button, ErrorNote } from "../../components/ui";
import { useApi } from "../../hooks";
import { BootstrapSummary, useBootstrap } from "./useBootstrap";
import { DoctorPanel } from "./DoctorPanel";
import { RESTART_TEXT } from "./systemText";

export function SetupScreen({ onReady }: { onReady: () => void }) {
  const api = useApi();
  const { busy, result, error, run } = useBootstrap();
  const [showDoctor, setShowDoctor] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [pendingContinue, setPendingContinue] = useState(false);
  const [checking, setChecking] = useState(false);

  /** Sağlığı yeniden okur; normal moda geçildiyse devam eder (ipucu varsa önce özet gösterilir). */
  async function recheck(autoContinue: boolean) {
    setChecking(true);
    setNote(null);
    try {
      const h = await api.health();
      if (h.mode === "normal") {
        if (autoContinue) onReady();
        else setPendingContinue(true);
      } else setNote("Daemon hâlâ kurulum modunda. Yeniden başlatmanız gerekebilir.");
    } catch {
      setNote("Daemon'a ulaşılamadı. Yeniden başlatıldıysa birkaç saniye sonra tekrar deneyin.");
    } finally {
      setChecking(false);
    }
  }

  async function start() {
    const r = await run();
    if (!r || r.restart_required) return;
    const hasInfo = (r.hints?.length ?? 0) > 0 || (r.created_files?.length ?? 0) > 0;
    await recheck(!hasInfo);
    if (hasInfo) setPendingContinue(true);
  }

  const restart = result?.restart_required === true;
  return (
    <main className="mx-auto flex min-h-full max-w-[560px] flex-col justify-center gap-6 px-6 py-16">
      <header className="space-y-2">
        <h1 className="text-xl font-semibold text-ink">Kuruluma hoş geldiniz</h1>
        <p className="text-sm text-ink-2">
          Personal AI Engineering OS ilk kez açılıyor. Kurulum, ev dizininizdeki <code className="font-mono text-xs">~/.aios</code> klasörüne
          varsayılan yapılandırma dosyalarını yazar. Var olan hiçbir dosyanın üzerine yazılmaz; hiçbir şey commit edilmez ve hiçbir model
          çağrılmaz.
        </p>
      </header>

      <div className="space-y-3">
        <Button tone="primary" onClick={() => void start()} disabled={busy || checking || pendingContinue}>
          {busy ? "Kuruluyor…" : "Kurulumu başlat"}
        </Button>
        <ErrorNote text={error} />
        {restart && (
          <p role="status" className="rounded border border-signal-amber/40 bg-signal-amber/10 px-2 py-1 text-sm text-signal-amber">
            {RESTART_TEXT}
          </p>
        )}
        {note && (
          <p role="status" className="text-xs text-ink-3">
            {note}
          </p>
        )}
        {result && <BootstrapSummary result={result} />}
        {restart && (
          <Button onClick={() => void recheck(true)} disabled={checking}>
            Yeniden kontrol et
          </Button>
        )}
        {pendingContinue && (
          <Button tone="primary" onClick={onReady}>
            Devam et
          </Button>
        )}
      </div>

      <section className="space-y-3 border-t border-line pt-4" aria-label="Sistem sağlığı">
        <p className="text-sm text-ink-2">İsterseniz önce nelerin eksik olduğunu görebilirsiniz.</p>
        {showDoctor ? (
          <DoctorPanel />
        ) : (
          <Button onClick={() => setShowDoctor(true)}>Sistem sağlığını kontrol et</Button>
        )}
      </section>
    </main>
  );
}
