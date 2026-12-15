import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { ApiContext } from "../hooks";
import { AppShell } from "./AppShell";
import { ShellProvider, SIDEBAR_STORAGE_KEY, useShellState } from "./shellState";

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

const SESSION = {
  session_id: "d1",
  mode: "design",
  title: "Fikir A",
  project_id: null,
  status: "active",
};

function makeClient(health: unknown = { server_time: "2026-12-15T10:00:00Z", providers: [] }) {
  const fetchFn = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects"))
      return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
    if (u.includes("/api/sessions?")) return json([SESSION]);
    if (u.endsWith("/providers/health")) return json(health);
    return json([]);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
}

function Probe() {
  const s = useShellState();
  return (
    <p data-testid="probe">
      {s.view}|{s.mode}|{s.activeProjectId ?? "-"}|{s.inspectorOpen ? "insp" : "noinsp"}
    </p>
  );
}

function setup(client = makeClient()) {
  return render(
    <ApiContext.Provider value={client}>
      <ShellProvider>
        <AppShell topBarAction={<button>Eylem</button>}>
          <Probe />
        </AppShell>
      </ShellProvider>
    </ApiContext.Provider>,
  );
}

describe("AppShell", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it("Cmd+B / Ctrl+B kenar çubuğunu gizler ve gösterir; durum localStorage'da tutulur", async () => {
    setup();
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "b", metaKey: true });
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    await waitFor(() => expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("0"));
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("1");
  });

  it("kayıtlı tercih kapalıysa kenar çubuğu kapalı açılır", () => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, "0");
    setup();
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
  });

  it("projeler ve taslaklar listelenir; görünüm geçişi ve proje seçimi shell state'i günceller", async () => {
    setup();
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    expect(await within(nav).findByRole("button", { name: "demo" })).toBeInTheDocument();
    expect(await within(nav).findByRole("button", { name: "Fikir A" })).toBeInTheDocument();
    fireEvent.click(within(nav).getByRole("button", { name: "AI Lab" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("lab|build");
    fireEvent.click(within(nav).getByRole("button", { name: "Ayarlar / Sağlık" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("settings|");
    fireEvent.click(within(nav).getByRole("button", { name: "demo" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("workspace|build|p1");
    fireEvent.click(within(nav).getByRole("button", { name: "Fikir A" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("session|design|p1");
    fireEvent.click(within(nav).getByRole("button", { name: "+ Yeni" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("session|design");
  });

  it("Cmd+I müfettiş bayrağını değiştirir; üst çubukta eylem yuvası vardır", () => {
    setup();
    expect(within(screen.getByTestId("topbar-action")).getByRole("button", { name: "Eylem" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "i", metaKey: true });
    expect(screen.getByTestId("probe")).toHaveTextContent("|insp");
  });

  it("CircuitPill yalnız bir devre OPEN iken görünür", async () => {
    const closed = { provider: "claude", state: "closed" };
    const { unmount } = setup(makeClient({ server_time: "x", providers: [closed] }));
    await act(async () => {});
    expect(screen.queryByRole("button", { name: /Devre açık/ })).toBeNull();
    unmount();

    setup(makeClient({ server_time: "x", providers: [closed, { provider: "codex", state: "open" }] }));
    const pill = await screen.findByRole("button", { name: "Devre açık · codex" });
    fireEvent.click(pill);
    expect(screen.getByTestId("probe")).toHaveTextContent("settings|");
    expect(screen.getAllByRole("button", { name: /Devre açık/ })).toHaveLength(1);
  });
});
