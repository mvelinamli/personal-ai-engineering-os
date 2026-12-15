// Build ekranı (Faz 8 C1): 780px ortalanmış tek akış. Üstte proje adı + sade koşu seçici; akışta
// kronolojik olaylar ve yalnız karar anında beliren kartlar; altta giriş kutusu + 3'lü mod seçici.
// İkincil eylemler (proje sil/ekle, iptal, reddet, yenile) Cmd+K komutlarındadır.
//
// Koşu listesi: sol şeride değil akışın üstünde kompakt bir `<select>` olarak durur. Gerekçe: B1
// şeridi yalnız Projeler/Taslaklar taşır; koşu listesi canlı güncellenen (yoklanan) ve proje-içi
// bir veridir, şeridi kalabalıklaştırır ve şerit gizliyken (Cmd+B) koşu değiştirmeyi imkânsız kılar.
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { Command } from "../../commands/registry";
import { useRegisterCommands } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { RunSubTabs } from "../../components/RunSubTabs";
import {
  EscalationCard,
  FoldedLine,
  MergeCard,
  PlanCard,
  PulseRow,
  abortConfirmText,
  skipConfirmText,
} from "../../components/InlineCards";
import { Composer } from "../../components/Composer";
import { Button, Empty, ErrorNote, inputCls } from "../../components/ui";
import type { OSEvent, RunSnapshot } from "../../api/types";
import { TERMINAL_RUN_STATES } from "../../api/types";
import { errText, useApi, type RunView } from "../../hooks";
import { t, useT, useTn } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { runTab } from "../../layout/tabs";
import { useShell } from "../../layout/shellState";
import { finalGateRed } from "../../lib/dag";
import { RUN_STATE_LABEL, describeEvent, fmtTime, shortenPaths } from "../../lib/labels";
import { POST_PLAN_STATES, RUNNING_RUN_STATES } from "../../lib/runInfo";
import { useRunAction } from "./useRunAction";
import { useRunList } from "./useRunList";

