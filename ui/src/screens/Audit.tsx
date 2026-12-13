// Audit/Diff: görev seçimi, unified diff, denetçi bulguları ve kapı özeti (olaylardan okunur).
import { useEffect, useMemo, useState } from "react";
import type { GateCompletedPayload, OSEvent, ReviewFinding, VerifierCompletedPayload } from "../api/types";
import { ApiRequestError } from "../api/client";
import { Empty, ErrorNote, Panel } from "../components/ui";
import { useApi, useLoader, type RunView } from "../hooks";
import { isFinalGate, isTaskStagingGate } from "../lib/dag";
import { DIFF_LINE_CLASS, parseUnifiedDiff, type DiffFile } from "../lib/diff";
import { SEVERITY_CLASS, SEVERITY_ORDER, TASK_STATE_LABEL, fmtMs, stateTone } from "../lib/labels";

export function Audit({ runId, view }: { runId: string | null; view: RunView }) {
  const tasks = view.snapshot?.tasks ?? [];
  const [taskId, setTaskId] = useState<string | null>(null);

  useEffect(() => {
    if (!taskId && tasks[0]) setTaskId(tasks[0].task_id);
  }, [taskId, tasks]);

  if (!runId) return <Empty>Önce Workspace'te bir koşu seç.</Empty>;

  // Son kapı: scope "staging" + task_id yok; Faz 6B öncesi koşularda scope "integration".
  const finalGates = view.events.filter(isFinalGate);

  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <Panel title="Görevler">
        {tasks.length === 0 && <Empty>Görev yok.</Empty>}
        <ul className="space-y-1">
          {tasks.map((t) => (
            <li key={t.task_id}>
              <button
                type="button"
                onClick={() => setTaskId(t.task_id)}
                className={`w-full rounded px-2 py-1 text-left text-sm ${
                  taskId === t.task_id ? "bg-sky-900/60" : "hover:bg-zinc-800"
                }`}
              >
                <code>{t.task_id}</code>
                <span className={`block text-xs ${stateTone(t.state)}`}>{TASK_STATE_LABEL[t.state] ?? t.state}</span>
              </button>
            </li>
          ))}
        </ul>
        {finalGates.length > 0 && (
          <div className="mt-4 border-t border-zinc-800 pt-2" data-testid="final-gates">
            <p className="mb-1 text-xs text-zinc-400">Son kapı</p>
            {finalGates.map((e) => (
              <GateLine key={e.seq_id} ev={e} />
            ))}
          </div>
        )}
      </Panel>
      {taskId ? (
        <div className="space-y-4">
          <TaskAudit taskId={taskId} events={view.events.filter((e) => e.task_id === taskId)} />
          <DiffView runId={runId} taskId={taskId} />
        </div>
      ) : (
        <Empty>Görev seç.</Empty>
      )}
    </div>
  );
}

function GateLine({ ev }: { ev: OSEvent }) {
  const p = ev.payload as unknown as GateCompletedPayload;
  return (
    <div className="text-xs">
      {isTaskStagingGate(ev) && <span className="text-zinc-500">staging · </span>}
      <span className={p.passed ? "text-emerald-400" : "text-rose-400"}>
        {p.passed ? "geçti" : `kırmızı${p.failed_gate ? `: ${p.failed_gate}` : ""}`}
      </span>
      {p.attempt !== undefined && <span className="text-zinc-500"> · deneme {p.attempt}</span>}
      {p.infra && <span className="text-amber-400"> · altyapı</span>}
      {p.checks && p.checks.length > 0 && (
        <span className="text-zinc-400">
          {" "}
          ·{" "}
          {p.checks.map((c) => (
            <span key={c.name} className={c.passed ? "text-emerald-500" : "text-rose-500"}>
              {c.name} ({fmtMs(c.duration_ms)}){" "}
            </span>
          ))}
        </span>
      )}
      {p.summary && <pre className="mt-1 whitespace-pre-wrap text-zinc-400">{p.summary}</pre>}
    </div>
  );
}

function TaskAudit({ taskId, events }: { taskId: string; events: OSEvent[] }) {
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
      <Panel title={`Kapı özeti — ${taskId}`}>
        {gates.length === 0 ? <Empty>Kapı sonucu yok.</Empty> : gates.map((e) => <GateLine key={e.seq_id} ev={e} />)}
      </Panel>
      <Panel title="Denetçi bulguları">
        {!lastP ? (
          <Empty>Denetim sonucu yok.</Empty>
        ) : (
          <div className="space-y-3 text-sm">
            <p>
              Son karar (deneme {lastP.attempt ?? "?"}, kademe {lastP.tier ?? "?"}
              {lastP.delta ? ", delta" : ""}):{" "}
              {lastP.error ? (
                <span className="text-amber-400">denetçi hatası: {lastP.error}</span>
              ) : lastP.approved ? (
                <span className="text-emerald-400">onay</span>
              ) : (
                <span className="text-rose-400">değişiklik istendi ({lastP.blocking ?? 0} engelleyici)</span>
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
                <div key={`${s}-${i}`} className="rounded border border-zinc-800 p-2">
                  <div className="flex gap-2">
                    <span className={`rounded px-1 text-xs ${SEVERITY_CLASS[s]}`}>{s}</span>
                    <code className="text-xs text-zinc-400">
                      {f.file_path}
                      {f.line_hint != null && `:${f.line_hint}`}
                    </code>
                  </div>
                  <p className="mt-1">{f.issue}</p>
                  <p className="text-xs text-zinc-400">Öneri: {f.suggested_fix}</p>
                </div>
              )),
            )}
            {verdicts.length > 1 && <p className="text-xs text-zinc-500">Önceki denetimler: {verdicts.length - 1}</p>}
          </div>
        )}
      </Panel>
      {others.length > 0 && (
        <Panel title="Diğer olaylar">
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
    <li className="rounded border border-zinc-800 p-1.5">
      <code className="text-zinc-300">{String(ev.event_type)}</code>
      <span className="text-zinc-500"> · #{ev.seq_id}</span>
      <pre className="mt-1 whitespace-pre-wrap break-all text-zinc-400">{JSON.stringify(ev.payload, null, 2)}</pre>
    </li>
  );
}

