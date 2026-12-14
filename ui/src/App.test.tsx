import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "./api/client";
import { App } from "./App";

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

describe("App smoke", () => {
  it("token yoksa token kapısını gösterir", () => {
    const client = new ApiClient({ baseUrl: "http://x", token: () => null, fetch: vi.fn() });
    render(<App client={client} />);
    expect(screen.getByText("Daemon bağlantısı")).toBeInTheDocument();
  });

  it("projeleri listeler ve sekmeler arasında geçer", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      if (u.endsWith("/api/projects"))
        return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      if (u.includes("/api/lab/models")) return json({ models: [] });
      if (u.includes("/api/lab/executions")) return json({ items: [], total: 0, limit: 50, offset: 0 });
      return json([]);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(<App client={client} />);
    expect(await screen.findByText("demo")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Lab" }));
    await waitFor(() => expect(screen.getByText("Henüz telemetri yok.")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: "Denetim / Diff" }));
    expect(screen.getByText("Önce Workspace'te bir koşu seç.")).toBeInTheDocument();
  });
});

describe("token kapısı döngüsü", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    sessionStorage.clear();
  });

  it("env token 401 alınca kapıya girilen yeni token kullanılır (sonsuz döngü yok)", async () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_AIOS_TOKEN", "ESKI_ENV");
    const seen: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string | URL | Request, init?: RequestInit) => {
        const auth = (init?.headers as Record<string, string>).Authorization ?? "";
        seen.push(auth);
        if (auth !== "Bearer YENI")
          return new Response(JSON.stringify({ code: "unauthorized", message: "geçersiz" }), {
            status: 401,
            headers: { "content-type": "application/json" },
          });
        return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      }),
    );
    render(<App />);
    expect(await screen.findByText(/Token geçersiz/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "YENI" } });
    fireEvent.click(screen.getByRole("button", { name: "Bağlan" }));
    expect(await screen.findByText("demo")).toBeInTheDocument();
    expect(seen[0]).toBe("Bearer ESKI_ENV");
    expect(seen.at(-1)).toBe("Bearer YENI");
  });

  it("sekmeler tabpanel ile ilişkilendirilir", async () => {
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn(async () => json([])) as typeof fetch });
    render(<App client={client} />);
    const tab = screen.getByRole("tab", { name: "Lab" });
    fireEvent.click(tab);
    // Lab kendi iç sekme panelini de taşır; dıştaki panel sekmeyle ilişkili olandır.
    const panel = screen.getAllByRole("tabpanel").find((p) => p.id === tab.getAttribute("aria-controls"));
    expect(panel).toBeDefined();
    if (!panel) return;
    expect(tab.getAttribute("aria-controls")).toBe(panel.id);
    expect(panel.getAttribute("aria-labelledby")).toBe(tab.id);
    await waitFor(() => expect(screen.getAllByRole("tabpanel").length).toBeGreaterThan(0));
  });
});
