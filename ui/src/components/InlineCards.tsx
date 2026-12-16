// Akış içi eylem kartları (Faz 8 C1, katman 1): yalnız KARAR ANINDA belirir; iş bitince tek satırlık
// sessiz özete katlanır. Kartlar sunumsaldır: yazan eylemler (onay/birleştirme/iptal) üst bileşenden
// gelen `act` ile çalışır; onay iletişim kutuları üst bileşende açılır (`onRequest*`).
// Renk yalnız sinyal: kehribar = bekliyor, kırmızı = hata, yeşil = geçti/birleşti; model/süre nötr gri.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { DependencyEdge, OSEvent, RunSnapshot, TaskRecord } from "../api/types";
import { useApi, useLoader, usePageVisible } from "../hooks";
import { t, useT, useTn } from "../i18n";
import {
  autoEdgesOf,
  describeAutoEdge,
  downstreamOf,
  finalGateRed,
  isFinalGate,
  stagingRecoveryCommand,
  taskDeps,
} from "../lib/dag";
import { ESCALATION_LABEL, RUN_STATE_LABEL, interruptedHint } from "../lib/labels";
import { activeTaskCount, fmtElapsed, readyToMerge } from "../lib/runInfo";
import type { RunAction } from "../screens/build/useRunAction";
import { DepsLine } from "./DepsLine";
import { Button, inputCls } from "./ui";

export function Card({ tone = "neutral", label, children, testId }: { tone?: "neutral" | "amber"; label: string; children: ReactNode; testId?: string }) {
  return (
    <section
      aria-label={label}
      data-testid={testId}
      className={`space-y-3 rounded-lg border bg-surface p-4 ${tone === "amber" ? "border-signal-amber/40" : "border-line"}`}
    >
      {children}
    </section>
  );
}

// --- nabız satırı ----------------------------------------------------------------------------

/** Saniyelik saat (yalnız `active` ve sekme görünürken); gösterim içindir. */
function useNowMs(active: boolean): number {
  const visible = usePageVisible();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active || !visible) return;
    setNow(Date.now());
    const iv = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(iv);
  }, [active, visible]);
  return now;
}

export function PulseRow({ snap, onDetail }: { snap: RunSnapshot; onDetail: () => void }) {
  const now = useNowMs(true);
  const tx = useT();
  const tn = useTn();
  const started = Date.parse(snap.created_at);
  const elapsed = Number.isNaN(started) ? "" : fmtElapsed((now - started) / 1000);
  const n = activeTaskCount(snap);
  const text = n > 0 ? tn("build.card.pulse.agents", n) : (RUN_STATE_LABEL[snap.state] ?? snap.state);
  return (
    <div className="flex items-center gap-2 text-sm text-ink-2" data-testid="pulse-row">
      <span aria-hidden="true" className="text-ink-3">
        ●
      </span>
      <span>
        {text}
        {elapsed && <span className="text-ink-3"> • {elapsed}</span>}
      </span>
      <button type="button" onClick={onDetail} className="ml-auto text-xs text-ink-3 hover:text-ink">
        {tx("build.card.pulse.detail")}
      </button>
    </div>
  );
}

// --- sessiz özet satırı -----------------------------------------------------------------------

export function FoldedLine({
  children,
  tone = "neutral",
  testId,
}: {
  children: ReactNode;
  tone?: "neutral" | "green" | "red";
  testId?: string;
}) {
  const cls = tone === "green" ? "text-signal-green" : tone === "red" ? "text-signal-red" : "text-ink-3";
  return (
    <p className={`text-sm ${cls}`} data-testid={testId}>
      {children}
    </p>
  );
}

// --- plan onay kartı --------------------------------------------------------------------------

