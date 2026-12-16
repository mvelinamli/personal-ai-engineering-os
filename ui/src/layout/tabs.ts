// Sekme üreticileri: projeye bağlı her sekme `ref.projectId` taşır (`setProject` aksi halde kapatır).
import type { EditorTab } from "./shellState";

export function projectTab(p: { id: string; name: string }): EditorTab {
  return {
    id: `project:${p.id}`,
    kind: "project",
    title: p.name,
    ref: { projectId: p.id },
  };
}

const RUN_TITLE_MAX = 28;

/** Koşu sekme başlığı: istek metni (kırpılmış); yoksa koşu kimliği. */
export function runTabTitle(runId: string, title?: string): string {
  const t = (title ?? "").trim();
  return t ? (t.length > RUN_TITLE_MAX ? `${t.slice(0, RUN_TITLE_MAX - 1)}…` : t) : runId;
}

export function runTab(
  projectId: string,
  runId: string,
  title?: string,
): EditorTab {
  return {
    id: `run:${runId}`,
    kind: "run",
    title: runTabTitle(runId, title),
    ref: { projectId, runId },
  };
}

/** Birleştirme onayı sekmesi (orta alan); koşu sekmesi gibi `ref.projectId` taşır. */
export function mergeTab(projectId: string, runId: string, title: string): EditorTab {
  return { id: `merge:${runId}`, kind: "merge", title, ref: { projectId, runId } };
}

/** Dosya sekmesi (salt okunur görüntüleyici); kimlik proje + yol. `line` varsa o satıra kaydırılır. */
export function fileTab(
  projectId: string,
  path: string,
  opts: { preview?: boolean; line?: number } = {},
): EditorTab {
  return {
    id: `file:${projectId}:${path}`,
    kind: "file",
    title: fileBaseName(path),
    ref: { projectId, path, ...(opts.line ? { line: String(opts.line) } : {}) },
    preview: opts.preview === true,
  };
}

export function fileBaseName(path: string): string {
  return path.split("/").filter(Boolean).pop() ?? path;
}
