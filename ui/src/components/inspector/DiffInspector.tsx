// Müfettiş çekmecesi · Diff sekmesi (eski Denetim ekranından taşındı): görev seçimi, unified diff, denetçi bulguları ve kapı özeti (olaylardan okunur).
import { useEffect, useMemo, useRef, useState } from "react";
import type { GateCompletedPayload, OSEvent, ReviewFinding, VerifierCompletedPayload } from "../../api/types";
import { ApiRequestError } from "../../api/client";
import { Empty, ErrorNote, Panel } from "../ui";
import { useApi, useLoader, type RunView } from "../../hooks";
import { useT, useTn } from "../../i18n";
import { isFinalGate, isTaskStagingGate } from "../../lib/dag";
import { readyToMerge, type MinorFinding } from "../../lib/runInfo";
import { DIFF_LINE_CLASS, parseUnifiedDiff, type DiffFile } from "../../lib/diff";
import { clearDiffFocus } from "../../screens/build/diffFocus";
import { SEVERITY_CLASS, SEVERITY_ORDER, TASK_STATE_LABEL, fmtMs } from "../../lib/labels";

export interface DiffFocusTarget {
  taskId: string;
  path: string;
  nonce: number;
}

export function DiffInspector({
  runId,
  view,
  focus = null,
}: {
  runId: string | null;
  view: RunView;
  /** Kenar çubuğundaki Değişiklikler panelinden gelen görev/dosya odağı. */
  focus?: DiffFocusTarget | null;
}) {
  const tx = useT();
  const tasks = view.snapshot?.tasks ?? [];
  const [picked, setPicked] = useState<string | null>(focus?.taskId ?? null);
  const focusNonce = focus?.nonce;
  const focusTask = focus?.taskId;
  useEffect(() => {
    if (focusTask) setPicked(focusTask);
  }, [focusNonce, focusTask]);
  // Seçim mevcut görevlerde yoksa (koşu/görev kümesi değişti) ilk göreve düşer; var olmayan göreve istek atılmaz.
  const taskId = picked && tasks.some((t) => t.task_id === picked) ? picked : (tasks[0]?.task_id ?? null);

  if (!runId) return <Empty>{tx("build.diffView.selectRun")}</Empty>;

  // Son kapı: scope "staging" + task_id yok; Faz 6B öncesi koşularda scope "integration".
  const finalGates = view.events.filter(isFinalGate);
  const ready = readyToMerge(view.events);

  return (
    <div className="space-y-4">
      {ready.minors.length > 0 && <MinorFindings findings={ready.minors} />}
      {finalGates.length > 0 && (
        <div data-testid="final-gates">
          <p className="mb-1 text-xs text-ink-2">{tx("build.diffView.finalGate")}</p>
          {finalGates.map((e) => (
            <GateLine key={e.seq_id} ev={e} />
          ))}
        </div>
      )}
      {tasks.length === 0 ? (
        <Empty>{tx("build.diffView.noTasks")}</Empty>
      ) : (
        <label className="block text-xs text-ink-2">
          {tx("build.diffView.task")}
          <select
            aria-label={tx("build.diffView.task")}
            value={taskId ?? ""}
            onChange={(e) => setPicked(e.target.value)}
            className="mt-1 block w-full rounded border border-line bg-canvas px-2 py-1.5 text-sm text-ink"
          >
            {tasks.map((t) => (
              <option key={t.task_id} value={t.task_id}>
                {t.task_id} · {TASK_STATE_LABEL[t.state] ?? t.state}
              </option>
            ))}
          </select>
        </label>
      )}
      {taskId && (
        <div className="space-y-4">
          <TaskAudit taskId={taskId} events={view.events.filter((e) => e.task_id === taskId)} />
          <DiffView runId={runId} taskId={taskId} focus={focus && focus.taskId === taskId ? focus : null} />
        </div>
      )}
    </div>
  );
}

