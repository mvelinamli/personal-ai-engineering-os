// Akış içi eylem kartları (Faz 8 C1, katman 1): yalnız KARAR ANINDA belirir; iş bitince tek satırlık
// sessiz özete katlanır. Kartlar sunumsaldır: yazan eylemler (onay/birleştirme/iptal) üst bileşenden
// gelen `act` ile çalışır; onay iletişim kutuları üst bileşende açılır (`onRequest*`).
// Renk yalnız sinyal: kehribar = bekliyor, kırmızı = hata, yeşil = geçti/birleşti; model/süre nötr gri.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { DependencyEdge, OSEvent, RunSnapshot, TaskRecord } from "../api/types";
import { useApi, useLoader, usePageVisible } from "../hooks";
import {
  autoEdgesOf,
  describeAutoEdge,
  downstreamOf,
  finalGateRed,
  isFinalGate,
  stagingRecoveryCommand,
  taskDeps,
} from "../lib/dag";
import { ESCALATION_LABEL, INTERRUPTED_HINT, RUN_STATE_LABEL } from "../lib/labels";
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
  const started = Date.parse(snap.created_at);
  const elapsed = Number.isNaN(started) ? "" : fmtElapsed((now - started) / 1000);
  const n = activeTaskCount(snap);
  const text = n > 0 ? `${n} ajan paralel çalışıyor` : (RUN_STATE_LABEL[snap.state] ?? snap.state);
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
        Detay ▸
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
  const [feedback, setFeedback] = useState("");
  const [revising, setRevising] = useState(false);
  const [profile, setProfile] = useState("");
  const plan = snap.plan;
  const autoEdges: DependencyEdge[] = useMemo(() => autoEdgesOf(snap, events), [snap, events]);
  const deps = useMemo(() => taskDeps(plan?.tasks ?? [], autoEdges), [plan, autoEdges]);
  return (
    <Card tone="amber" label="Plan onayı" testId="plan-card">
      <p className="text-xs font-medium uppercase tracking-wide text-signal-amber">Plan onayı bekliyor</p>
      {!plan ? (
        <p className="text-sm text-ink-3">Plan henüz yok.</p>
      ) : (
        <>
          <p className="break-words text-sm [overflow-wrap:anywhere]">{plan.summary}</p>
          {autoEdges.length > 0 && (
            <div className="rounded border border-line p-2 text-xs" data-testid="auto-edges">
              <p className="text-ink-2">
                Çekirdek, ortak dosyaya dokunan paralel görevleri otomatik sıraladı (planlayıcının bağımlılığı değil):
              </p>
              <ul className="ml-4 list-disc text-ink-2">
                {autoEdges.map((e) => (
                  <li key={`${e.from_task}->${e.to_task}`}>otomatik sıralandı: {describeAutoEdge(e)}</li>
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
                  <summary className="cursor-pointer text-ink-3">ayrıntı</summary>
                  <p className="break-words [overflow-wrap:anywhere]">{t.objective}</p>
                  <p className="break-all text-ink-3">izinli yollar: {t.allowed_paths.join(", ") || "—"}</p>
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
        <summary className="cursor-pointer text-ink-3">Model / profil değiştir (isteğe bağlı)</summary>
        <input
          className={`${inputCls} mt-2`}
          placeholder="profil (tüm görevler için)"
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
          aria-label="Profil değiştir"
        />
      </details>
      {revising && (
        <textarea
          className={`${inputCls} min-h-16`}
          placeholder="revizyon geri bildirimi"
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          aria-label="Revizyon geri bildirimi"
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
          Planı Onayla
        </Button>
        {!revising ? (
          <Button disabled={act.busy} onClick={() => setRevising(true)}>
            Revize Et
          </Button>
        ) : (
          <Button
            tone="primary"
            disabled={act.busy || !feedback.trim()}
            onClick={() => void act.run((a) => a.revisePlan(snap.run_id, feedback.trim()))}
          >
            Revizyonu Gönder
          </Button>
        )}
        {act.waiting && <span className="text-xs text-ink-3">karar işleniyor…</span>}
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
    <Card tone="amber" label="Merge onayı" testId="merge-card">
      <p className="text-xs font-medium uppercase tracking-wide text-signal-amber">Birleştirmeye hazır</p>
      <ul className="space-y-1 text-sm">
        {gateOk !== null && (
          <li>
            Testler/kapı:{" "}
            <span className={gateOk ? "text-signal-green" : "text-signal-red"}>{gateOk ? "geçti" : "kırmızı"}</span>
          </li>
        )}
        {verdicts.size > 0 && (
          <li>
            Denetim: <span className="text-signal-green">{approvedN}</span>/{verdicts.size} görev onaylı
          </li>
        )}
        {taskIds.length > 0 && <li>Uygulanan görevler: {taskIds.join(", ")}</li>}
        {stats.data && (
          <li data-testid="merge-lines">
            <span className="text-signal-green">+{stats.data.added}</span>{" "}
            <span className="text-signal-red">-{stats.data.deleted}</span> satır
            {stats.data.partial && <span className="text-ink-3"> (kısmi)</span>}
          </li>
        )}
        {minors.length > 0 && (
          <li className="text-ink-2" data-testid="merge-minors">
            {minors.length} engellemeyen bulgu — ayrıntı Diff çekmecesinde
          </li>
        )}
        {ready.head && (
          <li className="text-xs text-ink-3">
            head <code>{ready.head.slice(0, 12)}</code>
          </li>
        )}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={onDiff}>Diff İncele</Button>
        <Button tone="success" disabled={act.busy} onClick={onRequestMerge}>
          Birleştir
        </Button>
        {act.waiting && <span className="text-xs text-ink-3">karar işleniyor…</span>}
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
  if (affected === null) return `${taskId} atlansın mı? Bu göreve bağlı görevler varsa onlar da atlanır.`;
  return affected.length > 0
    ? `${taskId} atlansın mı? Bağımlı görevler de atlanır: ${affected.join(", ")}.`
    : `${taskId} atlansın mı? Bağımlı görev yok.`;
}

/** İptal onayı; son kapı kırmızısında yıkıcılık uyarısı + elle kurtarma komutu (ADR-005 D6). */
export function abortConfirmText(runId: string, finalGateRed: boolean): string {
  const base = "Koşu iptal edilsin mi? Çalışan süreçler sonlandırılır.";
  if (!finalGateRed) return base;
  const cmd = stagingRecoveryCommand(runId);
  const warn =
    `${base}\n\nDİKKAT: son kapı kırmızı. İptal staging dalını ve aios/${runId}/* dallarını siler; ` +
    `staging'e inmiş tüm iş kaybolur.`;
  return cmd
    ? `${warn} Korumak için önce şunu çalıştırın:\n${cmd}`
    : `${warn} Korumak için önce staging dalını elle yedekleyin.`;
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
    <Card tone="amber" label="Müdahale gerekli" testId="escalation-card">
      <p className="text-xs font-medium uppercase tracking-wide text-signal-amber">
        {interrupted ? "Koşu yarıda kaldı" : "Müdahale gerekli"}
      </p>
      {interrupted && (
        <p className="text-sm text-signal-amber" data-testid="interrupted-hint">
          {INTERRUPTED_HINT}
        </p>
      )}
      {snap.escalation_reason && (
        <p className="text-sm text-signal-amber">
          Eskalasyon: {ESCALATION_LABEL[snap.escalation_reason] ?? snap.escalation_reason}
          {lastEscalationDetail(events)}
        </p>
      )}
      {snap.state === "ESCALATED" && escalatedTasks.length === 0 && (
        <p className="text-xs text-ink-2">
          Bu eskalasyonda daemon yalnız iptali kabul eder (otomatik rebase/yeniden deneme yok).
        </p>
      )}
      {finalRed && (
        <div className="rounded border border-signal-red/40 p-2 text-xs text-signal-red" data-testid="final-gate-abort-warning">
          <p>
            Son kapı (staging) kırmızı: tüm görevler staging'e indi ama birleştirilemedi. İptal yıkıcıdır — staging dalı
            ve <code>aios/{snap.run_id}/*</code> dalları silinir.
            {recoveryCmd ? " Korumak için iptalden önce:" : " Korumak için iptalden önce staging dalını elle yedekleyin."}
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
          İptal et
        </Button>
        {act.waiting && <span className="text-xs text-ink-3">karar işleniyor…</span>}
      </div>
    </Card>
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
  const [profile, setProfile] = useState("");
  return (
    <li className="rounded border border-line p-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <code className="shrink-0 text-ink-3">{task.task_id}</code>
        {title && <span className="min-w-0 flex-1 truncate">{title}</span>}
        <span className="ml-auto shrink-0 text-xs text-ink-3">deneme {task.attempt}</span>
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
          Yeniden dene
        </Button>
        <input
          className={`${inputCls} w-40`}
          placeholder="profil"
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
          aria-label={`${task.task_id} için profil`}
        />
        <Button
          disabled={act.busy || !profile.trim()}
          onClick={() =>
            void act.run((a) =>
              a.resolveTask(runId, task.task_id, { action: "switch_profile_retry", profile_override: profile.trim() }),
            )
          }
        >
          Profille dene
        </Button>
        <Button tone="danger" disabled={act.busy} onClick={onSkip}>
          Atla
        </Button>
      </div>
    </li>
  );
}
