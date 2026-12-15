// Yeni oturum formu (Faz 8 C2): seçili oturum yokken akışta kart olarak görünür. Ask için proje
// zorunlu; Design'da proje boşsa taslak. Sağlayıcı/model boşsa daemon varsayılanı kullanılır.
import { useState } from "react";
import type { ProviderHealthView, Session, SessionMode } from "../../api/types";
import { Card } from "../../components/InlineCards";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { useProjects } from "../../layout/projects";

export function NewSessionForm({ mode, onCreated }: { mode: SessionMode; onCreated: (s: Session) => void }) {
  const api = useApi();
  const projects = useProjects().projects;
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
    <Card label={`Yeni ${mode === "ask" ? "Ask" : "Design"} oturumu`} testId="new-session">
      <h3 className="text-sm font-medium text-ink">Yeni {mode === "ask" ? "Ask" : "Design"} oturumu</h3>
      <div className="space-y-2">
        <label className="block text-xs text-ink-3">
          Başlık (isteğe bağlı)
          <input className={`${inputCls} mt-1`} value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="block text-xs text-ink-3">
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
          <label className="block text-xs text-ink-3">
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
          <label className="block text-xs text-ink-3">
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
          <label className="flex items-center gap-2 text-sm text-ink-2">
            <input type="checkbox" checked={askTools} onChange={(e) => setAskTools(e.target.checked)} />
            Dosya araçları (modelin projeyi salt okunur gezmesi)
          </label>
        )}
        <ErrorNote text={err} />
        <Button tone="primary" disabled={busy || needProject || needModel} onClick={() => void create()}>
          Oluştur
        </Button>
      </div>
    </Card>
  );
}
