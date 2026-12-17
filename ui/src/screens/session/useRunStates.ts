// Sohbetten başlatılan görevlerin koşu durumu (ADR-012 D4): ilk değer `GET /api/runs/{id}/snapshot`,
// sonrası mevcut `/ws/events` akışından (`run.state_changed` vb.; yeni daemon olayı yok). Oturum görünümü
// başına tek akış; yalnız izlenecek koşu varken bağlanır.
import { useEffect, useMemo, useState } from "react";
import type { OSEvent, RunState } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { useApi } from "../../hooks";
import { EventsStream } from "../../notify/eventsSocket";

const RUN_TYPES = ["run.state_changed", "run.completed", "run.interrupted"] as const;

export function nextRunState(ev: OSEvent): RunState | null {
  if (ev.event_type === "run.completed") return "COMPLETED";
  if (ev.event_type === "run.interrupted") return "INTERRUPTED";
  if (ev.event_type === "run.state_changed" && typeof ev.payload.to === "string") return ev.payload.to as RunState;
  return null;
}

export function useRunStates(
  runIds: readonly string[],
  createSocket?: (url: string) => WsLike,
): Record<string, RunState> {
  const api = useApi();
  const [states, setStates] = useState<Record<string, RunState>>({});
  const key = useMemo(() => [...new Set(runIds)].sort().join(","), [runIds]);

  // İlk durum: snapshot (yalnız henüz bilinmeyen koşular).
  useEffect(() => {
    if (!key) return;
    let live = true;
    for (const id of key.split(",")) {
      if (states[id]) continue;
      api
        .snapshot(id)
        .then((s) => live && setStates((m) => (m[id] ? m : { ...m, [id]: s.state })))
        .catch(() => undefined);
    }
    return () => {
      live = false;
    };
    // yalnız koşu kümesi değişince
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key]);

  useEffect(() => {
    if (!key) return;
    const ids = new Set(key.split(","));
    const stream = new EventsStream({
      httpBase: api.baseUrl,
      token: api.currentToken(),
      types: RUN_TYPES,
      onEvent: (ev) => {
        if (!ids.has(ev.run_id)) return;
        const next = nextRunState(ev);
        if (next) setStates((m) => (m[ev.run_id] === next ? m : { ...m, [ev.run_id]: next }));
      },
      ...(createSocket ? { createSocket } : {}),
    }).start();
    return () => stream.stop();
  }, [api, key, createSocket]);

  return states;
}
