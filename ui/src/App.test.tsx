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
    fireEvent.click(screen.getByRole("button", { name: "Ayarlar / Sağlık" }));
    expect(await screen.findByText("Ayar ekranı sonraki pakette gelecek. Sağlayıcı durumu:")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.click(await screen.findByRole("option", { name: /Diff'i aç/ }));
    // Palet kapanır; müfettiş çekmecesi Diff sekmesinde açılır (koşu seçili değil → boş durum).
    expect(await screen.findByRole("complementary", { name: "Müfettiş çekmecesi" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Diff" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Gösterilecek diff yok. Bir koşu seçin.")).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("complementary", { name: "Müfettiş çekmecesi" })).toBeNull();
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
    const group = screen.getByRole("group", { name: "Çalışma modu" });
    expect(group.querySelector("[aria-pressed=true]")).toHaveTextContent("Build");
    const main = within(screen.getByRole("main"));
    expect(await main.findByRole("textbox", { name: "Yeni istek" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Design" }));
    expect(await screen.findByText("Yeni Design oturumu")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Oturum" })).toBeInTheDocument();
    expect(main.queryByRole("textbox", { name: "Yeni istek" })).toBeNull();
    await waitFor(() => expect(urls.some((u) => u.includes("/api/sessions?") && u.includes("mode=design"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("Yeni Ask oturumu")).toBeInTheDocument();
    await waitFor(() => expect(urls.some((u) => u.includes("mode=ask"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "Build" }));
    expect(await main.findByRole("textbox", { name: "Yeni istek" })).toBeInTheDocument();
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

  it("gezinme: nav landmark'ı, aktif görünüm aria-current, tuval main içinde", async () => {
    const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: vi.fn(async () => json([])) as typeof fetch });
    render(<App client={client} />);
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    const lab = within(nav).getByRole("button", { name: "AI Lab" });
    fireEvent.click(lab);
    expect(lab).toHaveAttribute("aria-current", "page");
    expect(within(screen.getByRole("main")).getAllByRole("tab").length).toBeGreaterThan(0); // Lab iç sekmeleri
    await waitFor(() => expect(screen.getAllByRole("tabpanel").length).toBeGreaterThan(0));
  });
});
