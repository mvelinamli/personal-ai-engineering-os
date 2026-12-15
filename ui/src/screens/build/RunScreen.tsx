// Koşu ekranı (orta alan `run` sekmesi): akış (olaylar + karar kartları) ve alt sekmeler (Görev grafiği ·
// Değişiklikler · AST dilimi · Karar Defteri; durum `runSubTab`). Plan/merge onayı, ESCALATED ve olay akışı
// davranışı eski BuildView akışıyla aynıdır; birleştirme onayı ayrıca `merge` sekmesinde (MergeView) açılabilir.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Command } from "../../commands/registry";
import { useRegisterCommands } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { RunSubTabs } from "../../components/RunSubTabs";
import {
  EscalationCard,
  FoldedLine,
  MergeCard,
  PlanCard,
  PulseRow,
  abortConfirmText,
  skipConfirmText,
} from "../../components/InlineCards";
import { Button, Empty, ErrorNote } from "../../components/ui";
import type { OSEvent, RunSnapshot } from "../../api/types";
import { TERMINAL_RUN_STATES } from "../../api/types";
import { useApi, type RunView } from "../../hooks";
import { t, useT, useTn } from "../../i18n";
import { mergeTab } from "../../layout/tabs";
import { useShell } from "../../layout/shellState";
import { finalGateRed } from "../../lib/dag";
import { describeEvent, fmtTime, shortenPaths } from "../../lib/labels";
import { POST_PLAN_STATES, RUNNING_RUN_STATES } from "../../lib/runInfo";
import { useRunAction } from "./useRunAction";

// --- koşu akışı -------------------------------------------------------------------------------

type Confirm =
  | { kind: "abort" }
  | { kind: "merge" }
  | { kind: "reject" }
  | { kind: "skip"; taskId: string; affected: string[] | null };

function worktreeRoots(snap: RunSnapshot | null): string[] {
  return (snap?.tasks ?? []).map((t) => t.worktree_path ?? "").filter(Boolean);
}

