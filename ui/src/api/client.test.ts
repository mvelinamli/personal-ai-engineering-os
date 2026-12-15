import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiRequestError, clearToken, getToken, qs, setToken } from "./client";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("ApiClient", () => {
  it("Bearer token gönderir ve JSON döndürür", async () => {
    const fetchFn = vi.fn(async () => json(200, [{ id: "p1" }]));
    const c = new ApiClient({ baseUrl: "http://x:1/", token: () => "tok", fetch: fetchFn });
    const res = await c.listProjects();
    expect(res).toEqual([{ id: "p1" }]);
    const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://x:1/api/projects");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("ApiError gövdesini ApiRequestError'a çevirir", async () => {
    const c = new ApiClient({
      baseUrl: "http://x",
      token: () => "t",
      fetch: async () => json(409, { code: "conflict", message: "karar beklenmiyor" }),
    });
    const err = await c.merge("r1").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiRequestError);
    expect(err).toMatchObject({ status: 409, code: "conflict", message: "karar beklenmiyor" });
  });

  it("ApiError olmayan gövdede http_<durum> kodu üretir", async () => {
    const c = new ApiClient({
      baseUrl: "http://x",
      token: () => "t",
      fetch: async () => new Response("<html>kötü</html>", { status: 502 }),
    });
    await expect(c.listProjects()).rejects.toMatchObject({ status: 502, code: "http_502" });
  });

  it("401'de onUnauthorized çağrılır", async () => {
    const onUnauthorized = vi.fn();
    const c = new ApiClient({
      baseUrl: "http://x",
      token: () => "t",
      onUnauthorized,
      fetch: async () => json(401, { code: "unauthorized", message: "geçerli token gerekli" }),
    });
    await expect(c.listProjects()).rejects.toMatchObject({ isUnauthorized: true });
    expect(onUnauthorized).toHaveBeenCalledOnce();
  });

  it("ağ hatasını network koduyla sarar", async () => {
    const c = new ApiClient({
      baseUrl: "http://x",
      token: () => null,
      fetch: async () => {
        throw new TypeError("Failed to fetch");
      },
    });
    await expect(c.listProjects()).rejects.toMatchObject({ status: 0, code: "network" });
  });

  it("204'te undefined döner", async () => {
    const c = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: async () => new Response(null, { status: 204 }) });
    await expect(c.deleteProject("p")).resolves.toBeUndefined();
  });

  it("systemDoctor / systemBootstrap / initProject doğru uç ve gövdeyle çağrılır", async () => {
    const fetchFn = vi.fn(async (url: string) => {
      if (url.endsWith("/api/system/doctor")) return json(200, { overall_status: "ready", checks: [] });
      if (url.endsWith("/api/system/bootstrap")) {
        return json(200, { created_files: ["/h/.aios/config.yaml"], skipped_files: [], mode: "normal", hints: [], restart_required: false, blocked: false });
      }
      return json(200, { project_name: "p", detected_language: "python", created_files: [], detected_gates: [], skipped_files: [], git_initialized: false, registered: true, hints: [] });
    });
    const c = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as unknown as typeof fetch });
    await expect(c.systemDoctor()).resolves.toMatchObject({ overall_status: "ready" });
    await expect(c.systemBootstrap()).resolves.toMatchObject({ mode: "normal", restart_required: false });
    await expect(c.initProject({ project_path: "/r", init_git_if_missing: true })).resolves.toMatchObject({ registered: true });
    const calls = fetchFn.mock.calls as unknown as [string, RequestInit][];
    expect(calls.map(([u, i]) => `${i.method} ${u}`)).toEqual([
      "GET http://x/api/system/doctor",
      "POST http://x/api/system/bootstrap",
      "POST http://x/api/projects/init",
    ]);
    expect(JSON.parse(calls[2]![1].body as string)).toEqual({ project_path: "/r", init_git_if_missing: true });
    expect(new Headers(calls[0]![1].headers).get("authorization")).toBe("Bearer t");
  });

  it("503 setup_required ApiError olarak yüzeye çıkar", async () => {
    const c = new ApiClient({
      baseUrl: "http://x",
      token: () => "t",
      fetch: async () => json(503, { code: "setup_required", message: "kurulum gerekli" }),
    });
    await expect(c.listProjects()).rejects.toMatchObject({ status: 503, code: "setup_required" });
  });

  it("listRuns çıplak RunSummary[] döndürür ve süzgeci sorguya yazar", async () => {
    const fetchFn = vi.fn(async () => json(200, [{ run_id: "r1", state: "COMPLETED", request: "x", task_count: 2 }]));
    const c = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn });
    await expect(c.listRuns({ project_id: "p1" })).resolves.toHaveLength(1);
    expect((fetchFn.mock.calls[0] as unknown as [string])[0]).toBe("http://x/api/runs?project_id=p1");
  });

  it("taskDiff TaskDiffResponse döndürür", async () => {
    const body = { diff: "D", files: [{ path: "a.py", added: 3, deleted: 1 }], truncated: true };
    const c = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: async () => json(200, body) });
    await expect(c.taskDiff("r", "t")).resolves.toEqual(body);
  });

  it("lab: models {models:[...]} açar, executions {items,total,limit,offset} döndürür", async () => {
    const row = { provider: "p", model_name: "m", role: "worker", calls: 1 };
    const page = { items: [], total: 0, limit: 50, offset: 0 };
    const fetchFn = vi.fn(async (url: string | URL | Request) =>
      String(url).includes("models") ? json(200, { models: [row] }) : json(200, page),
    );
    const c = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
    await expect(c.labModels()).resolves.toEqual([row]);
    await expect(c.labExecutions({ limit: 50, offset: 0 })).resolves.toEqual(page);
    expect((fetchFn.mock.calls[1] as unknown as [string])[0]).toBe("http://x/api/lab/executions?limit=50&offset=0");
  });

  it("karar uçları doğru yol ve gövdeyle çağrılır (202 RunActionResponse)", async () => {
    const ack = { run_id: "r1", action: "skip_task", accepted: true };
    const fetchFn = vi.fn(async () => json(202, ack));
    const c = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn });
    await c.approvePlan("r1");
    await c.revisePlan("r1", "daha küçük");
    await expect(c.rejectPlan("r1")).resolves.toEqual(ack);
    await c.resolveTask("r1", "T1", { action: "switch_profile_retry", profile_override: "coder_heavy" });
    await c.resolveTask("r1", "T1", { action: "skip_task", profile_override: null });
    await c.merge("r1");
    await c.abort("r1");
    const calls = fetchFn.mock.calls as unknown as [string, RequestInit][];
    expect(calls.map(([u, i]) => `${i.method} ${u.replace("http://x", "")}`)).toEqual([
      "POST /api/runs/r1/plan/approve",
      "POST /api/runs/r1/plan/revise",
      "POST /api/runs/r1/plan/reject",
      "POST /api/runs/r1/tasks/T1/resolve",
      "POST /api/runs/r1/tasks/T1/resolve",
      "POST /api/runs/r1/merge",
      "POST /api/runs/r1/abort",
    ]);
    expect(calls[0]![1].body).toBe("{}");
    expect(calls[1]![1].body).toBe(JSON.stringify({ feedback: "daha küçük" }));
    expect(calls[2]![1].body).toBeUndefined();
    expect(calls[3]![1].body).toBe(JSON.stringify({ action: "switch_profile_retry", profile_override: "coder_heavy" }));
    expect(calls[4]![1].body).toBe(JSON.stringify({ action: "skip_task" }));
  });
});

describe("yardımcılar", () => {
  it("qs boş değerleri atar", () => {
    expect(qs({ a: "1", b: undefined, c: "", d: 0 })).toBe("?a=1&d=0");
    expect(qs({})).toBe("");
  });
});

describe("token kaynağı", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    sessionStorage.clear();
  });

  it("geliştirmede env token'ı kullanır; girilen token env'den önce gelir", () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_AIOS_TOKEN", "ENV_TOK");
    expect(getToken()).toBe("ENV_TOK");
    setToken(" USER_TOK ");
    expect(getToken()).toBe("USER_TOK");
  });

  it("401 sonrası (clearToken) env token oturum boyunca yok sayılır", () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_AIOS_TOKEN", "ENV_TOK");
    clearToken();
    expect(getToken()).toBeNull();
    setToken("YENI");
    expect(getToken()).toBe("YENI");
  });

  it("production'da (DEV=false) env token hiç okunmaz", () => {
    vi.stubEnv("DEV", false);
    vi.stubEnv("VITE_AIOS_TOKEN", "ENV_TOK");
    expect(getToken()).toBeNull();
  });
});
