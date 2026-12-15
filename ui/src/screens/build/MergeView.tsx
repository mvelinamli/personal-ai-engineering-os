// Birleştirme görünümü (orta alan `merge` sekmesi): koşunun görev diff'leri yan yana / tek sütun, engellemeyen
// bulgular, birleştir / reddet. Onay akışı koşu akışındaki MergeCard ile aynı uçları ve onay metinlerini kullanır.
// "Reddet" = koşuyu iptal (daemon'da ayrı reddetme ucu yok; ADR-010).
import { Fragment, useMemo, useRef, useState } from "react";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { abortConfirmText } from "../../components/InlineCards";
import { MinorFindings } from "../../components/inspector/DiffInspector";
import { Button, Empty, ErrorNote } from "../../components/ui";
import { useApi, type RunView } from "../../hooks";
import { t, useT } from "../../i18n";
import { finalGateRed } from "../../lib/dag";
import { DIFF_LINE_CLASS, type DiffFile } from "../../lib/diff";
import { RUN_STATE_LABEL } from "../../lib/labels";
import { readyToMerge } from "../../lib/runInfo";
import { splitRows } from "./splitDiff";
import { useRunAction } from "./useRunAction";
import { useRunChanges } from "./useRunChanges";

type Layout = "split" | "unified";

export function MergeView({ runId, view }: { runId: string; view: RunView }) {
  const api = useApi();
  const tx = useT();
  const rootRef = useRef<HTMLDivElement>(null);
  const act = useRunAction(api, view);
  const snap = view.snapshot;
  const ready = useMemo(() => readyToMerge(view.events), [view.events]);
  const taskIds = useMemo(
    () => (ready.applied.length > 0 ? ready.applied : (snap?.tasks ?? []).filter((x) => x.state === "APPROVED").map((x) => x.task_id)),
    [ready.applied, snap?.tasks],
  );
  const changes = useRunChanges(runId, taskIds);
  const [layout, setLayout] = useState<Layout>("split");
  const [confirm, setConfirm] = useState<"merge" | "abort" | null>(null);
  const finalRed = useMemo(() => finalGateRed(snap, view.events), [snap, view.events]);
  const awaiting = snap?.state === "AWAITING_MERGE_APPROVAL";
  const groups = changes.data ?? [];
  const entries = groups.flatMap((g) => g.files.map((f) => ({ taskId: g.taskId, file: f })));
  const allCleaned = groups.length > 0 && groups.every((g) => g.cleaned);

  const spec =
    confirm === "merge"
      ? { title: t("build.view.mergeTitle"), label: t("build.view.mergeYes"), tone: "success" as const, text: t("build.view.mergeText"), run: () => act.run((a) => a.merge(runId)) }
      : confirm === "abort"
        ? { title: t("build.view.abortTitle"), label: t("build.view.abortTitle"), tone: "danger" as const, text: abortConfirmText(runId, finalRed), run: () => act.run((a) => a.abort(runId)) }
        : null;

  return (
    <div ref={rootRef} data-testid="merge-view" className="space-y-4">
      <ErrorNote text={view.error ?? act.err ?? changes.error} />
      <header className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-medium text-ink">{tx("build.merge.heading")}</h2>
        <span className="text-xs text-ink-3">{tx("build.merge.run", { id: runId })}</span>
        <div role="group" aria-label={tx("build.merge.layout")} className="ml-auto flex gap-1">
          {(["split", "unified"] as const).map((l) => (
            <Button key={l} aria-pressed={layout === l} tone={layout === l ? "primary" : "neutral"} onClick={() => setLayout(l)}>
              {tx(l === "split" ? "build.merge.sideBySide" : "build.merge.unified")}
            </Button>
          ))}
        </div>
        <Button tone="danger" disabled={!awaiting || act.busy} title={tx("build.merge.rejectNote")} onClick={() => setConfirm("abort")}>
          {tx("build.merge.reject")}
        </Button>
        <Button tone="success" disabled={!awaiting || act.busy} onClick={() => setConfirm("merge")}>
          {tx("build.merge.approve")}
        </Button>
      </header>
      {snap && !awaiting && (
        <p role="status" className="text-xs text-ink-3">
          {tx("build.merge.notReady", { state: RUN_STATE_LABEL[snap.state] ?? snap.state })}
        </p>
      )}
      {ready.minors.length > 0 && <MinorFindings findings={ready.minors} />}
      {entries.length > 0 && (
        <nav aria-label={tx("build.merge.files")} className="flex flex-wrap gap-2 text-xs">
          {entries.map(({ taskId, file }) => (
            <button
              key={`${taskId}:${file.path}`}
              type="button"
              onClick={() => {
                const key = `merge-${taskId}-${file.path}`;
                const el = Array.from(rootRef.current?.querySelectorAll<HTMLElement>("[data-merge-anchor]") ?? []).find((n) => n.dataset.mergeAnchor === key);
                el?.scrollIntoView?.({ block: "start" });
              }}
              className="rounded border border-line px-2 py-0.5 text-ink-2 hover:text-ink"
            >
              {file.path}
            </button>
          ))}
        </nav>
      )}
      {changes.loading && groups.length === 0 && <Empty>{tx("build.merge.loading")}</Empty>}
      {allCleaned && <p role="status" className="text-xs text-ink-3">{tx("build.merge.cleaned")}</p>}
      {!changes.loading && !allCleaned && entries.length === 0 && <Empty>{tx("build.merge.noChanges")}</Empty>}
      {groups.some((g) => g.truncated) && <p className="text-xs text-signal-amber">{tx("build.merge.truncated")}</p>}
      <div className="space-y-4">
        {entries.map(({ taskId, file }) => (
          <MergeFile key={`${taskId}:${file.path}`} anchor={`merge-${taskId}-${file.path}`} taskId={taskId} file={file} layout={layout} />
        ))}
      </div>
      {spec && (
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
      )}
    </div>
  );
}

