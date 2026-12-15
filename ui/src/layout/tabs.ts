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

export function runTab(
  projectId: string,
  runId: string,
  title?: string,
): EditorTab {
  const t = (title ?? "").trim();
  return {
    id: `run:${runId}`,
    kind: "run",
    title: t
      ? t.length > RUN_TITLE_MAX
        ? `${t.slice(0, RUN_TITLE_MAX - 1)}…`
        : t
      : runId,
    ref: { projectId, runId },
  };
}
