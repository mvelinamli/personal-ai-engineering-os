// Oturum akışı (Faz 8 C2): kronolojik mesajlar, canlı akış metni, hata ipuçları, uyarı bantları ve
// altta Build ile aynı giriş kutusu. Akış içi kartlar (`children`) mesajların altında, giriş kutusunun
// üstünde belirir. Renk yalnız sinyal: kehribar = uyarı, kırmızı = hata; model/saat nötr gri.
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ChatTurn, ProviderHealthView, Session } from "../../api/types";
import type { SessionViewState } from "../../api/sessionWs";
import { hintsFor } from "../../api/sessionWs";
import type { StreamStatus } from "../../api/ws";
import { Composer } from "../../components/Composer";
import { Button, inputCls } from "../../components/ui";
import { useT } from "../../i18n";
import {
  fmtTime,
  SESSION_HINT_LABEL,
  SESSION_WARNING_LABEL,
  sessionErrorKindLabel,
} from "../../lib/labels";

export interface ChatPanelProps {
  session: Session;
  state: SessionViewState;
  status: StreamStatus;
  busy: boolean;
  actionError: string | null;
  providers: ProviderHealthView[];
  onSend: (content: string) => Promise<boolean>;
  onCancel: () => void;
  onChangeModel: (provider: string, model: string) => Promise<boolean>;
  onToggleAskTools: (on: boolean) => void;
  onDismissWarning: (code: string) => void;
  /** Model formu (etiket tıklaması ya da Cmd+K) açık mı; üst bileşen yönetir. */
  modelFormOpen: boolean;
  onModelFormOpen: (open: boolean) => void;
  /** Mesajların altındaki akış içi kartlar (eleştiri, defter özeti, aktarma). */
  children?: ReactNode;
  /** Tahmini token sınırı aşıldıysa yeni tur için onay (D13); test için değiştirilebilir. */
  confirmFn?: (msg: string) => boolean;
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
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  // Token sınırı onayı (D13): banner kapatılsa da ihtiyaç kalır; onaydan sonra oturum boyunca sorulmaz.
  // Sayfa yenilenince sıfırlanır (snapshot uyarı taşımaz; sunucu sonraki turda uyarıyı yeniden yayar).
  const [needTokenOk, setNeedTokenOk] = useState(false);
  const [tokenOk, setTokenOk] = useState(false);
  const hasTokenWarning = state.warnings.some((w) => w.code === "session_est_tokens");
  useEffect(() => {
    if (hasTokenWarning) setNeedTokenOk(true);
  }, [hasTokenWarning]);
  const streaming = state.inFlight !== null;
  const archived = session.status === "archived";

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [state.turns.length, state.inFlight?.text]);

  const submit = async () => {
    const content = text.trim();
    if (!content || sending || streaming || archived) return;
    if (!tokenOk && (needTokenOk || hasTokenWarning)) {
      const ok = (p.confirmFn ?? ((m) => window.confirm(m)))(
        t("session.chat.tokenConfirm"),
      );
      if (!ok) return;
      setTokenOk(true);
    }
    setSending(true);
    try {
      // Gönderim başarısızsa onay geri alınır: kullanıcı kabul ettiği turun gitmediğini görür, yeniden
      // denemede sınır uyarısı tekrar sorulur (sessizce onaylı sayılmaz).
      if (await p.onSend(content)) setText("");
      else setTokenOk(false);
    } finally {
      setSending(false);
    }
  };

  const lastIdx = state.turns.length ? state.turns[state.turns.length - 1]!.idx : -1;
  const failure = state.failure;
  const hints = failure ? failure.hints : [];

  return (
    <div className="space-y-4">
      {p.status !== "open" && (
        <p className="text-xs text-ink-3" data-testid="stream-status" aria-live="polite">
          {t(STATUS_KEY[p.status])}
        </p>
      )}
      {state.warnings.map((w) => (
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
            {session.mode === "ask" ? t("session.chat.emptyAsk") : t("session.chat.emptyDesign")}
          </p>
        )}
        {state.turns.map((turn) => (
          <TurnBubble key={turn.turn_id} turn={turn} hidden={streaming && state.inFlight?.turnId === turn.turn_id} />
        ))}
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
            <div aria-live="polite" aria-atomic="false" className="whitespace-pre-wrap break-words text-ink">
              {state.inFlight.text}
            </div>
          </div>
        )}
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
        </div>
      )}

      {p.children}

      {p.modelFormOpen && (
        <ModelForm
          session={session}
          providers={p.providers}
          disabled={streaming || p.busy}
          onToggleAskTools={p.onToggleAskTools}
          onChange={async (prov, model) => {
            if (await p.onChangeModel(prov, model)) p.onModelFormOpen(false);
          }}
        />
      )}

      <Composer
        value={text}
        onChange={setText}
        onSubmit={() => void submit()}
        placeholder={session.mode === "ask" ? t("session.chat.placeholderAsk") : t("session.chat.placeholderDesign")}
        ariaLabel={t("session.chat.message")}
        submitLabel={t("session.chat.send")}
        canSubmit={!!text.trim() && !sending && !streaming && !archived}
        disabled={archived}
        error={p.actionError}
        leading={
          <>
            <button
              type="button"
              className="truncate text-xs text-ink-3 hover:text-ink"
              onClick={() => p.onModelFormOpen(!p.modelFormOpen)}
              aria-expanded={p.modelFormOpen}
              title={t("session.chat.changeModel")}
            >
              {session.active_model}
            </button>
            {session.mode === "ask" && session.ask_tools && (
              <span className="shrink-0 text-xs text-ink-3" data-testid="ask-tools-tag">
                {t("session.chat.toolsOn")}
              </span>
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

function TurnBubble({ turn, hidden }: { turn: ChatTurn; hidden: boolean }) {
  const t = useT();
  if (hidden) return null;
  const mine = turn.role === "user";
  const bad = turn.status === "failed" || turn.status === "interrupted";
  return (
    <div data-testid={`turn-${turn.idx}`} className={mine ? "ml-12 rounded bg-elevated p-3 text-sm text-ink" : "text-sm text-ink"}>
      <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-ink-3">
        <span>{mine
            ? t("session.chat.you")
            : turn.role === "critique"
              ? t("session.chat.critique")
              : (turn.model_name ?? t("session.chat.assistant"))}</span>
        <span>{fmtTime(turn.created_at)}</span>
        {bad && (
          <span className="text-signal-red">
            {turn.status === "interrupted" ? t("session.chat.interrupted") : t("session.chat.failed")}
            {turn.error_kind ? ` · ${turn.error_kind}` : ""}
          </span>
        )}
      </div>
      <div className="whitespace-pre-wrap break-words">{turn.content || (bad ? t("session.chat.noReply") : "")}</div>
      {!mine && (turn.referenced_files?.length ?? 0) > 0 && (
        <p className="mt-1 break-words text-xs text-ink-3">{t("session.chat.files", { list: turn.referenced_files!.join(", ") })}</p>
      )}
    </div>
  );
}

function ModelForm({
  session,
  providers,
  disabled,
  onChange,
  onToggleAskTools,
}: {
  session: Session;
  providers: ProviderHealthView[];
  disabled: boolean;
  onChange: (provider: string, model: string) => Promise<void>;
  onToggleAskTools: (on: boolean) => void;
}) {
  const t = useT();
  const [provider, setProvider] = useState(session.active_provider);
  const [model, setModel] = useState(session.active_model);
  const names = Array.from(new Set([session.active_provider, ...providers.map((p) => p.provider)]));
  const health = providers.find((p) => p.provider === provider);
  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface p-3" data-testid="model-form">
      <div className="flex flex-wrap gap-2">
        <select
          aria-label={t("session.new.provider")}
          className={`${inputCls} w-auto`}
          value={provider}
          onChange={(e) => setProvider(e.target.value)}
        >
          {names.map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
        <input
          aria-label={t("session.new.model")}
          className={`${inputCls} w-48`}
          value={model}
          onChange={(e) => setModel(e.target.value)}
          placeholder={t("session.new.modelName")}
        />
        <Button
          disabled={disabled || !provider || !model.trim()}
          onClick={() => void onChange(provider, model.trim())}
        >
          {t("session.chat.change")}
        </Button>
      </div>
      {health && health.state !== "closed" && (
        <p className="text-xs text-signal-amber">
          {t(health.state === "open" ? "session.chat.circuitOpen" : "session.chat.circuitHalf", {
            reason: health.reason ?? "",
          })}
        </p>
      )}
      {session.mode === "ask" && (
        <label className="flex items-center gap-2 text-xs text-ink-2">
          <input
            type="checkbox"
            checked={session.ask_tools}
            disabled={disabled}
            onChange={(e) => onToggleAskTools(e.target.checked)}
          />
          {t("session.new.askTools")}
        </label>
      )}
      <p className="text-xs text-ink-3">
        {t("session.chat.modelNote")}
      </p>
    </div>
  );
}
