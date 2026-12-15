import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { builtinCommands, CommandRegistry, filterCommands, fuzzyScore, type Command } from "../commands/registry";
import { CommandPalette } from "./CommandPalette";

const cmds = (run = vi.fn()): Command[] => [
  { id: "a", title: "AI Lab'a geç", group: "Görünüm", run },
  { id: "b", title: "Ayarlar / Sistem Sağlığı'na geç", group: "Görünüm", keywords: ["doctor"], run },
  { id: "c", title: "Yeni fikir taslağı", group: "Oturum", run },
];

function setup(onRun = vi.fn(), onClose = vi.fn()) {
  render(<CommandPalette open commands={cmds()} onClose={onClose} onRun={onRun} />);
  return { onRun, onClose, input: screen.getByRole("combobox", { name: "Komut ara" }) };
}

describe("CommandPalette", () => {
  it("kapalıyken hiçbir şey çizmez; açıkken modal diyalog + listbox sunar, girişe odaklanır", () => {
    const { rerender } = render(<CommandPalette open={false} commands={cmds()} onClose={vi.fn()} onRun={vi.fn()} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    rerender(<CommandPalette open commands={cmds()} onClose={vi.fn()} onRun={vi.fn()} />);
    const dlg = screen.getByRole("dialog");
    expect(dlg).toHaveAttribute("aria-modal", "true");
    expect(within(dlg).getByRole("listbox")).toBeInTheDocument();
    expect(within(dlg).getAllByRole("option")).toHaveLength(3);
    expect(screen.getByRole("combobox")).toHaveFocus();
  });

  it("sonuçlar grup başlıkları altında toplanır ve ok gezintisi düzleştirilmiş sırayı izler", () => {
    const run = vi.fn();
    const list: Command[] = [
      { id: "x1", title: "Birinci", group: "Oturum", run },
      { id: "x2", title: "İkinci", group: "Görünüm", run },
      { id: "x3", title: "Üçüncü", group: "Oturum", run },
    ];
    render(<CommandPalette open commands={list} onClose={vi.fn()} onRun={vi.fn()} />);
    const lb = screen.getByRole("listbox");
    expect(within(lb).getAllByRole("presentation").map((h) => h.textContent)).toEqual(["Oturum", "Görünüm"]);
    expect(within(lb).getAllByRole("option").map((o) => o.textContent)).toEqual(["Birinci", "Üçüncü", "İkinci"]);
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" });
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" });
    expect(within(lb).getAllByRole("option")[2]).toHaveAttribute("aria-selected", "true");
  });

  it("Esc kapatır", () => {
    const { input, onClose } = setup();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });

  it("bulanık/alt dizi arama süzer; eşleşme yoksa mesaj gösterir", () => {
    const { input } = setup();
    fireEvent.change(input, { target: { value: "doc" } }); // keyword: doctor (düz alt dizi)
    expect(screen.getAllByRole("option")).toHaveLength(1);
    fireEvent.change(input, { target: { value: "ftsl" } }); // f-t-s-l alt dizi: "Yeni fikir taslağı"
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([expect.stringContaining("Yeni fikir")]);
    fireEvent.change(input, { target: { value: "zzzq" } });
    expect(screen.queryAllByRole("option")).toHaveLength(0);
    expect(screen.getByText("Eşleşen komut yok.")).toBeInTheDocument();
  });

  it("ok tuşlarıyla gezinir (döngüsel) ve Enter seçili komutu çalıştırır", () => {
    const { input, onRun } = setup();
    expect(screen.getAllByRole("option")[0]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(input, { key: "ArrowUp" });
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(screen.getAllByRole("option")[2]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onRun).toHaveBeenCalledWith(expect.objectContaining({ id: "c" }));
  });

  it("seçeneğe mousedown odağı girişten çalmaz; Tab girişte tutar; kapanınca odak tetikleyiciye döner", () => {
    const { rerender } = render(
      <>
        <button>tetik</button>
        <CommandPalette open={false} commands={cmds()} onClose={vi.fn()} onRun={vi.fn()} />
      </>,
    );
    const trigger = screen.getByRole("button", { name: "tetik" });
    trigger.focus();
    rerender(
      <>
        <button>tetik</button>
        <CommandPalette open commands={cmds()} onClose={vi.fn()} onRun={vi.fn()} />
      </>,
    );
    const input = screen.getByRole("combobox");
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute("aria-autocomplete", "list");
    expect(input).toHaveAttribute("aria-haspopup", "listbox");
    expect(fireEvent.mouseDown(screen.getAllByRole("option")[0]!)).toBe(false); // preventDefault
    fireEvent.keyDown(input, { key: "Tab" });
    expect(document.activeElement).toBe(input);
    rerender(
      <>
        <button>tetik</button>
        <CommandPalette open={false} commands={cmds()} onClose={vi.fn()} onRun={vi.fn()} />
      </>,
    );
    expect(trigger).toHaveFocus();
  });

  it("Esc odak diyalog dışındayken de kapatır", () => {
    const { onClose } = setup();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("tıklama komutu çalıştırır; Tab odak diyalogdan çıkmaz", () => {
    const { input, onRun } = setup();
    expect(fireEvent.keyDown(input, { key: "Tab" })).toBe(false); // preventDefault edildi
    fireEvent.click(screen.getAllByRole("option")[1]!);
    expect(onRun).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }));
  });
});

describe("komut kaydı", () => {
  it("fuzzyScore: alt dizi ve harf sırası; Türkçe harf katlama", () => {
    expect(fuzzyScore("lab", "AI Lab'a geç")).toBeGreaterThanOrEqual(0);
    expect(fuzzyScore("xyz", "AI Lab")).toBe(-1);
    expect(fuzzyScore("sagli", "Sistem Sağlığı")).toBeGreaterThanOrEqual(0);
    expect(fuzzyScore("ALB", "AI Lab")).toBeGreaterThanOrEqual(0);
  });

  it("bulanık eşleşme yalnız başlıkta; anahtar sözcük/grup düz alt dizi; proje komutu tam yolu sızdırmaz", () => {
    expect(fuzzyScore("dctr", "doctor")).toBeGreaterThanOrEqual(0);
    expect(fuzzyScore("dctr", "doctor", false)).toBe(-1);
    const cs: Command[] = [{ id: "k", title: "Başka", keywords: ["doctor"], group: "Görünüm", run: vi.fn() }];
    expect(filterCommands(cs, "dctr")).toHaveLength(0);
    expect(filterCommands(cs, "doc")).toHaveLength(1);
    expect(filterCommands(cs, "bsk")).toHaveLength(1); // başlıkta bulanık
    const reg = new CommandRegistry();
    reg.register(builtinCommands);
    const ctx = {
      shell: { sidebarOpen: true } as never,
      dispatch: vi.fn(),
      projects: [{ id: "p1", name: "demo", path: "/Users/x/gizli/demo", added_at: "x" }],
    };
    const all = reg.list(ctx);
    expect(filterCommands(all, "gizli")).toHaveLength(0);
    expect(filterCommands(all, "demo").map((c) => c.id)).toContain("project.switch.p1");
  });

  it("yerleşik komutlar: Denetim ekranı ve müfettiş komutları yok; koşu alt sekme komutları alt sekmeyi açar", () => {
    const reg = new CommandRegistry();
    reg.register(builtinCommands);
    const dispatch = vi.fn();
    const ctx = { shell: { sidebarOpen: true } as never, dispatch, projects: [] };
    const all = reg.list(ctx);
    expect(all.map((c) => c.id)).not.toContain("view.audit");
    expect(all.filter((c) => c.id.startsWith("inspector."))).toEqual([]);
    const subs = all.filter((c) => c.id.startsWith("run.subtab."));
    expect(subs.map((c) => c.id)).toEqual(["run.subtab.graph", "run.subtab.changes", "run.subtab.ast", "run.subtab.ledger"]);
    subs[1]!.run(ctx);
    expect(dispatch).toHaveBeenCalledWith({ type: "setRunSubTab", tab: "changes" });
  });

  it("Projeyi sil: her proje için komut; çalıştırınca projeye geçer ve silme isteği açar", () => {
    const reg = new CommandRegistry();
    reg.register(builtinCommands);
    const dispatch = vi.fn();
    const projects = [{ id: "P", name: "demo", path: "/a/demo", added_at: "x" }, { id: "Q", name: "diger", path: "/a/diger", added_at: "x" }];
    const ctx = { shell: { sidebarOpen: true } as never, dispatch, projects };
    const del = reg.list(ctx).filter((c) => c.id.startsWith("project.delete."));
    expect(del.map((c) => c.title)).toEqual(["Projeyi sil: demo", "Projeyi sil: diger"]);
    del[1]!.run(ctx);
    expect(dispatch).toHaveBeenCalledWith({ type: "setProject", projectId: "Q" });
    expect(dispatch).toHaveBeenCalledWith({ type: "requestDeleteProject", projectId: "Q" });
  });

  it("register/list: sağlayıcılar birleşir, aynı id tekrarlanmaz, unregister kaldırır", () => {
    const reg = new CommandRegistry();
    const ctx = { shell: {} as never, dispatch: vi.fn(), projects: [] };
    const off = reg.register(() => [{ id: "x", title: "X", run: vi.fn() }]);
    reg.register(() => [{ id: "x", title: "X2", run: vi.fn() }, { id: "y", title: "Y", run: vi.fn() }]);
    expect(reg.list(ctx).map((c) => c.id)).toEqual(["x", "y"]);
    off();
    expect(reg.list(ctx).map((c) => c.title)).toEqual(["X2", "Y"]);
    expect(filterCommands(reg.list(ctx), "y")).toHaveLength(1);
  });
});
