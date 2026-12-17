// Sohbetten başlatılan görevlerin koşu durumu (ADR-012 D4): mevcut `/ws/events` akışı (`run.state_changed`
// vb.; yeni daemon olayı yok) + `GET /api/runs/{id}/snapshot`. Oturum görünümü başına TEK akış; ilk
// izlenecek koşu görülünce açılır, unmount'ta kapanır. Yeni koşu eklenince akış yeniden açılmaz, yalnız
// süzgeç kümesi güncellenir (P2-F m3).
//
// Boşluk koruması: anlık görüntü her bağlantının `hello`'sundan SONRA alınır (ilk bağlantı ve her yeniden
// bağlanma; izlenen tüm koşular tazelenir), böylece snapshot ile akış arasında kaçan geçiş kalmaz. İstek
// sürerken aynı koşu için olay gelirse (olay daha yenidir) dönen anlık görüntü yok sayılır. Anlık görüntü
// alınamazsa durum "unknown" olur (sonsuz yükleme yok); sonraki olay ya da yeniden bağlanma düzeltir.
import { useEffect, useMemo, useRef, useState } from "react";
import type { OSEvent, RunState } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { useApi } from "../../hooks";
import { EventsStream } from "../../notify/eventsSocket";

const RUN_TYPES = ["run.state_changed", "run.completed", "run.interrupted"] as const;

export type RunStateView = RunState | "unknown";

export function nextRunState(ev: OSEvent): RunState | null {
  if (ev.event_type === "run.completed") return "COMPLETED";
  if (ev.event_type === "run.interrupted") return "INTERRUPTED";
  if (ev.event_type === "run.state_changed" && typeof ev.payload.to === "string") return ev.payload.to as RunState;
  return null;
}

export function useRunStates(
  runIds: readonly string[],
  createSocket?: (url: string) => WsLike,
): Record<string, RunStateView> {
  const api = useApi();
  const [states, setStates] = useState<Record<string, RunStateView>>({});
  const key = useMemo(() => [...new Set(runIds)].sort().join(","), [runIds]);
  const ids = useRef<Set<string>>(new Set());
  /** Koşu başına olay sayacı: anlık görüntü isteğinden sonra olay geldiyse yanıt bayattır. */
  const eventGen = useRef<Map<string, number>>(new Map());
  const helloSeen = useRef(false);
  const alive = useRef(true);
  const createRef = useRef(createSocket);
  createRef.current = createSocket;
  const [streamWanted, setStreamWanted] = useState(false);

  const fetchSnapshot = useRef((id: string) => {
    const gen = eventGen.current.get(id) ?? 0;
    api
      .snapshot(id)
      .then((s) => {
        if (!alive.current || (eventGen.current.get(id) ?? 0) !== gen) return;
        setStates((m) => (m[id] === s.state ? m : { ...m, [id]: s.state }));
      })
      .catch(() => {
        if (!alive.current || (eventGen.current.get(id) ?? 0) !== gen) return;
        setStates((m) => (m[id] && m[id] !== "unknown" ? m : { ...m, [id]: "unknown" }));
      });
  });

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // Süzgeç kümesi güncellenir; akış zaten `hello` aldıysa yeni koşunun durumu hemen çekilir.
  useEffect(() => {
    const next = new Set(key ? key.split(",") : []);
    const added = [...next].filter((id) => !ids.current.has(id));
    ids.current = next;
    if (next.size > 0) setStreamWanted(true);
    if (helloSeen.current) for (const id of added) fetchSnapshot.current(id);
  }, [key]);

  // Tek akış: ilk koşu görülünce açılır, unmount'ta kapanır.
  useEffect(() => {
    if (!streamWanted) return;
    helloSeen.current = false;
    const stream = new EventsStream({
      httpBase: api.baseUrl,
      token: api.currentToken(),
      types: RUN_TYPES,
      onHello: () => {
        helloSeen.current = true;
        for (const id of ids.current) fetchSnapshot.current(id);
      },
      onEvent: (ev) => {
        if (!ids.current.has(ev.run_id)) return;
        const next = nextRunState(ev);
        if (!next) return;
        eventGen.current.set(ev.run_id, (eventGen.current.get(ev.run_id) ?? 0) + 1);
        setStates((m) => (m[ev.run_id] === next ? m : { ...m, [ev.run_id]: next }));
      },
      ...(createRef.current ? { createSocket: createRef.current } : {}),
    }).start();
    return () => stream.stop();
  }, [api, streamWanted]);

  return states;
}
