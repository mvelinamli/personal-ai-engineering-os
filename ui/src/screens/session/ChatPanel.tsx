// Sohbet: turlar, canlı akış metni, gönderme/iptal, model değiştirme, hata ipuçları ve uyarı bantları.
import { useEffect, useRef, useState } from "react";
import type { ChatTurn, ProviderHealthView, Session } from "../../api/types";
import type { SessionViewState } from "../../api/sessionWs";
import { hintsFor } from "../../api/sessionWs";
import type { StreamStatus } from "../../api/ws";
import { Button, ErrorNote, Panel, inputCls } from "../../components/ui";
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
  /** Tahmini token sınırı aşıldıysa yeni tur için onay (D13); test için değiştirilebilir. */
  confirmFn?: (msg: string) => boolean;
}

const STATUS_TEXT: Record<StreamStatus, string> = {
  connecting: "Bağlanılıyor…",
  open: "Canlı",
  reconnecting: "Yeniden bağlanılıyor…",
  stopped: "Bağlantı kapalı",
};

export function ChatPanel(p: ChatPanelProps) {
  const { session, state } = p;
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [showModel, setShowModel] = useState(false);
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

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [state.turns.length, state.inFlight?.text]);

  const submit = async () => {
    const content = text.trim();
    if (!content || sending || streaming) return;
    if (!tokenOk && (needTokenOk || hasTokenWarning)) {
      const ok = (p.confirmFn ?? ((m) => window.confirm(m)))(
        "Bu oturum tahmini token sınırını aştı. Yine de yeni tur gönderilsin mi?",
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
    <Panel
      title={`${session.title || "(başlıksız)"}`}
      actions={
        <span className="flex flex-wrap items-center gap-2 text-xs text-zinc-400">
          <span data-testid="stream-status" aria-live="polite">
            {STATUS_TEXT[p.status]}
          </span>
          <button
            type="button"
            className="rounded bg-zinc-800 px-2 py-0.5 hover:bg-zinc-700"
            onClick={() => setShowModel((v) => !v)}
            aria-expanded={showModel}
            title="Modeli değiştir"
          >
            {session.active_provider} / {session.active_model}
          </button>
        </span>
      }
    >
      <div className="space-y-3">
        {state.warnings.map((w) => (
          <div
            key={w.code}
            role="status"
            data-testid={`warning-${w.code}`}
            className="flex items-start justify-between gap-2 rounded border border-amber-800 bg-amber-950/40 px-2 py-1 text-sm text-amber-200"
          >
            <span>
              {SESSION_WARNING_LABEL[w.code] ?? w.message}
              {w.code === "critique_failed" && w.message ? ` (${w.message})` : ""}
            </span>
            <button
              type="button"
              aria-label="Uyarıyı kapat"
              className="shrink-0 text-xs text-amber-400 hover:text-amber-200"
              onClick={() => p.onDismissWarning(w.code)}
            >
              kapat
            </button>
          </div>
        ))}
        {state.modelNotice && <p className="text-xs text-sky-300">{state.modelNotice}</p>}

        {showModel && (
          <ModelForm
            session={session}
            providers={p.providers}
            disabled={streaming || p.busy}
            onChange={async (prov, model) => {
              if (await p.onChangeModel(prov, model)) setShowModel(false);
            }}
          />
        )}
        {session.mode === "ask" && (
          <label className="flex items-center gap-2 text-xs text-zinc-400">
            <input
              type="checkbox"
              checked={session.ask_tools}
              disabled={streaming || p.busy}
              onChange={(e) => p.onToggleAskTools(e.target.checked)}
            />
            Dosya araçları (modelin projeyi salt okunur gezmesi)
          </label>
        )}

        <div className="max-h-[32rem] min-h-40 space-y-2 overflow-y-auto" data-testid="turns">
          {state.turns.length === 0 && !streaming && (
            <p className="text-sm text-zinc-500">
              {session.mode === "ask"
                ? "Projeyle ilgili bir soru sorun."
                : "Tasarımı anlatın; kararlar Karar Defterine işlenir."}
            </p>
          )}
          {state.turns.map((t) => (
            <TurnBubble key={t.turn_id} turn={t} hidden={streaming && state.inFlight?.turnId === t.turn_id} />
          ))}
          {state.inFlight && (
            <div className="rounded border border-sky-900 bg-sky-950/30 p-2 text-sm" data-testid="in-flight">
              <div className="mb-1 text-xs text-sky-400">
                Yanıt yazılıyor…
                {state.inFlight.stale && (
                  <span className="ml-2 text-amber-400" data-testid="in-flight-stale">
                    (akış eksik olabilir; yeniden senkronize ediliyor)
                  </span>
                )}
              </div>
              <div aria-live="polite" aria-atomic="false" className="whitespace-pre-wrap break-words text-zinc-200">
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
            className="space-y-1 rounded border border-rose-800 bg-rose-950/40 p-2 text-sm text-rose-200"
          >
            <p>
              {failure.interrupted && failure.errorKind !== "daemon_restart" ? "Yanıt kesildi. " : ""}
              {sessionErrorKindLabel(failure.errorKind)}
              {failure.detail && failure.errorKind !== "cancelled" ? ` ${failure.detail}` : ""}
            </p>
            {(hints.length ? hints : hintsFor(failure.errorKind)).map((h) => (
              <p key={h} className="text-xs text-rose-300" data-testid={`hint-${h}`}>
                {SESSION_HINT_LABEL[h] ?? h}
                {h === "change_model" && (
                  <button
                    type="button"
                    className="ml-2 underline"
                    onClick={() => setShowModel(true)}
                  >
                    Modeli değiştir
                  </button>
                )}
              </p>
            ))}
          </div>
        )}

        <ErrorNote text={p.actionError} />

        <div className="space-y-2">
          <textarea
            aria-label="Mesaj"
            className={`${inputCls} min-h-20`}
            placeholder={session.mode === "ask" ? "Soru yazın…" : "Tasarımı tartışın…"}
            value={text}
            disabled={session.status === "archived"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void submit();
              }
            }}
          />
          <div className="flex items-center gap-2">
            <Button
              tone="primary"
              onClick={() => void submit()}
              disabled={!text.trim() || sending || streaming || session.status === "archived"}
            >
              Gönder
            </Button>
            {streaming && (
              <Button tone="danger" onClick={p.onCancel} disabled={p.busy}>
                İptal et
              </Button>
            )}
            <span className="text-xs text-zinc-500">⌘/Ctrl+Enter ile gönder</span>
          </div>
        </div>
      </div>
    </Panel>
  );
}

