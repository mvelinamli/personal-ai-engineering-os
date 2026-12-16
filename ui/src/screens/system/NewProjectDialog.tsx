// "Yeni Proje Ekle" (ADR-009 D6/D9): `.aios/project.yaml` yazar ve projeyi kaydeder; hiçbir şey commit etmez.
import { useEffect, useId, useRef, useState } from "react";
import type { ProjectInitResult } from "../../api/types";
import { FolderPicker, type PickedFolder } from "../../components/FolderPicker";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { useApi } from "../../hooks";
import { useT } from "../../i18n";
import { useProjects } from "../../layout/projects";
import { useShell } from "../../layout/shellState";
import { useEscapeLayer } from "../../lib/escapeStack";
import { initErrorText } from "./systemText";

function FileList({ title, items }: { title: string; items: readonly string[] | undefined }) {
  if (!items || items.length === 0) return null;
  return (
    <div>
      <p className="text-xs text-ink-3">{title}</p>
      <ul className="mt-1 space-y-0.5">
        {items.map((f) => (
          <li key={f} className="break-all font-mono text-xs text-ink-2">
            {f}
          </li>
        ))}
      </ul>
    </div>
  );
}

const normPath = (x: string) => {
  const t = x.replace(/\/+$/, "");
  return t.startsWith("/private/") ? t.slice("/private".length) : t;
};

/** Yeni projeyi yoldan (sondaki / ve macOS /private öneki yok sayılır), yoksa tek eşleşen addan bulur. */
function findNewProject<T extends { id: string; name: string; path: string }>(list: T[], path: string, name: string): T | undefined {
  const want = normPath(path);
  const byPath = list.find((x) => normPath(x.path) === want);
  if (byPath) return byPath;
  const byName = list.filter((x) => x.name === name);
  return byName.length === 1 ? byName[0] : undefined;
}

/** Yoldan klasör adı (proje adı bundan türetilir); sondaki / yok sayılır. */
const baseName = (x: string) => x.replace(/\/+$/, "").split("/").pop() ?? "";

