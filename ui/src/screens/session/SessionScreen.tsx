// ASK/DESIGN oturum ekranı (ADR-008 D14; ADR-010 P3): sağ ajan panelinde. Üstte oturum seçici
// (SessionPicker); akışta mesajlar + yalnız karar anında beliren kartlar (eleştiri, defter özeti,
// aktarma); altta Composer (bağlam önerisi + mod seçici). Karar Defteri/spec orta alanda sekmedir.
//
// Eylem yoğunluğu: Design'da üst çubukta TEK birincil eylem aşamaya göre değişir —
//   defter var, güncel eleştiri yok → "Eleştiri Al"; eleştiri güncel → "Build'e Aktar";
//   aktarılmış → "Koşuyu aç". Gerekçe: tasarım akışı doğrusaldır (konuş → defter → eleştiri →
//   aktar); her aşamada tek doğru sonraki adım vardır. Karar Defteri, akıştaki sessiz özet satırından
//   orta alan sekmesi olarak açılır; diğer her şey Cmd+K'dedir (arşivle, sil, model, dosya araçları,
//   eleştiri/aktarma kısayolları).
import { useCallback, useState } from "react";
import type { Session, SessionMode } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { useRegisterCommands, type Command } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ModeSelector } from "./ModeSelector";
import { FoldedLine } from "../../components/InlineCards";
import { Button, Empty, ErrorNote } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { useT, useTn } from "../../i18n";
import { useShell } from "../../layout/shellState";
import { TopBarAction } from "../../layout/topBarSlot";
import { ChatPanel } from "./ChatPanel";
import { CritiqueCardView } from "./CritiqueCard";
import { NewSessionForm } from "./NewSessionForm";
import { PromoteCard } from "./PromoteCard";
import { ledgerTab, specTab } from "./docTabs";
import { SessionPicker } from "./SessionPicker";
import { useSession } from "./useSession";

type WsLikeFactory = (url: string) => WsLike;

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

