// Görev kartı (ADR-012 D4/D5, R7; ADR-013 D3): modelin ` ```aios-task ` önerisi ya da elle başlatılan görev.
// Model önerisi daemon'da OTOMATİK başlar (ADR-013): kart başlatılmış görevi koşu durumuyla (`useRunStates`)
// gösterir, koşu sürerken "Görevi iptal et" sunar ve "Koşuyu aç" bağlantısı verir. Otomatik başlatma
// başarısızsa (`session.task_start_failed`) hata kodu + "Yeniden dene" (elle `POST /tasks`) görünür;
// kapalı ayarda ("auto_start_tasks=false") öneri "Görevi başlat" / "Yoksay" ile elle başlatılır.
// Kart verisi her zaman snapshot `tasks` / `session.task_*` olaylarındandır; metindeki blok yalnız yer
// tutucudur (öneri gelmeden önce başlık gösterilir).
import { useState } from "react";
import { ApiRequestError } from "../../api/client";
import type { RunState, SessionTask } from "../../api/types";
import { Button, ErrorNote } from "../../components/ui";
import { errText } from "../../hooks";
import { useT, type MessageKey } from "../../i18n";
import { RUN_STATE_LABEL, stateTone } from "../../lib/labels";
import type { RunStateView } from "./useRunStates";

/** `POST /api/sessions/{id}/tasks` hata kodları → anlaşılır ileti (bilinmeyen kod: genel hata metni). */
const TASK_ERROR_CODES = [
  "project_required",
  "project_not_found",
  "task_already_started",
  "session_deleting",
  "session_not_found",
  "proposal_not_found",
  "turn_not_found",
  "task_too_large",
  "not_user_turn",
  "empty_task",
  "invalid_task_request",
  "build_start_failed",
  "tasks_unavailable",
  "shutting_down",
] as const;

/** Hata koduna göre ileti (`session.task_start_failed.code` ve `POST /tasks` hataları); bilinmeyen kod: genel metin. */
export function taskCodeText(code: string, t: (k: MessageKey) => string): string {
  return (TASK_ERROR_CODES as readonly string[]).includes(code)
    ? t(`session.task.error.${code}` as MessageKey)
    : t("session.task.error.unknown");
}

export function taskErrorText(e: unknown, t: (k: MessageKey) => string): string {
  if (e instanceof ApiRequestError && (TASK_ERROR_CODES as readonly string[]).includes(e.code))
    return t(`session.task.error.${e.code}` as MessageKey);
  return errText(e);
}

/** Bitmiş koşu durumları: iptal düğmesi gösterilmez. */
const ENDED_RUN_STATES: readonly RunState[] = ["COMPLETED", "ABORTED", "INTERRUPTED"];