/** Merge kartında yalnız özet görünür; engellemeyen (minor/nit) bulguların ayrıntısı burada. */
export function MinorFindings({ findings }: { findings: MinorFinding[] }) {
  const tx = useT();
  return (
    <Panel title={tx("build.diffView.minorTitle", { n: findings.length })}>
      <ul className="space-y-1 text-sm" data-testid="minor-findings">
        {findings.map((f, i) => (
          <li key={i} className="flex gap-2">
            <span className={`shrink-0 rounded px-1 text-xs ${SEVERITY_CLASS[f.severity]}`}>{f.severity}</span>
            <span className="min-w-0 break-words text-ink [overflow-wrap:anywhere]">
              {f.task_id && <code className="mr-1 text-ink-3">{f.task_id}</code>}
              {f.file_path}: {f.issue}
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function GateLine({ ev }: { ev: OSEvent }) {
  const tx = useT();
  const p = ev.payload as unknown as GateCompletedPayload;
  return (
    <div className="text-xs">
      {isTaskStagingGate(ev) && <span className="text-ink-3">{tx("build.diffView.staging")}</span>}
      <span className={p.passed ? "text-signal-green" : "text-signal-red"}>
        {p.passed ? tx("build.diffView.passed") : `${tx("build.diffView.failed")}${p.failed_gate ? `: ${p.failed_gate}` : ""}`}
      </span>
      {p.attempt !== undefined && <span className="text-ink-3">{tx("build.diffView.attempt", { n: p.attempt })}</span>}
      {p.infra && <span className="text-signal-amber">{tx("build.diffView.infra")}</span>}
      {p.checks && p.checks.length > 0 && (
        <span className="text-ink-2">
          {" "}
          ·{" "}
          {p.checks.map((c) => (
            <span key={c.name} className={c.passed ? "text-signal-green" : "text-signal-red"}>
              {c.name} ({fmtMs(c.duration_ms)}){" "}
            </span>
          ))}
        </span>
      )}
      {p.summary && <pre className="mt-1 whitespace-pre-wrap text-ink-2">{p.summary}</pre>}
    </div>
  );
}

function TaskAudit({ taskId, events }: { taskId: string; events: OSEvent[] }) {
  const tx = useT();
  const gates = events.filter((e) => e.event_type === "gate.completed");
  const verdicts = events.filter((e) => e.event_type === "verifier.completed");
  const last = verdicts[verdicts.length - 1];
  const lastP = last?.payload as VerifierCompletedPayload | undefined;
  const findings: ReviewFinding[] = lastP?.findings ?? [];
  const grouped = SEVERITY_ORDER.map((s) => [s, findings.filter((f) => f.severity === s)] as const);

  // Bilinmeyen/diğer olay türleri düşürülmez: genel görünümle listelenir (event_type olduğu gibi).
  const others = events.filter((e) => e.event_type !== "gate.completed" && e.event_type !== "verifier.completed");

  return (
    <>
      <Panel title={tx("build.diffView.gateTitle", { task: taskId })}>
        {gates.length === 0 ? <Empty>{tx("build.diffView.noGate")}</Empty> : gates.map((e) => <GateLine key={e.seq_id} ev={e} />)}
      </Panel>
      <Panel title={tx("build.diffView.findings")}>
        {!lastP ? (
          <Empty>{tx("build.diffView.noVerdict")}</Empty>
        ) : (
          <div className="space-y-3 text-sm">
            <p>
              {tx("build.diffView.lastVerdict", {
                attempt: lastP.attempt ?? "?",
                tier: lastP.tier ?? "?",
                delta: lastP.delta ? tx("build.diffView.delta") : "",
              })}
              {lastP.error ? (
                <span className="text-signal-amber">{tx("build.diffView.reviewerError", { e: lastP.error })}</span>
              ) : lastP.approved ? (
                <span className="text-signal-green">{tx("build.diffView.approved")}</span>
              ) : (
                <span className="text-signal-red">{tx("build.diffView.changesRequested", { n: lastP.blocking ?? 0 })}</span>
              )}
            </p>
            <div className="flex gap-2 text-xs">
              {grouped.map(([s, list]) => (
                <span key={s} className={`rounded px-1.5 ${SEVERITY_CLASS[s]}`}>
                  {s}: {list.length}
                </span>
              ))}
            </div>
            {grouped.map(([s, list]) =>
              list.map((f, i) => (
                <div key={`${s}-${i}`} className="rounded border border-line p-2">
                  <div className="flex gap-2">
                    <span className={`rounded px-1 text-xs ${SEVERITY_CLASS[s]}`}>{s}</span>
                    <code className="text-xs text-ink-2">
                      {f.file_path}
                      {f.line_hint != null && `:${f.line_hint}`}
                    </code>
                  </div>
                  <p className="mt-1">{f.issue}</p>
                  <p className="text-xs text-ink-2">{tx("build.diffView.suggestion", { fix: f.suggested_fix })}</p>
                </div>
              )),
            )}
            {verdicts.length > 1 && <p className="text-xs text-ink-3">{tx("build.diffView.earlier", { n: verdicts.length - 1 })}</p>}
          </div>
        )}
      </Panel>
      {others.length > 0 && (
        <Panel title={tx("build.diffView.others")}>
          <ul className="space-y-1 text-xs" data-testid="other-events">
            {others.map((e) => (
              <GenericEvent key={e.seq_id} ev={e} />
            ))}
          </ul>
        </Panel>
      )}
    </>
  );
}

/** Tür-bağımsız olay satırı: bilinmeyen event_type'lar da yükü ile görünür. */
function GenericEvent({ ev }: { ev: OSEvent }) {
  return (
    <li className="rounded border border-line p-1.5">
      <code className="text-ink">{String(ev.event_type)}</code>
      <span className="text-ink-3"> · #{ev.seq_id}</span>
      <pre className="mt-1 whitespace-pre-wrap break-all text-ink-2">{JSON.stringify(ev.payload, null, 2)}</pre>
    </li>
  );
}

function DiffView({ runId, taskId, focus }: { runId: string; taskId: string; focus: DiffFocusTarget | null }) {
  const api = useApi();
  const tx = useT();
  const tnx = useTn();
  // Tamamlanmış koşuda worktree silinir (404 worktree_not_found): hata değil, nötr bilgi.
  const diff = useLoader(async () => {
    try {
      return { cleaned: false as const, res: await api.taskDiff(runId, taskId) };
    } catch (e) {
      if (e instanceof ApiRequestError && e.code === "worktree_not_found") return { cleaned: true as const, res: null };
      throw e;
    }
  }, [api, runId, taskId]);
  const cleaned = diff.data?.cleaned === true;
  const diffData = diff.data?.res ?? null;
  const files = useMemo(() => parseUnifiedDiff(diffData?.diff ?? ""), [diffData]);
  // Dosya istatistikleri daemon'dan gelir (kırpılmış diff'te de doğrudur); metinden sayılmaz.
  const stats = diffData?.files ?? [];
  const statOf = new Map(stats.map((f) => [f.path, f]));
  const shown = new Set(files.map((f) => f.path));
  const hidden = stats.filter((f) => !shown.has(f.path));
  // Odaklanan yol diff'te yoksa (veya worktree temizlenmişse) bekleyen odak isteği yine de temizlenir.
  const focusPath = focus?.path ?? null;
  const focusNonce = focus?.nonce ?? null;
  const settled = !diff.loading && (diff.data !== null || diff.error !== null);
  useEffect(() => {
    if (focusNonce === null || !settled) return;
    if (!files.some((f) => f.path === focusPath)) clearDiffFocus();
  }, [focusNonce, focusPath, settled, files]);
  return (
    <Panel
      title={tx("build.diffView.diff")}
      actions={
        <button type="button" className="text-xs text-ink-2 hover:text-ink" onClick={diff.reload}>
          {tx("build.diffView.reload")}
        </button>
      }
    >
      <ErrorNote text={diff.error} />
      {diff.loading && <Empty>{tx("build.diffView.loading")}</Empty>}
      {diffData?.truncated && (
        <p role="alert" className="mb-2 rounded border border-signal-amber/40 bg-signal-amber/10 px-2 py-1 text-xs text-signal-amber">
          {tx("build.diffView.truncated")}
        </p>
      )}
      {cleaned && (
        <p role="status" data-testid="diff-cleaned" className="rounded border border-line bg-white/5 px-2 py-1 text-xs text-ink">
          {tx("build.diffView.cleaned")}
        </p>
      )}
      {stats.length > 0 && (
        <p className="mb-2 text-xs text-ink-2" data-testid="diff-summary">
          {tnx("build.diffView.summary", stats.length)}
          <span className="text-signal-green">+{stats.reduce((n, f) => n + f.added, 0)}</span>{" "}
          <span className="text-signal-red">-{stats.reduce((n, f) => n + f.deleted, 0)}</span>
        </p>
      )}
      {!diff.loading && !diff.error && !cleaned && files.length === 0 && stats.length === 0 && <Empty>{tx("build.diffView.noChanges")}</Empty>}
      <div className="space-y-4">
        {files.map((f, fi) => (
          <FileDiff
            key={`${f.path}-${fi}`}
            file={f}
            added={statOf.get(f.path)?.added ?? f.added}
            deleted={statOf.get(f.path)?.deleted ?? f.deleted}
            focusNonce={focus && focus.path === f.path ? focus.nonce : null}
          />
        ))}
        {hidden.map((f) => (
          <div key={`hidden-${f.path}`} className="flex justify-between gap-2 rounded border border-line bg-white/5 px-2 py-1 text-xs">
            <code className="min-w-0 break-all">{f.path}</code>
            <span className="shrink-0">
              <span className="text-signal-green">+{f.added}</span> <span className="text-signal-red">-{f.deleted}</span>
            </span>
          </div>
        ))}
      </div>
    </Panel>
  );
}

/** Bu kadar satırı aşan dosya daraltılmış gelir; tıklanınca render edilir. */
export const DIFF_COLLAPSE_LINES = 400;

function FileDiff({ file, added, deleted, focusNonce = null }: { file: DiffFile; added: number; deleted: number; focusNonce?: number | null }) {
  const tx = useT();
  const tnx = useTn();
  const body = useMemo(() => file.lines.filter((l) => l.kind !== "file"), [file]);
  const big = body.length > DIFF_COLLAPSE_LINES;
  const [open, setOpen] = useState(!big);
  const rootRef = useRef<HTMLDivElement>(null);
  // Odak tüketilince (kaydırma + vurgu) mağazadan silinir: koşu sekmesine dönüşte eski odak yeniden uygulanmaz.
  const [focused, setFocused] = useState(false);
  useEffect(() => {
    if (focusNonce === null) return;
    rootRef.current?.scrollIntoView?.({ block: "start" });
    setFocused(true);
    clearDiffFocus();
  }, [focusNonce]);
  return (
    <div
      ref={rootRef}
      data-focused={focused ? "true" : undefined}
      className={`overflow-hidden rounded border ${focused ? "border-ink-2" : "border-line"}`}
    >
      <div className="flex items-center justify-between gap-2 bg-white/10 px-2 py-1 text-xs">
        <code className="min-w-0 break-all">{file.path}</code>
        <span className="flex shrink-0 items-center gap-2">
          {big && (
            <button
              type="button"
              className="text-ink-2 hover:text-ink"
              aria-expanded={open}
              onClick={() => setOpen((o) => !o)}
            >
              {open ? tx("build.diffView.collapse") : tnx("build.diffView.expand", body.length)}
            </button>
          )}
          <span>
            <span className="text-signal-green">+{added}</span> <span className="text-signal-red">-{deleted}</span>
          </span>
        </span>
      </div>
      {open && (
        <pre className="overflow-x-auto text-xs leading-5">
          {body.map((l, i) => (
            <div key={i} className={`flex ${DIFF_LINE_CLASS[l.kind]}`}>
              <span className="w-10 shrink-0 select-none pr-1 text-right text-ink-3">{l.oldNo ?? ""}</span>
              <span className="w-10 shrink-0 select-none pr-2 text-right text-ink-3">{l.newNo ?? ""}</span>
              <span className="whitespace-pre">{l.text}</span>
            </div>
          ))}
        </pre>
      )}
    </div>
  );
}
