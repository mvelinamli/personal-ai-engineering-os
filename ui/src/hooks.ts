// Görüntüleme kancaları: snapshot + canlı olaylar. Durum kararları daemon'da; burada yalnız gösterim.
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiClient, ApiRequestError } from "./api/client";
import type { OSEvent, RunSnapshot } from "./api/types";
import { RunEventStream, type ProbeResult, type RunStreamOptions, type StreamStatus } from "./api/ws";
import { msgText, type MsgRef } from "./i18n";
import { ERROR_CODE_LABEL } from "./lib/labels";

export const ApiContext = createContext<ApiClient | null>(null);

export function useApi(): ApiClient {
  const c = useContext(ApiContext);
  if (!c) throw new Error("ApiContext yok");
  return c;
}

export function errText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    const friendly = ERROR_CODE_LABEL[e.code];
    if (friendly) return `${friendly} [${e.code}]`;
    return `${e.i18n ? msgText(e.i18n) : e.message} [${e.code}]`;
  }
  if (e instanceof Error) return e.message;
  return String(e);
}

/** Saklanan hata: çeviri başvurusu ya da ham hata; metin çizimde (etkin dile göre) üretilir. */
export type ErrRef = MsgRef | { readonly err: unknown };

export function errRefText(r: ErrRef): string {
  return "err" in r ? errText(r.err) : msgText(r);
}

/** Basit async yükleyici: {data, error, loading, reload}. deps değişince eski veri/hata silinir.
 *  Yenilemede (`reload()` ya da `revalidateKey` değişimi) stale-while-revalidate: eski veri
 *  yeni yanıt gelene dek korunur (kenar çubuğu yanıp sönmez); hata olursa veri yine korunur. */
export function useLoader<T>(fn: () => Promise<T>, deps: unknown[], revalidateKey: unknown = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [tick, setTick] = useState(0);
  const run = useCallback(fn, deps);
  const lastRun = useRef(run);
  useEffect(() => {
    if (lastRun.current !== run) {
      lastRun.current = run;
      setData(null);
      setError(null);
    }
    let alive = true;
    setLoading(true);
    run()
      .then((d) => alive && (setData(d), setError(null)))
      .catch((e: unknown) => alive && setError(errText(e)))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [run, tick, revalidateKey]);
  // Kararlı kimlik: zamanlayıcı/efekt bağımlılığı olarak kullanılabilir.
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

/** Sekme görünür mü (`visibilitychange`); gizliyken yoklamalar durur. */
export function usePageVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");
  useEffect(() => {
    const on = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return visible;
}

/** Zaman çizelgesinde tutulan en fazla olay sayısı (eskiler atılır). */
export const MAX_EVENTS = 2000;
const EVENT_FLUSH_MS = 50;

/** Olayları sona ekler, MAX_EVENTS'i aşarsa en eskileri atar. */
export function appendCapped(prev: OSEvent[], add: OSEvent[], max = MAX_EVENTS): OSEvent[] {
  if (add.length === 0) return prev;
  const all = prev.concat(add);
  return all.length > max ? all.slice(all.length - max) : all;
}

export interface RunView {
  snapshot: RunSnapshot | null;
  events: OSEvent[];
  status: StreamStatus;
  statusDetail?: string;
  error: string | null;
  refresh: () => void;
}

/** Seçili koşu: snapshot'ı çeker, WS'e after_seq=0 ile bağlanır (tam zaman çizelgesi),
 *  her olaydan ve her yeniden bağlanmadan sonra snapshot'ı yeniler.
 *  Koşu değişince havadaki eski yanıtlar atılır (yarış yok). */
export function useRunView(
  runId: string | null,
  streamOpts: Pick<RunStreamOptions, "createSocket"> = {},
): RunView {
  const api = useApi();
  const [snapshot, setSnapshot] = useState<RunSnapshot | null>(null);
  const [events, setEvents] = useState<OSEvent[]>([]);
  const [status, setStatus] = useState<StreamStatus>("stopped");
  const [statusDetail, setStatusDetail] = useState<string | undefined>();
  const [error, setError] = useState<string | null>(null);
  const currentRun = useRef<string | null>(runId);
  const createSocket = useRef(streamOpts.createSocket);

  /** Snapshot'ı çeker; yalnız hâlâ seçili koşuya aitse yazar. */
  const fetchSnap = useCallback(
    async (rid: string): Promise<RunSnapshot | null> => {
      try {
        const s = await api.snapshot(rid);
        if (currentRun.current !== rid || s.run_id !== rid) return null;
        setSnapshot(s);
        setError(null);
        return s;
      } catch (e) {
        if (currentRun.current === rid) setError(errText(e));
        throw e;
      }
    },
    [api],
  );

  const load = useCallback(() => {
    if (runId) fetchSnap(runId).catch(() => undefined);
  }, [fetchSnap, runId]);

  useEffect(() => {
    currentRun.current = runId;
    setSnapshot(null);
    setEvents([]);
    setError(null);
    setStatusDetail(undefined);
    if (!runId) {
      setStatus("stopped");
      return;
    }
    let refreshTimer: ReturnType<typeof setTimeout> | null = null;
    let flushTimer: ReturnType<typeof setTimeout> | null = null;
    let buffer: OSEvent[] = [];
    let opens = 0;
    const scheduleRefresh = (ms: number) => {
      if (refreshTimer) clearTimeout(refreshTimer);
      refreshTimer = setTimeout(load, ms);
    };
    const flush = () => {
      flushTimer = null;
      const add = buffer;
      buffer = [];
      setEvents((prev) => appendCapped(prev, add));
    };
    const probe = async (): Promise<ProbeResult> => {
      try {
        await fetchSnap(runId);
        return "ok";
      } catch (e) {
        // 401'de ApiClient onUnauthorized'ı zaten tetikledi (token kapısı).
        if (e instanceof ApiRequestError && e.isUnauthorized) return "unauthorized";
        if (e instanceof ApiRequestError && e.status === 404) return "unknown_run";
        throw e;
      }
    };
    const stream = new RunEventStream({
      httpBase: api.baseUrl,
      runId,
      afterSeq: 0,
      token: () => api.currentToken(),
      probe,
      ...(createSocket.current ? { createSocket: createSocket.current } : {}),
      onEvent: (ev) => {
        buffer.push(ev);
        if (!flushTimer) flushTimer = setTimeout(flush, EVENT_FLUSH_MS);
        scheduleRefresh(300);
      },
      onStatus: (s, d) => {
        setStatus(s);
        setStatusDetail(d);
        if (s === "open" && ++opens > 1) load(); // yeniden bağlanınca kaçırılan durumu yakala
        if (s === "stopped" && d === "unauthorized") api.notifyUnauthorized();
      },
    });
    stream.start();
    // INTERRUPTED koşu hiçbir zaman terminal olay yaymaz: geçmişi aldıktan sonra WS'i kapat.
    fetchSnap(runId)
      .then((s) => {
        if (s?.state === "INTERRUPTED") stream.endSoon("interrupted");
      })
      .catch(() => undefined);
    return () => {
      stream.stop();
      if (refreshTimer) clearTimeout(refreshTimer);
      if (flushTimer) clearTimeout(flushTimer);
    };
  }, [api, runId, load, fetchSnap]);

  return { snapshot, events, status, statusDetail, error, refresh: load };
}
