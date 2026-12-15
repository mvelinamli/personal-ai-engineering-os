// Karar Defteri / spec sekme üreticileri (`kind: "spec"`; `ref.view` ayırır). Projeye bağlı oturumda
// `ref.projectId` taşır (proje değişince kapanabilsin); taslakta (proje yok) taşımaz.
import { t } from "../../i18n";
import type { EditorTab } from "../../layout/shellState";

const TITLE_MAX = 24;

function docTab(view: "ledger" | "spec", s: { session_id: string; title: string; project_id?: string | null; promoted_project_id?: string | null }): EditorTab {
  const name = (s.title || t("session.untitled")).trim();
  const short = name.length > TITLE_MAX ? `${name.slice(0, TITLE_MAX - 1)}…` : name;
  const projectId = s.project_id ?? s.promoted_project_id ?? null;
  return {
    id: `${view}:${s.session_id}`,
    kind: "spec",
    title: t(view === "ledger" ? "session.tab.ledger" : "session.tab.spec", { title: short }),
    ref: { sessionId: s.session_id, view, ...(projectId ? { projectId } : {}) },
    preview: true,
  };
}

export const ledgerTab = (s: Parameters<typeof docTab>[1]) => docTab("ledger", s);
export const specTab = (s: Parameters<typeof docTab>[1]) => docTab("spec", s);
