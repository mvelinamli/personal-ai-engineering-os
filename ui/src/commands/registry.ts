// Komut kaydı (Faz 8 B1): `Cmd+K` paleti bu kayıttan beslenir. Sonraki paketler `register` ile
// kendi sağlayıcılarını ekler (`useRegisterCommands`). Saf mantık: React yok (bağlam hariç).
import { createContext, useContext, useEffect, useRef } from "react";
import { LOCALE_NAME, t, type Locale } from "../i18n";
import type { ProjectInfo } from "../api/types";
import type {
  ActivityView,
  InspectorTab,
  InspectorTarget,
  RunSubTab,
  ShellAction,
  ShellMode,
  ShellState,
} from "../layout/shellState";

export interface CommandContext {
  shell: ShellState;
  dispatch: (a: ShellAction) => void;
  projects: readonly ProjectInfo[];
  /** Etkin dil ve değiştirici (dil komutları için; kabuk sağlar). */
  locale?: Locale;
  setLocale?: (l: Locale) => void;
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

const norm = (s: string) =>
  s
    .toLocaleLowerCase("tr")
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/ı/g, "i");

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

export function filterCommands(
  commands: readonly Command[],
  query: string,
): Command[] {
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

const folderName = (path: string) =>
  path.split(/[\\/]/).filter(Boolean).pop() ?? path;

const MODE_LABEL: Record<ShellMode, string> = {
  ask: "Ask",
  design: "Design",
  build: "Build",
};

const INSPECTOR_COMMANDS: { tab: InspectorTab; keywords: string[] }[] = [
  { tab: "diff", keywords: ["diff", "denetim", "audit", "değişiklik"] },
  { tab: "dag", keywords: ["dag", "görev", "graf"] },
  { tab: "ledger", keywords: ["karar", "defter", "ledger"] },
  { tab: "ast", keywords: ["ast", "bağlam", "dilim", "slice"] },
];

const ACTIVITY_COMMANDS: readonly Exclude<ActivityView, "lab" | "settings">[] =
  ["explorer", "search", "changes", "runs"];

const RUN_SUBTAB_COMMANDS: { tab: RunSubTab; keywords: string[] }[] = [
  { tab: "graph", keywords: ["graph", "dag", "task"] },
  { tab: "changes", keywords: ["changes", "diff", "audit"] },
  { tab: "ast", keywords: ["ast", "slice", "context"] },
  { tab: "ledger", keywords: ["ledger", "decision"] },
];

function inspectorTargetFor(
  tab: InspectorTab,
  s: ShellState,
): InspectorTarget | null {
  if (tab === "ledger") {
    const id =
      s.view === "session" && s.mode !== "build"
        ? s.selectedSession[s.mode]
        : null;
    return id ? { kind: "session", sessionId: id } : null;
  }
  return s.activeRunId ? { kind: "run", runId: s.activeRunId } : null;
}

/** Yerleşik komutlar (B1; C1'de müfettiş sekme komutları eklendi). */
export const builtinCommands: CommandProvider = ({ shell, projects }) => [
  ...projects.map<Command>((p) => ({
    id: `project.switch.${p.id}`,
    title: t("shell.cmd.switchProject", { name: p.name }),
    group: t("shell.cmd.group.project"),
    keywords: ["proje", "project", folderName(p.path)],
    run: ({ dispatch }) => {
      dispatch({ type: "setProject", projectId: p.id });
      dispatch({ type: "setView", view: "workspace" });
    },
  })),
  ...projects.map<Command>((p) => ({
    id: `project.delete.${p.id}`,
    title: t("shell.cmd.deleteProject", { name: p.name }),
    group: t("shell.cmd.group.project"),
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
    title: t("shell.cmd.newDraft"),
    group: t("shell.cmd.group.session"),
    keywords: ["design", "taslak", "draft", "fikir"],
    run: ({ dispatch }) =>
      dispatch({ type: "openSession", mode: "design", id: null }),
  },
  {
    id: "session.new.ask",
    title: t("shell.cmd.newAsk"),
    group: t("shell.cmd.group.session"),
    keywords: ["ask", "soru", "oturum", "yeni", "session"],
    run: ({ dispatch }) =>
      dispatch({ type: "openSession", mode: "ask", id: null }),
  },
  ...(Object.keys(MODE_LABEL) as ShellMode[]).map<Command>((m) => ({
    id: `mode.${m}`,
    title: t("shell.cmd.switchMode", { mode: MODE_LABEL[m] }),
    group: t("shell.cmd.group.mode"),
    keywords: ["mod", "mode"],
    run: ({ dispatch }) => {
      dispatch({ type: "setMode", mode: m });
      dispatch({ type: "setView", view: "workspace" });
    },
  })),
  {
    id: "view.lab",
    title: t("shell.cmd.openLab"),
    group: t("shell.cmd.group.view"),
    keywords: ["lab"],
    run: ({ dispatch }) => dispatch({ type: "setView", view: "lab" }),
  },
  {
    id: "system.doctor",
    title: t("shell.cmd.doctor"),
    group: t("shell.cmd.group.system"),
    keywords: ["doctor", "sağlık", "teşhis", "health", "kontrol"],
    run: ({ dispatch }) => dispatch({ type: "requestDoctor" }),
  },
  {
    id: "project.new",
    title: t("shell.cmd.newProject"),
    group: t("shell.cmd.group.project"),
    keywords: ["proje", "project", "init", "ekle", "yeni", "başlat"],
    run: ({ dispatch }) => dispatch({ type: "setNewProject", open: true }),
  },
  {
    id: "view.settings",
    title: t("shell.cmd.openSettings"),
    group: t("shell.cmd.group.view"),
    keywords: ["ayarlar", "sağlık", "health", "doctor", "settings"],
    run: ({ dispatch }) => dispatch({ type: "setView", view: "settings" }),
  },
  ...INSPECTOR_COMMANDS.map<Command>((c) => ({
    id: `inspector.open.${c.tab}`,
    title: t(`shell.cmd.open.${c.tab}`),
    group: t("shell.cmd.group.inspector"),
    keywords: c.keywords,
    // Hedef etkin bağlamdan türetilir: Diff/DAG/AST aktif koşuyu, Karar Defteri aktif oturumu gösterir.
    run: ({ dispatch }) =>
      dispatch({
        type: "openInspector",
        tab: c.tab,
        target: inspectorTargetFor(c.tab, shell),
      }),
  })),
  {
    id: "sidebar.toggle",
    title: shell.sidebarOpen
      ? t("shell.cmd.sidebarClose")
      : t("shell.cmd.sidebarOpen"),
    group: t("shell.cmd.group.view"),
    keywords: ["sidebar", "kenar", "cmd+b"],
    run: ({ dispatch }) => dispatch({ type: "toggleSidebar" }),
  },
  {
    id: "panel.toggle",
    title: shell.panelOpen
      ? t("shell.cmd.panelClose")
      : t("shell.cmd.panelOpen"),
    group: t("shell.cmd.group.view"),
    keywords: ["panel", "bottom", "events", "problems", "cmd+j"],
    run: ({ dispatch }) => dispatch({ type: "togglePanel" }),
  },
  {
    id: "agent.toggle",
    title: shell.agentOpen
      ? t("shell.cmd.agentClose")
      : t("shell.cmd.agentOpen"),
    group: t("shell.cmd.group.view"),
    keywords: ["agent", "chat", "ajan", "cmd+l"],
    run: ({ dispatch }) => dispatch({ type: "toggleAgent" }),
  },
  // Sekmeyi kapatma: ⌘W kullanılmaz (Tauri'de pencereyi gizler, ADR-010 D9); × düğmesi + bu komut.
  ...(shell.activeTabId !== null
    ? [
        {
          id: "tab.close",
          title: t("shell.cmd.tabClose"),
          group: t("shell.cmd.group.view"),
          keywords: ["tab", "close", "sekme", "kapat"],
          run: ({ dispatch }: CommandContext) => dispatch({ type: "closeTab" }),
        } satisfies Command,
      ]
    : []),
  // Etkinlik görünümleri (Lab/Ayarlar için mevcut `view.lab`/`view.settings` komutları aynı işi yapar).
  ...ACTIVITY_COMMANDS.map<Command>((c) => ({
    id: `activity.${c}`,
    title: t(`shell.cmd.activity.${c}`),
    group: t("shell.cmd.group.view"),
    keywords: ["activity", "sidebar", c],
    run: ({ dispatch }) => dispatch({ type: "setActivity", activity: c }),
  })),
  ...RUN_SUBTAB_COMMANDS.map<Command>((c) => ({
    id: `run.subtab.${c.tab}`,
    title: t(`shell.cmd.subtab.${c.tab}`),
    group: t("shell.cmd.group.run"),
    keywords: c.keywords,
    run: ({ dispatch }) => dispatch({ type: "setRunSubTab", tab: c.tab }),
  })),
  {
    id: "inspector.toggle",
    title: shell.inspectorOpen
      ? t("shell.cmd.inspectorClose")
      : t("shell.cmd.inspectorOpen"),
    group: t("shell.cmd.group.view"),
    keywords: ["inspector", "müfettiş", "çekmece", "diff", "dag", "cmd+i"],
    run: ({ dispatch }) => dispatch({ type: "toggleInspector" }),
  },
  // Dil komutları: her dil kendi adıyla görünür ("Language: English" / "Dil: Türkçe").
  {
    id: "language.en",
    title: `Language: ${LOCALE_NAME.en}`,
    group: t("shell.cmd.group.language"),
    keywords: ["language", "dil", "english", "ingilizce", "locale"],
    run: ({ setLocale }) => setLocale?.("en"),
  },
  {
    id: "language.tr",
    title: `Dil: ${LOCALE_NAME.tr}`,
    group: t("shell.cmd.group.language"),
    keywords: ["language", "dil", "turkish", "türkçe", "turkce", "locale"],
    run: ({ setLocale }) => setLocale?.("tr"),
  },
];

export const CommandRegistryContext = createContext<CommandRegistry | null>(
  null,
);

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