export function SessionScreen({ mode, selected, onSelect, onOpenRun, createSocket, onListChanged }: Props) {
  const [refreshKey, setRefreshKey] = useState(0);
  return (
    <div className="min-w-0 space-y-4">
      <SessionPicker mode={mode} selected={selected} onSelect={onSelect} refreshKey={refreshKey} />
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
        <>
          <NewSessionForm
            mode={mode}
            onCreated={(s) => {
              setRefreshKey((k) => k + 1);
              onListChanged?.();
              onSelect(s.session_id);
            }}
          />
          {/* Oturum yokken de mod seçici giriş kutusuyla aynı yerde (alt sol) durur: düzen bozulmaz. */}
          <div className="sticky bottom-0 -mx-1 bg-canvas px-1 pb-1 pt-3">
            <ModeSelector />
          </div>
        </>
      )}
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
  const t = useT();
  const tn = useTn();
  const s = useSession(sessionId, createSocket ? { createSocket } : {});
  const health = useLoader(() => api.providersHealth(), [api]);
  const [opErr, setOpErr] = useState<string | null>(null);
  const [modelFormOpen, setModelFormOpen] = useState(false);
  const [promoteOpen, setPromoteOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const session: Session | null = s.state.session;
  const design = session?.mode === "design";
  const ledger = s.state.ledger;
  const critiques = s.state.critiques;
  const lastCritique = critiques[critiques.length - 1];
  const critiqueFresh = !!lastCritique && !!ledger && lastCritique.based_on_ledger_rev >= ledger.revision;
  const canCritique = design && !!ledger && !s.busy && !s.state.critiquePending && s.state.inFlight === null;
  const promotedRunId = session?.promoted_run_id ?? null;
  const promotedProject = session ? (session.promoted_project_id ?? session.project_id ?? null) : null;

  const lastChange = s.state.lastLedgerChange;
  // Karar Defteri ve spec orta alanda editör sekmesi olarak açılır (ön izleme sekmesi; ADR-010 P3).
  const { dispatch } = useShell();
  const openDoc = (tab: ReturnType<typeof ledgerTab>) => {
    dispatch({ type: "openTab", tab });
    dispatch({ type: "setView", view: "workspace" });
  };

  const archive = useCallback(async () => {
    if (!session) return;
    setOpErr(null);
    try {
      await api.updateSession(sessionId, { status: session.status === "active" ? "archived" : "active" });
      onChanged?.();
      s.reload();
    } catch (e) {
      setOpErr(errText(e));
    }
    // s.reload kararlı; yalnız session durumu/kimliği değişince yenilenir
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, sessionId, session?.status, onChanged]);

  const remove = async () => {
    setOpErr(null);
    try {
      await api.deleteSession(sessionId);
      setConfirmDelete(false);
      onGone();
    } catch (e) {
      setOpErr(errText(e));
      setConfirmDelete(false);
    }
  };

  const startCritique = s.startCritique;
  const setAskTools = s.setAskTools;
  const askToolsLocked = s.busy || s.state.inFlight !== null;
  const active = session?.status === "active";
  useRegisterCommands(
    useCallback((): Command[] => {
      if (!session) return [];
      const out: Command[] = [
        { id: "session.model", title: t("session.chat.changeModel"), group: t("session.cmd.group"), keywords: ["model", "sağlayıcı", "provider"], run: () => setModelFormOpen(true) },
        {
          id: "session.archive",
          title: session.status === "active" ? t("session.cmd.archive") : t("session.cmd.activate"),
          group: t("session.cmd.group"),
          keywords: ["arşiv", "archive", "etkinleştir", "aktif"],
          run: () => void archive(),
        },
        { id: "session.delete", title: t("session.cmd.delete"), group: t("session.cmd.group"), keywords: ["sil", "delete", "kaldır"], run: () => setConfirmDelete(true) },
      ];
      // Yanıt sürerken ask_tools değiştirilemez (model formundaki kutu da kilitlidir).
      if (session.mode === "ask" && !askToolsLocked) {
        out.push({
          id: "session.asktools",
          title: session.ask_tools ? t("session.cmd.toolsOff") : t("session.cmd.toolsOn"),
          group: t("session.cmd.group"),
          keywords: ["dosya", "araç", "tools", "repo", "okuma"],
          run: () => void setAskTools(!session.ask_tools),
        });
      }
      if (session.mode === "design") {
        if (canCritique && active)
          out.push({ id: "session.critique", title: t("session.cmd.critique"), group: t("session.cmd.group"), keywords: ["eleştiri", "critique", "review"], run: () => void startCritique() });
        // Defter yoksa sunucu reddeder ve PromoteCard hatayı gösterir; bu yüzden defter koşulu aranmaz.
        if (active)
          out.push({ id: "session.promote", title: t("session.promote.title"), group: t("session.cmd.group"), keywords: ["promote", "aktar", "build", "spec"], run: () => setPromoteOpen(true) });
      }
      return out;
    }, [session, archive, setAskTools, startCritique, canCritique, askToolsLocked, active, t]),
  );

  if (s.error && !session) return <ErrorNote text={s.error} />;
  if (!session) return <Empty>{s.loading ? t("session.view.loading") : t("session.view.none")}</Empty>;

  // Tek birincil eylem (Design): aşamaya göre.
  let action: { label: string; disabled: boolean; run: () => void } | null = null;
  if (design && promotedRunId && !promoteOpen) {
    // Aktarılmış oturumda koşuya geçiş durumdan bağımsızdır (arşivde de).
    action = { label: t("session.promote.openRun"), disabled: false, run: () => onOpenRun(promotedRunId, promotedProject) };
  } else if (design && session.status === "active" && !promoteOpen) {
    if (ledger && !critiqueFresh) action = { label: t("session.view.getCritique"), disabled: !canCritique, run: () => void startCritique() };
    else if (ledger) action = { label: t("session.view.promote"), disabled: false, run: () => setPromoteOpen(true) };
  }

  return (
    <div className="min-w-0 space-y-4">
      {action && (
        <TopBarAction>
          <Button tone="primary" disabled={action.disabled} onClick={action.run}>
            {action.label}
          </Button>
        </TopBarAction>
      )}
      <p className="truncate text-xs text-ink-3" data-testid="session-header" title={`${session.title || t("session.untitled")}`}>
        {session.title || t("session.untitled")} · {session.active_provider}/{session.active_model}
      </p>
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
        modelFormOpen={modelFormOpen}
        onModelFormOpen={setModelFormOpen}
      >
        {design && (
          <>
            {critiques.map((c) => (
              <CritiqueCardView key={c.critique_id} card={c} busy={s.busy} onApply={s.applyFinding} />
            ))}
            {s.state.critiquePending && (
              <p className="text-sm text-signal-amber" role="status">
                {t("session.view.critiquePending")}
              </p>
            )}
            {ledger && (
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-3" data-testid="ledger-line">
                <span className="min-w-0 break-words">
                  {t("session.view.ledgerLine", {
                    rev: ledger.revision,
                    decided: tn("session.view.ledgerDecided", (ledger.decided_items ?? []).length),
                    open: tn("session.view.ledgerOpen", (ledger.open_questions ?? []).length),
                  })}
                </span>
                <button
                  type="button"
                  className="ml-auto shrink-0 text-xs hover:text-ink"
                  onClick={() => openDoc(ledgerTab(session))}
                >
                  {t("session.view.open")}
                </button>
                <button
                  type="button"
                  className="shrink-0 text-xs hover:text-ink"
                  onClick={() => openDoc(specTab(session))}
                >
                  {t("session.view.openSpec")}
                </button>
              </div>
            )}
            {ledger && lastChange && (lastChange.added.length > 0 || lastChange.removed.length > 0) && (
              <p className="text-xs text-ink-3" data-testid="ledger-change">
                {t("session.ledger.lastUpdate", {
                  rev: lastChange.revision,
                  added: lastChange.added.length,
                  removed: lastChange.removed.length,
                })}
              </p>
            )}
            {promotedRunId && !promoteOpen && (
              <FoldedLine testId="promoted-line">
                <button
                  type="button"
                  className="hover:text-ink hover:underline"
                  onClick={() => onOpenRun(promotedRunId, promotedProject)}
                >
                  {t("session.view.promotedLine")}
                </button>
              </FoldedLine>
            )}
            {promoteOpen && (
              <PromoteCard
                session={session}
                onOpenRun={onOpenRun}
                onClose={() => setPromoteOpen(false)}
                onPromoted={() => {
                  onChanged?.();
                  s.reload(); // promoted_run_id için snapshot tazelenir
                }}
              />
            )}
          </>
        )}
      </ChatPanel>
      {confirmDelete && (
        <ConfirmDialog
          title={t("session.cmd.delete")}
          confirmLabel={t("session.cmd.delete")}
          tone="danger"
          onConfirm={remove}
          onCancel={() => setConfirmDelete(false)}
        >
          <p>{t("session.view.deleteConfirm")}</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
