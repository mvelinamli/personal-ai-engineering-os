import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

  it("projeleri listeler ve görünümler arasında geçer", async () => {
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
    await waitFor(() => expect(within(screen.getByRole("main")).getByText("demo")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "AI Lab" }));
    await waitFor(() => expect(screen.getByText("Henüz telemetri yok.")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Ayarlar" }));
    expect(await screen.findByRole("region", { name: "Ayarlar" })).toBeInTheDocument();
    // Ajan paneli kabuğun sağında durur (oturum ekranı artık orta alanda değil); palet komutuyla gizlenir.
    expect(screen.getByRole("complementary", { name: "Ajan paneli" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.click(await screen.findByRole("option", { name: /Ajan panelini gizle/ }));
    expect(screen.queryByRole("complementary", { name: "Ajan paneli" })).toBeNull();
  });
});

describe("birleşik sohbet paneli (ADR-012 D5)", () => {
  it("mod seçici ve BUILD istek kutusu yok; oturum listesi tüm modları (mode süzgeçsiz) getirir; eski Design oturumu etiketli açılır", async () => {
    const urls: string[] = [];
    const legacy = {
      session_id: "d1", mode: "design", title: "Eski tasarım", project_id: null, active_provider: "claude", active_model: "opus",
      model_source: "config", active_family: "anthropic", ask_tools: true, status: "active", ledger_rev: 0, promoted_run_id: null,
      promoted_project_id: null, created_at: "2026-12-15T10:00:00Z", updated_at: "2026-12-15T10:00:00Z",
    };
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      urls.push(u);
      if (u.endsWith("/api/projects"))
        return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      if (u.includes("/api/sessions?") && u.includes("status=active") && !u.includes("drafts_only")) return json([legacy]);
      if (u.includes("/api/sessions/d1/snapshot"))
        return json({ session: legacy, turns: [], ledger: null, last_seq: 0, in_flight: null, critiques: [], tasks: [] });
      return json([]);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    vi.stubGlobal(
      "WebSocket",
      class {
        onopen = null;
        onmessage = null;
        onclose = null;
        onerror = null;
        close() {}
      },
    );
    render(<App client={client} />);
    const agent = within(await screen.findByRole("complementary", { name: "Ajan paneli" }));
    expect(await agent.findByTestId("new-chat")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Çalışma modu" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Yeni istek" })).toBeNull();
    const picker = agent.getByRole("combobox", { name: "Oturum" });
    await waitFor(() => expect(within(picker).getByRole("option", { name: /\[Design \(eski\)\] Eski tasarım/ })).toBeInTheDocument());
    expect(urls.filter((u) => u.includes("/api/sessions?")).every((u) => !u.includes("mode="))).toBe(true);
    fireEvent.change(picker, { target: { value: "d1" } });
    expect(await agent.findByTestId("legacy-tag")).toHaveTextContent("Design (eski)");
    // Eski oturumda da yazma alanı çalışır (R9).
    expect(agent.getByLabelText("Mesaj")).toBeEnabled();
    vi.unstubAllGlobals();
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
    await waitFor(() => expect(within(screen.getByRole("main")).getByText("demo")).toBeInTheDocument());
    expect(seen[0]).toBe("Bearer ESKI_ENV");
    expect(seen.at(-1)).toBe("Bearer YENI");
  });

  it("gezinme: etkinlik çubuğu landmark'ı, aktif görünüm aria-current, tuval main içinde", async () => {
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn(async () => json([])) as typeof fetch });
    render(<App client={client} />);
    const nav = await screen.findByRole("navigation", { name: "Etkinlik çubuğu" });
    const lab = within(nav).getByRole("button", { name: "AI Lab" });
    fireEvent.click(lab);
    expect(lab).toHaveAttribute("aria-current", "page");
    expect(within(screen.getByRole("main")).getAllByRole("tab").length).toBeGreaterThan(0); // Lab iç sekmeleri
    await waitFor(() => expect(screen.getAllByRole("tabpanel").length).toBeGreaterThan(0));
  });
});
