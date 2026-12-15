import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { App } from "../App";
import { en } from "./en";
import { applyLocale, getLocale, interpolate, LOCALE_STORAGE_KEY, setFallbackLocale, translate, translatePlural } from "./core";
import { tr } from "./tr";

const TR_CHARS = /[ğüşöçıİĞÜŞÖÇ]/;

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

function mkClient() {
  const fetchFn = vi.fn(async (url: string | URL | Request) => {
    const u = String(url);
    if (u.endsWith("/api/projects"))
      return json([{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
    if (u.includes("/api/lab/models")) return json({ models: [] });
    if (u.includes("/api/lab/executions")) return json({ items: [], total: 0, limit: 50, offset: 0 });
    return json([]);
  });
  return new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
}

const openPalette = () => fireEvent.keyDown(window, { key: "k", code: "KeyK", ctrlKey: true });

afterEach(() => {
  cleanup();
  localStorage.clear();
  document.documentElement.lang = "";
  setFallbackLocale("tr");
});

describe("sözlük bütünlüğü", () => {
  it("en ve tr aynı anahtar kümesine sahip, boş metin yok", () => {
    expect(Object.keys(tr).sort()).toEqual(Object.keys(en).sort());
    for (const [k, v] of Object.entries(en)) expect(v.trim(), `en ${k}`).not.toBe("");
    for (const [k, v] of Object.entries(tr)) expect(v.trim(), `tr ${k}`).not.toBe("");
  });

  it("her iki dilde yer tutucular ({ad}) aynıdır", () => {
    const ph = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    for (const k of Object.keys(en) as (keyof typeof en)[]) expect(ph(tr[k]), k).toEqual(ph(en[k]));
  });

  it("çoğul anahtarlar .one ve .other çifti olarak bulunur", () => {
    for (const k of Object.keys(en)) {
      if (k.endsWith(".one")) expect(en, k).toHaveProperty(k.replace(/\.one$/, ".other"));
      if (k.endsWith(".other")) expect(en, k).toHaveProperty(k.replace(/\.other$/, ".one"));
    }
  });

  it("İngilizce sözlükte Türkçe harf yok", () => {
    // `*.kw` anahtarları arama sözcükleridir; Türkçe karşılıklar bilerek bulunur.
    for (const [k, v] of Object.entries(en)) if (!k.endsWith(".kw")) expect(TR_CHARS.test(v), `${k}: ${v}`).toBe(false);
  });
});

describe("çekirdek", () => {
  it("interpolasyon ve çoğul", () => {
    expect(interpolate("a {x} b {y}", { x: 1 })).toBe("a 1 b {y}");
    applyLocale("en", false);
    expect(translatePlural("system.notify.batchBody", 1)).not.toBe(translatePlural("system.notify.batchBody", 2));
    expect(translate("shell.cmd.switchProject", { name: "x" })).toBe("Switch project: x");
  });

  it("kayıtlı dil yoksa varsayılan en", () => {
    setFallbackLocale("en");
    localStorage.clear();
    expect(getLocale()).toBe("en");
  });
});

describe("dil seçimi (App)", () => {
  it("depolama boşken varsayılan İngilizcedir ve html lang en olur", async () => {
    setFallbackLocale("en");
    render(<App client={mkClient()} />);
    expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("en");
  });

  it("token kapısı da sağlayıcı içindedir (kabuk dışı ekran)", () => {
    setFallbackLocale("en");
    const client = new ApiClient({ baseUrl: "http://x", token: () => null, fetch: vi.fn() });
    render(<App client={client} />);
    expect(screen.getByText("Daemon connection")).toBeInTheDocument();
  });

  it("depolanan dil (tr) uygulanır", async () => {
    setFallbackLocale("en");
    localStorage.setItem(LOCALE_STORAGE_KEY, "tr");
    render(<App client={mkClient()} />);
    expect(await screen.findByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("tr");
  });

  it("Ayarlar'dan dil değişir, metin güncellenir ve kalıcı olur", async () => {
    setFallbackLocale("en");
    render(<App client={mkClient()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(await screen.findByRole("button", { name: "Language" }));
    const radio = await screen.findByRole("radio", { name: "Türkçe" });
    expect(screen.getByRole("radio", { name: "English" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(radio);
    expect(await screen.findByRole("button", { name: "Ayarlar" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("tr");
    expect(document.documentElement.lang).toBe("tr");
    fireEvent.click(screen.getByRole("radio", { name: "English" }));
    expect(await screen.findByRole("button", { name: "Settings" })).toBeInTheDocument();
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en");
  });

  it("Cmd+K komutlarıyla dil değişir; komutlar kendi dilinde görünür", async () => {
    setFallbackLocale("en");
    render(<App client={mkClient()} />);
    await screen.findByRole("navigation", { name: "Main navigation" });
    openPalette();
    expect(await screen.findByRole("option", { name: /Language: English/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: /Dil: Türkçe/ }));
    expect(await screen.findByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("tr");
    openPalette();
    fireEvent.click(await screen.findByRole("option", { name: /Language: English/ }));
    expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en");
  });
});

describe("İngilizce ekran duman testleri", () => {
  it("kabuk, Build, Lab, Ayarlar ve palet çizimlerinde Türkçe harf yok", async () => {
    setFallbackLocale("en");
    render(<App client={mkClient()} />);
    const main = await screen.findByRole("main");
    await waitFor(() => expect(screen.getAllByText("demo").length).toBeGreaterThan(0));
    const visibleText = () => document.body.innerText ?? document.body.textContent ?? "";
    const aria = () =>
      [...document.querySelectorAll("[aria-label],[title],[placeholder]")]
        .flatMap((e) => [e.getAttribute("aria-label"), e.getAttribute("title"), e.getAttribute("placeholder")])
        .join(" | ");
    const check = (where: string) => {
      const all = `${document.body.textContent ?? ""} ${aria()} ${visibleText()}`;
      expect(all.match(TR_CHARS) ? all : "", where).toBe("");
    };
    check("build");
    fireEvent.click(screen.getByRole("button", { name: "AI Lab" }));
    await waitFor(() => expect(main).toBeInTheDocument());
    await screen.findByText(/telemetry/i);
    check("lab");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("region", { name: "Settings" });
    // Dil seçici kendi adlarını (Türkçe) gösterir; bu denetimden çıkarılır.
    const text = (document.body.textContent ?? "").replace("Türkçe", "");
    expect(text).not.toMatch(TR_CHARS);
    openPalette();
    await screen.findByRole("dialog", { name: "Command palette" });
    const palette = (screen.getByRole("dialog").textContent ?? "").replace(/Dil: Türkçe/, "");
    expect(palette).not.toMatch(TR_CHARS);
  });
});
