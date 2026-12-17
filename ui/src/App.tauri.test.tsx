import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const tauri = await vi.hoisted(async () => (await import("./test/tauriMock")).createTauriMock());
vi.mock("@tauri-apps/api/core", () => ({ invoke: tauri.invoke }));
vi.mock("@tauri-apps/api/event", () => ({ listen: tauri.listen }));
const notifierTokens = vi.hoisted(() => [] as (string | null)[]);
vi.mock("./notify/Notifier", () => ({
  Notifier: ({ token }: { token: string | null }) => {
    notifierTokens.push(token);
    return null;
  },
}));

import { App } from "./App";
import { EVENT_DAEMON_STATUS, type DaemonStatus } from "./desktop/bridge";

const st = (state: DaemonStatus["state"]): DaemonStatus => ({
  state,
  base_url: "http://127.0.0.1:7337",
  message: null,
});

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

/** `valid` token'ı kabul eden sahte daemon; her isteğin Authorization'ı kaydedilir. */
function stubDaemon(valid: { token: string }) {
  const seen: { url: string; auth: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const auth = (init?.headers as Record<string, string> | undefined)?.Authorization ?? "";
      const u = String(url);
      seen.push({ url: u, auth });
      if (auth !== `Bearer ${valid.token}`) return json(401, { code: "unauthorized", message: "geçersiz" });
      if (u.endsWith("/api/projects"))
        return json(200, [{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
      return json(200, []);
    }),
  );
  return seen;
}

afterEach(() => {
  tauri.reset();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  sessionStorage.clear();
  localStorage.clear();
  notifierTokens.length = 0;
});

function tauriWith(status: DaemonStatus, tokens: string[]) {
  tauri.enable();
  tauri.on("daemon_status", async () => status);
  const readToken = vi.fn(async () => {
    const t = tokens.shift();
    if (t === undefined) throw new Error("health yanıt vermiyor");
    return t;
  });
  tauri.on("daemon_token", readToken);
  return readToken;
}

/** Workspace içeriğinin (ana alan) gerçekten yüklendiğini kanıtlar; kenar çubuğu eşleşmesi yetmez. */
const demoInMain = () =>
  waitFor(() => expect(within(screen.getByRole("main")).getByText("demo")).toBeInTheDocument());

describe("App (Tauri)", () => {
  it("token otomatik alınır, TokenGate gösterilmez; token DOM/storage'a yazılmaz", async () => {
    const seen = stubDaemon({ token: "GIZLI_T1" });
    const readToken = tauriWith(st("ready"), ["GIZLI_T1"]);
    render(<App />);
    await demoInMain();
    expect(screen.queryByLabelText("Token")).toBeNull();
    expect(readToken).toHaveBeenCalledOnce();
    expect(seen[0]).toEqual({ url: "http://127.0.0.1:7337/api/projects", auth: "Bearer GIZLI_T1" });
    expect(notifierTokens.at(-1)).toBe("GIZLI_T1");
    expect(document.documentElement.outerHTML).not.toContain("GIZLI");
    expect(JSON.stringify({ ...sessionStorage, ...localStorage })).not.toContain("GIZLI");
  });

  it("Risk 7: doğrulama 401 → 'doğrulanamadı', token yalnız bir kez gönderilir, TokenGate yok", async () => {
    const seen = stubDaemon({ token: "BASKA" });
    tauriWith(st("external"), ["T1", "T1"]);
    render(<App />);
    expect(await screen.findByText(/Bu sunucu doğrulanamadı/)).toBeInTheDocument();
    expect(screen.getByText("Dışarıda çalışan daemon'a bağlı.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Token")).toBeNull();
    await new Promise((r) => setTimeout(r, 20));
    expect(seen.filter((r) => r.auth === "Bearer T1")).toHaveLength(1);
    expect(notifierTokens.every((t) => t === null)).toBe(true);
  });

  it("starting'de token istenmez; ready olayıyla alınır", async () => {
    stubDaemon({ token: "T1" });
    const readToken = tauriWith(st("starting"), ["T1"]);
    render(<App />);
    expect(await screen.findByText("Daemon başlatılıyor…")).toBeInTheDocument();
    expect(screen.getByText("Daemon'a bağlanılıyor…")).toBeInTheDocument();
    expect(readToken).not.toHaveBeenCalled();
    act(() => tauri.emit(EVENT_DAEMON_STATUS, st("ready")));
    await demoInMain();
    expect(readToken).toHaveBeenCalledOnce();
  });

  it("daemon yeniden ready olunca token tazelenir ve veri yeniden yüklenir", async () => {
    const valid = { token: "T1" };
    const seen = stubDaemon(valid);
    const readToken = tauriWith(st("ready"), ["T1", "T2"]);
    render(<App />);
    await demoInMain();
    act(() => tauri.emit(EVENT_DAEMON_STATUS, st("failed")));
    expect(await screen.findByRole("button", { name: "Yeniden başlat" })).toBeInTheDocument();
    valid.token = "T2"; // yeni daemon, yeni token
    const before = seen.length;
    act(() => tauri.emit(EVENT_DAEMON_STATUS, st("ready")));
    await waitFor(() => expect(readToken).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(seen.slice(before).filter((r) => r.url.endsWith("/api/projects") && r.auth === "Bearer T2").length).toBe(2),
    ); // doğrulama + kenar çubuğu yenilemesi (ekranlar proje listesini kabuktan paylaşır)
    expect(within(screen.getByRole("main")).getByText("demo")).toBeInTheDocument();
    expect(notifierTokens.at(-1)).toBe("T2");
  });

  it("açılışta daemon_status başarısız → hata + 'Tekrar dene' (bağlanılıyor'da takılmaz)", async () => {
    stubDaemon({ token: "T1" });
    tauri.enable();
    let fail = true;
    tauri.on("daemon_status", async () => {
      if (fail) throw new Error("ipc kapalı");
      return st("ready");
    });
    tauri.on("daemon_token", async () => "T1");
    render(<App />);
    const alerts = await screen.findAllByText(/Daemon durumu okunamadı: ipc kapalı/);
    expect(alerts.length).toBeGreaterThan(0);
    expect(screen.queryByText("Daemon'a bağlanılıyor…")).toBeNull();
    fail = false;
    // Bağlantı ekranındaki düğme (sonuncusu): banner yeniden kurulur.
    act(() => screen.getAllByRole("button", { name: "Tekrar dene" }).at(-1)!.click());
    await demoInMain();
    expect(screen.queryByText(/Daemon durumu okunamadı/)).toBeNull();
  });

  it("token yokken daemon failed → 'Daemon çalışmıyor' (bağlanılıyor değil)", async () => {
    tauriWith(st("failed"), []);
    render(<App />);
    expect(await screen.findByText(/Daemon çalışmıyor\. Üstteki/)).toBeInTheDocument();
    expect(screen.queryByText("Daemon'a bağlanılıyor…")).toBeNull();
  });

  it("çalışırken 401 → token taze okunur, istek tekrarlanır (kapı açılmaz)", async () => {
    const valid = { token: "T1" };
    stubDaemon(valid);
    const readToken = tauriWith(st("ready"), ["T1", "T2"]);
    render(<App />);
    await demoInMain();
    valid.token = "T2"; // daemon olay yayınlamadan token değişti
    // Lab sekmesi yeni istek atar: T1 → 401 → taze T2 → doğrulama → tekrar.
    act(() => screen.getByRole("button", { name: "AI Lab" }).click());
    await waitFor(() => expect(readToken).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(notifierTokens.at(-1)).toBe("T2"));
    expect(screen.queryByLabelText("Token")).toBeNull();
    expect(screen.queryByText(/doğrulanamadı/)).toBeNull();
  });
});

describe("App (Tauri) — Ask/Design oturum ekranı (ADR-008 DoD 11)", () => {
  it("eski Ask oturumu açılır; oturum listesi ve snapshot token ile çekilir; WS URL'i token taşır", async () => {
    const sess = {
      session_id: "s1",
      mode: "ask",
      title: "Soru oturumu",
      project_id: "p1",
      active_provider: "claude",
      active_model: "opus",
      active_family: "anthropic",
      ask_tools: true,
      status: "active",
      ledger_rev: 0,
      promoted_run_id: null,
      promoted_project_id: null,
      created_at: "2026-12-15T10:00:00Z",
      updated_at: "2026-12-15T10:00:00Z",
    };
    const seen: { url: string; auth: string }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
        const auth = (init?.headers as Record<string, string> | undefined)?.Authorization ?? "";
        const u = String(url);
        seen.push({ url: u, auth });
        if (auth !== "Bearer GIZLI_T1") return json(401, { code: "unauthorized", message: "geçersiz" });
        if (u.includes("/api/sessions/s1/snapshot"))
          return json(200, { session: sess, turns: [], ledger: null, last_seq: 4, in_flight: null, critiques: [] });
        if (u.includes("/api/sessions?")) return json(200, [sess]);
        if (u.endsWith("/api/projects"))
          return json(200, [{ id: "p1", name: "demo", path: "/tmp/demo", added_at: "2026-12-13T10:00:00Z" }]);
        if (u.endsWith("/providers/health")) return json(200, { server_time: "x", providers: [] });
        return json(200, []);
      }),
    );
    const sockets: string[] = [];
    class FakeWs {
      onopen: unknown = null;
      onmessage: unknown = null;
      onclose: unknown = null;
      onerror: unknown = null;
      constructor(readonly url: string) {
        sockets.push(url);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", FakeWs);
    tauriWith(st("ready"), ["GIZLI_T1"]);
    render(<App />);
    await demoInMain();
    // ADR-012: mod seçici yok; ajan paneli doğrudan sohbet panelidir. Eski Ask oturumu listede etiketli.
    expect(screen.queryByRole("button", { name: "Sor" })).toBeNull();
    // Oturum seçici (akışın üstünde): listede kayıtlı oturum seçilir.
    const picker = await screen.findByRole("combobox", { name: "Oturum" });
    await waitFor(() => expect(within(picker).getAllByRole("option", { name: /\[Ask \(eski\)\] Soru oturumu/ }).length).toBeGreaterThan(0));
    expect(seen.find((r) => r.url.includes("/api/sessions?"))?.auth).toBe("Bearer GIZLI_T1");
    fireEvent.change(picker, { target: { value: "s1" } });
    await waitFor(() => expect(sockets).toHaveLength(1));
    const snapReq = seen.find((r) => r.url.includes("/api/sessions/s1/snapshot"));
    expect(snapReq?.auth).toBe("Bearer GIZLI_T1");
    const u = new URL(sockets[0]!);
    expect(u.protocol).toBe("ws:");
    expect(u.pathname).toBe("/ws/sessions/s1");
    expect(u.searchParams.get("token")).toBe("GIZLI_T1");
    expect(u.searchParams.get("since_seq")).toBe("4");
    expect(seen.every((r) => r.auth === "Bearer GIZLI_T1")).toBe(true);
    expect(screen.queryByLabelText("Token")).toBeNull();
    expect(document.documentElement.outerHTML).not.toContain("GIZLI");
  });
});

describe("App (tarayıcı yolu değişmedi)", () => {
  it("Tauri yokken TokenGate gösterilir ve Tauri komutu çağrılmaz", () => {
    stubDaemon({ token: "x" });
    render(<App />);
    expect(screen.getByLabelText("Token")).toBeInTheDocument();
    expect(tauri.invoke).not.toHaveBeenCalled();
    expect(tauri.listen).not.toHaveBeenCalled();
  });

  it("DEV env token'ı tarayıcıda hâlâ kullanılır", async () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_AIOS_TOKEN", "ENV_T");
    const seen = stubDaemon({ token: "ENV_T" });
    render(<App />);
    await demoInMain();
    expect(seen[0]!.auth).toBe("Bearer ENV_T");
    expect(tauri.invoke).not.toHaveBeenCalled();
  });
});
