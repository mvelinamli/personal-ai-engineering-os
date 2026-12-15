// ASK/DESIGN oturum ekranı (ADR-008 D14): sol liste, orta sohbet, sağ bağlama duyarlı panel
// (DESIGN: Karar Defteri + eleştiri + Promote). `Workspace` (BUILD) bundan bağımsızdır.
import { useState } from "react";
import type { Session, SessionMode } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { Button, Empty, ErrorNote } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { ChatPanel } from "./ChatPanel";
import { CritiqueCardView } from "./CritiqueCard";
import { LedgerPanel } from "./LedgerPanel";
import { PromoteDialog } from "./PromoteDialog";
import { SessionList } from "./SessionList";
import { useSession } from "./useSession";

interface Props {
  mode: SessionMode;
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** Promote sonrası ya da aktarılmış oturumdan BUILD koşu ekranına geçiş. */
  onOpenRun: (runId: string, projectId: string | null) => void;
  createSocket?: WsLikeFactory;
  /** Oturum yaratıldı/arşivlendi/silindi: kabuk kenar çubuğu taslak listesini yeniler. */
  onListChanged?: () => void;
}

type WsLikeFactory = (url: string) => WsLike;

export function SessionsScreen({ mode, selected, onSelect, onOpenRun, createSocket, onListChanged }: Props) {
  const [refreshKey, setRefreshKey] = useState(0);
  return (
    <div className="grid gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
      <SessionList
        mode={mode}
        selected={selected}
        onSelect={onSelect}
        refreshKey={refreshKey}
        {...(onListChanged ? { onListChanged } : {})}
      />
      <div className="min-w-0">
        {selected ? (
          <SessionView
            key={selected}
            sessionId={selected}
            onOpenRun={onOpenRun}
            onGone={() => {
              onSelect(null);
              setRefreshKey((k) => k + 1);
              onListChanged?.();
            }}
            onChanged={() => {
              setRefreshKey((k) => k + 1);
              onListChanged?.();
            }}
            {...(createSocket ? { createSocket } : {})}
          />
        ) : (
          <Empty>Bir oturum seç ya da yeni oturum oluştur.</Empty>
        )}
      </div>
    </div>
  );
}

export function SessionView({
  sessionId,
  onOpenRun,
  onGone,
  onChanged,
  createSocket,
}: {
  sessionId: string;
  onOpenRun: Props["onOpenRun"];
  onGone: () => void;
  onChanged?: () => void;
  createSocket?: WsLikeFactory;
}) {
  const api = useApi();
  const s = useSession(sessionId, createSocket ? { createSocket } : {});
  const health = useLoader(() => api.providersHealth(), [api]);
  const [opErr, setOpErr] = useState<string | null>(null);
  const session: Session | null = s.state.session;

  if (s.error && !session) return <ErrorNote text={s.error} />;
  if (!session) return <Empty>{s.loading ? "Oturum yükleniyor…" : "Oturum yok."}</Empty>;

  const archive = async () => {
    setOpErr(null);
    try {
      await api.updateSession(sessionId, { status: session.status === "active" ? "archived" : "active" });
      onChanged?.();
      s.reload();
    } catch (e) {
      setOpErr(errText(e));
    }
  };
  const remove = async () => {
    if (!window.confirm("Oturum ve tüm turları silinsin mi? (Aktarılmış proje/koşu etkilenmez.)")) return;
    setOpErr(null);
    try {
      await api.deleteSession(sessionId);
      onGone();
    } catch (e) {
      setOpErr(errText(e));
    }
  };

  const design = session.mode === "design";
  return (
    <div className={`grid gap-4 ${design ? "xl:grid-cols-[minmax(0,1fr)_24rem]" : ""}`}>
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button onClick={() => void archive()}>{session.status === "active" ? "Arşivle" : "Etkinleştir"}</Button>
          <Button tone="danger" onClick={() => void remove()}>
            Sil
          </Button>
        </div>
        <ErrorNote text={opErr ?? s.error} />
        <ChatPanel
          session={session}
          state={s.state}
          status={s.status}
          busy={s.busy}
          actionError={s.actionError}
          providers={health.data?.providers ?? []}
          onSend={s.send}
          onCancel={() => void s.cancel()}
          onChangeModel={s.changeModel}
          onToggleAskTools={(on) => void s.setAskTools(on)}
          onDismissWarning={s.dismissWarning}
        />
      </div>
      {design && (
        <div className="min-w-0 space-y-4" data-testid="design-side">
          <LedgerPanel
            ledger={s.state.ledger}
            revisions={s.revisions}
            lastChange={s.state.lastLedgerChange}
            busy={s.busy}
            onRevert={(r) => void s.revert(r)}
          />
          <div className="space-y-2">
            <Button
              disabled={s.busy || s.state.critiquePending || s.state.inFlight !== null || !s.state.ledger}
              onClick={() => void s.startCritique()}
            >
              Eleştiri başlat
            </Button>
            {s.state.critiquePending && (
              <p className="text-xs text-sky-400" role="status">
                Eleştiri hazırlanıyor… (farklı model ailesinden)
              </p>
            )}
            {!s.state.ledger && <p className="text-xs text-zinc-500">Eleştiri için önce bir Karar Defteri gerekir.</p>}
          </div>
          {[...s.state.critiques].reverse().map((c) => (
            <CritiqueCardView key={c.critique_id} card={c} busy={s.busy} onApply={s.applyFinding} />
          ))}
          <PromoteDialog
            session={session}
            onOpenRun={onOpenRun}
            onPromoted={() => {
              onChanged?.();
              s.reload(); // promoted_run_id için snapshot tazelenir
            }}
          />
        </div>
      )}
    </div>
  );
}
