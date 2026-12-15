// Komut kaydı (Faz 8 B1): `Cmd+K` paleti bu kayıttan beslenir. Sonraki paketler `register` ile
// kendi sağlayıcılarını ekler (`useRegisterCommands`). Saf mantık: React yok (bağlam hariç).
import { createContext, useContext, useEffect, useRef } from "react";
import type { ProjectInfo } from "../api/types";
import type { InspectorTab, InspectorTarget, ShellAction, ShellMode, ShellState } from "../layout/shellState";

export interface CommandContext {
  shell: ShellState;
  dispatch: (a: ShellAction) => void;
  projects: readonly ProjectInfo[];
}

export interface Command {
  id: string;
  title: string;
  /** Palette küçük gri grup etiketi (ör. "Proje", "Görünüm"). */
  group?: string;
  /** Aramada ek eşleşme sözcükleri. */
  keywords?: readonly string[];
  run: (ctx: CommandContext) => void;
}

/** Palet açıldığında/yeniden çizildiğinde çağrılır; bağlama göre dinamik komut üretebilir. */
export type CommandProvider = (ctx: CommandContext) => Command[];

export class CommandRegistry {
  private providers = new Set<CommandProvider>();

  /** Sağlayıcı ekler; dönen işlev kaydı kaldırır. */
  register(provider: CommandProvider): () => void {
    this.providers.add(provider);
    return () => {
      this.providers.delete(provider);
    };
  }

  list(ctx: CommandContext): Command[] {
    const seen = new Set<string>();
    const out: Command[] = [];
    for (const p of this.providers)
      for (const c of p(ctx))
        if (!seen.has(c.id)) {
          seen.add(c.id);
          out.push(c);
        }
    return out;
  }
}

const norm = (s: string) => s.toLocaleLowerCase("tr").normalize("NFD").replace(/\p{M}/gu, "").replace(/ı/g, "i");

/** Bulanık alt dizi puanı: -1 eşleşme yok; küçük = iyi. Ardışık/başta eşleşme öne çıkar. */
export function fuzzyScore(query: string, text: string, fuzzy = true): number {
  const q = norm(query).replace(/\s+/g, "");
  if (!q) return 0;
  const t = norm(text);
  const sub = t.indexOf(q);
  if (sub >= 0) return sub; // düz alt dizi en iyi
  if (!fuzzy) return -1;
  let ti = 0;
  let score = 1000;
  let last = -1;
  for (const ch of q) {
    const at = t.indexOf(ch, ti);
    if (at < 0) return -1;
    score += last >= 0 ? at - last - 1 : at;
    last = at;
    ti = at + 1;
  }
  return score;
}

export function filterCommands(commands: readonly Command[], query: string): Command[] {
  if (!query.trim()) return [...commands];
  const scored: { c: Command; s: number; i: number }[] = [];
  commands.forEach((c, i) => {
    // Bulanık harf-sırası eşleşmesi yalnız başlıkta; anahtar sözcük/grup için düz (katlanmış) alt dizi.
    let best = fuzzyScore(query, c.title);
    for (const h of [...(c.keywords ?? []), c.group ?? ""]) {
      const s = fuzzyScore(query, h, false);
      if (s >= 0 && (best < 0 || s < best)) best = s;
    }
    if (best >= 0) scored.push({ c, s: best, i });
  });
  return scored.sort((a, b) => a.s - b.s || a.i - b.i).map((x) => x.c);
}

const folderName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;

const MODE_LABEL: Record<ShellMode, string> = { ask: "Ask", design: "Design", build: "Build" };

const INSPECTOR_COMMANDS: { tab: InspectorTab; title: string; keywords: string[] }[] = [
  { tab: "diff", title: "Diff'i aç", keywords: ["diff", "denetim", "audit", "değişiklik"] },
  { tab: "dag", title: "DAG'ı aç", keywords: ["dag", "görev", "graf"] },
  { tab: "ledger", title: "Karar Defteri'ni aç", keywords: ["karar", "defter", "ledger"] },
  { tab: "ast", title: "AST Dilimi'ni aç", keywords: ["ast", "bağlam", "dilim", "slice"] },
];

function inspectorTargetFor(tab: InspectorTab, s: ShellState): InspectorTarget | null {
  if (tab === "ledger") {
    const id = s.view === "session" && s.mode !== "build" ? s.selectedSession[s.mode] : null;
    return id ? { kind: "session", sessionId: id } : null;
  }
  return s.activeRunId ? { kind: "run", runId: s.activeRunId } : null;
}

