import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ESC_PRIORITY, pushEscapeLayer, useEscapeLayer } from "./escapeStack";

function Layer({ name, on, active = true, priority }: { name: string; on: (n: string) => void; active?: boolean; priority?: number }) {
  useEscapeLayer(active, () => on(name), priority);
  return <p>{name}</p>;
}

describe("Esc yığını", () => {
  it("yalnız en üstteki katman kapanır; sonradan açılan üstte, modal çekmecenin üstünde", () => {
    const on = vi.fn();
    const { rerender } = render(<Layer name="cekmece" on={on} priority={ESC_PRIORITY.drawer} />);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(on).toHaveBeenLastCalledWith("cekmece");
    // modal sonradan açıldı → üstte
    rerender(
      <>
        <Layer name="cekmece" on={on} priority={ESC_PRIORITY.drawer} />
        <Layer name="modal" on={on} />
      </>,
    );
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(on).toHaveBeenLastCalledWith("modal");
    expect(on).toHaveBeenCalledTimes(2);
  });

  it("önce açılan modal, sonradan açılan çekmecenin üstünde kalır (öncelik > sıra)", () => {
    const on = vi.fn();
    render(
      <>
        <Layer name="modal" on={on} />
        <Layer name="cekmece" on={on} priority={ESC_PRIORITY.drawer} />
      </>,
    );
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(on).toHaveBeenCalledTimes(1);
    expect(on).toHaveBeenCalledWith("modal");
  });

  it("kapanan katman yığından düşer; pasif katman dinlemez; yığın boşken Esc'e dokunulmaz", () => {
    const on = vi.fn();
    const { rerender } = render(<Layer name="a" on={on} />);
    rerender(<Layer name="a" on={on} active={false} />);
    const notPrevented = fireEvent.keyDown(document.body, { key: "Escape" });
    expect(on).not.toHaveBeenCalled();
    expect(notPrevented).toBe(true); // preventDefault edilmedi
    expect(screen.getByText("a")).toBeInTheDocument();
  });

  it("aynı öncelikte iki katmanda en son açılan kapanır (sıra seq ile belirlenir)", () => {
    const on = vi.fn();
    const { rerender } = render(<Layer name="ilk" on={on} />);
    rerender(
      <>
        <Layer name="ilk" on={on} />
        <Layer name="son" on={on} />
      </>,
    );
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(on).toHaveBeenCalledTimes(1);
    expect(on).toHaveBeenLastCalledWith("son");
    // son kapanınca sıradaki ilk katman kapanır
    rerender(<Layer name="ilk" on={on} />);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(on).toHaveBeenLastCalledWith("ilk");
  });

  it("olay yutulur: diğer dinleyiciler tetiklenmez; IME bileşiminde yok sayılır", () => {
    const outer = vi.fn();
    window.addEventListener("keydown", outer);
    const handler = vi.fn();
    const off = pushEscapeLayer(handler);
    fireEvent.keyDown(document.body, { key: "Escape", isComposing: true });
    expect(handler).not.toHaveBeenCalled();
    outer.mockClear(); // bileşim olayı yutulmaz (IME'ye ait)
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(handler).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
    off();
    window.removeEventListener("keydown", outer);
  });
});
