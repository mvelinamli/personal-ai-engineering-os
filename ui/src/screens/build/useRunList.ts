// Seçili projenin koşu listesi: etkin (terminal olmayan) koşu varken periyodik yenilenir,
// sekme gizliyken durur; seçili koşunun canlı durumu listedeki öğeyi günceller.
import { useEffect, useMemo, useRef } from "react";
import type { RunSnapshot, RunState, RunSummary } from "../../api/types";
import { TERMINAL_RUN_STATES } from "../../api/types";
import { useApi, useLoader, usePageVisible } from "../../hooks";

export const RUNS_POLL_MS = 5000;
const SETTLED_RUN_STATES: readonly RunState[] = [...TERMINAL_RUN_STATES, "INTERRUPTED"];

export function useRunList(projectId: string | null, selected: string | null, live: RunSnapshot | null) {
  const api = useApi();
  const runs = useLoader<RunSummary[]>(
    () => (projectId ? api.listRuns({ project_id: projectId }) : Promise.resolve([])),
    [api, projectId],
  );
  const reload = runs.reload;
  const liveState = live?.run_id === selected ? live?.state : undefined;
  const items = useMemo(
    () =>
      (runs.data ?? []).map((r) =>
        live && r.run_id === live.run_id && r.state !== live.state ? { ...r, state: live.state } : r,
      ),
    [runs.data, live],
  );
  const hasActive = items.some((r) => !SETTLED_RUN_STATES.includes(r.state));
  const visible = usePageVisible();

  // Seçili koşunun durumu DEĞİŞİNCE listeyi de tazele (özet alanları için; ilk görüşte değil).
  const prevLive = useRef(liveState);
  useEffect(() => {
    if (prevLive.current !== undefined && liveState !== undefined && prevLive.current !== liveState) reload();
    prevLive.current = liveState;
  }, [liveState, reload]);

  useEffect(() => {
    if (!projectId || !hasActive || !visible) return;
    const iv = setInterval(reload, RUNS_POLL_MS);
    return () => clearInterval(iv);
  }, [projectId, hasActive, visible, reload]);

  return { items, error: runs.error, reload, loaded: runs.data !== null };
}