function MergeFile({ anchor, taskId, file, layout }: { anchor: string; taskId: string; file: DiffFile; layout: Layout }) {
  const tx = useT();
  const rows = useMemo(() => splitRows(file.lines), [file]);
  const body = useMemo(() => file.lines.filter((l) => l.kind !== "file"), [file]);
  return (
    <div data-merge-anchor={anchor} data-testid="merge-file" className="overflow-hidden rounded border border-line">
      <div className="flex items-center justify-between gap-2 bg-white/10 px-2 py-1 text-xs">
        <span className="min-w-0 break-all">
          <code>{file.path}</code> <span className="text-ink-3">{taskId}</span>
        </span>
        <span className="shrink-0">
          <span className="text-signal-green">+{file.added}</span> <span className="text-signal-red">-{file.deleted}</span>
        </span>
      </div>
      {layout === "unified" ? (
        <pre className="overflow-x-auto text-xs leading-5">
          {body.map((l, i) => (
            <div key={i} className={`flex ${DIFF_LINE_CLASS[l.kind]}`}>
              <span className="w-10 shrink-0 select-none pr-1 text-right text-ink-3">{l.oldNo ?? ""}</span>
              <span className="w-10 shrink-0 select-none pr-2 text-right text-ink-3">{l.newNo ?? ""}</span>
              <span className="whitespace-pre">{l.text}</span>
            </div>
          ))}
        </pre>
      ) : (
        <div data-testid="merge-split" className="grid grid-cols-2 overflow-x-auto font-mono text-xs leading-5">
          <div className="border-b border-line px-2 text-ink-3">{tx("build.merge.before")}</div>
          <div className="border-b border-l border-line px-2 text-ink-3">{tx("build.merge.after")}</div>
          {rows.map((r, i) =>
            r.kind === "full" ? (
              <div key={i} className={`col-span-2 whitespace-pre px-2 ${DIFF_LINE_CLASS[r.line.kind]}`}>
                {r.line.text}
              </div>
            ) : (
              <Fragment key={i}>
                <div className={`flex ${r.left ? DIFF_LINE_CLASS[r.left.kind] : ""}`}>
                  <span className="w-10 shrink-0 select-none pr-2 text-right text-ink-3">{r.left?.oldNo ?? ""}</span>
                  <span className="whitespace-pre">{r.left?.text ?? ""}</span>
                </div>
                <div className={`flex border-l border-line ${r.right ? DIFF_LINE_CLASS[r.right.kind] : ""}`}>
                  <span className="w-10 shrink-0 select-none pr-2 text-right text-ink-3">{r.right?.newNo ?? ""}</span>
                  <span className="whitespace-pre">{r.right?.text ?? ""}</span>
                </div>
              </Fragment>
            ),
          )}
        </div>
      )}
    </div>
  );
}
