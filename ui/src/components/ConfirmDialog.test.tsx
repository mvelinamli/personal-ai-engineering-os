import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";

function renderDialog(props: Partial<React.ComponentProps<typeof ConfirmDialog>> = {}) {
  const onConfirm = props.onConfirm ?? vi.fn();
  const onCancel = props.onCancel ?? vi.fn();
  const ui = (p: Partial<React.ComponentProps<typeof ConfirmDialog>>) => (
    <ConfirmDialog title="Başlık" confirmLabel="Onayla" onConfirm={onConfirm} onCancel={onCancel} {...props} {...p}>
      <p>içerik</p>
    </ConfirmDialog>
  );
  const r = render(ui({}));
  return { ...r, onConfirm, onCancel, rerenderWith: (p: Partial<React.ComponentProps<typeof ConfirmDialog>>) => r.rerender(ui(p)) };
}

describe("ConfirmDialog", () => {
  it("çift tıklamada onConfirm bir kez çağrılır; promise bitince kilit açılır", async () => {
    let resolve: () => void = () => {};
    const onConfirm = vi.fn(() => new Promise<void>((r) => (resolve = r)));
    renderDialog({ onConfirm });
    const btn = screen.getByRole("button", { name: "Onayla" });
    fireEvent.click(btn);
    fireEvent.click(btn); // busy prop'u hiç değişmese de ikinci tıklama yutulur
    expect(onConfirm).toHaveBeenCalledTimes(1);
    resolve();
    await waitFor(() => {
      fireEvent.click(btn);
      expect(onConfirm).toHaveBeenCalledTimes(2);
    });
  });

  it("reddedilen promise sonrası da kilit açılır", async () => {
    const onConfirm = vi.fn(() => Promise.reject(new Error("x")));
    renderDialog({ onConfirm });
    const btn = screen.getByRole("button", { name: "Onayla" });
    fireEvent.click(btn);
    await waitFor(() => {
      fireEvent.click(btn);
      expect(onConfirm.mock.calls.length).toBeGreaterThan(1);
    });
  });

  it("busy iken Escape kapatmaz; busy değilken kapatır ve yukarı yayılmaz", () => {
    const outer = vi.fn();
    const sibling = vi.fn();
    window.addEventListener("keydown", outer);
    const { onCancel, rerenderWith } = renderDialog({ busy: true });
    document.addEventListener("keydown", sibling); // iletişim kutusundan SONRA, aynı düğümde
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onCancel).not.toHaveBeenCalled();
    rerenderWith({ busy: false });
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
    expect(sibling).not.toHaveBeenCalled();
    window.removeEventListener("keydown", outer);
    document.removeEventListener("keydown", sibling);
  });

  it("işlem bitince (hatadan sonra) odak Vazgeç'e döner", () => {
    const { rerenderWith } = renderDialog({ busy: false });
    // Kullanıcı Onayla'ya basmıştı: odak orada; işlem sürerken düğme devre dışıdır.
    screen.getByRole("button", { name: "Onayla" }).focus();
    rerenderWith({ busy: true });
    expect(screen.getByRole("button", { name: "Vazgeç" })).toBeDisabled();
    rerenderWith({ busy: false, error: "hata" });
    expect(screen.getByRole("button", { name: "Vazgeç" })).toHaveFocus();
  });
});
