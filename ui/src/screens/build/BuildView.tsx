// Build ekranı (Faz 8 C1): 780px ortalanmış tek akış. Üstte proje adı + sade koşu seçici; akışta
// kronolojik olaylar ve yalnız karar anında beliren kartlar; altta giriş kutusu + 3'lü mod seçici.
// İkincil eylemler (proje sil/ekle, iptal, reddet, yenile) Cmd+K komutlarındadır.
//
// Koşu listesi: sol şeride değil akışın üstünde kompakt bir `<select>` olarak durur. Gerekçe: B1
// şeridi yalnız Projeler/Taslaklar taşır; koşu listesi canlı güncellenen (yoklanan) ve proje-içi
// bir veridir, şeridi kalabalıklaştırır ve şerit gizliyken (Cmd+B) koşu değiştirmeyi imkânsız kılar.
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import type { Command } from "../../commands/registry";
import { useRegisterCommands } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DagInspector } from "../../components/inspector/DagInspector";
import { DiffInspector } from "../../components/inspector/DiffInspector";
import { useInspectorContent } from "../../components/InspectorDrawer";
import {
  EscalationCard,
  FoldedLine,
  MergeCard,
  PlanCard,
  PulseRow,
  abortConfirmText,
  skipConfirmText,
} from "../../components/InlineCards";
import { ModeSelector } from "../../components/ModeSelector";
import { Button, Empty, ErrorNote, inputCls } from "../../components/ui";
import type { OSEvent, RunSnapshot } from "../../api/types";
import { TERMINAL_RUN_STATES } from "../../api/types";
import { errText, useApi, type RunView } from "../../hooks";
import { useProjects } from "../../layout/projects";
import { useShell } from "../../layout/shellState";
import { finalGateRed } from "../../lib/dag";
import { RUN_STATE_LABEL, describeEvent, fmtTime, shortenPaths } from "../../lib/labels";
import { POST_PLAN_STATES, RUNNING_RUN_STATES } from "../../lib/runInfo";
import { useRunAction } from "./useRunAction";
import { useRunList } from "./useRunList";

