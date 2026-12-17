// Birleşik sohbet paneli (ADR-012 D5; ADR-010 D3): sağ ajan panelinde. Üstte oturum seçici + "yeni sohbet";
// akışta mesajlar, görev kartları ve yalnız karar anında beliren kartlar (eleştiri, defter özeti, aktarma);
// altta Composer (model seçici + proje çipi). Mod seçici yoktur: yeni oturumlar `chat` modundadır; eski
// `ask`/`design` oturumları açılır ve aynı yazma alanıyla sürer (R9).
//
// Yeni sohbet: seçili oturum yokken panel boş bir yazma alanı gösterir; ilk ileti gönderilince `chat`
// oturumu (etkin proje + son seçilen model) oluşturulur ve ileti gönderilir (form yok; boş oturum birikmez).
//
// Eleştiri / Promote / Karar Defteri başlıktaki "⋯" menüsündedir (R8). Eski DESIGN oturumlarında üst
// çubuktaki tekil bağlamsal eylem (Eleştiri Al → Build'e Aktar → Koşuyu aç) korunur.
import { useCallback, useEffect, useRef, useState, type Ref } from "react";
import { ApiRequestError } from "../../api/client";
import type { Session } from "../../api/types";
import type { WsLike } from "../../api/ws";
import { useRegisterCommands, type Command } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { FoldedLine } from "../../components/InlineCards";
import { Button, Empty, ErrorNote, inputCls } from "../../components/ui";
import { errText, useApi } from "../../hooks";
import { useT, useTn } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { useOptionalShell, useShell } from "../../layout/shellState";
import { TopBarAction } from "../../layout/topBarSlot";
import { ChatPanel, type CatalogState } from "./ChatPanel";
import { findDefault, findProvider, readLastModel, titleFromMessage, writeLastModel, type ModelChoice } from "./chatPrefs";
import { Composer } from "./Composer";
import { CritiqueCardView } from "./CritiqueCard";
import { ledgerTab, specTab } from "./docTabs";
import { ModelPicker, useModelCatalog } from "./ModelPicker";
import { PromoteCard } from "./PromoteCard";
import { ProjectChip } from "./ProjectChip";
import { SessionMenu, type MenuItem } from "./SessionMenu";
import { SessionPicker } from "./SessionPicker";
import { taskErrorText } from "./TaskCard";
import { useRunStates } from "./useRunStates";
import { useSession } from "./useSession";

type WsLikeFactory = (url: string) => WsLike;

interface Props {
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** Promote / sohbetten görev sonrası koşu sekmesine geçiş. */
  onOpenRun: (runId: string, projectId: string | null) => void;
  createSocket?: WsLikeFactory;
  /** `/ws/events` soketi (görev koşu durumu); test için değiştirilebilir. */
  createEventsSocket?: WsLikeFactory;
  /** Oturum yaratıldı/arşivlendi/silindi: kabuk kenar çubuğu taslak listesini yeniler. */
  onListChanged?: () => void;
  /** Kabuğun "yeni sohbet" (⌘N) sayacı: değişince yazma alanı odak alır. */
  newChatSeq?: number;
}

interface Carry {
  id: string;
  text: string;
  error: string;
}

export function SessionScreen({
  selected,
  onSelect,
  onOpenRun,
  createSocket,
  createEventsSocket,
  onListChanged,
  newChatSeq = 0,
}: Props) {
  const [refreshKey, setRefreshKey] = useState(0);
  const [carry, setCarry] = useState<Carry | null>(null);
  const catalog = useModelCatalog();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [focusSeq, setFocusSeq] = useState(0);
  useEffect(() => {
    if (newChatSeq > 0 || focusSeq > 0) inputRef.current?.focus();
  }, [newChatSeq, focusSeq]);
  const catalogState: CatalogState = {
    data: catalog.data,
    loading: catalog.loading,
    error: catalog.error,
    refresh: catalog.refresh,
  };
  return (
    <div className="min-w-0 space-y-4">
      <SessionPicker
        selected={selected}
        onSelect={onSelect}
        refreshKey={refreshKey}
        onNew={() => {
          onSelect(null);
          setFocusSeq((n) => n + 1);
        }}
      />
      {selected ? (
        <SessionView
          key={selected}
          sessionId={selected}
          onOpenRun={onOpenRun}
          catalog={catalogState}
          inputRef={inputRef}
          {...(carry?.id === selected ? { carry } : {})}
          onCarryConsumed={() => setCarry(null)}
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
          {...(createEventsSocket ? { createEventsSocket } : {})}
        />
      ) : (
        <NewChat
          catalog={catalogState}
          inputRef={inputRef}
          onCreated={(s, c) => {
            setCarry(c ? { id: s.session_id, ...c } : null);
            setRefreshKey((k) => k + 1);
            onListChanged?.();
            onSelect(s.session_id);
          }}
        />
      )}
    </div>
  );
}

