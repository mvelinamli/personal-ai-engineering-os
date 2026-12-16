import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { ApiContext } from "../../hooks";
import { ConnectionsPanel } from "./ConnectionsPanel";

const restart = vi.fn(async () => undefined);
vi.mock("../../desktop/bridge", () => ({ isTauri: () => true, restartDaemon: () => restart() }));

function res(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

describe("ConnectionsPanel (masaüstü)", () => {
  it("yeniden başlatma gerekiyorsa köprüdeki restart_daemon düğmesi gösterilir", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.includes("/providers/detect")) return res({ clis: [], local_servers: [] });
      return res({ providers: [], overlay_errors: [], restart_pending: true });
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(
      <ApiContext.Provider value={client}>
        <ConnectionsPanel />
      </ApiContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Şimdi yeniden başlat" }));
    await waitFor(() => expect(restart).toHaveBeenCalledTimes(1));
  });
});
