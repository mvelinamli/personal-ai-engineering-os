// Build ekranı (Faz 8 C1): 780px ortalanmış tek akış. Üstte proje adı + sade koşu seçici; akışta
// kronolojik olaylar ve yalnız karar anında beliren kartlar; altta giriş kutusu + 3'lü mod seçici.
// İkincil eylemler (proje sil/ekle, iptal, reddet, yenile) Cmd+K komutlarındadır.
//
// Koşu listesi: sol şeride değil akışın üstünde kompakt bir `<select>` olarak durur. Gerekçe: B1
// şeridi yalnız Projeler/Taslaklar taşır; koşu listesi canlı güncellenen (yoklanan) ve proje-içi
// bir veridir, şeridi kalabalıklaştırır ve şerit gizliyken (Cmd+B) koşu değiştirmeyi imkânsız kılar.
import { useCallback, useState, type FormEvent } from "react";
import type { Command } from "../../commands/registry";
import { useRegisterCommands } from "../../commands/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Composer } from "../../components/Composer";
import { Button, Empty, ErrorNote, inputCls } from "../../components/ui";
import { errText, useApi, type RunView } from "../../hooks";
import { t, useT } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { runTab } from "../../layout/tabs";
import { useShell } from "../../layout/shellState";
import { RUN_STATE_LABEL, fmtTime } from "../../lib/labels";
import { MergeView } from "./MergeView";
import { ProjectOverview } from "./ProjectOverview";
import { RunScreen } from "./RunScreen";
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
  // Etkin sekme türü (ADR-010): `project` → ProjectOverview, `merge` → MergeView, aksi halde koşu ekranı.
  const activeTab = state.tabs.find((x) => x.id === state.activeTabId) ?? null;
  const tabKind = state.view === "workspace" ? activeTab?.kind : undefined;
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
      {tabKind === "project" && project && (
        <ProjectOverview
          key={project.id}
          project={project}
          // TODO(ProjectInfo branch/clean/gates): daemon alanları üretilmiş tiplere girince `meta` buradan bağlanır.
          meta={undefined}
          requestSlot={
            <BuildComposer
              projectId={projectId}
              onStarted={(id) => {
                reloadRuns();
                selectRun(id);
              }}
            />
          }
          error={err}
        />
      )}
      {tabKind === "project" ? null : tabKind === "merge" && runId ? (
        <MergeView key={runId} runId={runId} view={view} />
      ) : runId ? (
        <RunScreen key={runId} runId={runId} view={view} />
      ) : (
        projectId && <Empty>{tx("build.view.writeRequest")}</Empty>
      )}
      {state.mode === "build" && tabKind !== "project" && (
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