export function PlanCard({
  snap,
  events,
  act,
}: {
  snap: RunSnapshot;
  events: readonly OSEvent[];
  act: RunAction;
}) {
  const tx = useT();
  const [feedback, setFeedback] = useState("");
  const [revising, setRevising] = useState(false);
  const [profile, setProfile] = useState("");
  const plan = snap.plan;
  const autoEdges: DependencyEdge[] = useMemo(() => autoEdgesOf(snap, events), [snap, events]);
  const deps = useMemo(() => taskDeps(plan?.tasks ?? [], autoEdges), [plan, autoEdges]);
  return (
    <Card tone="amber" label={tx("build.card.plan.label")} testId="plan-card">
      <p className="text-xs font-medium uppercase tracking-wide text-signal-amber">{tx("build.card.plan.waiting")}</p>
      {!plan ? (
        <p className="text-sm text-ink-3">{tx("build.card.plan.none")}</p>
      ) : (
        <>
          <p className="break-words text-sm [overflow-wrap:anywhere]">{plan.summary}</p>
          {autoEdges.length > 0 && (
            <div className="rounded border border-line p-2 text-xs" data-testid="auto-edges">
              <p className="text-ink-2">
                {tx("build.card.plan.autoNote")}
              </p>
              <ul className="ml-4 list-disc text-ink-2">
                {autoEdges.map((e) => (
                  <li key={`${e.from_task}->${e.to_task}`}>{tx("build.card.plan.autoItem", { edge: describeAutoEdge(e) })}</li>
                ))}
              </ul>
            </div>
          )}
          <ol className="space-y-2">
            {plan.tasks.map((t) => (
              <li key={t.task_id} className="rounded border border-line p-2 text-sm">
                <div className="flex flex-wrap items-baseline gap-2">
                  <code className="text-ink-3">{t.task_id}</code>
                  <span className="font-medium">{t.title}</span>
                  <span className="text-xs text-ink-3">
                    {t.task_category} · {t.assigned_profile}
                  </span>
                </div>
                <DepsLine deps={deps.get(t.task_id)} testId={`plan-deps-${t.task_id}`} />
                <details className="mt-1 text-xs text-ink-2">
                  <summary className="cursor-pointer text-ink-3">{tx("build.card.plan.detail")}</summary>
                  <p className="break-words [overflow-wrap:anywhere]">{t.objective}</p>
                  <p className="break-all text-ink-3">{tx("build.card.plan.allowedPaths", { paths: t.allowed_paths.join(", ") || "—" })}</p>
                  {t.acceptance_criteria.length > 0 && (
                    <ul className="ml-4 list-disc">
                      {t.acceptance_criteria.map((c) => (
                        <li key={c}>{c}</li>
                      ))}
                    </ul>
                  )}
                </details>
              </li>
            ))}
          </ol>
        </>
      )}
      <details className="text-xs text-ink-2">
        <summary className="cursor-pointer text-ink-3">{tx("build.card.plan.override")}</summary>
        <input
          className={`${inputCls} mt-2`}
          placeholder={tx("build.card.plan.profilePlaceholder")}
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
          aria-label={tx("build.card.plan.profileAria")}
        />
      </details>
      {revising && (
        <textarea
          className={`${inputCls} min-h-16`}
          placeholder={tx("build.card.plan.feedbackPlaceholder")}
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          aria-label={tx("build.card.plan.feedbackAria")}
          maxLength={4000}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          tone="success"
          disabled={act.busy}
          onClick={() =>
            void act.run((a) => a.approvePlan(snap.run_id, profile.trim() ? { profile_override: profile.trim() } : {}))
          }
        >
          {tx("build.card.plan.approve")}
        </Button>
        {!revising ? (
          <Button disabled={act.busy} onClick={() => setRevising(true)}>
            {tx("build.card.plan.revise")}
          </Button>
        ) : (
          <Button
            tone="primary"
            disabled={act.busy || !feedback.trim()}
            onClick={() => void act.run((a) => a.revisePlan(snap.run_id, feedback.trim()))}
          >
            {tx("build.card.plan.sendRevision")}
          </Button>
        )}
        {act.waiting && <span className="text-xs text-ink-3">{tx("build.card.deciding")}</span>}
      </div>
    </Card>
  );
}

// --- merge kartı ------------------------------------------------------------------------------

export function MergeCard({
  snap,
  events,
  act,
  onDiff,
  onRequestMerge,
}: {
  snap: RunSnapshot;
  events: readonly OSEvent[];
  act: RunAction;
  onDiff: () => void;
  onRequestMerge: () => void;
}) {
  const api = useApi();
  const tx = useT();
  const tnx = useTn();
  const ready = useMemo(() => readyToMerge(events), [events]);
  const taskIds = useMemo(
    () => (ready.applied.length > 0 ? ready.applied : snap.tasks.filter((t) => t.state === "APPROVED").map((t) => t.task_id)),
    [ready.applied, snap.tasks],
  );
  const idsKey = taskIds.join("|");
  // Satır sayıları görev diff'lerinden toplanır; çalışma alanı silinmişse sessizce gösterilmez.
  const stats = useLoader(async () => {
    const res = await Promise.allSettled(taskIds.map((id) => api.taskDiff(snap.run_id, id)));
    let added = 0;
    let deleted = 0;
    let ok = 0;
    for (const r of res) {
      if (r.status !== "fulfilled") continue;
      ok++;
      for (const f of r.value.files) {
        added += f.added;
        deleted += f.deleted;
      }
    }
    return ok > 0 ? { added, deleted, partial: ok < res.length } : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, snap.run_id, idsKey]);

  const finalGates = events.filter(isFinalGate);
  const lastGate = finalGates[finalGates.length - 1];
  const gateOk = lastGate ? lastGate.payload.passed === true : null;
  const verdicts = new Map<string, boolean>();
  for (const e of events) {
    if (e.event_type === "verifier.completed" && e.task_id) verdicts.set(e.task_id, e.payload.approved === true);
  }
  const approvedN = [...verdicts.values()].filter(Boolean).length;
  const minors = ready.minors;

  return (
    <Card tone="amber" label={tx("build.card.merge.label")} testId="merge-card">
      <p className="text-xs font-medium uppercase tracking-wide text-signal-amber">{tx("build.card.merge.ready")}</p>
      <ul className="space-y-1 text-sm">
        {gateOk !== null && (
          <li>
            {tx("build.card.merge.gate")}{" "}
            <span className={gateOk ? "text-signal-green" : "text-signal-red"}>
              {gateOk ? tx("build.card.merge.gatePassed") : tx("build.card.merge.gateRed")}
            </span>
          </li>
        )}
        {verdicts.size > 0 && (
          <li>
            {tx("build.card.merge.review")} {tx("build.card.merge.reviewTasks", { ok: approvedN, total: verdicts.size })}
          </li>
        )}
        {taskIds.length > 0 && <li>{tx("build.card.merge.applied", { ids: taskIds.join(", ") })}</li>}
        {stats.data && (
          <li data-testid="merge-lines">
            <span className="text-signal-green">+{stats.data.added}</span>{" "}
            <span className="text-signal-red">-{stats.data.deleted}</span> {tx("build.card.merge.lines")}
            {stats.data.partial && <span className="text-ink-3"> {tx("build.card.merge.partial")}</span>}
          </li>
        )}
        {minors.length > 0 && (
          <li className="text-ink-2" data-testid="merge-minors">
            {tnx("build.card.merge.minors", minors.length)}
          </li>
        )}
        {ready.head && (
          <li className="text-xs text-ink-3">
            {tx("build.card.merge.head")} <code>{ready.head.slice(0, 12)}</code>
          </li>
        )}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={onDiff}>{tx("build.card.merge.diff")}</Button>
        <Button tone="success" disabled={act.busy} onClick={onRequestMerge}>
          {tx("build.card.merge.merge")}
        </Button>
        {act.waiting && <span className="text-xs text-ink-3">{tx("build.card.deciding")}</span>}
      </div>
    </Card>
  );
}

// --- ESCALATED / INTERRUPTED kartı ------------------------------------------------------------

function lastEscalationDetail(events: readonly OSEvent[]): string {
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev?.event_type === "run.escalation_needed" && typeof ev.payload.detail === "string") {
      return ` — ${ev.payload.detail}`;
    }
  }
  return "";
}

