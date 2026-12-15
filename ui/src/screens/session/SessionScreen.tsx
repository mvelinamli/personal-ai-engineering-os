// ASK/DESIGN oturum ekranı (Faz 8 C2, ADR-008 D14): Build ile aynı 780px tek akış. Üstte sade oturum
// seçici (Taslaklar sol şeritte de var); akışta mesajlar + yalnız karar anında beliren kartlar
// (eleştiri, defter özeti, aktarma); altta ortak giriş kutusu + 3'lü mod seçici.
//
// Eylem yoğunluğu: Design'da üst çubukta TEK birincil eylem aşamaya göre değişir —
//   defter var, güncel eleştiri yok → "Eleştiri Al"; eleştiri güncel → "Build'e Aktar";
//   aktarılmış → "Koşuyu aç". Gerekçe: tasarım akışı doğrusaldır (konuş → defter → eleştiri →
//   aktar); her aşamada tek doğru sonraki adım vardır. Karar Defteri, akıştaki sessiz özet satırından
//   ve müfettiş çekmecesinden açılır; diğer her şey Cmd+K'dedir (arşivle, sil, model, dosya araçları,
//   eleştiri/aktarma kısayolları).
import { useCallback, useMemo, useState } from "react";
import type { Session, SessionMode } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { useRegisterCommands, type Command } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ModeSelector } from "../../components/ModeSelector";
import { FoldedLine } from "../../components/InlineCards";
import { useInspectorContent } from "../../components/InspectorDrawer";
import { Button, Empty, ErrorNote } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { useT, useTn } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { useShell } from "../../layout/shellState";
import { TopBarAction } from "../../layout/topBarSlot";
import { fmtTime } from "../../lib/labels";
import { ChatPanel } from "./ChatPanel";
import { CritiqueCardView } from "./CritiqueCard";
import { LedgerPanel } from "./LedgerPanel";
import { NewSessionForm } from "./NewSessionForm";
import { PromoteCard } from "./PromoteCard";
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
    <div className="space-y-6">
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

