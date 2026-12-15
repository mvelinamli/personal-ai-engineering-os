// Çıkış onayı: `aios://quit-requested` gelince etkin koşu varsa uyarır; onaylanırsa
// `confirmQuit()`. Etkin koşu yoksa (ya da daemon erişilemezse) doğrudan `confirmQuit()`.
// Daemon `external` ise uygulama onu durdurmaz: koşular sürer, uyarı gösterilmeden çıkılır.
// Denetim (durum + listRuns) QUIT_CHECK_TIMEOUT_MS ile sınırlıdır; aşılırsa doğrudan çıkılır.
// `confirm_quit` daemon'un temiz kapanmasını 35 sn'ye kadar bekleyebilir: bu sürede "Kapanıyor…"
// gösterilir ve düğmeler devre dışıdır. Tarayıcıda (`!isTauri()`) hiçbir şey yapmaz.
// Olay gelir gelmez (denetimden ve meşgul kontrolünden önce) olaydaki kimlikle `ackQuitRequest(id)`
// çağrılır: Rust o kimlikle ack görmezse 10 sn sonra webview'ı ölü sayıp onaysız çıkar (ADR-003 §6).
import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import type { RunState } from "../api/types";
import { t as translate, useT, useTn, type MsgRef } from "../i18n";
import { ackQuitRequest, confirmQuit, daemonStatus, isTauri, onQuitRequested } from "./bridge";

export interface QuitGuardProps {
  /** Token yoksa null: etkin koşu sorgulanamaz. */
  api: ApiClient | null;
}

const INACTIVE: readonly RunState[] = ["COMPLETED", "ABORTED", "ESCALATED", "INTERRUPTED"];
export const QUIT_CHECK_TIMEOUT_MS = 4000;
export const externalNote = (): string => translate("system.quit.externalNote");

/** Söz `signal` iptal edilince reddedilir (alttaki istek iptal edilemiyorsa bile beklenmez). */
function withAbort<T>(p: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) return Promise.reject(new Error(translate("system.quit.timeout")));
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new Error(translate("system.quit.timeout")));
    signal.addEventListener("abort", onAbort, { once: true });
    p.then(resolve, reject).finally(() => signal.removeEventListener("abort", onAbort));
  });
}

type Decision = { kind: "quit"; external: boolean } | { kind: "warn"; active: number };

async function decide(api: ApiClient | null, signal: AbortSignal): Promise<Decision> {
  const st = await withAbort(daemonStatus(), signal).catch(() => null);
  if (st?.state === "external") return { kind: "quit", external: true };
  if (!api) return { kind: "quit", external: false };
  const runs = await withAbort(api.listRuns(), signal);
  const n = runs.filter((r) => !INACTIVE.includes(r.state)).length;
  return n === 0 ? { kind: "quit", external: false } : { kind: "warn", active: n };
}

export function QuitGuard({ api }: QuitGuardProps) {
  const t = useT();
  const tn = useTn();
  const [active, setActive] = useState<number | null>(null);
  const [quitting, setQuitting] = useState(false);
  const [errorRef, setErrorRef] = useState<MsgRef | null>(null);
  const error = errorRef ? t(errorRef.key, errorRef.params) : null;
  const [external, setExternal] = useState(false);
  const busy = useRef(false);
  const apiRef = useRef(api);
  apiRef.current = api;

  const quit = () => {
    if (busy.current) return;
    busy.current = true;
    setQuitting(true);
    setErrorRef(null);
    confirmQuit().catch((e: unknown) => {
      busy.current = false;
      setQuitting(false);
      setActive(null);
      setErrorRef({ key: "system.quit.failed", params: { message: e instanceof Error ? e.message : String(e) } });
    });
  };

  useEffect(() => {
    if (!isTauri()) return;
    let un: (() => void) | null = null;
    let dead = false;
    let checking = false;
    void onQuitRequested((id) => {
      ackQuitRequest(id).catch(() => {}); // ack başarısızsa Rust yedeği 10 sn sonra çıkar
      if (busy.current || checking) return;
      checking = true;
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), QUIT_CHECK_TIMEOUT_MS);
      decide(apiRef.current, ctl.signal)
        .then((d) => {
          if (d.kind === "warn") {
            setExternal(false);
            setActive(d.active);
          } else {
            setExternal(d.external);
            quit();
          }
        })
        .catch(() => quit()) // daemon erişilemez ya da zaman aşımı
        .finally(() => {
          clearTimeout(timer);
          checking = false;
        });
    }).then((f) => {
      if (dead) f();
      else un = f;
    });
    return () => {
      dead = true;
      un?.();
    };
  }, []);

  if (!isTauri() || (active === null && !quitting && error === null)) return null;
  return (
    <div role="dialog" aria-modal="true" aria-label={t("system.quit.aria")} className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="max-w-md rounded-lg bg-zinc-900 p-5 text-zinc-100 shadow-xl">
        {active !== null && (
          <p>{tn("system.quit.active", active)}</p>
        )}
        {quitting && (
          <p role="status" className={active !== null ? "mt-2 text-sm text-zinc-400" : ""}>
            {external ? t("system.quit.closingExternal", { note: externalNote() }) : t("system.quit.closing")}
          </p>
        )}
        {error && (
          <p role="alert" className="text-sm text-rose-400">
            {error}
          </p>
        )}
        <div className="mt-4 flex justify-end gap-2">
          <button
            type="button"
            className="rounded bg-zinc-700 px-3 py-1 disabled:opacity-40"
            disabled={quitting}
            onClick={() => {
              setActive(null);
              setErrorRef(null);
            }}
          >
            {error ? t("system.quit.close") : t("system.quit.cancel")}
          </button>
          {active !== null && (
            <button
              type="button"
              className="rounded bg-rose-600 px-3 py-1 disabled:opacity-40"
              disabled={quitting}
              onClick={quit}
            >
              {t("system.quit.confirm")}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
