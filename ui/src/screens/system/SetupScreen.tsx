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

  const [needsRecheck, setNeedsRecheck] = useState(false);

  /** Sağlığı yeniden okur; yalnız mode==="normal" doğrulanırsa true döner (kabuk yalnız o zaman açılır). */
  async function recheck(autoContinue: boolean): Promise<boolean> {
    setChecking(true);
    setNote(null);
    try {
      const h = await api.health();
      if (h.mode === "normal") {
        setNeedsRecheck(false);
        if (autoContinue) onReady();
        return true;
      }
      setNote("Daemon hâlâ kurulum modunda. Yeniden başlatmanız gerekebilir.");
    } catch {
      setNote("Daemon'a ulaşılamadı. Yeniden başlatıldıysa birkaç saniye sonra tekrar deneyin.");
    } finally {
      setChecking(false);
    }
    setNeedsRecheck(true);
    return false;
  }

  async function start() {
    setPendingContinue(false);
    const r = await run();
    if (!r || r.restart_required) return;
    if (r.mode !== "normal") {
      // Süreç içi geçiş başarısız: ipucu özette gösterilir; yeniden deneme yolu açık kalır.
      setNote("Kurulum modundan çıkılamadı. Aşağıdaki ipucunu inceleyip kurulumu yeniden başlatabilirsiniz.");
      return;
    }
    const hasInfo = (r.hints?.length ?? 0) > 0 || (r.created_files?.length ?? 0) > 0;
    const ok = await recheck(!hasInfo);
    if (ok && hasInfo) setPendingContinue(true);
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
        {(restart || needsRecheck) && (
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