function TurnBubble({ turn, hidden }: { turn: ChatTurn; hidden: boolean }) {
  if (hidden) return null;
  const mine = turn.role === "user";
  const bad = turn.status === "failed" || turn.status === "interrupted";
  return (
    <div
      data-testid={`turn-${turn.idx}`}
      className={`rounded p-2 text-sm ${
        mine ? "ml-8 bg-zinc-800 text-zinc-100" : "mr-8 border border-zinc-800 bg-zinc-900 text-zinc-200"
      }`}
    >
      <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
        <span>{mine ? "Siz" : turn.role === "critique" ? "Eleştiri" : (turn.model_name ?? "Asistan")}</span>
        <span>{fmtTime(turn.created_at)}</span>
        {bad && (
          <span className="rounded bg-rose-900/60 px-1 text-rose-200">
            {turn.status === "interrupted" ? "yarıda kaldı" : "başarısız"}
            {turn.error_kind ? ` · ${turn.error_kind}` : ""}
          </span>
        )}
      </div>
      <div className="whitespace-pre-wrap break-words">{turn.content || (bad ? "(yanıt alınamadı)" : "")}</div>
      {!mine && (turn.referenced_files?.length ?? 0) > 0 && (
        <p className="mt-1 break-words text-xs text-zinc-500">Dosyalar: {turn.referenced_files!.join(", ")}</p>
      )}
    </div>
  );
}

function ModelForm({
  session,
  providers,
  disabled,
  onChange,
}: {
  session: Session;
  providers: ProviderHealthView[];
  disabled: boolean;
  onChange: (provider: string, model: string) => Promise<void>;
}) {
  const [provider, setProvider] = useState(session.active_provider);
  const [model, setModel] = useState(session.active_model);
  const names = Array.from(new Set([session.active_provider, ...providers.map((p) => p.provider)]));
  const health = providers.find((p) => p.provider === provider);
  return (
    <div className="space-y-2 rounded border border-zinc-800 p-2" data-testid="model-form">
      <div className="flex flex-wrap gap-2">
        <select
          aria-label="Sağlayıcı"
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
          aria-label="Model"
          className={`${inputCls} w-48`}
          value={model}
          onChange={(e) => setModel(e.target.value)}
          placeholder="model adı"
        />
        <Button
          disabled={disabled || !provider || !model.trim()}
          onClick={() => void onChange(provider, model.trim())}
        >
          Değiştir
        </Button>
      </div>
      {health && health.state !== "closed" && (
        <p className="text-xs text-amber-400">
          Bu sağlayıcının devresi {health.state === "open" ? "açık" : "yarı açık"} ({health.reason}).
        </p>
      )}
      <p className="text-xs text-zinc-500">
        DESIGN'da model ailesi değişirse defter önce yeniden sıkıştırılır. Yanıt sürerken model değiştirilemez.
      </p>
    </div>
  );
}
