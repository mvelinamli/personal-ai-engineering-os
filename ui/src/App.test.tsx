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

describe("çalışma modu (Ask | Design | Build)", () => {
  it("varsayılan Build; Ask/Design oturum listesini gösterir, Build'e dönünce Workspace gelir", async () => {
    const urls: string[] = [];
    const fetchFn = vi.fn(async (url: string | URL | Request) => {
      const u = String(url);
      urls.push(u);
      if (u.endsWith("/api/projects"))
        return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      return json([]);
    });
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    render(<App client={client} />);
    const group = await screen.findByRole("group", { name: "Çalışma modu" });
    expect(group.querySelector("[aria-pressed=true]")).toHaveTextContent("İnşa");
    const main = within(screen.getByRole("main"));
    const agent = within(screen.getByRole("complementary", { name: "Ajan paneli" }));
    // BUILD isteği ajan panelindedir (ADR-010 P3); orta alanda istek kutusu yok.
    expect(await agent.findByRole("textbox", { name: "Yeni istek" })).toBeInTheDocument();
    expect(main.queryByRole("textbox", { name: "Yeni istek" })).toBeNull();
    expect(screen.getAllByRole("group", { name: "Çalışma modu" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Tasarla" }));
    expect(await screen.findByText("Yeni Design oturumu")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Oturum" })).toBeInTheDocument();
    expect(agent.queryByRole("textbox", { name: "Yeni istek" })).toBeNull();
    await waitFor(() => expect(urls.some((u) => u.includes("/api/sessions?") && u.includes("mode=design"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "Sor" }));
    expect(await screen.findByText("Yeni Ask oturumu")).toBeInTheDocument();
    await waitFor(() => expect(urls.some((u) => u.includes("mode=ask"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "İnşa" }));
    expect(await agent.findByRole("textbox", { name: "Yeni istek" })).toBeInTheDocument();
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