/** Seçili oturum yokken: boş yazma alanı; ilk iletide `chat` oturumu açılır (ADR-012 D5). "Görev olarak
 *  gönder" (P2-F M2): oturum açılır ve metin doğrudan görev olur (model turu yok). */
function NewChat({
  catalog,
  inputRef,
  onCreated,
}: {
  catalog: CatalogState;
  inputRef: Ref<HTMLTextAreaElement>;
  onCreated: (s: Session, carry: { text: string; error: string } | null) => void;
}) {
  const api = useApi();
  const t = useT();
  const shell = useOptionalShell();
  const projects = useProjects().projects;
  const projectId = shell?.state.activeProjectId ?? null;
  const project = projects.find((p) => p.id === projectId) ?? null;
  const [choice, setChoice] = useState<ModelChoice | null>(() => readLastModel());
  const [readOn, setReadOn] = useState(true);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"send" | "task" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // Seçim yoksa daemon varsayılanı (katalogda `default`) gösterilir ve aile ondan çözülür (P2-F m2).
  const effective = choice ?? findDefault(catalog.data);
  const family = effective ? (findProvider(catalog.data, effective.provider)?.family ?? null) : null;

  const submit = async (asTask: boolean) => {
    const content = text.trim();
    if (!content || busy) return;
    if (asTask && !project) return;
    setBusy(asTask ? "task" : "send");
    setErr(null);
    let s: Session;
    try {
      s = await api.createSession({
        mode: "chat",
        title: titleFromMessage(content),
        project_id: project?.id ?? null,
        provider: choice?.provider ?? null,
        model: choice?.model ?? null,
        ...(project ? { ask_tools: readOn } : {}),
      });
    } catch (e) {
      setErr(errText(e));
      setBusy(null);
      return;
    }
    try {
      if (asTask) await api.startSessionTask(s.session_id, { request: content });
      else await api.sendTurn(s.session_id, content);
      onCreated(s, null);
    } catch (e) {
      // Oturum açıldı ama ileti/görev gitmedi: oturuma geçilir, metin ve hata yazma alanında kalır.
      onCreated(s, { text: content, error: asTask ? taskErrorText(e, t) : errText(e) });
    }
  };

  return (
    <div className="min-w-0 space-y-4" data-testid="new-chat">
      <p className="text-sm text-ink-3">
        {project ? t("session.newChat.hintProject", { name: project.name }) : t("session.newChat.hint")}
      </p>
      <Composer
        value={text}
        onChange={setText}
        onSubmit={() => void submit(false)}
        placeholder={t("session.chat.placeholderChat")}
        ariaLabel={t("session.chat.message")}
        submitLabel={t("session.chat.send")}
        canSubmit={!!text.trim() && !busy}
        readOnly={busy !== null}
        error={err}
        inputRef={inputRef}
        alt={{
          label: busy === "task" ? t("session.task.starting") : t("session.chat.sendAsTask"),
          hint: t("session.chat.sendAsTaskHint"),
          onRun: () => void submit(true),
          disabled: !project || !text.trim() || busy !== null,
          reason: project ? null : t("session.task.needProject"),
        }}
        leading={
          <>
            <ModelPicker
              catalog={catalog.data}
              loading={catalog.loading}
              error={catalog.error}
              {...(catalog.refresh ? { onRefresh: catalog.refresh } : {})}
              value={effective}
              disabled={busy !== null}
              onSelect={(c) => {
                setChoice(c);
                writeLastModel(c);
              }}
            />
            <ProjectChip
              projectName={project?.name ?? null}
              readOn={readOn}
              disabled={busy !== null}
              // Aile bilinmiyorsa (katalog yok/yükleniyor, sağlayıcı katalogda değil) temkinli taraf: uyarı.
              nonClaude={family !== "anthropic"}
              onToggle={() => setReadOn((v) => !v)}
            />
          </>
        }
      />
    </div>
  );
}

