// Workspace: projeler, yeni istek, koşu listesi, seçili koşunun canlı zaman çizelgesi ve kararlar.
// Hangi butonun görüneceği yalnız daemon'un bildirdiği duruma göre seçilir; geçiş kararı daemon'dadır.
import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import type { DependencyEdge, OSEvent, ReviewFinding, RunSnapshot, RunState, TaskRecord } from "../api/types";
import { TERMINAL_RUN_STATES } from "../api/types";
import { Button, Empty, ErrorNote, Panel, inputCls } from "../components/ui";
import { errText, useApi, useLoader, type RunView } from "../hooks";
import {
  autoEdgesOf,
  describeAutoEdge,
  downstreamOf,
  finalGateRed,
  stagingRecoveryCommand,
  taskDeps,
  type TaskDeps,
} from "../lib/dag";
import {
  ESCALATION_LABEL,
  RUN_STATE_LABEL,
  SEVERITY_CLASS,
  TASK_STATE_LABEL,
  INTERRUPTED_HINT,
  describeEvent,
  fmtTime,
  shortenPaths,
  stateTone,
} from "../lib/labels";

interface Props {
  projectId: string | null;
  onProject: (id: string | null) => void;
  runId: string | null;
  onRun: (id: string | null) => void;
  view: RunView;
}

export function Workspace({ projectId, onProject, runId, onRun, view }: Props) {
  return (
    // minmax(0,1fr) + min-w-0: uzun yol/metin ızgara sütununu genişletip yatay taşma yaratmasın.
    <div className="grid gap-4 lg:grid-cols-[22rem_minmax(0,1fr)]">
      <div className="min-w-0 space-y-4">
        <Projects selected={projectId} onSelect={onProject} />
        {projectId && (
          <Runs projectId={projectId} selected={runId} onSelect={onRun} live={view.snapshot} />
        )}
      </div>
      <div className="min-w-0 space-y-4">
        {runId ? <RunDetail key={runId} runId={runId} view={view} /> : <Empty>Bir koşu seç ya da yeni istek gönder.</Empty>}
      </div>
    </div>
  );
}

// --- projeler -----------------------------------------------------------------------------------

function Projects({ selected, onSelect }: { selected: string | null; onSelect: (id: string | null) => void }) {
  const api = useApi();
  const list = useLoader(() => api.listProjects(), [api]);
  const [path, setPath] = useState("");
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const add = async () => {
    setBusy(true);
    setErr(null);
    try {
      const p = await api.addProject({ path: path.trim(), name: name.trim() || null });
      setPath("");
      setName("");
      list.reload();
      onSelect(p.id);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    if (!confirm("Proje kaydı silinsin mi? (Repo ve worktree'lere dokunulmaz.)")) return;
    try {
      await api.deleteProject(id);
      if (selected === id) onSelect(null);
      list.reload();
    } catch (e) {
      setErr(errText(e));
    }
  };

  return (
    <Panel title="Projeler">
      <ErrorNote text={list.error ?? err} />
      <ul className="mb-3 space-y-1">
        {(list.data ?? []).map((p) => (
          <li key={p.id} className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => onSelect(p.id)}
              className={`min-w-0 flex-1 truncate rounded px-2 py-1 text-left text-sm ${
                selected === p.id ? "bg-sky-900/60 text-sky-100" : "hover:bg-zinc-800"
              }`}
              title={p.path}
            >
              <span className="font-medium">{p.name}</span>
              <span className="block truncate text-xs text-zinc-500">{p.path}</span>
            </button>
            <button
              type="button"
              aria-label={`${p.name} kaydını sil`}
              className="shrink-0 text-xs text-zinc-500 hover:text-rose-400"
              onClick={() => void remove(p.id)}
            >
              sil
            </button>
          </li>
        ))}
        {list.data?.length === 0 && <Empty>Kayıtlı proje yok.</Empty>}
      </ul>
      <form
        className="space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
      >
        <input
          className={inputCls}
          placeholder="/mutlak/repo/yolu"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          aria-label="Proje yolu"
        />
        <input
          className={inputCls}
          placeholder="ad (isteğe bağlı)"
          value={name}
          onChange={(e) => setName(e.target.value)}
          aria-label="Proje adı"
        />
        <Button tone="primary" type="submit" disabled={busy || !path.trim()}>
          Proje ekle
        </Button>
      </form>
    </Panel>
  );
}

