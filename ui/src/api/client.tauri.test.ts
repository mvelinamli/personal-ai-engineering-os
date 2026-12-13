import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiRequestError, TauriTokenProvider } from "./client";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}
const unauthorized = () => json(401, { code: "unauthorized", message: "geçerli token gerekli" });

/** Yalnız `valid` token'ları kabul eden sahte daemon; her isteğin Authorization'ını kaydeder. */
function fakeDaemon(valid: Set<string>) {
  const seen: { url: string; auth: string }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const auth = (init?.headers as Record<string, string> | undefined)?.Authorization ?? "";
    seen.push({ url: String(url).replace("http://x", ""), auth });
    if (!valid.has(auth.replace(/^Bearer /, ""))) return unauthorized();
    return json(200, [{ id: "p1" }]);
  });
  return { fetchFn: fetchFn as unknown as typeof fetch, seen };
}

function setup(tokens: string[], valid: Set<string>) {
  const d = fakeDaemon(valid);
  const readToken = vi.fn(async () => {
    const t = tokens.shift();
    if (t === undefined) throw new Error("health yanıt vermiyor");
    return t;
  });
  const onChange = vi.fn();
  const provider = new TauriTokenProvider({ baseUrl: "http://x", fetch: d.fetchFn, readToken, onChange });
  const onUnauthorized = vi.fn();
  const api = new ApiClient({ baseUrl: "http://x", fetch: d.fetchFn, tokenProvider: provider, onUnauthorized });
  return { ...d, readToken, onChange, provider, api, onUnauthorized };
}

afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