export function RunScreen({ runId, view }: { runId: string; view: RunView }) {
  const api = useApi();
  const tx = useT();
  const tn = useTn();
  const { state: shell, dispatch } = useShell();
  const act = useRunAction(api, view);
  const snap = view.snapshot;
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const openSub = useCallback((tab: "changes" | "graph") => dispatch({ type: "setRunSubTab", tab }), [dispatch]);

  const state = snap?.state;
  const terminal = state ? TERMINAL_RUN_STATES.includes(state) : true;
  const viewRef = useRef(view);
  viewRef.current = view;

  useRegisterCommands(
    useCallback(
      (): Command[] => [
        { id: "build.run.refresh", title: t("build.view.cmdRefreshRun"), group: t("build.view.groupRun"), keywords: t("build.view.kwRefresh").split(", "), run: () => viewRef.current.refresh() },
        ...(state && !terminal
          ? [{ id: "build.run.abort", title: t("build.view.cmdAbort"), group: t("build.view.groupRun"), keywords: t("build.view.kwAbort").split(", "), run: () => setConfirm({ kind: "abort" }) }]
          : []),
        ...(state === "AWAITING_PLAN_APPROVAL"
          ? [{ id: "build.plan.reject", title: t("build.view.cmdReject"), group: t("build.view.groupRun"), keywords: t("build.view.kwReject").split(", "), run: () => setConfirm({ kind: "reject" }) }]
          : []),
      ],
      [state, terminal],
    ),
  );

  const finalRed = useMemo(() => finalGateRed(snap, view.events), [snap, view.events]);

  const confirmSpec = (c: Confirm) => {
    switch (c.kind) {
      case "abort":
        return {
          title: t("build.view.abortTitle"),
          label: t("build.view.abortTitle"),
          tone: "danger" as const,
          text: abortConfirmText(runId, finalRed),
          run: () => act.run((a) => a.abort(runId)),
        };
      case "merge":
        return {
          title: t("build.view.mergeTitle"),
          label: t("build.view.mergeYes"),
          tone: "success" as const,
          text: t("build.view.mergeText"),
          run: () => act.run((a) => a.merge(runId)),
        };
      case "reject":
        return {
          title: t("build.view.rejectTitle"),
          label: t("build.view.rejectTitle"),
          tone: "danger" as const,
          text: t("build.view.rejectText"),
          run: () => act.run((a) => a.rejectPlan(runId)),
        };
      case "skip":
        return {
          title: t("build.view.skipTitle"),
          label: t("build.view.skipTitle"),
          tone: "danger" as const,
          text: skipConfirmText(c.taskId, c.affected),
          run: () => act.run((a) => a.resolveTask(runId, c.taskId, { action: "skip_task" })),
        };
    }
  };

  return (
    <div className="space-y-4">
      <ErrorNote text={view.error ?? act.err} />
      {!snap ? (
        <Empty>{tx("build.view.loading")}</Empty>
      ) : (
        <>
          <div data-testid="run-flow" className="space-y-4">
          <p className="whitespace-pre-wrap break-words text-sm text-ink [overflow-wrap:anywhere]" title={runId}>
            {snap.request}
          </p>
          {view.status !== "open" && view.status !== "stopped" && (
            <p className="text-xs text-ink-3">
              {view.status === "reconnecting" ? tx("build.view.reconnecting") : tx("build.view.connecting")}
            </p>
          )}
          <EventList events={view.events} roots={worktreeRoots(snap)} />
          {snap.plan && POST_PLAN_STATES.includes(snap.state) && (
            <FoldedLine testId="plan-folded">{tn("build.card.plan.folded", snap.plan.tasks.length)}</FoldedLine>
          )}
          {snap.state === "AWAITING_PLAN_APPROVAL" && <PlanCard snap={snap} events={view.events} act={act} />}
          {snap.state === "AWAITING_MERGE_APPROVAL" && shell.activeProjectId && (
            <Button
              onClick={() => {
                if (shell.activeProjectId)
                  dispatch({ type: "openTab", tab: mergeTab(shell.activeProjectId, runId, tx("build.run.mergeTab", { id: runId })) });
              }}
            >
              {tx("build.run.openMerge")}
            </Button>
          )}
          {snap.state === "AWAITING_MERGE_APPROVAL" && (
            <MergeCard
              snap={snap}
              events={view.events}
              act={act}
              onDiff={() => openSub("changes")}
              onRequestMerge={() => setConfirm({ kind: "merge" })}
            />
          )}
          {(snap.state === "ESCALATED" || snap.state === "INTERRUPTED") && (
            <EscalationCard
              snap={snap}
              events={view.events}
              act={act}
              onRequestAbort={() => setConfirm({ kind: "abort" })}
              onRequestSkip={(taskId, affected) => setConfirm({ kind: "skip", taskId, affected })}
            />
          )}
          {RUNNING_RUN_STATES.includes(snap.state) && <PulseRow snap={snap} onDetail={() => openSub("graph")} />}
          {snap.state === "COMPLETED" && <FoldedLine tone="green" testId="run-done">{tx("build.view.doneMerged")}</FoldedLine>}
          {snap.state === "ABORTED" && <FoldedLine tone="red" testId="run-done">{tx("build.view.aborted")}</FoldedLine>}
          </div>
          <RunSubTabs runId={runId} view={view} />
        </>
      )}
      {confirm &&
        (() => {
          const spec = confirmSpec(confirm);
          return (
            <ConfirmDialog
              title={spec.title}
              confirmLabel={spec.label}
              tone={spec.tone}
              onConfirm={async () => {
                await spec.run();
                setConfirm(null);
              }}
              onCancel={() => setConfirm(null)}
            >
              <p className="whitespace-pre-wrap break-words">{spec.text}</p>
            </ConfirmDialog>
          );
        })()}
    </div>
  );
}

/** Kronolojik (eskiden yeniye) sade olay satırları; model/süre/sıra nötr gri. */
function EventList({ events, roots }: { events: OSEvent[]; roots: string[] }) {
  const tx = useT();
  const rootsKey = roots.join("\n");
  const rootList = useMemo(() => (rootsKey ? rootsKey.split("\n") : []), [rootsKey]);
  const endRef = useRef<HTMLLIElement>(null);
  const count = events.length;
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [count]);
  if (events.length === 0) return <p className="text-sm text-ink-3">{tx("build.view.noEvents")}</p>;
  return (
    <ol aria-label={tx("build.view.events")} className="max-h-72 space-y-0.5 overflow-auto font-mono text-xs">
      {events.map((ev) => (
        <EventRow key={ev.seq_id} ev={ev} roots={rootList} />
      ))}
      <li ref={endRef} aria-hidden="true" />
    </ol>
  );
}

function EventRow({ ev, roots }: { ev: OSEvent; roots: string[] }) {
  const full = describeEvent(ev);
  const short = shortenPaths(full, roots);
  return (
    <li className="flex gap-2">
      <span className="w-36 shrink-0 text-ink-3">{fmtTime(ev.timestamp)}</span>
      <span className="min-w-0 break-all text-ink-2" title={short !== full ? full : undefined}>
        {short}
      </span>
    </li>
  );
}