// --- koşular ------------------------------------------------------------------------------------

/** Liste etkin (terminal olmayan) koşu içerdiği sürece bu aralıkla yenilenir; sekme gizliyken
 *  durur. */
export const RUNS_POLL_MS = 5000;
const SETTLED_RUN_STATES: readonly RunState[] = [...TERMINAL_RUN_STATES, "INTERRUPTED"];

function usePageVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");
  useEffect(() => {
    const on = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return visible;
}

function Runs({
  projectId,
  selected,
  onSelect,
  live,
}: {
  projectId: string;
  selected: string | null;
  onSelect: (id: string) => void;
  /** Seçili koşunun canlı (WS/snapshot) görüntüsü: listedeki öğe bununla güncellenir. */
  live: RunSnapshot | null;
}) {
  const api = useApi();
  const runs = useLoader(() => api.listRuns({ project_id: projectId }), [api, projectId]);
  const reload = runs.reload;
  const liveState = live?.run_id === selected ? live?.state : undefined;
  const items = useMemo(
    () =>
      (runs.data ?? []).map((r) =>
        live && r.run_id === live.run_id && r.state !== live.state ? { ...r, state: live.state } : r,
      ),
    [runs.data, live],
  );
  const hasActive = items.some((r) => !SETTLED_RUN_STATES.includes(r.state));
  const visible = usePageVisible();

  // Seçili koşunun durumu DEĞİŞİNCE listeyi de tazele (özet alanları için; ilk görüşte değil).
  const prevLive = useRef(liveState);
  useEffect(() => {
    if (prevLive.current !== undefined && liveState !== undefined && prevLive.current !== liveState) {
      reload();
    }
    prevLive.current = liveState;
  }, [liveState, reload]);

  useEffect(() => {
    if (!hasActive || !visible) return;
    const iv = setInterval(reload, RUNS_POLL_MS);
    return () => clearInterval(iv);
  }, [hasActive, visible, reload]);
  const [request, setRequest] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const start = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.startRun(projectId, request.trim());
      setRequest("");
      runs.reload();
      onSelect(r.run_id);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel
      title="Koşular"
      actions={
        <button type="button" className="text-xs text-zinc-400 hover:text-zinc-200" onClick={runs.reload}>
          yenile
        </button>
      }
    >
      <form
        className="mb-3 space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          void start();
        }}
      >
        <textarea
          className={`${inputCls} min-h-20`}
          placeholder="Ne yapılsın? (yeni istek)"
          value={request}
          onChange={(e) => setRequest(e.target.value)}
          aria-label="Yeni istek"
          maxLength={20000}
        />
        <Button tone="primary" type="submit" disabled={busy || !request.trim()}>
          İsteği gönder
        </Button>
      </form>
      <ErrorNote text={runs.error ?? err} />
      <ul className="space-y-1">
        {items.map((r) => (
          <li key={r.run_id}>
            <button
              type="button"
              onClick={() => onSelect(r.run_id)}
              data-testid={`run-item-${r.run_id}`}
              className={`w-full min-w-0 rounded px-2 py-1 text-left text-sm ${
                selected === r.run_id ? "bg-sky-900/60" : "hover:bg-zinc-800"
              }`}
            >
              <span className={`text-xs ${stateTone(r.state)}`}>{RUN_STATE_LABEL[r.state] ?? r.state}</span>
              <span className="block truncate">{r.request}</span>
              {r.created_at && <span className="text-xs text-zinc-500">{fmtTime(r.created_at)}</span>}
            </button>
          </li>
        ))}
        {runs.data?.length === 0 && <Empty>Bu projede koşu yok.</Empty>}
      </ul>
    </Panel>
  );
}

// --- koşu ayrıntısı ------------------------------------------------------------------------------