export function NewProjectDialog({ onClose }: { onClose: () => void }) {
  const api = useApi();
  const t = useT();
  const { dispatch } = useShell();
  const titleId = useId();
  const pathRef = useRef<HTMLInputElement>(null);
  const [path, setPath] = useState("");
  const [initGit, setInitGit] = useState(false);
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ProjectInitResult | null>(null);
  const lock = useRef(false);
  const [browsing, setBrowsing] = useState(false);
  const [picked, setPicked] = useState<PickedFolder | null>(null);
  const known = useProjects();

  useEffect(() => pathRef.current?.focus(), []);
  useEscapeLayer(!browsing, () => {
    if (!lock.current) onClose();
  });

  async function submit() {
    const p = path.trim();
    if (!p || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(null);
    try {
      const r = await api.initProject({ project_path: p, init_git_if_missing: initGit, overwrite });
      setResult(r);
      // Sonuç yanıtı proje kimliğini taşımaz: listeyi yenileyip yoldan/addan bulur ve seçeriz.
      dispatch({ type: "refreshSidebar" });
      try {
        const list = await api.listProjects();
        const hit = findNewProject(list, p, r.project_name);
        if (hit) {
          dispatch({ type: "setProject", projectId: hit.id });
          dispatch({ type: "setMode", mode: "build" });
          dispatch({ type: "setView", view: "workspace" });
        }
      } catch {
        /* liste yenilenemedi: kenar çubuğu zaten yenileniyor; seçim kullanıcıya kalır */
      }
    } catch (e) {
      setError(initErrorText(e));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="max-h-[90vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-lg border border-line bg-elevated p-4 shadow-xl"
      >
        <h2 id={titleId} className="text-base font-semibold text-ink">
          {t("system.newProject.title")}
        </h2>
        {result ? (
          <div className="space-y-3" data-testid="init-result">
            <p role="status" className="text-sm text-signal-green">
              {result.registered ? t("system.newProject.readyRegistered", { name: result.project_name }) : t("system.newProject.ready", { name: result.project_name })}
            </p>
            <p className="text-xs text-ink-3">
              {t("system.newProject.language", { lang: result.detected_language })}
              {result.git_initialized ? t("system.newProject.gitInitialized") : ""}
            </p>
            <FileList title={t("system.newProject.created")} items={result.created_files} />
            <FileList title={t("system.newProject.skipped")} items={result.skipped_files} />
            <FileList title={t("system.newProject.gates")} items={result.detected_gates} />
            <FileList title={t("system.newProject.hints")} items={result.hints} />
            <p className="text-xs text-ink-3">{t("system.newProject.notCommitted")}</p>
            <div className="flex justify-end">
              <Button tone="primary" onClick={onClose}>
                {t("system.newProject.close")}
              </Button>
            </div>
          </div>
        ) : (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              void submit();
            }}
          >
            <label className="block space-y-1 text-sm text-ink">
              <span>{t("system.newProject.pathLabel")}</span>
              <div className="flex gap-2">
                <input
                  ref={pathRef}
                  value={path}
                  onChange={(e) => {
                    setPath(e.target.value);
                    setPicked(null);
                  }}
                  placeholder={t("system.newProject.pathPlaceholder")}
                  className={inputCls}
                  spellCheck={false}
                />
                <Button onClick={() => setBrowsing(true)} disabled={busy}>
                  {t("folderPicker.browse")}
                </Button>
              </div>
              <span className="block text-xs text-ink-3">{t("system.newProject.nameHelp")}</span>
            </label>
            {picked && picked.path === path && (
              <p role="status" data-testid="picked-info" className="text-xs text-ink-2">
                {picked.isGitRepo ? t("folderPicker.pickedGit") : t("folderPicker.pickedNotGit")}
                {picked.isRegistered ? ` ${t("folderPicker.pickedKnown")}` : ""}
              </p>
            )}
            <label className="flex items-start gap-2 text-sm text-ink">
              <input type="checkbox" checked={initGit} onChange={(e) => setInitGit(e.target.checked)} className="mt-1" />
              <span>
                {t("system.newProject.initGit")}
                <span className="block text-xs text-ink-3">{t("system.newProject.initGitHelp")}</span>
              </span>
            </label>
            <label className="flex items-start gap-2 text-sm text-ink">
              <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} className="mt-1" />
              <span>
                {t("system.newProject.overwrite")}
                <span className="block text-xs text-ink-3">{t("system.newProject.overwriteHelp")}</span>
              </span>
            </label>
            {path.trim() !== "" && (
              <section
                aria-label={t("system.newProject.preview")}
                data-testid="init-preview"
                className="space-y-1 rounded border border-line bg-canvas p-3 text-xs text-ink-2"
              >
                <h3 className="font-medium text-ink">{t("system.newProject.preview")}</h3>
                {baseName(path.trim()) !== "" && (
                  <p>{t("system.newProject.previewName", { name: baseName(path.trim()) })}</p>
                )}
                <p>{overwrite ? t("system.newProject.previewWriteOver") : t("system.newProject.previewWrite")}</p>
                {initGit && <p>{t("system.newProject.previewGit")}</p>}
                <p>{t("system.newProject.previewGates")}</p>
                {known.projects.some((x) => normPath(x.path) === normPath(path.trim())) && (
                  <p role="status" className="text-signal-amber">
                    {t("system.newProject.previewKnown")}
                  </p>
                )}
                <p className="text-ink-3">{t("system.newProject.writesNote")}</p>
              </section>
            )}
            {path.trim() === "" && <p className="text-xs text-ink-3">{t("system.newProject.writesNote")}</p>}
            <ErrorNote text={error} />
            <div className="flex justify-end gap-2">
              <Button onClick={onClose} disabled={busy}>
                {t("system.newProject.cancel")}
              </Button>
              <Button tone="primary" onClick={() => void submit()} disabled={busy || !path.trim()}>
                {busy ? t("system.newProject.adding") : t("system.newProject.add")}
              </Button>
            </div>
          </form>
        )}
      </div>
      {browsing && (
        <FolderPicker
          initialPath={path.trim()}
          onCancel={() => setBrowsing(false)}
          onSelect={(f) => {
            setPath(f.path);
            setPicked(f);
            setBrowsing(false);
          }}
        />
      )}
    </div>
  );
}