export function SessionView({
  sessionId,
  onOpenRun,
  onGone,
  onChanged,
  createSocket,
  createEventsSocket,
  catalog,
  inputRef,
  carry,
  onCarryConsumed,
}: {
  sessionId: string;
  onOpenRun: Props["onOpenRun"];
  onGone: () => void;
  onChanged?: () => void;
  createSocket?: WsLikeFactory;
  createEventsSocket?: WsLikeFactory;
  catalog?: CatalogState;
  inputRef?: Ref<HTMLTextAreaElement>;
  carry?: Carry;
  /** Taşınan metin/hata görünüme alındı: üst bileşen taşımayı bırakır (geri dönüşte yinelenmez). */
  onCarryConsumed?: () => void;
}) {
  const api = useApi();
  const t = useT();
  const tn = useTn();
  const s = useSession(sessionId, createSocket ? { createSocket } : {});
  const projects = useProjects();
  // Taşıma yalnız ilk bağlanışta okunur (ChatPanel oturum yüklenince bağlanır; metin burada saklanır).
  const [draft] = useState(carry?.text);
  const [opErr, setOpErr] = useState<string | null>(carry?.error ?? null);
  const consumedRef = useRef(onCarryConsumed);
  useEffect(() => {
    if (carry) consumedRef.current?.();
    // yalnız bağlanışta
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [renameOpen, setRenameOpen] = useState(false);
  const [modelFormOpen, setModelFormOpen] = useState(false);
  const [promoteOpen, setPromoteOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const session: Session | null = s.state.session;
  const design = session?.mode === "design";
  const chat = session?.mode === "chat";
  const ledgerCapable = design || chat;
  const ledger = s.state.ledger;
  const critiques = s.state.critiques;
  const lastCritique = critiques[critiques.length - 1];
  const critiqueFresh = !!lastCritique && !!ledger && lastCritique.based_on_ledger_rev >= ledger.revision;
  const idle = !s.busy && !s.state.critiquePending && s.state.inFlight === null;
  const canCritique = ledgerCapable && !!ledger && idle;
  const promotedRunId = session?.promoted_run_id ?? null;
  const promotedProject = session ? (session.promoted_project_id ?? session.project_id ?? null) : null;
  const runIds = s.state.tasks.flatMap((x) => (x.run_id ? [x.run_id] : []));
  const runStates = useRunStates(runIds, createEventsSocket);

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
      // 409 task_starting: oturumda görev başlatılıyor (P1-F F2); bekleyip yeniden denenir.
      setOpErr(
        e instanceof ApiRequestError && e.code === "task_starting" ? t("session.view.deleteTaskStarting") : errText(e),
      );
      setConfirmDelete(false);
    }
  };

  const rename = async (title: string) => {
    const s2 = await api.updateSession(sessionId, { title });
    s.reload();
    onChanged?.();
    return s2;
  };

  // İlk başarılı gönderim taşınan/önceki işlem hatasını temizler (P2-F m1).
  const send = async (content: string) => {
    const ok = await s.send(content);
    if (ok) setOpErr(null);
    return ok;
  };

  const startCritique = s.startCritique;
  const setAskTools = s.setAskTools;
  const askToolsLocked = s.busy || s.state.inFlight !== null;
  const active = session?.status === "active";
  useRegisterCommands(
    useCallback((): Command[] => {
      if (!session) return [];
      const out: Command[] = [
        {
          id: "session.archive",
          title: session.status === "active" ? t("session.cmd.archive") : t("session.cmd.activate"),
          group: t("session.cmd.group"),
          keywords: ["arşiv", "archive", "etkinleştir", "aktif"],
          run: () => void archive(),
        },
        { id: "session.delete", title: t("session.cmd.delete"), group: t("session.cmd.group"), keywords: ["sil", "delete", "kaldır"], run: () => setConfirmDelete(true) },
      ];
      // Yanıt sürerken model değiştirilemez (seçici de kilitlidir; P2-F m4).
      if (!askToolsLocked && session.status === "active")
        out.unshift({ id: "session.model", title: t("session.chat.changeModel"), group: t("session.cmd.group"), keywords: ["model", "sağlayıcı", "provider"], run: () => setModelFormOpen(true) });
      out.push({ id: "session.rename", title: t("session.menu.rename"), group: t("session.cmd.group"), keywords: ["ad", "başlık", "rename", "title"], run: () => setRenameOpen(true) });
      // Yanıt sürerken ask_tools değiştirilemez (proje çipi de kilitlidir).
      if (session.mode !== "design" && session.project_id && !askToolsLocked) {
        out.push({
          id: "session.asktools",
          title: session.ask_tools ? t("session.cmd.toolsOff") : t("session.cmd.toolsOn"),
          group: t("session.cmd.group"),
          keywords: ["dosya", "araç", "tools", "repo", "okuma"],
          run: () => void setAskTools(!session.ask_tools),
        });
      }
      if (session.mode === "design" || session.mode === "chat") {
        if (canCritique && active)
          out.push({ id: "session.critique", title: t("session.cmd.critique"), group: t("session.cmd.group"), keywords: ["eleştiri", "critique", "review"], run: () => void startCritique() });
        // DESIGN'da defter yoksa sunucu reddeder ve PromoteCard hatayı gösterir; CHAT'te defter
        // ancak pencere taşınca oluştuğu için komut yalnız defter varken sunulur.
        if (active && (session.mode === "design" || ledger))
          out.push({ id: "session.promote", title: t("session.promote.title"), group: t("session.cmd.group"), keywords: ["promote", "aktar", "build", "spec"], run: () => setPromoteOpen(true) });
      }
      return out;
    }, [session, archive, setAskTools, startCritique, canCritique, askToolsLocked, active, ledger, t]),
  );

  if (s.error && !session) return <ErrorNote text={s.error} />;
  if (!session) return <Empty>{s.loading ? t("session.view.loading") : t("session.view.none")}</Empty>;

  // Tek birincil eylem (eski Design oturumları): aşamaya göre.
  let action: { label: string; disabled: boolean; run: () => void } | null = null;
  if (design && promotedRunId && !promoteOpen) {
    // Aktarılmış oturumda koşuya geçiş durumdan bağımsızdır (arşivde de).
    action = { label: t("session.promote.openRun"), disabled: false, run: () => onOpenRun(promotedRunId, promotedProject) };
  } else if (design && session.status === "active" && !promoteOpen) {
    if (ledger && !critiqueFresh) action = { label: t("session.view.getCritique"), disabled: !canCritique, run: () => void startCritique() };
    else if (ledger) action = { label: t("session.view.promote"), disabled: false, run: () => setPromoteOpen(true) };
  }

  const needLedger = t("session.menu.needLedger");
  const menu: MenuItem[] = [];
  if (ledgerCapable) {
    menu.push(
      {
        id: "critique",
        label: t("session.menu.critique"),
        run: () => void startCritique(),
        disabled: !canCritique || !active,
        reason: !ledger ? needLedger : !active ? t("session.menu.archived") : !idle ? t("session.menu.busy") : null,
      },
      {
        id: "promote",
        label: t("session.promote.title"),
        run: () => setPromoteOpen(true),
        disabled: !ledger || !active,
        reason: !ledger ? needLedger : !active ? t("session.menu.archived") : null,
      },
      {
        id: "ledger",
        label: t("session.menu.ledger"),
        run: () => openDoc(ledgerTab(session)),
        disabled: !ledger,
        reason: !ledger ? needLedger : null,
      },
    );
  }
  menu.push(
    { id: "rename", label: t("session.menu.rename"), run: () => setRenameOpen(true) },
    {
      id: "archive",
      label: session.status === "active" ? t("session.cmd.archive") : t("session.cmd.activate"),
      run: () => void archive(),
    },
    { id: "delete", label: t("session.cmd.delete"), run: () => setConfirmDelete(true), tone: "danger" },
  );

  const projectName = session.project_id
    ? (projects.projects.find((p) => p.id === session.project_id)?.name ??
      (projects.loaded ? t("projects.removedLabel") : session.project_id))
    : null;
  const legacy = session.mode === "ask" || session.mode === "design";

  return (
    <div className="min-w-0 space-y-4">
      {action && (
        <TopBarAction>
          <Button tone="primary" disabled={action.disabled} onClick={action.run}>
            {action.label}
          </Button>
        </TopBarAction>
      )}
      <div className="flex min-w-0 items-center gap-2">
        <p className="min-w-0 flex-1 truncate text-xs text-ink-3" data-testid="session-header" title={`${session.title || t("session.untitled")}`}>
          {session.title || t("session.untitled")} · {session.active_provider}/{session.active_model}
        </p>
        {legacy && (
          <span className="shrink-0 rounded border border-line px-1 text-[10px] uppercase leading-4 text-ink-3" data-testid="legacy-tag">
            {t(session.mode === "ask" ? "session.legacy.ask" : "session.legacy.design")}
          </span>
        )}
        <SessionMenu items={menu} />
      </div>
      <ErrorNote text={opErr ?? s.error} />
      <ChatPanel
        session={session}
        state={s.state}
        status={s.status}
        busy={s.busy}
        actionError={s.actionError}
        onSend={send}
        onCancel={() => void s.cancel()}
        onChangeModel={s.changeModel}
        onToggleAskTools={(on) => void s.setAskTools(on)}
        onDismissWarning={s.dismissWarning}
        modelFormOpen={modelFormOpen}
        onModelFormOpen={setModelFormOpen}
        projectName={projectName}
        onStartTask={s.startTask}
        onOpenRun={(runId) => onOpenRun(runId, session.project_id ?? null)}
        runStates={runStates}
        {...(catalog ? { catalog } : {})}
        {...(inputRef ? { inputRef } : {})}
        {...(draft !== undefined ? { initialDraft: draft } : {})}
      >
        {ledgerCapable && (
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
      {renameOpen && (
        <RenameDialog
          initial={session.title ?? ""}
          onSave={async (title) => {
            await rename(title);
            setRenameOpen(false);
          }}
          onCancel={() => setRenameOpen(false)}
        />
      )}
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

const TITLE_MAX = 200;

/** Yeniden adlandırma (P2-F m6): `ConfirmDialog` deseni; Enter kaydeder, Esc/Vazgeç iptal; hata görünür. */
function RenameDialog({
  initial,
  onSave,
  onCancel,
}: {
  initial: string;
  onSave: (title: string) => Promise<void>;
  onCancel: () => void;
}) {
  const t = useT();
  const [value, setValue] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    // ConfirmDialog odağı "Vazgeç"e verir; ad alanı odak alır ve metin seçilir.
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);
  const save = async () => {
    const title = value.trim();
    if (!title) {
      setErr(t("session.rename.empty"));
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      await onSave(title);
    } catch (e) {
      setErr(errText(e));
      setBusy(false);
    }
  };
  return (
    <ConfirmDialog
      title={t("session.rename.title")}
      confirmLabel={t("session.rename.save")}
      busy={busy}
      error={err}
      onConfirm={save}
      onCancel={onCancel}
    >
      <label className="block space-y-1">
        <span className="text-xs text-ink-3">{t("session.rename.label")}</span>
        <input
          ref={inputRef}
          className={inputCls}
          value={value}
          maxLength={TITLE_MAX}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void save();
            }
          }}
        />
      </label>
    </ConfirmDialog>
  );
}