export function TaskCard({
  task,
  fallbackTitle,
  pending = false,
  runState,
  canStart,
  blockedReason,
  dismissed,
  onCancelRun,
  onStart,
  onDismiss,
  onRestore,
  onOpenRun,
}: {
  /** Öneri/görev kaydı; yoksa (öneri henüz gelmedi ya da üretilmedi) yalnız başlık gösterilir. */
  task: SessionTask | null;
  fallbackTitle?: string;
  /** Akış sürüyor (blok henüz kapanmadı). */
  pending?: boolean;
  /** "unknown": anlık görüntü alınamadı (sonsuz yükleme yerine). */
  runState?: RunStateView | undefined;
  canStart: boolean;
  /** Başlatılamıyorsa görünür açıklama (ör. proje yok, arşivli oturum). */
  blockedReason?: string | null;
  dismissed: boolean;
  /** Koşuyu iptal eder (`POST /api/runs/{id}/abort`); hata fırlatır. */
  onCancelRun?: (runId: string) => Promise<void>;
  onStart: (task: SessionTask) => Promise<void>;
  onDismiss: (task: SessionTask) => void;
  onRestore: (task: SessionTask) => void;
  onOpenRun: (runId: string) => void;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const title = task?.title || fallbackTitle || t("session.task.untitled");
  // Kalıcı otomatik-başlatma sonucu (snapshot + olaylar; sayfa yenilenince de görünür, ADR-013 D6).
  const startFailure = task && !task.run_id ? (task.start_error ?? null) : null;
  const skipReason = task && !task.run_id ? (task.skip_reason ?? null) : null;
  const testId = `task-card-${task?.proposal_id ?? "pending"}`;

  if (task && dismissed && !task.run_id)
    return (
      <p className="flex flex-wrap items-center gap-2 text-xs text-ink-3" data-testid={`${testId}-dismissed`}>
        <span className="min-w-0 truncate">{t("session.task.dismissedLine", { title })}</span>
        <button type="button" className="underline hover:text-ink" onClick={() => onRestore(task)}>
          {t("session.task.restore")}
        </button>
      </p>
    );

  const start = async () => {
    if (!task || busy) return;
    setBusy(true);
    setErr(null);
    try {
      await onStart(task);
    } catch (e) {
      setErr(taskErrorText(e, t));
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    if (!task?.run_id || !onCancelRun || cancelling) return;
    setCancelling(true);
    setErr(null);
    try {
      await onCancelRun(task.run_id);
      // Başarıda "iptal ediliyor" kalır: koşu durumu bitene dek (cancellable=false) düğme yeniden açılmaz.
    } catch (e) {
      setErr(errText(e));
      setCancelling(false);
    }
  };
  const cancellable =
    !!task?.run_id && !!onCancelRun && !!runState && runState !== "unknown" && !ENDED_RUN_STATES.includes(runState);

  return (
    <section
      aria-label={t("session.task.aria", { title })}
      data-testid={testId}
      className="min-w-0 space-y-2 rounded-lg border border-line bg-surface p-3 text-sm"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
        <span className="text-[11px] font-medium uppercase tracking-wide text-ink-3">
          {t(
            task?.source === "manual"
              ? "session.task.manualLabel"
              : task?.run_id
                ? "session.task.startedLabel"
                : "session.task.label",
          )}
        </span>
        {task?.run_id && (
          <span
            className={`text-xs ${runState && runState !== "unknown" ? stateTone(runState) : "text-ink-3"}`}
            data-testid="task-run-state"
            aria-live="polite"
          >
            {runState === "unknown"
              ? t("session.task.runUnknown")
              : runState
                ? RUN_STATE_LABEL[runState]
                : t("session.task.runLoading")}
          </span>
        )}
      </div>
      <p className="break-words font-medium text-ink">{title}</p>
      {task?.request && !task.run_id && (
        <details className="text-xs text-ink-2">
          <summary className="cursor-pointer text-ink-3 hover:text-ink">{t("session.task.showRequest")}</summary>
          <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono">{task.request}</pre>
        </details>
      )}
      {pending && <p className="text-xs text-ink-3">{t("session.task.pending")}</p>}
      {!pending && !task && <p className="text-xs text-ink-3">{t("session.task.unavailable")}</p>}
      <ErrorNote text={err} />
      {task && !task.run_id && startFailure && (
        <p role="alert" className="text-xs text-signal-red" data-testid="task-start-failed">
          {t("session.task.autoFailed", { reason: taskCodeText(startFailure, t) })}
        </p>
      )}
      {skipReason && (
        <p className="text-xs text-ink-2" data-testid="task-auto-skipped">
          {t("session.task.autoSkipped", { reason: t(`session.task.skip.${skipReason}` as MessageKey) })}
        </p>
      )}
      {task && !task.run_id && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <Button tone="primary" disabled={!canStart || busy} onClick={() => void start()}>
              {busy ? t("session.task.starting") : t(startFailure ? "session.task.retry" : "session.task.start")}
            </Button>
            <Button disabled={busy} onClick={() => onDismiss(task)}>
              {t("session.task.dismiss")}
            </Button>
          </div>
          {!canStart && blockedReason && (
            <p className="text-xs text-ink-3" data-testid="task-blocked">
              {blockedReason}
            </p>
          )}
        </>
      )}
      {task?.run_id && (
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={() => onOpenRun(task.run_id!)}>{t("session.task.openRun")}</Button>
          {cancellable && (
            <Button tone="danger" disabled={cancelling} onClick={() => void cancel()} data-testid="task-cancel-run">
              {cancelling ? t("session.task.cancelling") : t("session.task.cancelRun")}
            </Button>
          )}
          <span className="text-xs text-ink-3">{t("session.task.runId", { id: task.run_id })}</span>
        </div>
      )}
    </section>
  );
}
