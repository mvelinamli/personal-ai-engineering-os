// Bir koşunun görevlerinin diff'leri (mevcut `taskDiff` ucu; daemon değişikliği yok). Tamamlanmış koşuda
// worktree silinir (404 worktree_not_found): hata değil, `cleaned`.
import { ApiRequestError } from "../../api/client";
import type { RunSnapshot, TaskFileStat } from "../../api/types";
import { useApi, useLoader } from "../../hooks";
import { parseUnifiedDiff, type DiffFile } from "../../lib/diff";

export interface TaskChanges {
  taskId: string;
  files: DiffFile[];
  stats: TaskFileStat[];
  truncated: boolean;
  cleaned: boolean;
  error: string | null;
}

/** Diff'i anlamlı görevler: henüz çalışma alanı açılmamış (PENDING) görevler atlanır. */
export function diffableTaskIds(snap: Pick<RunSnapshot, "tasks"> | null): string[] {
  return (snap?.tasks ?? []).filter((t) => t.state !== "PENDING").map((t) => t.task_id);
}

export function useRunChanges(runId: string | null, taskIds: readonly string[]) {
  const api = useApi();
  const idsKey = taskIds.join("|");
  return useLoader<TaskChanges[]>(async () => {
    if (!runId) return [];
    const res = await Promise.allSettled(taskIds.map((id) => api.taskDiff(runId, id)));
    return res.map((r, i): TaskChanges => {
      const taskId = taskIds[i]!;
      if (r.status === "fulfilled")
        return {
          taskId,
          files: parseUnifiedDiff(r.value.diff),
          stats: r.value.files,
          truncated: r.value.truncated,
          cleaned: false,
          error: null,
        };
      const e = r.reason as unknown;
      if (e instanceof ApiRequestError && e.code === "worktree_not_found")
        return { taskId, files: [], stats: [], truncated: false, cleaned: true, error: null };
      return { taskId, files: [], stats: [], truncated: false, cleaned: false, error: e instanceof Error ? e.message : String(e) };
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, runId, idsKey]);
}
