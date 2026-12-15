import { describe, expect, it } from "vitest";
import {
  initialShellState,
  type ShellAction,
} from "../layout/shellState";
import {
  CommandRegistry,
  builtinCommands,
  type CommandContext,
} from "./registry";

function run(id: string, over: Parameters<typeof initialShellState>[0] = {}) {
  const actions: ShellAction[] = [];
  const ctx: CommandContext = {
    shell: initialShellState(over),
    dispatch: (a) => actions.push(a),
    projects: [],
    locale: "tr",
    setLocale: () => {},
  } as CommandContext;
  const reg = new CommandRegistry();
  reg.register(builtinCommands);
  const cmd = reg.list(ctx).find((c) => c.id === id);
  cmd?.run(ctx);
  return { cmd, actions };
}

describe("yeni kabuk komutları (ADR-010 Aşama 1)", () => {
  it("panel.toggle / agent.toggle başlığı duruma göre değişir ve eylem gönderir", () => {
    const closed = run("panel.toggle", { panelOpen: false });
    const open = run("panel.toggle", { panelOpen: true });
    expect(closed.cmd?.title).not.toBe(open.cmd?.title);
    expect(closed.actions).toEqual([{ type: "togglePanel" }]);
    expect(run("agent.toggle").actions).toEqual([{ type: "toggleAgent" }]);
  });

  it("tab.close yalnız etkin sekme varken listelenir ve etkin sekmeyi kapatır", () => {
    expect(run("tab.close").cmd).toBeUndefined();
    const { cmd, actions } = run("tab.close", { activeTabId: "a" });
    expect(cmd).toBeDefined();
    expect(actions).toEqual([{ type: "closeTab" }]);
  });

  it("activity.* etkinliği değiştirir", () => {
    for (const a of ["explorer", "search", "changes", "runs"] as const)
      expect(run(`activity.${a}`).actions).toEqual([
        { type: "setActivity", activity: a },
      ]);
  });

  it("run.subtab.* alt sekmeyi değiştirir", () => {
    for (const t of ["graph", "changes", "ast", "ledger"] as const)
      expect(run(`run.subtab.${t}`).actions).toEqual([
        { type: "setRunSubTab", tab: t },
      ]);
  });

  it("müfettiş (inspector.*) komutları kalktı; yerine run.subtab.* ve bölge komutları var", () => {
    const ids = new CommandRegistry();
    ids.register(builtinCommands);
    const all = ids.list({ shell: initialShellState(), dispatch: () => {}, projects: [] }).map((c) => c.id);
    expect(all.filter((id) => id.startsWith("inspector"))).toEqual([]);
    expect(all).toEqual(expect.arrayContaining(["run.subtab.changes", "panel.toggle", "agent.toggle", "sidebar.toggle"]));
  });
});
