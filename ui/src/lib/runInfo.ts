// Koşu görünümü için küçük saf türetmeler (gösterim; karar daemon'dadır). I/O, saat, rastgelelik yok.
import { t } from "../i18n";
import type { OSEvent, ReviewFinding, RunSnapshot, RunState, TaskState } from "../api/types";

export type MinorFinding = ReviewFinding & { task_id?: string };

export interface ReadyToMerge {
  head: string | null;
  applied: string[];
  minors: MinorFinding[];
}

/** Son `run.ready_to_merge` olayının yükü (yoksa boş). */
export function readyToMerge(events: readonly OSEvent[]): ReadyToMerge {
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev?.event_type !== "run.ready_to_merge") continue;
    const p = ev.payload;
    return {
      head: typeof p.head === "string" ? p.head : null,
      applied: Array.isArray(p.applied_tasks) ? (p.applied_tasks as unknown[]).map(String) : [],
      minors: Array.isArray(p.minor_findings) ? (p.minor_findings as MinorFinding[]) : [],
    };
  }
  return { head: null, applied: [], minors: [] };
}

/** Aktif olarak ajan/işçi çalıştıran görev durumları (nabız satırı sayacı). */
const ACTIVE_TASK_STATES: readonly TaskState[] = [
  "WORKTREE_READY",
  "WORKING",
  "PRECHECK",
  "AUTOFIX",
  "GATE_CHECKING",
  "COMPRESSING_ERR",
  "VERIFYING",
  "RETRY_CHECK",
  "STAGING",
];

export function activeTaskCount(snap: RunSnapshot | null): number {
  return (snap?.tasks ?? []).filter((t) => ACTIVE_TASK_STATES.includes(t.state)).length;
}

/** Koşu, onay/karar beklemeyen ve henüz bitmemiş (yürüyen) bir durumda mı? */
export const RUNNING_RUN_STATES: readonly RunState[] = [
  "INTAKE",
  "TRIAGING",
  "FAST_PATH",
  "PLANNING",
  "EXECUTING_TASKS",
  "INTEGRATING",
];

/** Plan onaylandıktan sonraki durumlar (plan kartı tek satırlık özete katlanır). */
export const POST_PLAN_STATES: readonly RunState[] = [
  "EXECUTING_TASKS",
  "INTEGRATING",
  "AWAITING_MERGE_APPROVAL",
  "COMPLETED",
];

/** Saniyeyi `41s` / `3d 2s` / `1sa 4d` biçimler. */
export function fmtElapsed(totalSec: number): string {
  const s = Math.max(0, Math.floor(totalSec));
  if (s < 60) return t("build.fmt.elapsedS", { s });
  const m = Math.floor(s / 60);
  if (m < 60) return t("build.fmt.elapsedMS", { m, s: s % 60 });
  return t("build.fmt.elapsedHM", { h: Math.floor(m / 60), m: m % 60 });
}
