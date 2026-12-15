// Daemon durumu bandı (Tauri'de, ADR-003): başlangıçta `daemonStatus()`, sonra `aios://daemon-status`
// olayları. starting → "başlatılıyor"; failed/stopped → mesaj + "Yeniden başlat" (`restartDaemon`);
// external → küçük bilgi; ready → gizli. Tarayıcıda (`!isTauri()`) hiçbir şey çizmez.
// `onStatus` her durum değişiminde çağrılır (App token'ı ve veriyi buna göre yeniler).
// Açılıştaki `daemon_status` (ya da dinleyici kaydı) başarısız olursa hata + "Tekrar dene"
// gösterilir ve `onStatusError` çağrılır; böylece App "bağlanılıyor"da takılı kalmaz.
import { useEffect, useRef, useState } from "react";
import { daemonStatus, isTauri, onDaemonStatus, restartDaemon, type DaemonStatus } from "../desktop/bridge";
import { useT, type MsgRef } from "../i18n";
import type { ErrRef } from "../hooks";
import { Button } from "./ui";

export interface DaemonBannerProps {
  onStatus?: (s: DaemonStatus) => void;
  /** Açılış durumu okunamadı (App bağlantı ekranında hata gösterir). */
  onStatusError?: (message: ErrRef) => void;
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function DaemonBanner({ onStatus, onStatusError }: DaemonBannerProps) {
  const t = useT();
  const [status, setStatus] = useState<DaemonStatus | null>(null);
  const [errorRef, setErrorRef] = useState<MsgRef | null>(null);
  const error = errorRef ? t(errorRef.key, errorRef.params) : null;
  const [busy, setBusy] = useState(false);
  // Açılış okuması başarısız oldu: "Tekrar dene" effect'i yeniden koşturur (attempt artar).
  const [initFailed, setInitFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const cb = useRef(onStatus);
  cb.current = onStatus;
  const errCb = useRef(onStatusError);
  errCb.current = onStatusError;

  useEffect(() => {
    if (!isTauri()) return;
    let dead = false;
    let un: (() => void) | null = null;
    let gotEvent = false;
    const apply = (s: DaemonStatus) => {
      if (dead) return;
      setInitFailed(false);
      setStatus(s);
      cb.current?.(s);
    };
    // Önce dinleyici, sonra anlık durum: aradaki olay kaçmaz. Olay anlık yanıttan önce geldiyse
    // (daha yeni) anlık yanıt yok sayılır.
    void onDaemonStatus((s) => {
      gotEvent = true;
      setErrorRef(null);
      apply(s);
    })
      .then((f) => {
        if (dead) f();
        else un = f;
        return daemonStatus();
      })
      .then((s) => {
        if (!gotEvent) apply(s);
      })
      .catch((e: unknown) => {
        if (dead || gotEvent) return;
        const msg: MsgRef = { key: "shell.daemon.statusUnreadable", params: { error: errMsg(e) } };
        setErrorRef(msg);
        setInitFailed(true);
        errCb.current?.(msg);
      });
    return () => {
      dead = true;
      un?.();
    };
  }, [attempt]);

  if (!isTauri()) return null;

  const restart = () => {
    setBusy(true);
    setErrorRef(null);
    restartDaemon()
      .catch((e: unknown) => setErrorRef({ key: "shell.daemon.restartFailed", params: { error: errMsg(e) } }))
      .finally(() => setBusy(false));
  };

  const retryInit = () => {
    setErrorRef(null);
    setInitFailed(false);
    setAttempt((a) => a + 1);
  };

  const state = status?.state;
  if (state === "ready" || (!state && !error)) return null;

  if (state === "external") {
    return (
      <div role="status" className="border-b border-zinc-800 bg-zinc-900 px-4 py-1 text-xs text-zinc-400">
        {t("shell.daemon.external")}
      </div>
    );
  }

  const failed = state === "failed" || state === "stopped";
  return (
    <div
      role={failed || error ? "alert" : "status"}
      className={`flex flex-wrap items-center gap-3 border-b px-4 py-2 text-sm ${
        failed || error ? "border-rose-900 bg-rose-950 text-rose-200" : "border-amber-900 bg-amber-950 text-amber-200"
      }`}
    >
      {state === "starting" && <span>{t("shell.daemon.starting")}</span>}
      {failed && (
        <span>
          {state === "failed" ? t("shell.daemon.failed") : t("shell.daemon.stopped")}
          {status?.message ? `: ${status.message}` : "."}
        </span>
      )}
      {error && <span>{error}</span>}
      {failed && (
        <Button tone="primary" type="button" disabled={busy} onClick={restart}>
          {busy ? t("shell.daemon.restarting") : t("shell.daemon.restart")}
        </Button>
      )}
      {initFailed && !failed && (
        <Button type="button" onClick={retryInit}>
          {t("shell.daemon.retry")}
        </Button>
      )}
    </div>
  );
}
