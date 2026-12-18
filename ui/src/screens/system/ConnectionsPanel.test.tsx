import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { ApiContext } from "../../hooks";
import { expectEnglishUi, useEnglish } from "../../test/en";
import { ConnectionsPanel } from "./ConnectionsPanel";

function res(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const CLI = (over: Record<string, unknown>) => ({
  id: "claude",
  label: "x",
  driver: "claude_code_cli",
  binary: "claude",
  installed: false,
  version: null,
  auth: "unknown",
  install_hint: "npm i -g @anthropic-ai/claude-code && claude login",
  login_hint: "claude login",
  note: null,
  suggested_models: {},
  available_models: [],
  configured_as: [],
  ...over,
});

const DETECTION = {
  clis: [
    CLI({ id: "claude", installed: true, version: "2.0.1", configured_as: ["claude_cli"] }),
    CLI({ id: "codex", driver: "openai_codex_cli", binary: "codex", install_hint: "npm i -g @openai/codex && codex login" }),
    CLI({
      id: "agy",
      driver: "google_antigravity_cli",
      binary: "agy",
      installed: true,
      version: "agy 0.1",
      auth: "signed_out",
      login_hint: "agy login",
      install_hint: "curl -fsSL https://antigravity.google/cli/install.sh | bash && agy login",
    }),
    CLI({ id: "gemini", driver: "google_gemini_cli", binary: "gemini" }),
  ],
  local_servers: [
    { id: "ollama", label: "Ollama", base_url: "http://127.0.0.1:11434/v1", reachable: true, models: ["qwen2.5-coder:7b", "phi"], configured_as: [], detail: "" },
    { id: "lmstudio", label: "LM Studio", base_url: "http://127.0.0.1:1234/v1", reachable: false, models: [], configured_as: [], detail: "ConnectError" },
  ],
};
const LIST = {
  providers: [
    { name: "claude_cli", driver: "claude_code_cli", kind: "cli", source: "config", models: { sonnet: "x" }, removable: false },
    { name: "local_old", driver: "openai_compatible_http", kind: "local", source: "overlay", base_url: "http://127.0.0.1:1/v1", models: { a: "a" }, thinking: false, max_tokens: 256, removable: true },
  ],
  overlay_errors: [],
  restart_pending: false,
};

function setup(extra?: (u: string, init?: RequestInit) => Response | undefined) {
  const calls: { method: string; url: string; body?: unknown }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ method, url: u, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const r = extra?.(u, init);
    if (r) return r;
    if (u.includes("/api/system/providers/detect")) return res(200, DETECTION);
    if (u.endsWith("/api/system/providers") && method === "GET") return res(200, LIST);
    return res(200, {});
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  render(
    <ApiContext.Provider value={client}>
      <ConnectionsPanel />
    </ApiContext.Provider>,
  );
  return { calls };
}

describe("ConnectionsPanel", () => {
  beforeEach(() => localStorage.clear());

  it("abonelikleri durum rozetleri ve kopyalanabilir komutlarla gösterir", async () => {
    setup();
    const agy = await screen.findByTestId("cli-agy");
    expect(within(agy).getByText("Oturum kapalı")).toBeInTheDocument();
    expect(within(agy).getByText("agy login")).toBeInTheDocument();
    expect(within(screen.getByTestId("cli-claude")).getByText("Bağlı")).toBeInTheDocument();
    const codex = screen.getByTestId("cli-codex");
    expect(within(codex).getByText("Kurulu değil")).toBeInTheDocument();
    expect(within(codex).getByText(/npm i -g @openai\/codex/)).toBeInTheDocument();
    expect(within(codex).getByRole("button", { name: "Codex bağla" })).toBeDisabled();
    // Gemini kişisel hesaplar için artık çalışmıyor; Antigravity'ye yönlendirir.
    expect(within(screen.getByTestId("cli-gemini")).getByText(/Antigravity CLI kullanın/)).toBeInTheDocument();
  });

  it("Antigravity 'Bağla' katmana yazar ve yeniden başlatma bandı çıkar; yönlendirme örneği gösterilir", async () => {
    const { calls } = setup((u, init) => {
      if (u.endsWith("/api/system/providers") && init?.method === "POST")
        return res(201, { provider: { name: "antigravity_cli", driver: "google_antigravity_cli", kind: "cli", source: "overlay", models: {}, removable: true }, restart_required: true, routing_snippet: "# Optional\n#   triage: x", hints: [] });
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: "Antigravity CLI bağla" }));
    expect(await screen.findByTestId("restart-banner")).toHaveTextContent("Yeniden başlatma gerekiyor");
    expect(screen.getByTestId("restart-banner")).toHaveTextContent("aios serve"); // tarayıcıda yönerge
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toMatchObject({ name: "antigravity_cli", kind: "cli", driver: "google_antigravity_cli" });
    expect(screen.getByTestId("routing-snippet")).toHaveTextContent("# Optional");
  });

  it("yerel sunucu: modeller onay kutusuyla seçilir; seçmeden Bağla kapalı", async () => {
    const { calls } = setup((u, init) => {
      if (u.endsWith("/api/system/providers") && init?.method === "POST")
        return res(201, { provider: { name: "local_ollama", driver: "openai_compatible_http", kind: "local", source: "overlay", models: {}, removable: true }, restart_required: false, hints: [] });
      return undefined;
    });
    const box = await screen.findByTestId("server-ollama");
    const connect = within(box).getByRole("button", { name: "Ollama bağla" });
    expect(connect).toBeDisabled();
    fireEvent.click(within(box).getByLabelText("qwen2.5-coder:7b"));
    expect(connect).toBeEnabled();
    fireEvent.click(connect);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({
      name: "local_ollama",
      kind: "local",
      base_url: "http://127.0.0.1:11434/v1",
      model_ids: ["qwen2.5-coder:7b"],
    });
    expect(within(screen.getByTestId("server-lmstudio")).getByText("Çalışmıyor")).toBeInTheDocument();
  });

  it("yerel ayarlar kapalı modunu gösterir, model adını korur ve varsayılana döner", async () => {
    const { calls } = setup();
    const box = within(await screen.findByTestId("provider-local_old"));
    const mode = box.getByLabelText("Düşünme modu");
    const tokens = box.getByLabelText("Maksimum çıktı tokenı");
    expect(mode).toHaveValue("false");
    expect(tokens).toHaveValue(256);
    fireEvent.change(tokens, { target: { value: "0" } });
    fireEvent.click(box.getByRole("button", { name: "Kaydet" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.change(mode, { target: { value: "" } });
    fireEvent.change(tokens, { target: { value: "" } });
    fireEvent.click(box.getByRole("button", { name: "Kaydet" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({
      name: "local_old", models: { a: "a" }, thinking: null, max_tokens: null,
    }));
  });

  it("elle girilen adres taranır (scan_url)", async () => {
    const { calls } = setup();
    await screen.findByTestId("server-ollama");
    fireEvent.change(screen.getByLabelText("Başka bir yerel adres"), { target: { value: "http://127.0.0.1:5000/v1" } });
    fireEvent.click(screen.getByRole("button", { name: "Tara" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("scan_url=http%3A%2F%2F127.0.0.1%3A5000%2Fv1"))).toBe(true));
  });

  it("bağlı olanlar: config.yaml girdisi salt okunur, katman girdisi denetlenir ve kaldırılır", async () => {
    const { calls } = setup((u, init) => {
      if (u.endsWith("/providers/local_old/check")) return res(200, { name: "local_old", status: "fail", detail: "local server unreachable" });
      if (u.endsWith("/providers/local_old") && init?.method === "DELETE") return res(200, { restart_required: true, hints: [] });
      return undefined;
    });
    const cfg = await screen.findByTestId("provider-claude_cli");
    expect(within(cfg).getByText(/salt okunur/)).toBeInTheDocument();
    expect(within(cfg).queryByRole("button", { name: /kaldır/ })).toBeNull();
    const old = screen.getByTestId("provider-local_old");
    fireEvent.click(within(old).getByRole("button", { name: "local_old denetle" }));
    expect(await within(old).findByText(/Çalışmıyor/)).toBeInTheDocument();
    fireEvent.click(within(old).getByRole("button", { name: "local_old kaldır" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(await screen.findByTestId("restart-banner")).toBeInTheDocument();
  });

  it("config.yaml adı çakışması dostça gösterilir", async () => {
    setup((u, init) =>
      u.endsWith("/api/system/providers") && init?.method === "POST" ? res(409, { code: "provider_in_config", message: "x" }) : undefined,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Antigravity CLI bağla" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("config.yaml içinde tanımlı");
  });
});

describe("ConnectionsPanel (İngilizce)", () => {
  useEnglish();
  it("ham anahtar ve Türkçe harf sızmaz", async () => {
    setup();
    await screen.findByTestId("cli-agy");
    expectEnglishUi();
    expect(screen.getByRole("button", { name: "Connect Antigravity CLI" })).toBeEnabled();
  });
});
