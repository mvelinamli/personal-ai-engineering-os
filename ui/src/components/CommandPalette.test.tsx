import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CommandRegistry, filterCommands, fuzzyScore, type Command } from "../commands/registry";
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

  it("Esc kapatır", () => {
    const { input, onClose } = setup();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });

  it("bulanık/alt dizi arama süzer; eşleşme yoksa mesaj gösterir", () => {
    const { input } = setup();
    fireEvent.change(input, { target: { value: "dr" } }); // keyword: doctor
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
