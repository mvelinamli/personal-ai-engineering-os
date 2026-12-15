// Müfettiş çekmecesi · DAG sekmesi: görevlerin bağımlılık katmanları, durumları, engelleyenler,
// staging ve son işçi adımı. Salt okunur (kararlar akış içi kartlardadır).
import { useMemo } from "react";
import { Empty, Panel } from "../ui";
import { DepsLine } from "../DepsLine";
import { autoEdgesOf, taskDeps, type TaskDeps } from "../../lib/dag";
import { ESCALATION_LABEL, TASK_STATE_LABEL, describeEvent, shortenPaths, stateTone } from "../../lib/labels";
import type { RunView } from "../../hooks";
import { useT } from "../../i18n";

/** Her görevin katmanı: bağımlılığı olmayan 0; aksi halde en uzun üst zincir + 1 (döngüye karşı korumalı). */
export function taskLevels(order: readonly string[], deps: ReadonlyMap<string, TaskDeps>): Map<string, number> {
  const memo = new Map<string, number>();
  const visiting = new Set<string>();
  const known = new Set(order);
  const level = (id: string): number => {
    const hit = memo.get(id);
    if (hit !== undefined) return hit;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const d = deps.get(id);
    const parents = [...(d?.explicit ?? []), ...(d?.auto.map((e) => e.from_task) ?? [])].filter((p) => known.has(p));
    const v = parents.length === 0 ? 0 : 1 + Math.max(...parents.map(level));
    visiting.delete(id);
    memo.set(id, v);
    return v;
  };
  for (const id of order) level(id);
  return memo;
}

export function DagInspector({ view }: { view: RunView }) {
  const tx = useT();
  const snap = view.snapshot;
  const autoEdges = useMemo(() => autoEdgesOf(snap, view.events), [snap, view.events]);
  const deps = useMemo(
    () => taskDeps(snap?.plan?.tasks ?? (snap?.tasks ?? []).map((t) => ({ task_id: t.task_id })), autoEdges),
    [snap, autoEdges],
  );
  const roots = useMemo(
    () =>
      (snap?.tasks ?? [])
        .map((t) => t.worktree_path ?? "")
        .filter(Boolean),
    [snap],
  );
  const lastStep = useMemo(() => {
    const m = new Map<string, { short: string; full: string }>();
    for (const ev of view.events) {
      if (!ev.task_id || ev.event_type !== "task.progress") continue;
      const full = describeEvent(ev);
      m.set(ev.task_id, { short: shortenPaths(full, roots), full });
    }
    return m;
  }, [view.events, roots]);

  if (!snap || snap.tasks.length === 0) return <Empty>{tx("build.dag.empty")}</Empty>;
  const titles = new Map(snap.plan?.tasks.map((t) => [t.task_id, t.title]) ?? []);
  const order = snap.tasks.map((t) => t.task_id);
  const levels = taskLevels(order, deps);
  const maxLevel = Math.max(...order.map((id) => levels.get(id) ?? 0));
  const columns = Array.from({ length: maxLevel + 1 }, (_, l) => snap.tasks.filter((t) => (levels.get(t.task_id) ?? 0) === l));

  return (
    <div className="space-y-4" data-testid="dag">
      {columns.map((tasks, l) => (
        <Panel key={l} title={columns.length > 1 ? tx("build.dag.layer", { n: l + 1 }) : tx("build.dag.tasks")}>
          <ul className="space-y-2">
            {tasks.map((t) => (
              <li key={t.task_id} className="rounded border border-line p-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <code className="shrink-0 text-ink-2">{t.task_id}</code>
                  {titles.get(t.task_id) && (
                    <span className="min-w-0 flex-1 truncate" title={titles.get(t.task_id)}>
                      {titles.get(t.task_id)}
                    </span>
                  )}
                  <span className={`ml-auto shrink-0 whitespace-nowrap text-xs ${stateTone(t.state)}`}>
                    {tx("build.dag.stateAttempt", { state: TASK_STATE_LABEL[t.state] ?? t.state, n: t.attempt })}
                  </span>
                </div>
                <DepsLine deps={deps.get(t.task_id)} testId={`task-deps-${t.task_id}`} />
                {t.state === "BLOCKED_UPSTREAM" && (
                  <p className="text-xs text-ink-2" data-testid={`blocked-${t.task_id}`}>
                    {tx("build.dag.blockedBy", { list: (t.blocked_by ?? []).length > 0 ? (t.blocked_by ?? []).join(", ") : "—" })}
                  </p>
                )}
                {t.state === "STAGING" && (
                  <p className="text-xs text-ink-2" data-testid={`staging-${t.task_id}`}>
                    {tx("build.dag.staging")}
                  </p>
                )}
                {t.staged_commit && t.state === "APPROVED" && (
                  <p className="text-xs text-ink-3">
                    {tx("build.dag.staged")}<code>{t.staged_commit.slice(0, 10)}</code>
                  </p>
                )}
                {t.escalation_reason && (
                  <p className="text-xs text-signal-amber">
                    {ESCALATION_LABEL[t.escalation_reason] ?? t.escalation_reason}
                  </p>
                )}
                {lastStep.get(t.task_id) && (
                  <p className="truncate font-mono text-xs text-ink-3" title={lastStep.get(t.task_id)?.full}>
                    {lastStep.get(t.task_id)?.short}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </Panel>
      ))}
    </div>
  );
}