/** `affected === null`: plan (dolayısıyla bağımlılar) bilinmiyor → genel uyarı. */
export function skipConfirmText(taskId: string, affected: readonly string[] | null): string {
  if (affected === null) return t("build.card.skip.unknown", { task: taskId });
  return affected.length > 0
    ? t("build.card.skip.deps", { task: taskId, list: affected.join(", ") })
    : t("build.card.skip.none", { task: taskId });
}

/** İptal onayı; son kapı kırmızısında yıkıcılık uyarısı + elle kurtarma komutu (ADR-005 D6). */
export function abortConfirmText(runId: string, finalGateRed: boolean): string {
  const base = t("build.card.abort.base");
  if (!finalGateRed) return base;
  const cmd = stagingRecoveryCommand(runId);
  const warn = t("build.card.abort.warn", { base, run: runId });
  return cmd ? t("build.card.abort.withCmd", { warn, cmd }) : t("build.card.abort.noCmd", { warn });
}

export function EscalationCard({
  snap,
  events,
  act,
  onRequestAbort,
  onRequestSkip,
}: {
  snap: RunSnapshot;
  events: readonly OSEvent[];
  act: RunAction;
  onRequestAbort: () => void;
  /** Atlama onayı üst bileşende açılır; etkilenecek alt görevler (`null`: plan yok, bilinmiyor). */
  onRequestSkip: (taskId: string, affected: string[] | null) => void;
}) {
  const tx = useT();
  const interrupted = snap.state === "INTERRUPTED";
  const autoEdges = useMemo(() => autoEdgesOf(snap, events), [snap, events]);
  const deps = useMemo(
    () => taskDeps(snap.plan?.tasks ?? snap.tasks.map((t) => ({ task_id: t.task_id })), autoEdges),
    [snap.plan, snap.tasks, autoEdges],
  );
  const finalRed = useMemo(() => finalGateRed(snap, events), [snap, events]);
  // Güvensiz biçimli runId → null; uyarı komutsuz gösterilir (kaçışsız komut basılmaz).
  const recoveryCmd = stagingRecoveryCommand(snap.run_id);
  const order = snap.tasks.map((t) => t.task_id);
  const states = new Map(snap.tasks.map((t) => [t.task_id, t.state]));
  const affected = (id: string) => downstreamOf(id, deps, order).filter((d) => states.get(d) !== "SKIPPED");
  const escalatedTasks = snap.tasks.filter((t) => t.state === "ESCALATED");

  return (
    <Card tone="amber" label={tx("build.card.esc.label")} testId="escalation-card">
      <p className="text-xs font-medium uppercase tracking-wide text-signal-amber">
        {interrupted ? tx("build.card.esc.interrupted") : tx("build.card.esc.label")}
      </p>
      {interrupted && (
        <p className="text-sm text-signal-amber" data-testid="interrupted-hint">
          {interruptedHint()}
        </p>
      )}
      {snap.escalation_reason && (
        <p className="text-sm text-signal-amber">
          {tx("build.card.esc.reason", { reason: ESCALATION_LABEL[snap.escalation_reason] ?? snap.escalation_reason })}
          {lastEscalationDetail(events)}
        </p>
      )}
      {snap.state === "ESCALATED" && escalatedTasks.length === 0 && (
        <p className="text-xs text-ink-2">
          {tx("build.card.esc.abortOnly")}
        </p>
      )}
      {finalRed && (
        <div className="rounded border border-signal-red/40 p-2 text-xs text-signal-red" data-testid="final-gate-abort-warning">
          <p>
            {tx("build.card.esc.finalRed")} <code>aios/{snap.run_id}/*</code> {tx("build.card.esc.finalRedTail")}
            {recoveryCmd ? tx("build.card.esc.keepWithCmd") : tx("build.card.esc.keepNoCmd")}
          </p>
          {recoveryCmd && <code className="block break-all text-ink-2">{recoveryCmd}</code>}
        </div>
      )}
      {!interrupted && escalatedTasks.length > 0 && (
        <ul className="space-y-2">
          {escalatedTasks.map((t) => (
            <EscalatedTask
              key={t.task_id}
              runId={snap.run_id}
              task={t}
              title={snap.plan?.tasks.find((p) => p.task_id === t.task_id)?.title}
              act={act}
              onSkip={() => onRequestSkip(t.task_id, snap.plan ? affected(t.task_id) : null)}
            />
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button tone="danger" disabled={act.busy} onClick={onRequestAbort}>
          {tx("build.card.esc.cancel")}
        </Button>
        {act.waiting && <span className="text-xs text-ink-3">{tx("build.card.deciding")}</span>}
      </div>
      {act.err && <ActionError text={act.err} />}
    </Card>
  );
}

/** Karar eyleminin hatası kartın içinde, butonların yanında (üstteki not ek olarak kalır). */
function ActionError({ text }: { text: string }) {
  return (
    <p role="alert" className="text-xs text-signal-red" data-testid="escalation-action-error">
      {text}
    </p>
  );
}

function EscalatedTask({
  runId,
  task,
  title,
  act,
  onSkip,
}: {
  runId: string;
  task: TaskRecord;
  title: string | undefined;
  act: RunAction;
  onSkip: () => void;
}) {
  const tx = useT();
  const [profile, setProfile] = useState("");
  return (
    <li className="rounded border border-line p-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <code className="shrink-0 text-ink-3">{task.task_id}</code>
        {title && <span className="min-w-0 flex-1 truncate">{title}</span>}
        <span className="ml-auto shrink-0 text-xs text-ink-3">{tx("build.card.esc.attempt", { n: task.attempt })}</span>
      </div>
      {task.escalation_reason && (
        <p className="text-xs text-signal-amber">{ESCALATION_LABEL[task.escalation_reason] ?? task.escalation_reason}</p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button
          tone="primary"
          disabled={act.busy}
          onClick={() => void act.run((a) => a.resolveTask(runId, task.task_id, { action: "retry_escalated" }))}
        >
          {tx("build.card.esc.retry")}
        </Button>
        <input
          className={`${inputCls} w-40`}
          placeholder={tx("build.card.esc.profilePlaceholder")}
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
          aria-label={tx("build.card.esc.profileAria", { task: task.task_id })}
        />
        <Button
          disabled={act.busy || !profile.trim()}
          onClick={() =>
            void act.run((a) =>
              a.resolveTask(runId, task.task_id, { action: "switch_profile_retry", profile_override: profile.trim() }),
            )
          }
        >
          {tx("build.card.esc.retryProfile")}
        </Button>
        <Button tone="danger" disabled={act.busy} onClick={onSkip}>
          {tx("build.card.esc.skip")}
        </Button>
      </div>
    </li>
  );
}
