// Oturum akışı (Faz 8 C2; ADR-012 D5): kronolojik mesajlar (Markdown + kopyalanabilir kod blokları),
// canlı akış metni, görev kartları, hata ipuçları, uyarı bantları ve altta giriş kutusu (model seçici +
// proje çipi). Akış içi kartlar (`children`) mesajların altında, giriş kutusunun üstünde belirir.
// Renk yalnız sinyal: kehribar = uyarı, kırmızı = hata; model/saat nötr gri.
import { useEffect, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import type {
  ChatTurn,
  ModelCatalog,
  Session,
  SessionTask,
  StartTaskRequest,
} from "../../api/types";
import type { SessionViewState } from "../../api/sessionWs";
import { hintsFor } from "../../api/sessionWs";
import type { StreamStatus } from "../../api/ws";
import { Button } from "../../components/ui";
import { useT } from "../../i18n";
import {
  fmtTime,
  SESSION_HINT_LABEL,
  SESSION_WARNING_LABEL,
  sessionErrorKindLabel,
} from "../../lib/labels";
import { parseMarkdown } from "../../lib/markdown";
import { findProvider, readDismissed, setDismissed, writeLastModel } from "./chatPrefs";
import { Composer } from "./Composer";
import { CopyButton, Markdown } from "./Markdown";
import { ModelPicker } from "./ModelPicker";
import { ProjectChip } from "./ProjectChip";
import { TaskCard, taskErrorText } from "./TaskCard";
import type { RunStateView } from "./useRunStates";

export interface CatalogState {
  data: ModelCatalog | null;
  loading: boolean;
  error: string | null;
  refresh?: () => void;
}

export interface ChatPanelProps {
  session: Session;
  state: SessionViewState;
  status: StreamStatus;
  busy: boolean;
  actionError: string | null;
  onSend: (content: string) => Promise<boolean>;
  onCancel: () => void;
  onChangeModel: (provider: string, model: string) => Promise<boolean>;
  onToggleAskTools: (on: boolean) => void;
  onDismissWarning: (code: string) => void;
  /** Model seçici açık mı (ipucu düğmesi ya da Cmd+K "Modeli değiştir"); üst bileşen yönetir. */
  modelFormOpen: boolean;
  onModelFormOpen: (open: boolean) => void;
  /** Mesajların altındaki akış içi kartlar (eleştiri, defter özeti, aktarma). */
  children?: ReactNode;
  /** Tahmini token sınırı aşıldıysa yeni tur için onay (D13); test için değiştirilebilir. */
  confirmFn?: (msg: string) => boolean;
  /** Model kataloğu (`GET /api/models`); yoksa seçici ham takma adı gösterir. */
  catalog?: CatalogState;
  /** Bağlı projenin adı (yoksa null). */
  projectName?: string | null;
  /** Sohbetten görev (ADR-012 D4); hata fırlatır. */
  onStartTask?: (body: StartTaskRequest) => Promise<unknown>;
  onOpenRun?: (runId: string) => void;
  runStates?: Record<string, RunStateView>;
  /** Yeni sohbetten taşınan (gönderilemeyen) metin. */
  initialDraft?: string;
  inputRef?: Ref<HTMLTextAreaElement>;
}

const STATUS_KEY = {
  connecting: "session.chat.status.connecting",
  open: "session.chat.status.open",
  reconnecting: "session.chat.status.reconnecting",
  stopped: "session.chat.status.stopped",
} as const satisfies Record<StreamStatus, string>;

export function ChatPanel(p: ChatPanelProps) {
  const { session, state } = p;
  const t = useT();
  const [text, setText] = useState(p.initialDraft ?? "");
  const [sending, setSending] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  // Token sınırı onayı (D13): banner kapatılsa da ihtiyaç kalır; onaydan sonra oturum boyunca sorulmaz.
  // Sayfa yenilenince sıfırlanır (snapshot uyarı taşımaz; sunucu sonraki turda uyarıyı yeniden yayar).
  const [needTokenOk, setNeedTokenOk] = useState(false);
  const [tokenOk, setTokenOk] = useState(false);
  const [dismissed, setDismissedState] = useState<string[]>(() => readDismissed());
  const [turnTaskBusy, setTurnTaskBusy] = useState<string | null>(null);
  const [turnTaskErr, setTurnTaskErr] = useState<{ turnId: string; text: string } | null>(null);
  const [sendingTask, setSendingTask] = useState(false);
  const [taskSendErr, setTaskSendErr] = useState<string | null>(null);
  const hasTokenWarning = state.warnings.some((w) => w.code === "session_est_tokens");
  useEffect(() => {
    if (hasTokenWarning) setNeedTokenOk(true);
  }, [hasTokenWarning]);
  const streaming = state.inFlight !== null;
  const archived = session.status === "archived";
  const isChat = session.mode === "chat";
  const catalog = p.catalog?.data ?? null;

  // Yanıt akarken model seçici açık kalmaz (P2-F m4; açılış da engellenir).
  const { modelFormOpen, onModelFormOpen } = p;
  useEffect(() => {
    if (streaming && modelFormOpen) onModelFormOpen(false);
  }, [streaming, modelFormOpen, onModelFormOpen]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [state.turns.length, state.inFlight?.text]);

  const submitContent = async (content: string, clear: boolean) => {
    if (!content || sending || streaming || archived) return;
    if (!tokenOk && (needTokenOk || hasTokenWarning)) {
      const ok = (p.confirmFn ?? ((m) => window.confirm(m)))(t("session.chat.tokenConfirm"));
      if (!ok) return;
      setTokenOk(true);
    }
    setSending(true);
    try {
      // Gönderim başarısızsa onay geri alınır: kullanıcı kabul ettiği turun gitmediğini görür, yeniden
      // denemede sınır uyarısı tekrar sorulur (sessizce onaylı sayılmaz).
      if (await p.onSend(content)) {
        if (clear) setText("");
      } else setTokenOk(false);
    } finally {
      setSending(false);
    }
  };

  const lastIdx = state.turns.length ? state.turns[state.turns.length - 1]!.idx : -1;
  const failure = state.failure;
  const hints = failure ? failure.hints : [];
  // Başarısız turun yeniden denenmesi: ondan önceki son kullanıcı mesajı yeniden gönderilir.
  const failedTurn = failure ? state.turns.find((x) => x.turn_id === failure.turnId) : undefined;
  const retryContent = useMemo(() => {
    if (!failure) return null;
    const before = failedTurn ? state.turns.filter((x) => x.idx < failedTurn.idx) : state.turns;
    return [...before].reverse().find((x) => x.role === "user")?.content ?? null;
  }, [failure, failedTurn, state.turns]);

  // Görevler: model önerisi asistan turuna, elle görev kullanıcı turuna bağlanır; bağlanamayanlar sonda.
  const { byTurn, orphans } = useMemo(() => {
    const ids = new Set(state.turns.map((x) => x.turn_id));
    const m = new Map<string, SessionTask[]>();
    const rest: SessionTask[] = [];
    for (const task of state.tasks) {
      if (task.turn_id && ids.has(task.turn_id)) m.set(task.turn_id, [...(m.get(task.turn_id) ?? []), task]);
      else rest.push(task);
    }
    return { byTurn: m, orphans: rest };
  }, [state.tasks, state.turns]);

  const canStartTask = !!session.project_id && !archived && !!p.onStartTask;
  const blockedReason = !session.project_id
    ? t("session.task.needProject")
    : archived
      ? t("session.task.archived")
      : null;

  const renderCard = (task: SessionTask | null, fallbackTitle?: string, pending = false, key?: string) => (
    <TaskCard
      key={key ?? task?.proposal_id ?? fallbackTitle ?? "pending"}
      task={task}
      {...(fallbackTitle !== undefined ? { fallbackTitle } : {})}
      pending={pending}
      runState={task?.run_id ? p.runStates?.[task.run_id] : undefined}
      canStart={canStartTask}
      blockedReason={blockedReason}
      dismissed={!!task && dismissed.includes(task.proposal_id)}
      onStart={async (x) => {
        await p.onStartTask?.({ proposal_id: x.proposal_id });
      }}
      onDismiss={(x) => setDismissedState(setDismissed(x.proposal_id, true))}
      onRestore={(x) => setDismissedState(setDismissed(x.proposal_id, false))}
      onOpenRun={(runId) => p.onOpenRun?.(runId)}
    />
  );

  const startTurnTask = async (turn: ChatTurn) => {
    if (!p.onStartTask || turnTaskBusy) return;
    setTurnTaskBusy(turn.turn_id);
    setTurnTaskErr(null);
    try {
      await p.onStartTask({ turn_id: turn.turn_id });
    } catch (e) {
      setTurnTaskErr({ turnId: turn.turn_id, text: taskErrorText(e, t) });
    } finally {
      setTurnTaskBusy(null);
    }
  };

  // "Görev olarak gönder" (P2-F M2): yazılan metin doğrudan BUILD görevi olur; model turu açılmaz (0 token).
  // Başarıda metin temizlenir ve kart akışta (taskStarted / session.task_started) görünür; hatada metin kalır.
  const sendAsTask = async () => {
    const content = text.trim();
    if (!content || !p.onStartTask || !canStartTask || sendingTask || sending) return;
    setSendingTask(true);
    setTaskSendErr(null);
    try {
      await p.onStartTask({ request: content });
      setText("");
    } catch (e) {
      setTaskSendErr(taskErrorText(e, t));
    } finally {
      setSendingTask(false);
    }
  };

  const changeModel = async (provider: string, model: string) => {
    if (provider === session.active_provider && model === session.active_model) return;
    // Hata: oturumun modeli değişmez (seçim geri alınmış olur), ileti giriş kutusunun üstünde görünür.
    if (await p.onChangeModel(provider, model)) writeLastModel({ provider, model });
  };

  const family = findProvider(catalog, session.active_provider)?.family ?? session.active_family ?? null;
  // Aile bilinmiyorsa temkinli taraf: uyarı gösterilir (gizli dosya süzgeci yalnız Claude'da tam).
  const nonClaude = family !== "anthropic";
  const truncated = state.warnings.find((w) => w.code === "context_truncated");
  const banners = state.warnings.filter((w) => w.code !== "context_truncated");

  return (
    <div className="space-y-4">
      {p.status !== "open" && (
        <p className="text-xs text-ink-3" data-testid="stream-status" aria-live="polite">
          {t(STATUS_KEY[p.status])}
        </p>
      )}
      {banners.map((w) => (
        <div
          key={w.code}
          role="status"
          data-testid={`warning-${w.code}`}
          className="flex items-start justify-between gap-2 rounded border border-signal-amber/40 bg-signal-amber/10 px-3 py-2 text-sm text-signal-amber"
        >
          <span>
            {SESSION_WARNING_LABEL[w.code] ?? w.message}
            {w.code === "critique_failed" && w.message ? ` (${w.message})` : ""}
          </span>
          <button
            type="button"
            aria-label={t("session.chat.dismissWarning")}
            className="shrink-0 text-xs text-ink-3 hover:text-ink"
            onClick={() => p.onDismissWarning(w.code)}
          >
            {t("session.chat.dismiss")}
          </button>
        </div>
      ))}
      {state.modelNotice && <p className="text-xs text-ink-3">{state.modelNotice}</p>}

      <div className="space-y-3" data-testid="turns">
        {state.turns.length === 0 && !streaming && (
          <p className="text-sm text-ink-3">
            {isChat
              ? t("session.chat.emptyChat")
              : session.mode === "ask"
                ? t("session.chat.emptyAsk")
                : t("session.chat.emptyDesign")}
          </p>
        )}
        {truncated && (
          <p className="text-xs text-ink-3" role="status" data-testid="context-truncated">
            {t("session.chat.contextTruncated", {
              n: Number(truncated.extra.dropped_turns ?? 0),
              w: Number(truncated.extra.window_turns ?? 0),
            })}
          </p>
        )}
        {state.turns.map((turn) => {
          if (streaming && state.inFlight?.turnId === turn.turn_id) return null;
          const tasks = byTurn.get(turn.turn_id) ?? [];
          const mine = turn.role === "user";
          const hasManual = mine && tasks.length > 0;
          return (
            <div key={turn.turn_id} className="space-y-2">
              <TurnBubble
                turn={turn}
                tasks={mine ? [] : tasks}
                renderCard={renderCard}
                actions={
                  <>
                    {turn.content && <CopyButton text={turn.content} label={t("session.msg.copyMessage")} />}
                    {mine && p.onStartTask && !hasManual && (
                      <StartAsTaskButton
                        disabled={!canStartTask || turnTaskBusy !== null}
                        busy={turnTaskBusy === turn.turn_id}
                        reason={blockedReason}
                        onClick={() => void startTurnTask(turn)}
                      />
                    )}
                  </>
                }
              />
              {turnTaskErr?.turnId === turn.turn_id && (
                <p role="alert" className="text-xs text-signal-red" data-testid="turn-task-error">
                  {turnTaskErr.text}
                </p>
              )}
              {mine && tasks.map((x) => renderCard(x))}
            </div>
          );
        })}
        {state.inFlight && (
          <div className="text-sm" data-testid="in-flight">
            <div className="mb-1 text-xs text-ink-3">
              {t("session.chat.writing")}
              {state.inFlight.stale && (
                <span className="ml-2 text-signal-amber" data-testid="in-flight-stale">
                  {t("session.chat.stale")}
                </span>
              )}
            </div>
            <div aria-live="polite" aria-atomic="false" className="text-ink">
              <Markdown text={state.inFlight.text} renderTask={(b, i) => renderCard(null, b.title, true, `if-${i}`)} />
            </div>
          </div>
        )}
        {orphans.map((x) => renderCard(x))}
        <div ref={endRef} />
      </div>

      {failure && !streaming && lastIdx >= 0 && (
        <div
          role="alert"
          data-testid="turn-failure"
          className="space-y-1 rounded border border-signal-red/40 bg-signal-red/10 p-3 text-sm text-signal-red"
        >
          <p>
            {failure.interrupted && failure.errorKind !== "daemon_restart" ? `${t("session.chat.cut")} ` : ""}
            {sessionErrorKindLabel(failure.errorKind)}
            {failure.detail && failure.errorKind !== "cancelled" ? ` ${failure.detail}` : ""}
          </p>
          {(hints.length ? hints : hintsFor(failure.errorKind)).map((h) => (
            <p key={h} className="text-xs" data-testid={`hint-${h}`}>
              {SESSION_HINT_LABEL[h] ?? h}
              {h === "change_model" && (
                <button type="button" className="ml-2 underline" onClick={() => p.onModelFormOpen(true)}>
                  {t("session.chat.changeModel")}
                </button>
              )}
            </p>
          ))}
          {retryContent && !archived && (
            <button
              type="button"
              className="text-xs underline disabled:opacity-40"
              disabled={sending || p.busy}
              onClick={() => void submitContent(retryContent, false)}
            >
              {t("session.msg.retry")}
            </button>
          )}
        </div>
      )}

      {p.children}

      <Composer
        value={text}
        onChange={(v) => {
          setText(v);
          if (taskSendErr) setTaskSendErr(null);
        }}
        onSubmit={() => void submitContent(text.trim(), true)}
        placeholder={
          isChat
            ? t("session.chat.placeholderChat")
            : session.mode === "ask"
              ? t("session.chat.placeholderAsk")
              : t("session.chat.placeholderDesign")
        }
        ariaLabel={t("session.chat.message")}
        submitLabel={t("session.chat.send")}
        canSubmit={!!text.trim() && !sending && !streaming && !archived}
        disabled={archived}
        error={taskSendErr ?? p.actionError}
        readOnly={sending || sendingTask}
        {...(p.inputRef ? { inputRef: p.inputRef } : {})}
        {...(p.onStartTask
          ? {
              alt: {
                label: sendingTask ? t("session.task.starting") : t("session.chat.sendAsTask"),
                hint: t("session.chat.sendAsTaskHint"),
                onRun: () => void sendAsTask(),
                disabled: !canStartTask || !text.trim() || sendingTask || sending,
                reason: blockedReason,
              },
            }
          : {})}
        leading={
          <>
            <ModelPicker
              catalog={catalog}
              loading={p.catalog?.loading ?? false}
              error={p.catalog?.error ?? null}
              {...(p.catalog?.refresh ? { onRefresh: p.catalog.refresh } : {})}
              value={{ provider: session.active_provider, model: session.active_model }}
              fallbackLabel={session.active_model}
              disabled={streaming || p.busy || archived}
              open={p.modelFormOpen}
              onOpenChange={p.onModelFormOpen}
              onSelect={(c) => void changeModel(c.provider, c.model)}
            />
            {session.mode !== "design" && (
              <ProjectChip
                projectName={session.project_id ? (p.projectName ?? session.project_id) : null}
                readOn={session.ask_tools}
                disabled={streaming || p.busy || archived}
                nonClaude={nonClaude}
                onToggle={() => p.onToggleAskTools(!session.ask_tools)}
              />
            )}
          </>
        }
        trailing={
          streaming ? (
            <Button tone="danger" onClick={p.onCancel} disabled={p.busy}>
              {t("session.chat.cancel")}
            </Button>
          ) : undefined
        }
      />
    </div>
  );
}

function StartAsTaskButton({
  disabled,
  busy,
  reason,
  onClick,
}: {
  disabled: boolean;
  busy: boolean;
  reason: string | null;
  onClick: () => void;
}) {
  const t = useT();
  return (
    <button
      type="button"
      disabled={disabled}
      title={disabled && reason ? reason : t("session.msg.startAsTaskHint")}
      onClick={onClick}
      className="text-xs text-ink-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
    >
      {busy ? t("session.task.starting") : t("session.msg.startAsTask")}
      {disabled && reason && <span className="sr-only"> ({reason})</span>}
    </button>
  );
}

function TurnBubble({
  turn,
  tasks,
  renderCard,
  actions,
}: {
  turn: ChatTurn;
  /** Bu asistan turuna bağlı model önerileri (sonuncusu metindeki son görev bloğunun yerine çizilir). */
  tasks: SessionTask[];
  renderCard: (task: SessionTask | null, fallbackTitle?: string, pending?: boolean, key?: string) => ReactNode;
  actions: ReactNode;
}) {
  const t = useT();
  const mine = turn.role === "user";
  const bad = turn.status === "failed" || turn.status === "interrupted";
  // Tek ayrıştırma: aynı bloklar hem çizime hem "görev bloğu var mı" sorusuna gider (P2-F M1).
  const blocks = useMemo(() => (mine || !turn.content ? null : parseMarkdown(turn.content)), [mine, turn.content]);
  // Son görev bloğu (daemon sonuncuyu okur) ilk öneriyle eşlenir; bloğu olmayan öneri metnin altına çizilir.
  const placed = !mine && tasks.length > 0 && !!blocks?.some((b) => b.kind === "task");
  return (
    <div
      data-testid={`turn-${turn.idx}`}
      className={mine ? "group ml-12 rounded bg-elevated p-3 text-sm text-ink" : "group text-sm text-ink"}
    >
      <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-ink-3">
        <span>
          {mine
            ? t("session.chat.you")
            : turn.role === "critique"
              ? t("session.chat.critique")
              : (turn.model_name ?? t("session.chat.assistant"))}
        </span>
        <span>{fmtTime(turn.created_at)}</span>
        {bad && (
          <span className="text-signal-red">
            {turn.status === "interrupted" ? t("session.chat.interrupted") : t("session.chat.failed")}
            {turn.error_kind ? ` · ${turn.error_kind}` : ""}
          </span>
        )}
      </div>
      {mine ? (
        <div className="whitespace-pre-wrap break-words">{turn.content}</div>
      ) : turn.content ? (
        <Markdown
          text={turn.content}
          {...(blocks ? { blocks } : {})}
          renderTask={(b, i, last) => {
            if (last && tasks[0]) return renderCard(tasks[0], b.title);
            return renderCard(null, b.title, !b.closed, `${turn.turn_id}-b${i}`);
          }}
        />
      ) : (
        <div>{bad ? t("session.chat.noReply") : ""}</div>
      )}
      {/* Metinde bloğu bulunmayan öneriler (ör. çit biçimi farklı) yine kart olarak gösterilir. */}
      {tasks.slice(placed ? 1 : 0).map((x) => (
        <div key={x.proposal_id} className="mt-2">
          {renderCard(x)}
        </div>
      ))}
      {!mine && (turn.referenced_files?.length ?? 0) > 0 && (
        <p className="mt-1 break-words text-xs text-ink-3">{t("session.chat.files", { list: turn.referenced_files!.join(", ") })}</p>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-3" data-testid={`turn-actions-${turn.idx}`}>
        {actions}
      </div>
    </div>
  );
}
