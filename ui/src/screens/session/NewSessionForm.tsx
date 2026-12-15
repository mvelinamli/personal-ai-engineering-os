// Yeni oturum formu (Faz 8 C2): seçili oturum yokken akışta kart olarak görünür. Ask için proje
// zorunlu; Design'da proje boşsa taslak. Sağlayıcı/model boşsa daemon varsayılanı kullanılır.
import { useState } from "react";
import type { ProviderHealthView, Session, SessionMode } from "../../api/types";
import { Card } from "../../components/InlineCards";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { useT } from "../../i18n";
import { useProjects } from "../../layout/projects";

export function NewSessionForm({ mode, onCreated }: { mode: SessionMode; onCreated: (s: Session) => void }) {
  const api = useApi();
  const t = useT();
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
    <Card label={t("session.new.title", { mode: mode === "ask" ? "Ask" : "Design" })} testId="new-session">
      <h3 className="text-sm font-medium text-ink">{t("session.new.title", { mode: mode === "ask" ? "Ask" : "Design" })}</h3>
      <div className="space-y-2">
        <label className="block text-xs text-ink-3">
          {t("session.new.titleLabel")}
          <input className={`${inputCls} mt-1`} value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="block text-xs text-ink-3">
          {t(mode === "ask" ? "session.new.projectRequired" : "session.new.projectOptional")}
          <select
            aria-label={t("session.new.project")}
            className={`${inputCls} mt-1`}
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
          >
            <option value="">{mode === "ask" ? t("session.new.choose") : t("session.new.draft")}</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-ink-3">
            {t("session.new.provider")}
            <select
              aria-label={t("session.new.provider")}
              className={`${inputCls} mt-1`}
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
            >
              <option value="">{t("session.new.default")}</option>
              {providers.map((p) => (
                <option key={p.provider} value={p.provider}>
                  {p.provider}
                  {p.state !== "closed" ? ` (${p.state})` : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs text-ink-3">
            {t("session.new.model")}
            <input
              aria-label={t("session.new.model")}
              className={`${inputCls} mt-1`}
              value={model}
              disabled={!provider}
              onChange={(e) => setModel(e.target.value)}
              placeholder={provider ? t("session.new.modelName") : t("session.new.defaultLower")}
            />
          </label>
        </div>
        {mode === "ask" && (
          <label className="flex items-center gap-2 text-sm text-ink-2">
            <input type="checkbox" checked={askTools} onChange={(e) => setAskTools(e.target.checked)} />
            {t("session.new.askTools")}
          </label>
        )}
        <ErrorNote text={err} />
        <Button tone="primary" disabled={busy || needProject || needModel} onClick={() => void create()}>
          {t("session.new.create")}
        </Button>
      </div>
    </Card>
  );
}
