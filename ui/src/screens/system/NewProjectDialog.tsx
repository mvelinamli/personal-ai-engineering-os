// "Yeni Proje Ekle" (ADR-009 D6/D9): `.aios/project.yaml` yazar ve projeyi kaydeder; hiçbir şey commit etmez.
import { useEffect, useId, useRef, useState } from "react";
import type { ProjectInitResult } from "../../api/types";
import { Button, ErrorNote, inputCls } from "../../components/ui";
import { useApi } from "../../hooks";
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

export function NewProjectDialog({ onClose }: { onClose: () => void }) {
  const api = useApi();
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

  useEffect(() => pathRef.current?.focus(), []);
  useEscapeLayer(true, () => {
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
          Yeni proje ekle
        </h2>
        {result ? (
          <div className="space-y-3" data-testid="init-result">
            <p role="status" className="text-sm text-signal-green">
              «{result.project_name}» projesi hazır{result.registered ? " ve kaydedildi" : ""}.
            </p>
            <p className="text-xs text-ink-3">
              Algılanan dil: {result.detected_language}
              {result.git_initialized ? " · git deposu başlatıldı" : ""}
            </p>
            <FileList title="Yazılan dosyalar" items={result.created_files} />
            <FileList title="Atlanan (zaten vardı)" items={result.skipped_files} />
            <FileList title="Algılanan kapılar" items={result.detected_gates} />
            <FileList title="Notlar" items={result.hints} />
            <p className="text-xs text-ink-3">Hiçbir şey commit edilmedi; dosyaları inceleyip siz commit edersiniz.</p>
            <div className="flex justify-end">
              <Button tone="primary" onClick={onClose}>
                Kapat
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
              <span>Proje klasörü (mutlak yol)</span>
              <input
                ref={pathRef}
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder="/Users/siz/Developer/proje"
                className={inputCls}
                spellCheck={false}
              />
              <span className="block text-xs text-ink-3">Proje adı klasör adından türetilir.</span>
            </label>
            <label className="flex items-start gap-2 text-sm text-ink">
              <input type="checkbox" checked={initGit} onChange={(e) => setInitGit(e.target.checked)} className="mt-1" />
              <span>
                Git deposu yoksa başlat
                <span className="block text-xs text-ink-3">Yalnız <code className="font-mono">git init</code>; commit atılmaz.</span>
              </span>
            </label>
            <label className="flex items-start gap-2 text-sm text-ink">
              <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} className="mt-1" />
              <span>
                Var olan proje dosyasının üzerine yaz
                <span className="block text-xs text-ink-3">Kapalıyken var olan dosyalara dokunulmaz.</span>
              </span>
            </label>
            <p className="text-xs text-ink-3">
              Yalnız <code className="font-mono">.aios/project.yaml</code> gibi proje dosyaları yazılır. Hiçbir şey commit edilmez.
            </p>
            <ErrorNote text={error} />
            <div className="flex justify-end gap-2">
              <Button onClick={onClose} disabled={busy}>
                Vazgeç
              </Button>
              <Button tone="primary" onClick={() => void submit()} disabled={busy || !path.trim()}>
                {busy ? "Ekleniyor…" : "Projeyi ekle"}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

