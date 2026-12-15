// Oturum listesi (mod başına) + filtreler + yeni oturum formu.
import { useState } from "react";
import type { ProjectInfo, ProviderHealthView, Session, SessionMode, SessionStatus } from "../../api/types";
import { Button, Empty, ErrorNote, Panel, inputCls } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { fmtTime } from "../../lib/labels";

interface ListProps {
  mode: SessionMode;
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** Dışarıdan tetiklenen yenileme (ör. oturum silindi/yaratıldı). */
  refreshKey?: number;
  /** Liste içeriği değişti (oturum yaratıldı); kabuk kenar çubuğunu yenilemek için. */
  onListChanged?: () => void;
}

export function SessionList({ mode, selected, onSelect, refreshKey = 0, onListChanged }: ListProps) {
  const api = useApi();
  const projects = useLoader(() => api.listProjects(), [api]);
  const [status, setStatus] = useState<SessionStatus>("active");
  const [projectId, setProjectId] = useState("");
  const [draftsOnly, setDraftsOnly] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const list = useLoader(
    () =>
      api.listSessions({
        mode,
        status,
        ...(projectId ? { project_id: projectId } : {}),
        ...(mode === "design" && draftsOnly ? { drafts_only: true } : {}),
        limit: 100,
      }),
    [api, mode, status, projectId, draftsOnly, refreshKey],
  );
  const nameOf = (id: string | null | undefined) =>
    id ? (projects.data ?? []).find((p) => p.id === id)?.name ?? id : "Taslak";

  return (
    <div className="min-w-0 space-y-4">
      <Panel
        title={mode === "ask" ? "Ask oturumları" : "Design oturumları"}
        actions={
          <Button tone="primary" onClick={() => setShowNew((v) => !v)} aria-expanded={showNew}>
            Yeni oturum
          </Button>
        }
      >
        <div className="mb-2 flex flex-wrap gap-2 text-sm">
          <select
            aria-label="Durum"
            className={`${inputCls} w-auto`}
            value={status}
            onChange={(e) => setStatus(e.target.value as SessionStatus)}
          >
            <option value="active">Aktif</option>
            <option value="archived">Arşiv</option>
          </select>
          <select
            aria-label="Proje süzgeci"
            className={`${inputCls} w-auto max-w-40`}
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
          >
            <option value="">Tüm projeler</option>
            {(projects.data ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          {mode === "design" && (
            <label className="flex items-center gap-1 text-xs text-zinc-400">
              <input type="checkbox" checked={draftsOnly} onChange={(e) => setDraftsOnly(e.target.checked)} />
              Yalnız taslaklar
            </label>
          )}
        </div>
        <ErrorNote text={list.error} />
        <ul className="space-y-1" data-testid="session-list">
          {(list.data ?? []).map((s) => (
            <li key={s.session_id}>
              <button
                type="button"
                onClick={() => onSelect(s.session_id)}
                aria-current={selected === s.session_id}
                className={`w-full min-w-0 rounded px-2 py-1 text-left text-sm ${
                  selected === s.session_id ? "bg-sky-900/60 text-sky-100" : "hover:bg-zinc-800"
                }`}
              >
                <span className="block truncate font-medium">{s.title || "(başlıksız)"}</span>
                <span className="block truncate text-xs text-zinc-500">
                  {nameOf(s.project_id)} · {s.active_provider}/{s.active_model} · {fmtTime(s.updated_at)}
                  {s.promoted_run_id ? " · aktarıldı" : ""}
                </span>
              </button>
            </li>
          ))}
          {list.data?.length === 0 && <Empty>Oturum yok.</Empty>}
        </ul>
      </Panel>
      {showNew && (
        <NewSessionForm
          mode={mode}
          projects={projects.data ?? []}
          onCreated={(s) => {
            setShowNew(false);
            list.reload();
            onListChanged?.();
            onSelect(s.session_id);
          }}
        />
      )}
    </div>
  );
}

function NewSessionForm({
  mode,
  projects,
  onCreated,
}: {
  mode: SessionMode;
  projects: ProjectInfo[];
  onCreated: (s: Session) => void;
}) {
  const api = useApi();
  const health = useLoader(() => api.providersHealth(), [api]);
  const providers: ProviderHealthView[] = health.data?.providers ?? [];
  const [title, setTitle] = useState("");
  const [projectId, setProjectId] = useState("");
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [askTools, setAskTools] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const needProject = mode === "ask" && !projectId;
  const needModel = provider !== "" && model.trim() === "";

  const create = async () => {
    setBusy(true);
    setErr(null);
    try {
      const s = await api.createSession({
        mode,
        title: title.trim(),
        project_id: projectId || null,
        provider: provider || null,
        model: provider ? model.trim() : null,
        ...(mode === "ask" ? { ask_tools: askTools } : {}),
      });
      onCreated(s);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel title={`Yeni ${mode === "ask" ? "Ask" : "Design"} oturumu`}>
      <div className="space-y-2">
        <label className="block text-xs text-zinc-400">
          Başlık (isteğe bağlı)
          <input className={`${inputCls} mt-1`} value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="block text-xs text-zinc-400">
          Proje{mode === "ask" ? " (zorunlu)" : " (isteğe bağlı; boşsa taslak)"}
          <select
            aria-label="Proje"
            className={`${inputCls} mt-1`}
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
          >
            <option value="">{mode === "ask" ? "Seçin…" : "Taslak (proje yok)"}</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-zinc-400">
            Sağlayıcı
            <select
              aria-label="Sağlayıcı"
              className={`${inputCls} mt-1`}
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
            >
              <option value="">Varsayılan</option>
              {providers.map((p) => (
                <option key={p.provider} value={p.provider}>
                  {p.provider}
                  {p.state !== "closed" ? ` (${p.state})` : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs text-zinc-400">
            Model
            <input
              aria-label="Model"
              className={`${inputCls} mt-1`}
              value={model}
              disabled={!provider}
              onChange={(e) => setModel(e.target.value)}
              placeholder={provider ? "model adı" : "varsayılan"}
            />
          </label>
        </div>
        {mode === "ask" && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={askTools} onChange={(e) => setAskTools(e.target.checked)} />
            Dosya araçları (modelin projeyi salt okunur gezmesi)
          </label>
        )}
        <ErrorNote text={err} />
        <Button tone="primary" disabled={busy || needProject || needModel} onClick={() => void create()}>
          Oluştur
        </Button>
      </div>
    </Panel>
  );
}
