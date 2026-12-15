// Bağlam önerisi (K-06): etkin editör sekmesinin dosyası/koşusu kesikli çip olarak ÖNERİLİR; yalnız
// kullanıcı tıklayınca mesaja eklenir (otomatik eklenmez; token maliyeti). API'de bağlam alanı yok:
// ek, mesaj metnine `@run:<id>` / `@file:<yol>` / `@spec:<oturum>` olarak yazılır.
import { useT } from "../../i18n";
import { useShell, type EditorTab } from "../../layout/shellState";

export interface ContextSuggestion {
  label: string;
  /** Mesaja eklenecek metin (örn. `@run:r-1`). */
  insert: string;
}

/** Sekmeden öneri üretir; önerilecek bir şey yoksa null (proje/lab/ayarlar sekmeleri bağlam değildir). */
export function suggestionFor(tab: EditorTab | null): { kind: "run" | "file" | "spec"; value: string; insert: string } | null {
  if (!tab) return null;
  if (tab.kind === "run" && tab.ref.runId) return { kind: "run", value: tab.title, insert: `@run:${tab.ref.runId}` };
  if (tab.kind === "file" && tab.ref.path) return { kind: "file", value: tab.ref.path, insert: `@file:${tab.ref.path}` };
  if (tab.kind === "spec" && tab.ref.sessionId) return { kind: "spec", value: tab.title, insert: `@spec:${tab.ref.sessionId}` };
  return null;
}

export function ContextChip({ text, onInsert }: { text: string; onInsert: (insert: string) => void }) {
  const t = useT();
  const { state } = useShell();
  const tab = state.view === "workspace" ? (state.tabs.find((x) => x.id === state.activeTabId) ?? null) : null;
  const s = suggestionFor(tab);
  if (!s || text.includes(s.insert)) return null;
  const label = t(`session.context.${s.kind}` as const, { name: s.value });
  return (
    <button
      type="button"
      data-testid="context-chip"
      title={t("session.context.hint")}
      aria-label={t("session.context.add", { label })}
      onClick={() => onInsert(s.insert)}
      className="block max-w-full truncate rounded border border-dashed border-line px-2 py-0.5 text-left text-xs text-ink-3 hover:border-ink-3 hover:text-ink"
    >
      + {label}
    </button>
  );
}