/** Yerleşik komutlar (B1; C1'de müfettiş sekme komutları eklendi). */
export const builtinCommands: CommandProvider = ({ shell, projects }) => [
  ...projects.map<Command>((p) => ({
    id: `project.switch.${p.id}`,
    title: `Proje değiştir: ${p.name}`,
    group: "Proje",
    keywords: ["proje", "project", folderName(p.path)],
    run: ({ dispatch }) => {
      dispatch({ type: "setProject", projectId: p.id });
      dispatch({ type: "setView", view: "workspace" });
    },
  })),
  ...projects.map<Command>((p) => ({
    id: `project.delete.${p.id}`,
    title: `Projeyi sil: ${p.name}`,
    group: "Proje",
    keywords: ["kaydı", "kaldır", "delete", "sil", folderName(p.path)],
    run: ({ dispatch }) => {
      dispatch({ type: "setProject", projectId: p.id });
      dispatch({ type: "setView", view: "workspace" });
      dispatch({ type: "setMode", mode: "build" });
      dispatch({ type: "requestDeleteProject", projectId: p.id });
    },
  })),
  {
    id: "draft.new",
    title: "Yeni fikir taslağı",
    group: "Oturum",
    keywords: ["design", "taslak", "draft", "fikir"],
    run: ({ dispatch }) => dispatch({ type: "openSession", mode: "design", id: null }),
  },
  {
    id: "session.new.ask",
    title: "Yeni Ask oturumu",
    group: "Oturum",
    keywords: ["ask", "soru", "oturum", "yeni", "session"],
    run: ({ dispatch }) => dispatch({ type: "openSession", mode: "ask", id: null }),
  },
  ...(Object.keys(MODE_LABEL) as ShellMode[]).map<Command>((m) => ({
    id: `mode.${m}`,
    title: `Mod değiştir: ${MODE_LABEL[m]}`,
    group: "Mod",
    keywords: ["mod", "mode"],
    run: ({ dispatch }) => {
      dispatch({ type: "setMode", mode: m });
      dispatch({ type: "setView", view: "workspace" });
    },
  })),
  {
    id: "view.lab",
    title: "AI Lab'a geç",
    group: "Görünüm",
    keywords: ["lab"],
    run: ({ dispatch }) => dispatch({ type: "setView", view: "lab" }),
  },
  {
    id: "system.doctor",
    title: "Sistem Sağlığı (Doctor) çalıştır",
    group: "Sistem",
    keywords: ["doctor", "sağlık", "teşhis", "health", "kontrol"],
    run: ({ dispatch }) => dispatch({ type: "requestDoctor" }),
  },
  {
    id: "project.new",
    title: "Yeni proje ekle",
    group: "Proje",
    keywords: ["proje", "project", "init", "ekle", "yeni", "başlat"],
    run: ({ dispatch }) => dispatch({ type: "setNewProject", open: true }),
  },
  {
    id: "view.settings",
    title: "Ayarlar / Sistem Sağlığı'na geç",
    group: "Görünüm",
    keywords: ["ayarlar", "sağlık", "health", "doctor", "settings"],
    run: ({ dispatch }) => dispatch({ type: "setView", view: "settings" }),
  },
  ...INSPECTOR_COMMANDS.map<Command>((c) => ({
    id: `inspector.open.${c.tab}`,
    title: c.title,
    group: "Müfettiş",
    keywords: c.keywords,
    // Hedef etkin bağlamdan türetilir: Diff/DAG/AST aktif koşuyu, Karar Defteri aktif oturumu gösterir.
    run: ({ dispatch }) => dispatch({ type: "openInspector", tab: c.tab, target: inspectorTargetFor(c.tab, shell) }),
  })),
  {
    id: "sidebar.toggle",
    title: shell.sidebarOpen ? "Kenar çubuğunu kapat" : "Kenar çubuğunu aç",
    group: "Görünüm",
    keywords: ["sidebar", "kenar", "cmd+b"],
    run: ({ dispatch }) => dispatch({ type: "toggleSidebar" }),
  },
  {
    id: "inspector.toggle",
    title: shell.inspectorOpen ? "Müfettiş çekmecesini kapat" : "Müfettiş çekmecesini aç",
    group: "Görünüm",
    keywords: ["inspector", "müfettiş", "çekmece", "diff", "dag", "cmd+i"],
    run: ({ dispatch }) => dispatch({ type: "toggleInspector" }),
  },
];

export const CommandRegistryContext = createContext<CommandRegistry | null>(null);

export function useCommandRegistry(): CommandRegistry {
  const r = useContext(CommandRegistryContext);
  if (!r) throw new Error("CommandRegistryContext yok");
  return r;
}

/** Bileşen yaşadığı sürece komut sağlayıcısını kaydeder (sağlayıcı her render'da yenilenebilir). */
export function useRegisterCommands(provider: CommandProvider): void {
  const registry = useCommandRegistry();
  const ref = useRef(provider);
  ref.current = provider;
  useEffect(() => registry.register((ctx) => ref.current(ctx)), [registry]);
}