function DiffView({ runId, taskId }: { runId: string; taskId: string }) {
  const api = useApi();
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
  return (
    <Panel
      title="Diff"
      actions={
        <button type="button" className="text-xs text-zinc-400 hover:text-zinc-200" onClick={diff.reload}>
          yenile
        </button>
      }
    >
      <ErrorNote text={diff.error} />
      {diff.loading && <Empty>Yükleniyor…</Empty>}
      {diffData?.truncated && (
        <p role="alert" className="mb-2 rounded border border-amber-700 bg-amber-950/40 px-2 py-1 text-xs text-amber-300">
          Diff çok büyük olduğu için kırpıldı; aşağıdaki metin eksik olabilir. Dosya istatistikleri tamdır.
        </p>
      )}
      {cleaned && (
        <p role="status" data-testid="diff-cleaned" className="rounded border border-zinc-700 bg-zinc-800/40 px-2 py-1 text-xs text-zinc-300">
          Bu koşunun çalışma alanı temizlendi; değişiklikler birleştirildi veya atıldı.
        </p>
      )}
      {stats.length > 0 && (
        <p className="mb-2 text-xs text-zinc-400" data-testid="diff-summary">
          {stats.length} dosya ·{" "}
          <span className="text-emerald-400">+{stats.reduce((n, f) => n + f.added, 0)}</span>{" "}
          <span className="text-rose-400">-{stats.reduce((n, f) => n + f.deleted, 0)}</span>
        </p>
      )}
      {!diff.loading && !diff.error && !cleaned && files.length === 0 && stats.length === 0 && <Empty>Değişiklik yok.</Empty>}
      <div className="space-y-4">
        {files.map((f, fi) => (
          <FileDiff
            key={`${f.path}-${fi}`}
            file={f}
            added={statOf.get(f.path)?.added ?? f.added}
            deleted={statOf.get(f.path)?.deleted ?? f.deleted}
          />
        ))}
        {hidden.map((f) => (
          <div key={`hidden-${f.path}`} className="flex justify-between gap-2 rounded border border-zinc-800 bg-zinc-800/40 px-2 py-1 text-xs">
            <code className="min-w-0 break-all">{f.path}</code>
            <span className="shrink-0">
              <span className="text-emerald-400">+{f.added}</span> <span className="text-rose-400">-{f.deleted}</span>
            </span>
          </div>
        ))}
      </div>
    </Panel>
  );
}

/** Bu kadar satırı aşan dosya daraltılmış gelir; tıklanınca render edilir. */
export const DIFF_COLLAPSE_LINES = 400;

function FileDiff({ file, added, deleted }: { file: DiffFile; added: number; deleted: number }) {
  const body = useMemo(() => file.lines.filter((l) => l.kind !== "file"), [file]);
  const big = body.length > DIFF_COLLAPSE_LINES;
  const [open, setOpen] = useState(!big);
  return (
    <div className="overflow-hidden rounded border border-zinc-800">
      <div className="flex items-center justify-between gap-2 bg-zinc-800/70 px-2 py-1 text-xs">
        <code className="min-w-0 break-all">{file.path}</code>
        <span className="flex shrink-0 items-center gap-2">
          {big && (
            <button
              type="button"
              className="text-zinc-400 hover:text-zinc-200"
              aria-expanded={open}
              onClick={() => setOpen((o) => !o)}
            >
              {open ? "daralt" : `göster (${body.length} satır)`}
            </button>
          )}
          <span>
            <span className="text-emerald-400">+{added}</span> <span className="text-rose-400">-{deleted}</span>
          </span>
        </span>
      </div>
      {open && (
        <pre className="overflow-x-auto text-xs leading-5">
          {body.map((l, i) => (
            <div key={i} className={`flex ${DIFF_LINE_CLASS[l.kind]}`}>
              <span className="w-10 shrink-0 select-none pr-1 text-right text-zinc-600">{l.oldNo ?? ""}</span>
              <span className="w-10 shrink-0 select-none pr-2 text-right text-zinc-600">{l.newNo ?? ""}</span>
              <span className="whitespace-pre">{l.text}</span>
            </div>
          ))}
        </pre>
      )}
    </div>
  );
}