/** Karar sonrası (202) snapshot değişene dek butonlar kilitli kalır; bu sürede snapshot yoklanır
 *  (WS kapalı olabilir, ör. INTERRUPTED). Emniyet için ACTION_WAIT_MAX_MS sonra kilit açılır. */
export const ACTION_POLL_MS = 1500;
export const ACTION_WAIT_MAX_MS = 30_000;

function snapKey(s: RunSnapshot | null): string {
  return s ? `${s.state}|${s.updated_at}|${s.last_seq_id}` : "";
}

function useAction(api: ApiClient, view: RunView) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const key = snapKey(view.snapshot);
  const waiting = pendingKey !== null && pendingKey === key;
  const refresh = view.refresh;

  useEffect(() => {
    if (pendingKey !== null && pendingKey !== key) setPendingKey(null);
  }, [key, pendingKey]);

  useEffect(() => {
    if (!waiting) return;
    const iv = setInterval(refresh, ACTION_POLL_MS);
    const to = setTimeout(() => setPendingKey(null), ACTION_WAIT_MAX_MS);
    return () => {
      clearInterval(iv);
      clearTimeout(to);
    };
  }, [waiting, refresh]);

  const run = async (fn: (api: ApiClient) => Promise<unknown>) => {
    const before = key;
    setBusy(true);
    setErr(null);
    try {
      await fn(api);
      setPendingKey(before);
      refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  return { busy: busy || waiting, waiting, err, run };
}

function RunDetail({ runId, view }: { runId: string; view: RunView }) {
  const api = useApi();
  const act = useAction(api, view);
  const snap = view.snapshot;
  const autoEdges = useMemo(() => autoEdgesOf(snap, view.events), [snap, view.events]);
  // ADR-005 D6: son kapı kırmızısında ABORT staging içeriğini de siler; elle kurtarma uyarısı.
  const finalRed = useMemo(() => finalGateRed(snap, view.events), [snap, view.events]);
  // Güvensiz biçimli runId → null; uyarı komutsuz gösterilir (kaçışsız komut basılmaz).
  const recoveryCmd = stagingRecoveryCommand(runId);

  return (
    <>
      <Panel
        title="Koşu"
        actions={
          <span className="text-xs text-zinc-500">
            canlı akış: {streamLabel(view.status, view.statusDetail)}
          </span>
        }
      >
        <ErrorNote text={view.error ?? act.err} />
        {!snap ? (
          <Empty>Yükleniyor…</Empty>
        ) : (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <span className={`shrink-0 font-semibold ${stateTone(snap.state)}`} data-testid="run-state">
                {RUN_STATE_LABEL[snap.state] ?? snap.state}
              </span>
              <code className="min-w-0 truncate text-xs text-zinc-500" title={runId}>
                {runId}
              </code>
              <code className="shrink-0 text-xs text-zinc-500">base {snap.base_commit.slice(0, 10)}</code>
              {act.waiting && <span className="shrink-0 text-xs text-zinc-500">karar işleniyor…</span>}
              {!TERMINAL_RUN_STATES.includes(snap.state) && (
                <Button
                  tone="danger"
                  className="ml-auto shrink-0"
                  disabled={act.busy}
                  onClick={() => {
                    if (confirm(abortConfirmText(runId, finalRed))) {
                      void act.run((a) => a.abort(runId));
                    }
                  }}
                >
                  İptal et
                </Button>
              )}
            </div>
            <p className="whitespace-pre-wrap break-words text-sm text-zinc-300 [overflow-wrap:anywhere]">
              {snap.request}
            </p>
            {finalRed && (
              <div className="rounded border border-red-800 p-2 text-xs text-red-300" data-testid="final-gate-abort-warning">
                <p>
                  Son kapı (staging) kırmızı: tüm görevler staging'e indi ama birleştirilemedi. İptal yıkıcıdır —
                  staging dalı ve <code>aios/{runId}/*</code> dalları silinir.
                  {recoveryCmd ? " Korumak için iptalden önce:" : " Korumak için iptalden önce staging dalını elle yedekleyin."}
                </p>
                {recoveryCmd && <code className="block break-all text-zinc-300">{recoveryCmd}</code>}
              </div>
            )}
            {snap.state === "INTERRUPTED" && (
              <p className="text-sm text-amber-400" data-testid="interrupted-hint">
                {INTERRUPTED_HINT}
              </p>
            )}
            {snap.state === "ESCALATED" && !snap.tasks.some((t) => t.state === "ESCALATED") && (
              <p className="text-xs text-zinc-400">
                Bu eskalasyonda daemon yalnız iptali kabul eder (otomatik rebase/yeniden deneme yok).
              </p>
            )}
            {snap.escalation_reason && (
              <p className="text-sm text-amber-400">
                Eskalasyon: {ESCALATION_LABEL[snap.escalation_reason] ?? snap.escalation_reason}
                {lastEscalationDetail(view.events)}
              </p>
            )}
          </div>
        )}
      </Panel>

      {snap?.state === "AWAITING_PLAN_APPROVAL" && <PlanDecision snap={snap} autoEdges={autoEdges} act={act} />}
      {snap?.state === "AWAITING_MERGE_APPROVAL" && <MergeDecision snap={snap} events={view.events} act={act} />}
      {snap && <Tasks snap={snap} autoEdges={autoEdges} act={act} resumable={snap.state !== "INTERRUPTED"} />}
      <Timeline events={view.events} roots={worktreeRoots(snap)} />
    </>
  );
}

/** Olay metinlerindeki mutlak yolların kısaltılacağı görev worktree kökleri. */
function worktreeRoots(snap: RunSnapshot | null): string {
  return (snap?.tasks ?? [])
    .map((t) => t.worktree_path ?? "")
    .filter(Boolean)
    .join("\n");
}

function streamLabel(s: RunView["status"], d?: string): string {
  if (s === "open") return "bağlı";
  if (s === "connecting") return "bağlanıyor";
  if (s === "reconnecting") return "yeniden bağlanıyor";
  if (d === "unknown_run") return "bilinmeyen koşu";
  if (d === "unauthorized") return "yetkisiz";
  if (d === "terminal") return "koşu bitti, bağlantı kapatıldı";
  if (d === "interrupted") return "koşu yarıda kaldı, bağlantı kapatıldı";
  return "kapalı";
}

function lastEscalationDetail(events: OSEvent[]): string {
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev?.event_type === "run.escalation_needed" && typeof ev.payload.detail === "string") {
      return ` — ${ev.payload.detail}`;
    }
  }
  return "";
}

type Act = ReturnType<typeof useAction>;

/** Asıl bağımlılıklar ve otomatik sıralama kenarları; ikisi görsel olarak ayrılır. */
function DepsLine({ deps, testId }: { deps: TaskDeps | undefined; testId: string }) {
  if (!deps || (deps.explicit.length === 0 && deps.auto.length === 0)) return null;
  return (
    <p className="break-all text-xs text-zinc-500" data-testid={testId}>
      {deps.explicit.length > 0 && <span>bağımlı: {deps.explicit.join(", ")}</span>}
      {deps.explicit.length > 0 && deps.auto.length > 0 && " · "}
      {deps.auto.length > 0 && (
        <span className="text-violet-300" title="Çekirdek ortak dosya nedeniyle sıraladı (planlayıcı değil)">
          otomatik sıralı: {deps.auto.map((e) => e.from_task).join(", ")}
        </span>
      )}
    </p>
  );
}

function PlanDecision({ snap, autoEdges, act }: { snap: RunSnapshot; autoEdges: DependencyEdge[]; act: Act }) {
  const [feedback, setFeedback] = useState("");
  const [profile, setProfile] = useState("");
  const plan = snap.plan;
  const deps = useMemo(() => taskDeps(plan?.tasks ?? [], autoEdges), [plan, autoEdges]);
  return (
    <Panel title="Plan onayı">
      {!plan ? (
        <Empty>Plan henüz yok.</Empty>
      ) : (
        <div className="space-y-3">
          <p className="break-words text-sm [overflow-wrap:anywhere]">{plan.summary}</p>
          {autoEdges.length > 0 && (
            <div className="rounded border border-violet-800/60 p-2 text-xs" data-testid="auto-edges">
              <p className="text-zinc-400">
                Çekirdek, ortak dosyaya dokunan paralel görevleri otomatik sıraladı (planlayıcının
                bağımlılığı değil):
              </p>
              <ul className="ml-4 list-disc text-violet-300">
                {autoEdges.map((e) => (
                  <li key={`${e.from_task}->${e.to_task}`}>otomatik sıralandı: {describeAutoEdge(e)}</li>
                ))}
              </ul>
            </div>
          )}
          <ol className="space-y-2">
            {plan.tasks.map((t) => (
              <li key={t.task_id} className="rounded border border-zinc-800 p-2 text-sm">
                <div className="flex flex-wrap gap-2">
                  <code className="text-zinc-400">{t.task_id}</code>
                  <span className="font-medium">{t.title}</span>
                  <span className="text-xs text-zinc-500">
                    {t.task_category} · {t.assigned_profile}
                  </span>
                </div>
                <DepsLine deps={deps.get(t.task_id)} testId={`plan-deps-${t.task_id}`} />
                <p className="break-words text-zinc-400 [overflow-wrap:anywhere]">{t.objective}</p>
                <p className="break-all text-xs text-zinc-500">izinli yollar: {t.allowed_paths.join(", ") || "—"}</p>
                {t.acceptance_criteria.length > 0 && (
                  <ul className="ml-4 list-disc text-xs text-zinc-400">
                    {t.acceptance_criteria.map((c) => (
                      <li key={c}>{c}</li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        </div>
      )}
      <div className="mt-3 grid gap-2 sm:grid-cols-[1fr_auto]">
        <input
          className={inputCls}
          placeholder="profil değiştir (isteğe bağlı, tüm görevler için)"
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
          aria-label="Profil değiştir"
        />
        <Button
          tone="success"
          disabled={act.busy}
          onClick={() =>
            void act.run((a) => a.approvePlan(snap.run_id, profile.trim() ? { profile_override: profile.trim() } : {}))
          }
        >
          Planı onayla
        </Button>
        <textarea
          className={`${inputCls} min-h-16`}
          placeholder="revizyon geri bildirimi"
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          aria-label="Revizyon geri bildirimi"
          maxLength={4000}
        />
        <div className="flex flex-col gap-2">
          <Button
            tone="primary"
            disabled={act.busy || !feedback.trim()}
            onClick={() => void act.run((a) => a.revisePlan(snap.run_id, feedback.trim()))}
          >
            Revize iste
          </Button>
          <Button
            tone="danger"
            disabled={act.busy}
            onClick={() => {
              if (confirm("Plan reddedilsin mi? Koşu iptal olur.")) void act.run((a) => a.rejectPlan(snap.run_id));
            }}
          >
            Reddet
          </Button>
        </div>
      </div>
    </Panel>
  );
}

type MinorFinding = ReviewFinding & { task_id?: string };

function MergeDecision({ snap, events, act }: { snap: RunSnapshot; events: OSEvent[]; act: Act }) {
  const ready = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) if (events[i]?.event_type === "run.ready_to_merge") return events[i];
    return undefined;
  }, [events]);
  const minors = (ready?.payload.minor_findings as MinorFinding[] | undefined) ?? [];
  const applied = (ready?.payload.applied_tasks as string[] | undefined) ?? [];
  return (
    <Panel title="Merge onayı">
      <div className="space-y-2 text-sm">
        {typeof ready?.payload.head === "string" && (
          <p>
            Entegre head: <code>{ready.payload.head.slice(0, 12)}</code>
          </p>
        )}
        {applied.length > 0 && <p>Uygulanan görevler: {applied.join(", ")}</p>}
        {minors.length > 0 && (
          <div>
            <p className="text-zinc-400">Engellemeyen bulgular:</p>
            <ul className="space-y-1">
              {minors.map((f, i) => (
                <li key={i} className="flex gap-2">
                  <span className={`shrink-0 rounded px-1 text-xs ${SEVERITY_CLASS[f.severity]}`}>{f.severity}</span>
                  <span className="min-w-0 break-words text-zinc-300 [overflow-wrap:anywhere]">
                    {f.task_id && <code className="mr-1 text-zinc-500">{f.task_id}</code>}
                    {f.file_path}: {f.issue}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <Button
          tone="success"
          disabled={act.busy}
          onClick={() => {
            if (confirm("Değişiklikler ana dala birleştirilsin mi?")) void act.run((a) => a.merge(snap.run_id));
          }}
        >
          Merge et
        </Button>
      </div>
    </Panel>
  );
}

function Tasks({
  snap,
  autoEdges,
  act,
  resumable,
}: {
  snap: RunSnapshot;
  autoEdges: DependencyEdge[];
  act: Act;
  resumable: boolean;
}) {
  const deps = useMemo(
    // Plan yoksa (ör. hızlı yol) bağımlılık bilinmez; görevler kayıttan listelenir.
    () => taskDeps(snap.plan?.tasks ?? snap.tasks.map((t) => ({ task_id: t.task_id })), autoEdges),
    [snap.plan, snap.tasks, autoEdges],
  );
  if (snap.tasks.length === 0) return null;
  const titles = new Map(snap.plan?.tasks.map((t) => [t.task_id, t.title]) ?? []);
  const order = snap.tasks.map((t) => t.task_id);
  const states = new Map(snap.tasks.map((t) => [t.task_id, t.state]));
  /** Atlama onayında etkilenecek alt görevler (zaten atlanmış olanlar hariç). */
  const affected = (id: string) => downstreamOf(id, deps, order).filter((d) => states.get(d) !== "SKIPPED");
  return (
    <Panel title="Görevler">
      <ul className="space-y-2">
        {snap.tasks.map((t) => (
          <TaskRow
            key={t.task_id}
            runId={snap.run_id}
            task={t}
            title={titles.get(t.task_id)}
            deps={deps.get(t.task_id)}
            skipAffects={t.state === "ESCALATED" ? (snap.plan ? affected(t.task_id) : null) : []}
            act={act}
            resumable={resumable}
          />
        ))}
      </ul>
    </Panel>
  );
}

function TaskRow({
  runId,
  task,
  title,
  deps,
  skipAffects,
  act,
  resumable,
}: {
  runId: string;
  task: TaskRecord;
  title?: string;
  deps?: TaskDeps;
  /** ESCALATED görev atlanırsa zincirleme atlanacak alt görevler; `null`: plan yok, bilinmiyor. */
  skipAffects: string[] | null;
  act: Act;
  resumable: boolean;
}) {
  const [profile, setProfile] = useState("");
  return (
    <li className="rounded border border-zinc-800 p-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <code className="shrink-0 text-zinc-400">{task.task_id}</code>
        {title && (
          <span className="min-w-0 flex-1 truncate" title={title}>
            {title}
          </span>
        )}
        <span className={`ml-auto shrink-0 whitespace-nowrap text-xs ${stateTone(task.state)}`}>
          {TASK_STATE_LABEL[task.state] ?? task.state} · deneme {task.attempt}
        </span>
      </div>
      <DepsLine deps={deps} testId={`task-deps-${task.task_id}`} />
      {task.state === "BLOCKED_UPSTREAM" && (
        <p className="text-xs" data-testid={`blocked-${task.task_id}`}>
          <span className="rounded bg-orange-500/20 px-1 text-orange-300">
            engelleyen: {(task.blocked_by ?? []).length > 0 ? (task.blocked_by ?? []).join(", ") : "—"}
          </span>
        </p>
      )}
      {task.state === "STAGING" && (
        <p className="text-xs text-sky-300" data-testid={`staging-${task.task_id}`}>
          Onaylı commit staging dalına uygulanıyor; gerekirse staging kapısı koşuyor.
        </p>
      )}
      {task.staged_commit && task.state === "APPROVED" && (
        <p className="text-xs text-zinc-500">
          staging'e indi: <code>{task.staged_commit.slice(0, 10)}</code>
        </p>
      )}
      {task.escalation_reason && (
        <p className="text-xs text-amber-400">
          {ESCALATION_LABEL[task.escalation_reason] ?? task.escalation_reason}
        </p>
      )}
      {task.state === "ESCALATED" && resumable && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button
            tone="primary"
            disabled={act.busy}
            onClick={() => void act.run((a) => a.resolveTask(runId, task.task_id, { action: "retry_escalated" }))}
          >
            Yeniden dene
          </Button>
          <input
            className={`${inputCls} w-48`}
            placeholder="profil"
            value={profile}
            onChange={(e) => setProfile(e.target.value)}
            aria-label={`${task.task_id} için profil`}
          />
          <Button
            disabled={act.busy || !profile.trim()}
            onClick={() =>
              void act.run((a) =>
                a.resolveTask(runId, task.task_id, {
                  action: "switch_profile_retry",
                  profile_override: profile.trim(),
                }),
              )
            }
          >
            Profille dene
          </Button>
          <Button
            tone="danger"
            disabled={act.busy}
            onClick={() => {
              if (confirm(skipConfirmText(task.task_id, skipAffects))) {
                void act.run((a) => a.resolveTask(runId, task.task_id, { action: "skip_task" }));
              }
            }}
          >
            Atla
          </Button>
        </div>
      )}
    </li>
  );
}

/** `affected === null`: plan (dolayısıyla bağımlılar) bilinmiyor → genel uyarı. */
export function skipConfirmText(taskId: string, affected: readonly string[] | null): string {
  if (affected === null) return `${taskId} atlansın mı? Bu göreve bağlı görevler varsa onlar da atlanır.`;
  return affected.length > 0
    ? `${taskId} atlansın mı? Bağımlı görevler de atlanır: ${affected.join(", ")}.`
    : `${taskId} atlansın mı? Bağımlı görev yok.`;
}

/** İptal onayı; son kapı kırmızısında yıkıcılık uyarısı + elle kurtarma komutu (ADR-005 D6). */
export function abortConfirmText(runId: string, finalGateRed: boolean): string {
  const base = "Koşu iptal edilsin mi? Çalışan süreçler sonlandırılır.";
  if (!finalGateRed) return base;
  const cmd = stagingRecoveryCommand(runId);
  const warn =
    `${base}\n\nDİKKAT: son kapı kırmızı. İptal staging dalını ve aios/${runId}/* dallarını siler; ` +
    `staging'e inmiş tüm iş kaybolur.`;
  return cmd
    ? `${warn} Korumak için önce şunu çalıştırın:\n${cmd}`
    : `${warn} Korumak için önce staging dalını elle yedekleyin.`;
}

/** Olaylar en yeni üstte; ters çevirme yalnız olay dizisi değişince yapılır. */
const Timeline = memo(function Timeline({ events, roots }: { events: OSEvent[]; roots: string }) {
  const newestFirst = useMemo(() => events.slice().reverse(), [events]);
  const rootList = useMemo(() => (roots ? roots.split("\n") : []), [roots]);
  return (
    <Panel title={`Zaman çizelgesi (${events.length})`}>
      {events.length === 0 ? (
        <Empty>Henüz olay yok.</Empty>
      ) : (
        <ol className="max-h-96 space-y-0.5 overflow-auto font-mono text-xs">
          {newestFirst.map((ev) => (
            <li key={ev.seq_id} className="flex gap-2">
              <span className="w-10 shrink-0 text-right text-zinc-600">#{ev.seq_id}</span>
              <span className="w-36 shrink-0 text-zinc-500">{fmtTime(ev.timestamp)}</span>
              <EventText ev={ev} roots={rootList} />
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
});

/** Olay metni: mutlak worktree yolları köke göreli; tam metin `title`'da. */
function EventText({ ev, roots }: { ev: OSEvent; roots: string[] }) {
  const full = describeEvent(ev);
  const short = shortenPaths(full, roots);
  return (
    <span className="min-w-0 break-all text-zinc-300" title={short !== full ? full : undefined}>
      {short}
    </span>
  );
}