export function BuildView({ view }: { view: RunView }) {
  const api = useApi();
  const tx = useT();
  const { state, dispatch } = useShell();
  const projectId = state.activeProjectId;
  const runId = state.activeRunId;
  const projects = useProjects();
  const project = projects.projects.find((p) => p.id === projectId) ?? null;
  const runs = useRunList(projectId, runId, view.snapshot);
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const reloadRuns = runs.reload;
  // Silme isteği Cmd+K'den (shell durumu) gelir; yalnız aktif projeyle eşleşirse onay kutusu açılır.
  const confirmDelete = !!projectId && state.deleteProjectRequest === projectId;
  const closeDelete = () => dispatch({ type: "requestDeleteProject", projectId: null });

  // Koşu seçmek koşu sekmesi açar (`ref.projectId` ile: proje değişince kapanabilsin).
  const selectRun = useCallback(
    (id: string | null) => {
      dispatch({ type: "setRun", runId: id });
      if (id && projectId) dispatch({ type: "openTab", tab: runTab(projectId, id, runs.items.find((r) => r.run_id === id)?.request) });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [dispatch, projectId, runs.items],
  );

  // Proje düzeyi komutlar (Cmd+K): ikincil düğmelerin yeni yeri.
  useRegisterCommands(
    useCallback(
      (): Command[] => [
        {
          id: "build.project.add",
          title: t("build.view.addProject"),
          group: t("build.view.groupProject"),
          keywords: t("build.view.kwAdd").split(", "),
          run: () => setAdding(true),
        },
        ...(project
          ? [
              {
                id: "build.runs.refresh",
                title: t("build.view.refreshRuns"),
                group: t("build.view.groupRun"),
                keywords: t("build.view.kwRefresh").split(", "),
                run: () => reloadRuns(),
              },
            ]
          : []),
      ],
      [project, reloadRuns],
    ),
  );

  const deleteProject = async () => {
    if (!project) return;
    try {
      await api.deleteProject(project.id);
      dispatch({ type: "setProject", projectId: null });
      dispatch({ type: "refreshSidebar" });
      closeDelete();
    } catch (e) {
      setErr(errText(e));
      closeDelete();
    }
  };

  const showAdd = adding || (projects.loaded && projects.projects.length === 0 && !projectId);

  return (
    <div className="space-y-6">
      {projectId && (
        <header className="flex items-center gap-3">
          <h2 className="min-w-0 truncate text-sm font-medium text-ink" title={project?.path}>
            {project?.name ?? tx("build.view.project")}
          </h2>
          <select
            aria-label={tx("build.view.run")}
            value={runId ?? ""}
            onChange={(e) => selectRun(e.target.value || null)}
            className="ml-auto max-w-[60%] truncate rounded border border-line bg-canvas px-2 py-1 text-xs text-ink-2"
          >
            <option value="">{runs.items.length === 0 ? tx("build.view.noRuns") : tx("build.view.pickRun")}</option>
            {runs.items.map((r) => (
              <option key={r.run_id} value={r.run_id} data-testid={`run-item-${r.run_id}`}>
                {RUN_STATE_LABEL[r.state] ?? r.state} · {r.request}
                {r.created_at ? ` · ${fmtTime(r.created_at)}` : ""}
              </option>
            ))}
          </select>
        </header>
      )}
      <ErrorNote text={projects.error ?? runs.error ?? err} />
      {showAdd && (
        <AddProject
          onDone={(id) => {
            setAdding(false);
            dispatch({ type: "refreshSidebar" });
            if (id) dispatch({ type: "setProject", projectId: id });
          }}
          onCancel={projects.projects.length > 0 ? () => setAdding(false) : undefined}
        />
      )}
      {!projectId && !showAdd && (
        <div className="space-y-2">
          <Empty>{tx("build.view.pickProject")}</Empty>
          <ul className="space-y-1">
            {projects.projects.map((p) => (
              <li key={p.id}>
                <button
                  type="button"
                  onClick={() => dispatch({ type: "setProject", projectId: p.id })}
                  title={p.path}
                  className="w-full truncate rounded px-2 py-1.5 text-left text-sm text-ink-2 hover:bg-white/5 hover:text-ink"
                >
                  {p.name}
                  <span className="ml-2 text-xs text-ink-3">{p.path}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {runId ? (
        <RunFlow key={runId} runId={runId} view={view} />
      ) : (
        projectId && <Empty>{tx("build.view.writeRequest")}</Empty>
      )}
      {state.mode === "build" && (
        <BuildComposer
          projectId={projectId}
          onStarted={(id) => {
            reloadRuns();
            selectRun(id);
          }}
        />
      )}
      {confirmDelete && project && (
        <ConfirmDialog
          title={tx("build.view.deleteTitle")}
          confirmLabel={tx("build.view.deleteConfirm")}
          tone="danger"
          onConfirm={deleteProject}
          onCancel={closeDelete}
        >
          <p>{tx("build.view.deleteText", { name: project.name })}</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

// --- proje ekleme (mevcut API; `aios init` sonraki paket) -------------------------------------

function AddProject({ onDone, onCancel }: { onDone: (id: string | null) => void; onCancel: (() => void) | undefined }) {
  const api = useApi();
  const tx = useT();
  const [path, setPath] = useState("");
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const p = await api.addProject({ path: path.trim(), name: name.trim() || null });
      onDone(p.id);
    } catch (x) {
      setErr(errText(x));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={(e) => void submit(e)} className="space-y-2 rounded-lg border border-line bg-surface p-4" aria-label={tx("build.view.addProject")}>
      <ErrorNote text={err} />
      <input
        className={inputCls}
        placeholder={tx("build.view.pathPlaceholder")}
        value={path}
        onChange={(e) => setPath(e.target.value)}
        aria-label={tx("build.view.pathAria")}
        autoFocus
      />
      <input
        className={inputCls}
        placeholder={tx("build.view.namePlaceholder")}
        value={name}
        onChange={(e) => setName(e.target.value)}
        aria-label={tx("build.view.nameAria")}
      />
      <div className="flex gap-2">
        <Button tone="primary" type="submit" disabled={busy || !path.trim()}>
          {tx("build.view.addProject")}
        </Button>
        {onCancel && (
          <Button onClick={onCancel} disabled={busy}>
            {tx("build.view.cancel")}
          </Button>
        )}
      </div>
    </form>
  );
}

// --- giriş kutusu -----------------------------------------------------------------------------

function BuildComposer({ projectId, onStarted }: { projectId: string | null; onStarted: (runId: string) => void }) {
  const api = useApi();
  const tx = useT();
  const [request, setRequest] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const can = !!projectId && !busy && request.trim().length > 0;

  const start = async () => {
    if (!projectId || !can) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api.startRun(projectId, request.trim());
      setRequest("");
      onStarted(r.run_id);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Composer
      value={request}
      onChange={setRequest}
      onSubmit={() => void start()}
      placeholder={projectId ? tx("build.view.requestPlaceholder") : tx("build.view.requestNoProject")}
      ariaLabel={tx("build.view.requestAria")}
      submitLabel={tx("build.view.send")}
      canSubmit={can}
      disabled={!projectId}
      maxLength={20000}
      error={err}
    />
  );
}

// --- koşu akışı -------------------------------------------------------------------------------

type Confirm =
  | { kind: "abort" }
  | { kind: "merge" }
  | { kind: "reject" }
  | { kind: "skip"; taskId: string; affected: string[] | null };

function worktreeRoots(snap: RunSnapshot | null): string[] {
  return (snap?.tasks ?? []).map((t) => t.worktree_path ?? "").filter(Boolean);
}

function RunFlow({ runId, view }: { runId: string; view: RunView }) {
  const api = useApi();
  const tx = useT();
  const tn = useTn();
  const { dispatch } = useShell();
  const act = useRunAction(api, view);
  const snap = view.snapshot;
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const openSub = useCallback((tab: "changes" | "graph") => dispatch({ type: "setRunSubTab", tab }), [dispatch]);

  const state = snap?.state;
  const terminal = state ? TERMINAL_RUN_STATES.includes(state) : true;
  const viewRef = useRef(view);
  viewRef.current = view;

  useRegisterCommands(
    useCallback(
      (): Command[] => [
        { id: "build.run.refresh", title: t("build.view.cmdRefreshRun"), group: t("build.view.groupRun"), keywords: t("build.view.kwRefresh").split(", "), run: () => viewRef.current.refresh() },
        ...(state && !terminal
          ? [{ id: "build.run.abort", title: t("build.view.cmdAbort"), group: t("build.view.groupRun"), keywords: t("build.view.kwAbort").split(", "), run: () => setConfirm({ kind: "abort" }) }]
          : []),
        ...(state === "AWAITING_PLAN_APPROVAL"
          ? [{ id: "build.plan.reject", title: t("build.view.cmdReject"), group: t("build.view.groupRun"), keywords: t("build.view.kwReject").split(", "), run: () => setConfirm({ kind: "reject" }) }]
          : []),
      ],
      [state, terminal],
    ),
  );

  const finalRed = useMemo(() => finalGateRed(snap, view.events), [snap, view.events]);

  const confirmSpec = (c: Confirm) => {
    switch (c.kind) {
      case "abort":
        return {
          title: t("build.view.abortTitle"),
          label: t("build.view.abortTitle"),
          tone: "danger" as const,
          text: abortConfirmText(runId, finalRed),
          run: () => act.run((a) => a.abort(runId)),
        };
      case "merge":
        return {
          title: t("build.view.mergeTitle"),
          label: t("build.view.mergeYes"),
          tone: "success" as const,
          text: t("build.view.mergeText"),
          run: () => act.run((a) => a.merge(runId)),
        };
      case "reject":
        return {
          title: t("build.view.rejectTitle"),
          label: t("build.view.rejectTitle"),
          tone: "danger" as const,
          text: t("build.view.rejectText"),
          run: () => act.run((a) => a.rejectPlan(runId)),
        };
      case "skip":
        return {
          title: t("build.view.skipTitle"),
          label: t("build.view.skipTitle"),
          tone: "danger" as const,
          text: skipConfirmText(c.taskId, c.affected),
          run: () => act.run((a) => a.resolveTask(runId, c.taskId, { action: "skip_task" })),
        };
    }
  };

  return (
    <div className="space-y-4">
      <ErrorNote text={view.error ?? act.err} />
      {!snap ? (
        <Empty>{tx("build.view.loading")}</Empty>
      ) : (
        <>
          <div data-testid="run-flow" className="space-y-4">
          <p className="whitespace-pre-wrap break-words text-sm text-ink [overflow-wrap:anywhere]" title={runId}>
            {snap.request}
          </p>
          {view.status !== "open" && view.status !== "stopped" && (
            <p className="text-xs text-ink-3">
              {view.status === "reconnecting" ? tx("build.view.reconnecting") : tx("build.view.connecting")}
            </p>
          )}
          <EventList events={view.events} roots={worktreeRoots(snap)} />
          {snap.plan && POST_PLAN_STATES.includes(snap.state) && (
            <FoldedLine testId="plan-folded">{tn("build.card.plan.folded", snap.plan.tasks.length)}</FoldedLine>
          )}
          {snap.state === "AWAITING_PLAN_APPROVAL" && <PlanCard snap={snap} events={view.events} act={act} />}
          {snap.state === "AWAITING_MERGE_APPROVAL" && (
            <MergeCard
              snap={snap}
              events={view.events}
              act={act}
              onDiff={() => openSub("changes")}
              onRequestMerge={() => setConfirm({ kind: "merge" })}
            />
          )}
          {(snap.state === "ESCALATED" || snap.state === "INTERRUPTED") && (
            <EscalationCard
              snap={snap}
              events={view.events}
              act={act}
              onRequestAbort={() => setConfirm({ kind: "abort" })}
              onRequestSkip={(taskId, affected) => setConfirm({ kind: "skip", taskId, affected })}
            />
          )}
          {RUNNING_RUN_STATES.includes(snap.state) && <PulseRow snap={snap} onDetail={() => openSub("graph")} />}
          {snap.state === "COMPLETED" && <FoldedLine tone="green" testId="run-done">{tx("build.view.doneMerged")}</FoldedLine>}
          {snap.state === "ABORTED" && <FoldedLine tone="red" testId="run-done">{tx("build.view.aborted")}</FoldedLine>}
          </div>
          <RunSubTabs runId={runId} view={view} />
        </>
      )}
      {confirm &&
        (() => {
          const spec = confirmSpec(confirm);
          return (
            <ConfirmDialog
              title={spec.title}
              confirmLabel={spec.label}
              tone={spec.tone}
              onConfirm={async () => {
                await spec.run();
                setConfirm(null);
              }}
              onCancel={() => setConfirm(null)}
            >
              <p className="whitespace-pre-wrap break-words">{spec.text}</p>
            </ConfirmDialog>
          );
        })()}
    </div>
  );
}

/** Kronolojik (eskiden yeniye) sade olay satırları; model/süre/sıra nötr gri. */
function EventList({ events, roots }: { events: OSEvent[]; roots: string[] }) {
  const tx = useT();
  const rootsKey = roots.join("\n");
  const rootList = useMemo(() => (rootsKey ? rootsKey.split("\n") : []), [rootsKey]);
  const endRef = useRef<HTMLLIElement>(null);
  const count = events.length;
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [count]);
  if (events.length === 0) return <p className="text-sm text-ink-3">{tx("build.view.noEvents")}</p>;
  return (
    <ol aria-label={tx("build.view.events")} className="max-h-72 space-y-0.5 overflow-auto font-mono text-xs">
      {events.map((ev) => (
        <EventRow key={ev.seq_id} ev={ev} roots={rootList} />
      ))}
      <li ref={endRef} aria-hidden="true" />
    </ol>
  );
}

function EventRow({ ev, roots }: { ev: OSEvent; roots: string[] }) {
  const full = describeEvent(ev);
  const short = shortenPaths(full, roots);
  return (
    <li className="flex gap-2">
      <span className="w-36 shrink-0 text-ink-3">{fmtTime(ev.timestamp)}</span>
      <span className="min-w-0 break-all text-ink-2" title={short !== full ? full : undefined}>
        {short}
      </span>
    </li>
  );
}
