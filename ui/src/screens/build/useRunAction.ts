// Karar eylemi kilidi: 202 sonrası snapshot değişene dek butonlar kilitli kalır; bu sürede snapshot
// yoklanır (WS kapalı olabilir, ör. INTERRUPTED). Emniyet için ACTION_WAIT_MAX_MS sonra kilit açılır.
import { useEffect, useState } from "react";
import type { ApiClient } from "../../api/client";
import type { RunSnapshot } from "../../api/types";
import { errText, type RunView } from "../../hooks";

export const ACTION_POLL_MS = 1500;
export const ACTION_WAIT_MAX_MS = 30_000;

function snapKey(s: RunSnapshot | null): string {
  return s ? `${s.state}|${s.updated_at}|${s.last_seq_id}` : "";
}

export function useRunAction(api: ApiClient, view: RunView) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const key = snapKey(view.snapshot);
  const waiting = pendingKey !== null && pendingKey === key;
  const refresh = view.refresh;

  useEffect(() => {
    if (pendingKey !== null && pendingKey !== key) setPendingKey(null);
  }, [key, pendingKey]);

  useEffect(() => {
    if (!waiting) return;
    const iv = setInterval(refresh, ACTION_POLL_MS);
    const to = setTimeout(() => setPendingKey(null), ACTION_WAIT_MAX_MS);
    return () => {
      clearInterval(iv);
      clearTimeout(to);
    };
  }, [waiting, refresh]);

  const run = async (fn: (api: ApiClient) => Promise<unknown>) => {
    const before = key;
    setBusy(true);
    setErr(null);
    try {
      await fn(api);
      setPendingKey(before);
      refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  return { busy: busy || waiting, waiting, err, run };
}

export type RunAction = ReturnType<typeof useRunAction>;