export function BuildView({ view }: { view: RunView }) {
  const api = useApi();
  const { state, dispatch } = useShell();
  const projectId = state.activeProjectId;
  const runId = state.activeRunId;
  const projects = useProjects();
  const project = projects.projects.find((p) => p.id === projectId) ?? null;
  const runs = useRunList(projectId, runId, view.snapshot);
  const [adding, setAdding] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const reloadRuns = runs.reload;

  const selectRun = useCallback((id: string | null) => dispatch({ type: "setRun", runId: id }), [dispatch]);

  // Proje düzeyi komutlar (Cmd+K): ikincil düğmelerin yeni yeri.
  useRegisterCommands(
    useCallback(
      (): Command[] => [
        {
          id: "build.project.add",
          title: "Proje ekle",
          group: "Proje",
          keywords: ["yeni", "repo", "ekle", "project", "init"],
          run: () => setAdding(true),
        },
        ...(project
          ? [
              {
                id: "build.project.delete",
                title: `Projeyi sil: ${project.name}`,
                group: "Proje",
                keywords: ["kaydı", "kaldır", "delete"],
                run: () => setConfirmDelete(true),
              },
              {
                id: "build.runs.refresh",
                title: "Koşu listesini yenile",
                group: "Koşu",
                keywords: ["yenile", "refresh"],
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
      setConfirmDelete(false);
    } catch (e) {
      setErr(errText(e));
      setConfirmDelete(false);
    }
  };

  const showAdd = adding || (projects.loaded && projects.projects.length === 0 && !projectId);

  return (
    <div className="space-y-6">
      {projectId && (
        <header className="flex items-center gap-3">
          <h2 className="min-w-0 truncate text-sm font-medium text-ink" title={project?.path}>
            {project?.name ?? "Proje"}
          </h2>
          <select
            aria-label="Koşu"
            value={runId ?? ""}
            onChange={(e) => selectRun(e.target.value || null)}
            className="ml-auto max-w-[60%] truncate rounded border border-line bg-canvas px-2 py-1 text-xs text-ink-2"
          >
            <option value="">{runs.items.length === 0 ? "Koşu yok" : "Koşu seç…"}</option>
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
          <Empty>Bir proje seçin (ya da soldaki şeritten).</Empty>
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
        projectId && <Empty>Yeni bir istek yazın ya da yukarıdan bir koşu seçin.</Empty>
      )}
      <Composer
        projectId={projectId}
        onStarted={(id) => {
          reloadRuns();
          selectRun(id);
        }}
      />
      {confirmDelete && project && (
        <ConfirmDialog
          title="Projeyi sil"
          confirmLabel="Kaydı sil"
          tone="danger"
          onConfirm={deleteProject}
          onCancel={() => setConfirmDelete(false)}
        >
          <p>
            “{project.name}” proje kaydı silinsin mi? (Repo ve worktree'lere dokunulmaz.)
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

// --- proje ekleme (mevcut API; `aios init` sonraki paket) -------------------------------------

function AddProject({ onDone, onCancel }: { onDone: (id: string | null) => void; onCancel: (() => void) | undefined }) {
  const api = useApi();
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
    <form onSubmit={(e) => void submit(e)} className="space-y-2 rounded-lg border border-line bg-surface p-4" aria-label="Proje ekle">
      <ErrorNote text={err} />
      <input
        className={inputCls}
        placeholder="/mutlak/repo/yolu"
        value={path}
        onChange={(e) => setPath(e.target.value)}
        aria-label="Proje yolu"
        autoFocus
      />
      <input
        className={inputCls}
        placeholder="ad (isteğe bağlı)"
        value={name}
        onChange={(e) => setName(e.target.value)}
        aria-label="Proje adı"
      />
      <div className="flex gap-2">
        <Button tone="primary" type="submit" disabled={busy || !path.trim()}>
          Proje ekle
        </Button>
        {onCancel && (
          <Button onClick={onCancel} disabled={busy}>
            Vazgeç
          </Button>
        )}
      </div>
    </form>
  );
}

// --- giriş kutusu -----------------------------------------------------------------------------

function Composer({ projectId, onStarted }: { projectId: string | null; onStarted: (runId: string) => void }) {
  const api = useApi();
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
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void start();
    }
  };

  return (
    <form
      className="sticky bottom-0 -mx-1 space-y-2 bg-canvas px-1 pb-1 pt-3"
      onSubmit={(e) => {
        e.preventDefault();
        void start();
      }}
    >
      <ErrorNote text={err} />
      <textarea
        className={`${inputCls} min-h-16`}
        placeholder={projectId ? "Ne yapılsın? (yeni istek)" : "Önce bir proje seçin"}
        value={request}
        onChange={(e) => setRequest(e.target.value)}
        onKeyDown={onKey}
        aria-label="Yeni istek"
        maxLength={20000}
        disabled={!projectId}
      />
      <div className="flex items-center justify-between">
        <ModeSelector />
        <Button tone="primary" type="submit" disabled={!can}>
          İsteği gönder
        </Button>
      </div>
    </form>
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
  const { dispatch } = useShell();
  const act = useRunAction(api, view);
  const snap = view.snapshot;
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const openInspector = useCallback(
    (tab: "diff" | "dag") => dispatch({ type: "openInspector", tab, target: { kind: "run", runId } }),
    [dispatch, runId],
  );

  // Çekmece içerikleri: Diff (eski Denetim ekranı) ve DAG bu koşuya bağlıdır.
  const diffNode = useMemo(() => <DiffInspector runId={runId} view={view} />, [runId, view]);
  const dagNode = useMemo(() => <DagInspector view={view} />, [view]);
  useInspectorContent("diff", diffNode);
  useInspectorContent("dag", dagNode);

  const state = snap?.state;
  const terminal = state ? TERMINAL_RUN_STATES.includes(state) : true;
  const viewRef = useRef(view);
  viewRef.current = view;

  useRegisterCommands(
    useCallback(
      (): Command[] => [
        { id: "build.run.refresh", title: "Koşuyu yenile", group: "Koşu", keywords: ["refresh", "yenile"], run: () => viewRef.current.refresh() },
        ...(state && !terminal
          ? [{ id: "build.run.abort", title: "Koşuyu iptal et", group: "Koşu", keywords: ["abort", "durdur"], run: () => setConfirm({ kind: "abort" }) }]
          : []),
        ...(state === "AWAITING_PLAN_APPROVAL"
          ? [{ id: "build.plan.reject", title: "Planı reddet", group: "Koşu", keywords: ["reject", "plan"], run: () => setConfirm({ kind: "reject" }) }]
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
          title: "Koşuyu iptal et",
          label: "Koşuyu iptal et",
          tone: "danger" as const,
          text: abortConfirmText(runId, finalRed),
          run: () => act.run((a) => a.abort(runId)),
        };
      case "merge":
        return {
          title: "Birleştirme onayı",
          label: "Evet, birleştir",
          tone: "success" as const,
          text: "Değişiklikler ana dala birleştirilsin mi?",
          run: () => act.run((a) => a.merge(runId)),
        };
      case "reject":
        return {
          title: "Planı reddet",
          label: "Planı reddet",
          tone: "danger" as const,
          text: "Plan reddedilsin mi? Koşu iptal olur.",
          run: () => act.run((a) => a.rejectPlan(runId)),
        };
      case "skip":
        return {
          title: "Görevi atla",
          label: "Görevi atla",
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
        <Empty>Yükleniyor…</Empty>
      ) : (
        <>
          <p className="whitespace-pre-wrap break-words text-sm text-ink [overflow-wrap:anywhere]" title={runId}>
            {snap.request}
          </p>
          {view.status !== "open" && view.status !== "stopped" && (
            <p className="text-xs text-ink-3">
              {view.status === "reconnecting" ? "Canlı akış yeniden bağlanıyor…" : "Canlı akışa bağlanılıyor…"}
            </p>
          )}
          <EventList events={view.events} roots={worktreeRoots(snap)} />
          {snap.plan && POST_PLAN_STATES.includes(snap.state) && (
            <FoldedLine testId="plan-folded">Plan onaylandı · {snap.plan.tasks.length} görev</FoldedLine>
          )}
          {snap.state === "AWAITING_PLAN_APPROVAL" && <PlanCard snap={snap} events={view.events} act={act} />}
          {snap.state === "AWAITING_MERGE_APPROVAL" && (
            <MergeCard
              snap={snap}
              events={view.events}
              act={act}
              onDiff={() => openInspector("diff")}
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
          {RUNNING_RUN_STATES.includes(snap.state) && <PulseRow snap={snap} onDetail={() => openInspector("dag")} />}
          {snap.state === "COMPLETED" && <FoldedLine tone="green" testId="run-done">✓ Tamamlandı · birleştirildi</FoldedLine>}
          {snap.state === "ABORTED" && <FoldedLine tone="red" testId="run-done">İptal edildi</FoldedLine>}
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
  const rootsKey = roots.join("\n");
  const rootList = useMemo(() => (rootsKey ? rootsKey.split("\n") : []), [rootsKey]);
  const endRef = useRef<HTMLLIElement>(null);
  const count = events.length;
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [count]);
  if (events.length === 0) return <p className="text-sm text-ink-3">Henüz olay yok.</p>;
  return (
    <ol aria-label="Olaylar" className="max-h-72 space-y-0.5 overflow-auto font-mono text-xs">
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