/** Akışın üstünde kompakt oturum seçici (Build'deki koşu seçicisi gibi): aktifler, sonra arşiv. */
function SessionPicker({
  mode,
  selected,
  onSelect,
  refreshKey,
}: {
  mode: SessionMode;
  selected: string | null;
  onSelect: (id: string | null) => void;
  refreshKey: number;
}) {
  const api = useApi();
  const t = useT();
  const [projectId, setProjectId] = useState<string | null>(null);
  const [draftsOnly, setDraftsOnly] = useState(false);
  const drafts = mode === "design" && draftsOnly;
  const filter = {
    mode,
    limit: 100,
    ...(projectId ? { project_id: projectId } : {}),
    ...(drafts ? { drafts_only: true } : {}),
  };
  const active = useLoader(
    () => api.listSessions({ ...filter, status: "active" }),
    [api, mode, refreshKey, projectId, drafts],
  );
  const archived = useLoader(
    () => api.listSessions({ ...filter, status: "archived" }),
    [api, mode, refreshKey, projectId, drafts],
  );
  // Kabuğun paylaştığı proje listesi (çift istek yok, bayat liste yok).
  const projectList = useProjects().projects;
  const projectName = (id: string | null | undefined) =>
    id ? (projectList.find((p) => p.id === id)?.name ?? id) : null;
  const activeList = Array.isArray(active.data) ? active.data : [];
  const archivedList = Array.isArray(archived.data) ? archived.data : [];
  const listed =
    !selected || activeList.some((s) => s.session_id === selected) || archivedList.some((s) => s.session_id === selected);
  const label = (s: Session) => {
    const proj = projectName(s.project_id);
    return `${s.title || t("session.untitled")}${proj ? ` — ${proj}` : ""} · ${fmtTime(s.updated_at)}${s.promoted_run_id ? ` · ${t("session.picker.promoted")}` : ""}`;
  };
  const clearFilter = () => {
    setProjectId(null);
    setDraftsOnly(false);
  };
  useRegisterCommands(
    useCallback((): Command[] => {
      const out: Command[] = projectList.map((p) => ({
        id: `session.filter.project.${p.id}`,
        title: t("session.picker.filterBy", { name: p.name }),
        group: t("session.cmd.group"),
        keywords: ["süz", "filtre", "proje", "filter"],
        run: () => setProjectId(p.id),
      }));
      if (projectId || drafts)
        out.push({
          id: "session.filter.clear",
          title: t("session.picker.clearFilter"),
          group: t("session.cmd.group"),
          keywords: ["süz", "filtre", "temizle", "clear"],
          run: clearFilter,
        });
      if (mode === "design")
        out.push({
          id: "session.filter.drafts",
          title: draftsOnly ? t("session.picker.draftsOff") : t("session.picker.draftsOn"),
          group: t("session.cmd.group"),
          keywords: ["taslak", "drafts", "süz", "filtre"],
          run: () => setDraftsOnly((v) => !v),
        });
      return out;
      // clearFilter yalnız kararlı set* çağırır
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [projectList, projectId, drafts, draftsOnly, mode, t]),
  );
  return (
    <header className="space-y-1">
      <div className="flex items-center gap-3">
        <h2 className="text-sm font-medium text-ink">{mode === "ask" ? "Ask" : "Design"}</h2>
      <select
        aria-label={t("session.picker.session")}
        value={selected ?? ""}
        onChange={(e) => onSelect(e.target.value || null)}
        className="ml-auto max-w-[70%] truncate rounded border border-line bg-canvas px-2 py-1 text-xs text-ink-2"
      >
        <option value="">{activeList.length + archivedList.length === 0 ? t("session.picker.none") : t("session.picker.newOrSelect")}</option>
        {selected && !listed && (
          <option value={selected}>
            {active.data === null || archived.data === null
              ? t("session.picker.loadingSelected")
              : t("session.picker.outsideFilter")}
          </option>
        )}
        {activeList.map((s) => (
          <option key={s.session_id} value={s.session_id}>
            {label(s)}
          </option>
        ))}
        {archivedList.length > 0 && (
          <optgroup label={t("session.picker.archive")}>
            {archivedList.map((s) => (
              <option key={s.session_id} value={s.session_id}>
                {label(s)}
              </option>
            ))}
          </optgroup>
        )}
      </select>
        <ErrorNote text={active.error ?? archived.error} />
      </div>
      {(projectId || drafts) && (
        <p className="flex items-center gap-1 text-xs text-ink-3" data-testid="session-filter">
          <span>
            {t("session.picker.filter", {
              value: [projectId ? projectName(projectId) : null, drafts ? t("session.picker.draftsWord") : null]
                .filter(Boolean)
                .join(" · "),
            })}
          </span>
          <button type="button" aria-label={t("session.picker.clearFilter")} className="hover:text-ink" onClick={clearFilter}>
            ×
          </button>
        </p>
      )}
    </header>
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
  const { dispatch } = useShell();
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

  const { revisions, busy, revert } = s;
  const lastChange = s.state.lastLedgerChange;
  // Karar Defteri çekmecenin "ledger" sekmesinde (yalnız Design; Ask'ta defter yoktur).
  const ledgerNode = useMemo(
    () =>
      design ? (
        <LedgerPanel
          ledger={ledger}
          revisions={revisions}
          lastChange={lastChange}
          busy={busy}
          onRevert={(r) => void revert(r)}
        />
      ) : null,
    [design, ledger, revisions, lastChange, busy, revert],
  );
  useInspectorContent("ledger", ledgerNode);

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
    <div className="space-y-4">
      {action && (
        <TopBarAction>
          <Button tone="primary" disabled={action.disabled} onClick={action.run}>
            {action.label}
          </Button>
        </TopBarAction>
      )}
      <p className="truncate text-xs text-ink-3" data-testid="session-header">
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
              <div className="flex items-center gap-2 text-sm text-ink-3" data-testid="ledger-line">
                <span>
                  {t("session.view.ledgerLine", {
                    rev: ledger.revision,
                    decided: tn("session.view.ledgerDecided", (ledger.decided_items ?? []).length),
                    open: tn("session.view.ledgerOpen", (ledger.open_questions ?? []).length),
                  })}
                </span>
                <button
                  type="button"
                  className="ml-auto text-xs hover:text-ink"
                  onClick={() => dispatch({ type: "openInspector", tab: "ledger", target: { kind: "session", sessionId } })}
                >
                  {t("session.view.open")}
                </button>
              </div>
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
