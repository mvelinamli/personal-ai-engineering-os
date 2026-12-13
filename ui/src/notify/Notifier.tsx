// Masaüstü bildirimleri: `/ws/events` akışını dinler ve `@tauri-apps/plugin-notification` ile
// bildirim atar (plan onayı, merge onayı, ESCALATED, COMPLETED, INTERRUPTED/ABORTED).
// Tarayıcıda (`!isTauri()`) hiçbir şey yapmaz.
//
// Akış nesnesi bileşen ömrü boyunca tektir: token değişince yeniden bağlanır ama son görülen seq
// korunur, böylece daemon yeniden başlarken (token yazılmadan önce) yazılan `run.interrupted`
// after_seq ile yakalanır (ADR-003 §7). Geçmişten gelenler `backlogSpecs` ile catch-up oturumu
// başına toplam BACKLOG_MAX bildirimle sınırlanır.
import { useEffect, useRef } from "react";
import { isPermissionGranted, requestPermission, sendNotification } from "@tauri-apps/plugin-notification";
import { baseUrl } from "../api/client";
import { isTauri } from "../desktop/bridge";
import { EventsStream } from "./eventsSocket";
import { backlogSpecs, mapEvent, newBacklogBudget, NOTIFY_TYPES, type BacklogBudget, type NotificationSpec } from "./rules";

export interface NotifierProps {
  /** Geçerli daemon token'ı; yoksa bağlanılmaz. */
  token: string | null;
  /**
   * WS açılmadan kapanınca (el sıkışmada 403 → istemci 1006 görür) taze token ister. Tauri'de
   * `TauriTokenProvider.refresh`. Verilmezse yalnız sınırlı backoff ile aynı token denenir.
   */
  refreshToken?: () => Promise<string | null>;
}

export function Notifier({ token, refreshToken }: NotifierProps) {
  const streamRef = useRef<EventsStream | null>(null);
  const refreshRef = useRef(refreshToken);
  refreshRef.current = refreshToken;
  const tokenRef = useRef(token);
  tokenRef.current = token;

  useEffect(() => {
    if (!isTauri()) return;
    let permission: Promise<boolean> | null = null;
    const ensurePermission = (): Promise<boolean> => {
      permission ??= (async () => {
        try {
          if (await isPermissionGranted()) return true;
          return (await requestPermission()) === "granted";
        } catch {
          return false;
        }
      })();
      return permission;
    };
    const notify = (specs: NotificationSpec[]) => {
      if (specs.length === 0) return;
      void ensurePermission().then((ok) => {
        if (ok) specs.forEach((s) => sendNotification({ title: s.title, body: s.body }));
      });
    };
    // Catch-up oturumu başına tek bütçe: kopuşla bölünen partiler toplamda BACKLOG_MAX'ı aşmaz.
    let budget: { session: number; b: BacklogBudget } | null = null;
    const stream = new EventsStream({
      httpBase: baseUrl(),
      token: tokenRef.current,
      types: NOTIFY_TYPES,
      onEvent: (ev) => {
        const spec = mapEvent(ev);
        if (spec) notify([spec]);
      },
      onBacklog: (evs, session) => {
        if (budget?.session !== session) budget = { session, b: newBacklogBudget() };
        notify(backlogSpecs(evs, budget.b));
      },
      refreshToken: () => (refreshRef.current ? refreshRef.current() : Promise.resolve(null)),
    }).start();
    streamRef.current = stream;
    return () => {
      stream.stop();
      streamRef.current = null;
    };
  }, []);

  useEffect(() => {
    streamRef.current?.setToken(token);
  }, [token]);

  return null;
}