describe("TauriTokenProvider + ApiClient", () => {
  it("token'ı otomatik alır, önce /api/projects ile doğrular, sonra bellekten kullanır", async () => {
    const s = setup(["T1"], new Set(["T1"]));
    await s.api.listRuns();
    await s.api.listRuns();
    expect(s.readToken).toHaveBeenCalledOnce();
    expect(s.seen.map((r) => `${r.url} ${r.auth}`)).toEqual([
      "/api/projects Bearer T1", // doğrulama
      "/api/runs Bearer T1",
      "/api/runs Bearer T1",
    ]);
    expect(s.provider.state).toBe("ok");
    expect(s.api.currentToken()).toBe("T1");
    expect(s.onChange).toHaveBeenLastCalledWith("T1", "ok");
  });

  it("401 → token bir kez taze okunur ve istek bir kez tekrarlanır (daemon yeniden başladı)", async () => {
    const valid = new Set(["T1"]);
    const s = setup(["T1", "T2"], valid);
    await s.api.listRuns();
    valid.clear();
    valid.add("T2"); // daemon yeniden başladı: token değişti
    await expect(s.api.listRuns()).resolves.toEqual([{ id: "p1" }]);
    expect(s.readToken).toHaveBeenCalledTimes(2);
    expect(s.seen.slice(2).map((r) => `${r.url} ${r.auth}`)).toEqual([
      "/api/runs Bearer T1", // 401
      "/api/projects Bearer T2", // taze token doğrulaması
      "/api/runs Bearer T2", // tek tekrar
    ]);
    expect(s.api.currentToken()).toBe("T2");
    expect(s.onUnauthorized).not.toHaveBeenCalled();
  });

  it("taze token ile tekrar da 401 → doğrulanamadı; token artık gönderilmez", async () => {
    const d = fakeDaemon(new Set(["T1"]));
    // /api/projects kabul eder ama /api/runs her zaman 401 (tutarsız sunucu).
    const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) =>
      String(url).endsWith("/api/runs") ? unauthorized() : d.fetchFn(url, init),
    ) as unknown as typeof fetch;
    const readToken = vi.fn(async () => "T1");
    const provider = new TauriTokenProvider({ baseUrl: "http://x", fetch: fetchFn, readToken });
    const onUnauthorized = vi.fn();
    const api = new ApiClient({ baseUrl: "http://x", fetch: fetchFn, tokenProvider: provider, onUnauthorized });
    await expect(api.listRuns()).rejects.toMatchObject({ status: 401 });
    expect(provider.state).toBe("unverified");
    expect(api.currentToken()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalledOnce();
    const calls = (fetchFn as unknown as { mock: { calls: unknown[] } }).mock.calls.length;
    await expect(api.listProjects()).rejects.toMatchObject({ code: "unverified" });
    expect((fetchFn as unknown as { mock: { calls: unknown[] } }).mock.calls.length).toBe(calls);
  });

  it("Risk 7: doğrulama 401 → 'doğrulanamadı'; token o sunucuya bir daha gönderilmez (reset'e kadar)", async () => {
    const s = setup(["SAHTE", "T2"], new Set(["T2"]));
    const err = await s.api.listRuns().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiRequestError);
    expect(err).toMatchObject({ status: 401 });
    expect(s.provider.state).toBe("unverified");
    expect(s.onChange).toHaveBeenLastCalledWith(null, "unverified");
    // Token yalnız doğrulama isteğinde gitti; /api/runs'a hiç gönderilmedi.
    expect(s.seen.filter((r) => r.auth.includes("SAHTE")).map((r) => r.url)).toEqual(["/api/projects"]);
    const before = s.seen.length;
    await expect(s.api.listRuns()).rejects.toMatchObject({ code: "unverified" });
    await expect(s.provider.get()).rejects.toMatchObject({ code: "unverified" });
    expect(s.seen.length).toBe(before);
    expect(s.readToken).toHaveBeenCalledOnce();
    // Daemon ready/restart olayı → reset: yeniden okunur ve doğrulanır.
    s.provider.reset();
    await expect(s.api.listRuns()).resolves.toEqual([{ id: "p1" }]);
    expect(s.api.currentToken()).toBe("T2");
  });

  it("refresh başarısızsa (daemon geçici kapalı) eski token korunur; başarıda yenisiyle değişir", async () => {
    const valid = new Set(["T1"]);
    const s = setup(["T1"], valid); // ikinci readToken hata atar (health yanıt vermiyor)
    expect(await s.provider.get()).toBe("T1");
    await expect(s.provider.refresh()).resolves.toBeNull();
    expect(s.provider.current()).toBe("T1"); // koşu WS'leri token'sız bağlanmaz
    expect(s.provider.state).toBe("ok");
    expect(s.readToken).toHaveBeenCalledTimes(2);
    // Ağ hatası da eski token'ı silmez.
    const failing = vi.fn(async () => {
      throw new TypeError("bağlantı reddedildi");
    }) as unknown as typeof fetch;
    const p2 = new TauriTokenProvider({ baseUrl: "http://x", fetch: failing, readToken: async () => "T9" });
    (p2 as unknown as { tok: string; st: string }).tok = "T1";
    (p2 as unknown as { tok: string; st: string }).st = "ok";
    await expect(p2.refresh()).resolves.toBeNull();
    expect(p2.current()).toBe("T1");
    // Yeni token okunup doğrulanınca değişir.
    s.readToken.mockImplementationOnce(async () => "T2");
    valid.add("T2");
    await expect(s.provider.refresh()).resolves.toBe("T2");
    expect(s.provider.current()).toBe("T2");
    expect(s.onChange).toHaveBeenLastCalledWith("T2", "ok");
  });

  it("refresh doğrulamada 401 → reject token'ı temizler (doğrulanamadı)", async () => {
    const valid = new Set(["T1"]);
    const s = setup(["T1", "X"], valid);
    await s.provider.get();
    await expect(s.provider.refresh()).resolves.toBeNull();
    expect(s.provider.state).toBe("unverified");
    expect(s.provider.current()).toBeNull();
  });

  it("daemon_token hatası daemon_unavailable olarak yüzeye çıkar; kalıcı karar verilmez", async () => {
    const s = setup([], new Set(["T1"]));
    await expect(s.api.listRuns()).rejects.toMatchObject({ status: 0, code: "daemon_unavailable" });
    expect(s.provider.state).toBe("idle");
    expect(s.seen).toEqual([]);
  });

  it("eşzamanlı istekler tek token okuması/doğrulaması paylaşır", async () => {
    const s = setup(["T1"], new Set(["T1"]));
    await Promise.all([s.api.listRuns(), s.api.listProjects(), s.api.labModels().catch(() => null)]);
    expect(s.readToken).toHaveBeenCalledOnce();
    expect(s.seen.filter((r) => r.url === "/api/projects").length).toBe(2); // 1 doğrulama + 1 istek
  });

  it("token console'a ve storage'a yazılmaz", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((k) =>
      vi.spyOn(console, k).mockImplementation(() => undefined),
    );
    const valid = new Set(["GIZLI1"]);
    const s = setup(["GIZLI1", "GIZLI2", "GIZLI3"], valid);
    await s.api.listRuns();
    valid.clear();
    valid.add("GIZLI2");
    await s.api.listRuns();
    valid.clear();
    await s.api.listRuns().catch(() => undefined);
    for (const spy of spies) {
      for (const args of spy.mock.calls) expect(JSON.stringify(args)).not.toMatch(/GIZLI/);
    }
    const dump = JSON.stringify({ ...sessionStorage }) + JSON.stringify({ ...localStorage });
    expect(dump).not.toMatch(/GIZLI/);
  });
});
