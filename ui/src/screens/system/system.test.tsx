import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { App } from "../../App";
import { builtinCommands } from "../../commands/registry";
import { initialShellState, shellReducer } from "../../layout/shellState";
import { expectEnglishUi, useEnglish } from "../../test/en";

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response> | undefined;

function res(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}
const err = (status: number, code: string, message = "m") => res(status, { code, message });

const PROJECT = { id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" };
const NORMAL_DOCTOR = {
  overall_status: "degraded",
  checks: [
    { id: "git", category: "core", name: "git", status: "pass", detail: "2.45" },
    { id: "codex", category: "provider", name: "Codex CLI", status: "warn", detail: "bulunamadı", fix_hint: "npm i -g @openai/codex" },
    { id: "cfg", category: "config", name: "config.yaml", status: "fail", detail: "yok", fix_hint: "aios bootstrap" },
  ],
};

function makeApp(handler: Handler) {
  const calls: { method: string; url: string; body?: unknown }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    calls.push({ method: init?.method ?? "GET", url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const r = await handler(u, init);
    if (r) return r;
    if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "normal" });
    if (u.endsWith("/api/projects")) return res(200, [PROJECT]);
    if (u.endsWith("/providers/health")) return res(200, { server_time: "2026-12-15T10:00:00Z", providers: [] });
    return res(200, []);
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  return { client, calls };
}

beforeEach(() => localStorage.clear());
afterEach(() => localStorage.clear());

describe("kurulum ekranı (mode=setup)", () => {
  it("setup modunda kabuk yerine tek ekran; bootstrap başarılı → ipuçları gösterilir, Devam → kabuk", async () => {
    let mode = "setup";
    const { client, calls } = makeApp((u, init) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode });
      if (u.endsWith("/api/system/bootstrap") && init?.method === "POST") {
        mode = "normal";
        return res(200, { created_files: ["/home/u/.aios/config.yaml"], skipped_files: [], hints: ["codex PATH'te yok"], mode: "normal", restart_required: false, blocked: false });
      }
      return undefined;
    });
    render(<App client={client} />);
    expect(await screen.findByRole("heading", { name: "Kuruluma hoş geldiniz" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    // Kabuk istekleri (projeler) kurulum modunda hiç atılmaz.
    expect(calls.some((c) => c.url.endsWith("/api/projects"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Kurulumu başlat" }));
    const summary = await screen.findByTestId("bootstrap-summary");
    expect(summary).toHaveTextContent("/home/u/.aios/config.yaml");
    expect(summary).toHaveTextContent("codex PATH'te yok");
    fireEvent.click(await screen.findByRole("button", { name: "Devam et" }));
    expect(await screen.findByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "POST" && c.url.endsWith("/api/system/bootstrap"))).toHaveLength(1);
  });

  it("kurulum ekranı üç adımı ve kurulum modu bilgisini gösterir", async () => {
    const { client } = makeApp((u) => (u.endsWith("/api/health") ? res(200, { status: "ok", mode: "setup" }) : undefined));
    render(<App client={client} />);
    const steps = await screen.findByRole("list", { name: "Kurulum neler yapar" });
    expect(within(steps).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByText("daemon kurulum modunda")).toBeInTheDocument();
  });

  it("bilgi yoksa sağlık yeniden kontrol edilir; bağlantı adımı atlanabilir ve kabuğa geçilir", async () => {
    let mode = "setup";
    const { client } = makeApp((u) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode });
      if (u.endsWith("/api/system/bootstrap")) {
        mode = "normal";
        return res(200, { created_files: [], skipped_files: [], hints: [], mode: "normal", restart_required: false, blocked: false });
      }
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Kurulumu başlat" }));
    // ADR-011: bootstrap sonrası isteğe bağlı "modellerinizi bağlayın" adımı; atlanınca kabuk açılır.
    expect(await screen.findByRole("heading", { name: "Modellerinizi bağlayın" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Devam et" }));
    expect(await screen.findByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
  });

  it("409 unsafe_home: açık mesaj, otomatik yeniden deneme yok", async () => {
    const { client, calls } = makeApp((u) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "setup" });
      if (u.endsWith("/api/system/bootstrap")) return err(409, "unsafe_home", "~/.aios sembolik bağ");
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Kurulumu başlat" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("güvenli değil");
    expect(alert).toHaveTextContent("sembolik bağ");
    await new Promise((r) => setTimeout(r, 50));
    expect(calls.filter((c) => c.url.endsWith("/api/system/bootstrap"))).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Kurulumu başlat" })).toBeEnabled();
  });

  it("503 setup_failed: kurulum modunda kaldığı söylenir", async () => {
    const { client } = makeApp((u) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "setup" });
      if (u.endsWith("/api/system/bootstrap")) return err(503, "setup_failed", "boom");
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Kurulumu başlat" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("kurulum modunda kaldı");
  });

  it("bootstrap 200 ama mode=setup + ipucu: Devam et yok, yeniden deneme açık, kabuk açılmaz", async () => {
    const { client } = makeApp((u) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "setup" });
      if (u.endsWith("/api/system/bootstrap"))
        return res(200, { created_files: [], skipped_files: [], hints: ["kurulum modundan çıkılamadı: x"], mode: "setup", restart_required: false, blocked: false });
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Kurulumu başlat" }));
    expect(await screen.findByTestId("bootstrap-summary")).toHaveTextContent("kurulum modundan çıkılamadı");
    expect(screen.queryByRole("button", { name: "Devam et" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    expect(screen.getByRole("button", { name: "Kurulumu başlat" })).toBeEnabled();
  });

  it("bootstrap sonrası health hata verirse Devam et yok; Yeniden kontrol et ile kurtarılır", async () => {
    let healthOk = false;
    let boot = false;
    const { client } = makeApp((u) => {
      if (u.endsWith("/api/health")) {
        if (!boot) return res(200, { status: "ok", mode: "setup" });
        return healthOk ? res(200, { status: "ok", mode: "normal" }) : err(500, "x");
      }
      if (u.endsWith("/api/system/bootstrap")) {
        boot = true;
        return res(200, { created_files: ["/h/.aios/config.yaml"], skipped_files: [], hints: [], mode: "normal", restart_required: false, blocked: false });
      }
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Kurulumu başlat" }));
    expect(await screen.findByText(/Daemon'a ulaşılamadı/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Devam et" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    healthOk = true;
    fireEvent.click(screen.getByRole("button", { name: "Yeniden kontrol et" }));
    fireEvent.click(await screen.findByRole("button", { name: "Devam et" }));
    expect(await screen.findByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
  });

  it("kapı: health başarısızsa sakin hata + Yeniden dene; sonra kabuk", async () => {
    vi.useFakeTimers();
    try {
      let ok = false;
      const { client } = makeApp((u) => (u.endsWith("/api/health") && !ok ? err(500, "x") : undefined));
      render(<App client={client} />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      expect(screen.getByText(/Daemon'a ulaşılamadı/)).toBeInTheDocument();
      expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
      ok = true;
      fireEvent.click(screen.getByRole("button", { name: "Yeniden dene" }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      expect(screen.getByRole("navigation", { name: "Ana gezinme" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("restart_required: daemon'u yeniden başlatma yönergesi; kabuğa geçilmez", async () => {
    const { client } = makeApp((u) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "setup" });
      if (u.endsWith("/api/system/bootstrap"))
        return res(200, { created_files: ["/h/.aios/config.yaml"], skipped_files: [], hints: ["port farklı"], mode: "setup", restart_required: true, blocked: false });
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Kurulumu başlat" }));
    expect(await screen.findByText(/yeniden başlatılması gerekiyor/)).toBeInTheDocument();
    expect(screen.getByTestId("bootstrap-summary")).toHaveTextContent("port farklı");
    expect(screen.queryByRole("navigation", { name: "Ana gezinme" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Devam et" })).toBeNull();
  });

  it("isteğe bağlı sistem sağlığı kontrolü kurulum ekranında çalışır", async () => {
    const { client } = makeApp((u) => {
      if (u.endsWith("/api/health")) return res(200, { status: "ok", mode: "setup" });
      if (u.endsWith("/api/system/doctor")) return res(200, NORMAL_DOCTOR);
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sistem sağlığını kontrol et" }));
    expect(await screen.findByTestId("doctor-overall")).toHaveTextContent("Kısmen hazır");
  });
});

describe("Ayarlar / Sistem Sağlığı", () => {
  async function openSettings(handler: Handler) {
    const app = makeApp(handler);
    render(<App client={app.client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Ayarlar" }));
    return app;
  }
  const openSection = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

  it("açılışta doctor çalışır; kategoriye göre kontroller, düzeltme ipuçları; Yeniden çalıştır", async () => {
    const { calls } = await openSettings((u) => (u.endsWith("/api/system/doctor") ? res(200, NORMAL_DOCTOR) : undefined));
    expect(await screen.findByTestId("doctor-overall")).toHaveTextContent("Kısmen hazır");
    const cfg = screen.getByTestId("check-cfg");
    expect(within(cfg).getByText("Hata")).toBeInTheDocument();
    expect(within(cfg).getByText("aios bootstrap")).toBeInTheDocument();
    expect(within(screen.getByTestId("check-codex")).getByText("npm i -g @openai/codex")).toBeInTheDocument();
    expect(calls.filter((c) => c.url.endsWith("/api/system/doctor"))).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Yeniden çalıştır" }));
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith("/api/system/doctor"))).toHaveLength(2));
  });

  it("bölümler sol panelde listelenir; yalnız seçili bölüm orta alanda görünür", async () => {
    await openSettings((u) => (u.endsWith("/api/system/doctor") ? res(200, NORMAL_DOCTOR) : undefined));
    await screen.findByTestId("doctor-overall");
    expect(screen.queryByRole("radiogroup")).toBeNull();
    openSection("Sağlayıcılar");
    expect(screen.queryByTestId("doctor-overall")).toBeNull();
    expect(screen.getByRole("heading", { name: "Sağlayıcı durumu" })).toBeInTheDocument();
    openSection("Dil");
    expect(screen.getByRole("radiogroup")).toBeInTheDocument();
  });

  it("504 zaman aşımı sakin bir mesajla gösterilir ve yeniden denenebilir", async () => {
    let n = 0;
    await openSettings((u) => {
      if (!u.endsWith("/api/system/doctor")) return undefined;
      return n++ === 0 ? err(504, "doctor_timeout", "t") : res(200, { overall_status: "ready", checks: [] });
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("zaman aşımına uğradı");
    fireEvent.click(screen.getByRole("button", { name: "Yeniden çalıştır" }));
    expect(await screen.findByTestId("doctor-overall")).toHaveTextContent("Hazır");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("bootstrap düğmesi idempotent sonucu gösterir ve teşhisi yeniler", async () => {
    const { calls } = await openSettings((u) => {
      if (u.endsWith("/api/system/doctor")) return res(200, NORMAL_DOCTOR);
      if (u.endsWith("/api/system/bootstrap"))
        return res(200, { created_files: [], skipped_files: ["/h/.aios/config.yaml"], hints: [], mode: "normal", restart_required: false, blocked: false });
      return undefined;
    });
    await screen.findByTestId("doctor-overall");
    openSection("Kurulum (~/.aios)");
    fireEvent.click(screen.getByRole("button", { name: "Eksik yapıyı oluştur (bootstrap)" }));
    expect(await screen.findByTestId("bootstrap-summary")).toHaveTextContent("/h/.aios/config.yaml");
    // Teşhis bölümüne dönünce yeni sonuçla yeniden çalışır.
    openSection("Sistem sağlığı");
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith("/api/system/doctor"))).toHaveLength(2));
  });

  it("bootstrap 409 unsafe_home Ayarlar'da da açık mesaj verir", async () => {
    await openSettings((u) => {
      if (u.endsWith("/api/system/doctor")) return res(200, NORMAL_DOCTOR);
      if (u.endsWith("/api/system/bootstrap")) return err(409, "unsafe_home", "x");
      return undefined;
    });
    await screen.findByTestId("doctor-overall");
    openSection("Kurulum (~/.aios)");
    fireEvent.click(screen.getByRole("button", { name: "Eksik yapıyı oluştur (bootstrap)" }));
    expect(await screen.findByText(/güvenli değil/)).toBeInTheDocument();
  });
});

describe("Yeni proje ekle", () => {
  it("ön izleme yol yazılınca görünür; seçeneklere göre güncellenir; kayıtlı klasörü uyarır", async () => {
    const app = makeApp((u) =>
      u.endsWith("/api/projects") ? res(200, [{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]) : undefined,
    );
    render(<App client={app.client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yeni proje ekle" }));
    const dlg = await screen.findByRole("dialog", { name: "Yeni proje ekle" });
    expect(within(dlg).queryByTestId("init-preview")).toBeNull();
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "/work/ornek-api/" } });
    const pv = within(dlg).getByTestId("init-preview");
    expect(pv).toHaveTextContent("Proje adı: ornek-api");
    expect(pv).toHaveTextContent(".aios/project.yaml");
    expect(pv).not.toHaveTextContent("git init");
    expect(pv).not.toHaveTextContent("zaten proje olarak kayıtlı");
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /git/i }));
    expect(pv).toHaveTextContent("git init");
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "/tmp/demo" } });
    await waitFor(() => expect(pv).toHaveTextContent("zaten proje olarak kayıtlı"));
  });

  it("Gözat: klasör seçici açılır; seçilen git deposu yola yazılır ve durumu gösterilir", async () => {
    const dir = (name: string, over: Record<string, unknown> = {}) => ({ name, path: `/home/u/${name}`, is_git_repo: false, is_registered: false, ...over });
    const { client } = makeApp((u) => {
      if (u.includes("/api/fs/dirs")) {
        const p = new URL(u).searchParams.get("path") ?? "/home/u";
        const isRepo = p === "/home/u/repo";
        return res(200, {
          path: p,
          parent: p === "/home/u" ? null : "/home/u",
          home: "/home/u",
          breadcrumbs: [{ name: "~", path: "/home/u" }, ...(p === "/home/u" ? [] : [{ name: "repo", path: p }])],
          entries: p === "/home/u" ? [dir("repo", { is_git_repo: true, is_registered: true })] : [],
          truncated: false,
          is_git_repo: isRepo,
          is_registered: isRepo,
        });
      }
      return undefined;
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yeni proje ekle" }));
    const dlg = await screen.findByRole("dialog", { name: "Yeni proje ekle" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Gözat…" }));
    const picker = await screen.findByTestId("folder-picker");
    fireEvent.doubleClick(await within(picker).findByRole("option", { name: /repo/ }));
    await waitFor(() => expect(within(picker).getByRole("button", { name: "Bu klasörü seç" })).toBeEnabled());
    await within(picker).findByText("Burada alt klasör yok.");
    fireEvent.click(within(picker).getByRole("button", { name: "Bu klasörü seç" }));
    expect(screen.queryByTestId("folder-picker")).toBeNull();
    expect(within(dlg).getByRole("textbox")).toHaveValue("/home/u/repo");
    expect(within(dlg).getByTestId("picked-info")).toHaveTextContent("Git deposu. Çalışma ortamına zaten eklenmiş.");
    expect(within(dlg).getByTestId("init-preview")).toHaveTextContent("Proje adı: repo");
    // Elle düzenlemek seçim notunu kaldırır.
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "/home/u/repo2" } });
    expect(within(dlg).queryByTestId("picked-info")).toBeNull();
  });

  async function openDialog(handler: Handler) {
    const app = makeApp(handler);
    render(<App client={app.client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yeni proje ekle" }));
    const dlg = await screen.findByRole("dialog", { name: "Yeni proje ekle" });
    return { ...app, dlg };
  }
  const RESULT = {
    project_name: "yeni",
    detected_language: "python",
    created_files: ["/w/yeni/.aios/project.yaml"],
    skipped_files: ["/w/yeni/.gitignore"],
    detected_gates: ["pytest"],
    git_initialized: true,
    registered: true,
    hints: [],
  };

  it("başarı: dosyalar listelenir, 'commit yok' notu, proje listesi yenilenir ve yeni proje seçilir", async () => {
    let added = false;
    const NEW = { id: "p2", name: "yeni", path: "/w/yeni", added_at: "2026-12-15T10:00:00Z" };
    const { calls, dlg } = await openDialog((u, init) => {
      if (u.endsWith("/api/projects/init") && init?.method === "POST") {
        added = true;
        return res(200, RESULT);
      }
      if (u.endsWith("/api/projects")) return res(200, added ? [PROJECT, NEW] : [PROJECT]);
      return undefined;
    });
    expect(dlg).toHaveTextContent("Hiçbir şey commit edilmez");
    fireEvent.change(within(dlg).getByLabelText(/Proje klasörü/), { target: { value: "/w/yeni" } });
    fireEvent.click(within(dlg).getByLabelText(/Git deposu yoksa başlat/));
    fireEvent.click(within(dlg).getByRole("button", { name: "Projeyi ekle" }));
    const result = await screen.findByTestId("init-result");
    expect(result).toHaveTextContent("/w/yeni/.aios/project.yaml");
    expect(result).toHaveTextContent("/w/yeni/.gitignore");
    expect(result).toHaveTextContent("Hiçbir şey commit edilmedi");
    const post = calls.find((c) => c.url.endsWith("/api/projects/init"));
    expect(post?.body).toEqual({ project_path: "/w/yeni", init_git_if_missing: true, overwrite: false });
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    await waitFor(() => expect(within(nav).getByRole("button", { name: "yeni" })).toHaveAttribute("aria-current", "true"));
    fireEvent.click(within(result).getByRole("button", { name: "Kapat" }));
    expect(screen.queryByRole("dialog", { name: "Yeni proje ekle" })).toBeNull();
  });

  it("yol eşleşmesi: sondaki / ve /private öneki yok sayılır; ad yalnız tekilse yedek olur", async () => {
    let added = false;
    const NEW = { id: "p2", name: "yeni", path: "/private/w/yeni", added_at: "2026-12-15T10:00:00Z" };
    const DUP = { id: "p3", name: "yeni", path: "/baska/yeni", added_at: "2026-12-16T10:00:00Z" };
    await openDialog((u, init) => {
      if (u.endsWith("/api/projects/init") && init?.method === "POST") {
        added = true;
        return res(200, RESULT);
      }
      if (u.endsWith("/api/projects")) return res(200, added ? [PROJECT, DUP, NEW] : [PROJECT]);
      return undefined;
    });
    const dlg = screen.getByRole("dialog", { name: "Yeni proje ekle" });
    fireEvent.change(within(dlg).getByLabelText(/Proje klasörü/), { target: { value: "/w/yeni/" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Projeyi ekle" }));
    await screen.findByTestId("init-result");
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    await waitFor(() => {
      const cur = within(nav).getAllByRole("button", { name: "yeni" }).filter((b) => b.getAttribute("aria-current") === "true");
      expect(cur).toHaveLength(1);
    });
  });

  it("yol eşleşmezse ve ad belirsizse seçim yapılmaz", async () => {
    let added = false;
    const A = { id: "p2", name: "yeni", path: "/a/yeni", added_at: "2026-12-15T10:00:00Z" };
    const B = { id: "p3", name: "yeni", path: "/b/yeni", added_at: "2026-12-16T10:00:00Z" };
    await openDialog((u, init) => {
      if (u.endsWith("/api/projects/init") && init?.method === "POST") {
        added = true;
        return res(200, RESULT);
      }
      if (u.endsWith("/api/projects")) return res(200, added ? [PROJECT, A, B] : [PROJECT]);
      return undefined;
    });
    const dlg = screen.getByRole("dialog", { name: "Yeni proje ekle" });
    fireEvent.change(within(dlg).getByLabelText(/Proje klasörü/), { target: { value: "/w/yeni" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Projeyi ekle" }));
    await screen.findByTestId("init-result");
    await new Promise((r) => setTimeout(r, 50));
    const nav = screen.getByRole("navigation", { name: "Ana gezinme" });
    for (const b of within(nav).getAllByRole("button", { name: "yeni" })) expect(b).not.toHaveAttribute("aria-current", "true");
  });

  it.each([
    [400, "invalid_project", "Klasör bulunamadı"],
    [400, "not_git_repo", "git deposu değil"],
    [403, "forbidden_path", "izin verilmiyor"],
    [403, "unsafe_target", "güvenli değil"],
    [500, "init_failed", "başlatılamadı"],
  ])("hata %i %s Türkçe mesaja çevrilir; iletişim kutusu açık kalır", async (status, code, text) => {
    const { dlg } = await openDialog((u, init) =>
      u.endsWith("/api/projects/init") && init?.method === "POST" ? err(status, code, "ham") : undefined,
    );
    fireEvent.change(within(dlg).getByLabelText(/Proje klasörü/), { target: { value: "/x" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Projeyi ekle" }));
    expect(await within(dlg).findByRole("alert")).toHaveTextContent(text);
    expect(within(dlg).getByRole("button", { name: "Projeyi ekle" })).toBeEnabled();
  });

  it("Esc ve Vazgeç iletişim kutusunu kapatır; yol boşken gönderilemez", async () => {
    const { dlg } = await openDialog(() => undefined);
    expect(within(dlg).getByRole("button", { name: "Projeyi ekle" })).toBeDisabled();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Yeni proje ekle" })).toBeNull();
  });

  it("Cmd+K 'Yeni proje ekle' iletişim kutusunu açar", async () => {
    const { client } = makeApp(() => undefined);
    render(<App client={client} />);
    await screen.findByRole("navigation", { name: "Ana gezinme" });
    fireEvent.keyDown(window, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.click(await screen.findByRole("option", { name: /Yeni proje ekle/ }));
    expect(await screen.findByRole("dialog", { name: "Yeni proje ekle" })).toBeInTheDocument();
  });

  it("Cmd+K 'Sistem Sağlığı (Doctor) çalıştır' Ayarlar'ı açar ve teşhisi çalıştırır", async () => {
    const { client, calls } = makeApp((u) => (u.endsWith("/api/system/doctor") ? res(200, NORMAL_DOCTOR) : undefined));
    render(<App client={client} />);
    await screen.findByRole("navigation", { name: "Ana gezinme" });
    fireEvent.keyDown(window, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.click(await screen.findByRole("option", { name: /Sistem Sağlığı \(Doctor\) çalıştır/ }));
    expect(await screen.findByTestId("doctor-overall")).toBeInTheDocument();
    expect(calls.filter((c) => c.url.endsWith("/api/system/doctor"))).toHaveLength(1);
  });
});

describe("komut kaydı ve durum", () => {
  it("yerleşik komutlar doctor ve yeni proje komutlarını içerir ve doğru eylemi gönderir", () => {
    const dispatch = vi.fn();
    const ctx = { shell: initialShellState(), dispatch, projects: [] };
    const cmds = builtinCommands(ctx);
    act(() => cmds.find((c) => c.title === "Sistem Sağlığı (Doctor) çalıştır")!.run(ctx));
    act(() => cmds.find((c) => c.title === "Yeni proje ekle")!.run(ctx));
    expect(dispatch).toHaveBeenCalledWith({ type: "requestDoctor" });
    expect(dispatch).toHaveBeenCalledWith({ type: "setNewProject", open: true });
  });

  it("requestDoctor görünümü settings yapar ve sayacı artırır", () => {
    const s = shellReducer(initialShellState(), { type: "requestDoctor" });
    expect(s.view).toBe("settings");
    expect(s.doctorSeq).toBe(1);
  });
});

describe("İngilizce: kurulum, Ayarlar/Doctor ve Yeni Proje", () => {
  useEnglish();

  it("kurulum ekranı İngilizce çizilir", async () => {
    const { client } = makeApp((u) => (u.endsWith("/api/health") ? res(200, { status: "ok", mode: "setup" }) : undefined));
    render(<App client={client} />);
    expect(await screen.findByRole("button", { name: "Start setup" })).toBeInTheDocument();
    expectEnglishUi();
  });

  it("Ayarlar ve Doctor İngilizce çizilir", async () => {
    const { client } = makeApp((u) => (u.endsWith("/api/system/doctor") ? res(200, NORMAL_DOCTOR) : undefined));
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    expect(await screen.findByTestId("doctor-overall")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Settings / System health" })).toBeInTheDocument();
    // Dil seçici kendi adını (Türkçe) gösterir; sistem kontrol ayrıntıları daemon verisidir.
    expectEnglishUi(document.body, ["Türkçe", "bulunamadı", "yok"]);
  });

  it("Yeni Proje iletişim kutusu İngilizce çizilir", async () => {
    const { client } = makeApp(() => undefined);
    render(<App client={client} />);
    await screen.findByRole("navigation", { name: "Main navigation" });
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));
    const dlg = await screen.findByRole("dialog", { name: "Add project" });
    expect(within(dlg).getByText("Project folder (absolute path)")).toBeInTheDocument();
    expectEnglishUi(dlg);
  });
});
