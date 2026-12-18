// Masaüstü (Tauri) yerel klasör seçici: git bilgisi alınamazsa "git deposu değil" yanlışlıkla gösterilmemeli.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { App } from "../../App";

const m = vi.hoisted(() => ({ open: vi.fn() }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ open: m.open }));
vi.mock("../../desktop/bridge", async (orig) => ({
  ...(await orig<typeof import("../../desktop/bridge")>()),
  isTauri: () => true,
  // Gerçek Tauri olay köprüsü jsdom'da yok: kabuk dinleyicileri etkisiz.
  onQuitRequested: async () => () => undefined,
  onDaemonStatus: async () => () => undefined,
  daemonStatus: async () => ({ state: "external" }),
}));

function res(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

describe("NewProjectDialog (masaüstü)", () => {
  it("git bilgisi alınamazsa (ev dizini dışı) git satırı gösterilmez ama yol yazılır", async () => {
    m.open.mockResolvedValue("/Volumes/disk/proje");
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("/api/fs/dirs")) return res(400, { code: "path_outside_home", message: "x" });
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "normal" });
      return res(200, []);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yeni proje ekle" }));
    const dlg = await screen.findByRole("dialog", { name: "Yeni proje ekle" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Gözat…" }));
    await waitFor(() => expect(within(dlg).getByRole("textbox")).toHaveValue("/Volumes/disk/proje"));
    expect(within(dlg).queryByTestId("picked-info")).toBeNull();
    expect(screen.queryByTestId("folder-picker")).toBeNull();
  });
});
