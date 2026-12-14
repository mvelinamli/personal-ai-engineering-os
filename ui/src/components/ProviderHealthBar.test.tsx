import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { OSEvent, ProviderHealthList, ProviderHealthView } from "../api/types";
import { ApiContext } from "../hooks";
import {
  EVENT_REFRESH_DEBOUNCE_MS,
  EXPIRY_GRACE_MS,
  EXPIRY_REFETCH_MIN_GAP_MS,
  HEALTH_POLL_MS,
  isCircuitEvent,
  ProviderHealthBar,
} from "./ProviderHealthBar";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const CLIENT_NOW = new Date("2026-12-14T10:00:00Z");

const pv = (over: Partial<ProviderHealthView> = {}): ProviderHealthView => ({
  provider: "claude",
  driver: "claude_code_cli",
  model_family: "anthropic",
  state: "closed",
  reason: "none",
  quota_scope: null,
  cooldown_until: null,
  cooldown_remaining_sec: null,
  permanent: false,
  active: true,
  binary_found: true,
  last_error: "",
  updated_at: null,
  ...over,
});

const list = (providers: ProviderHealthView[], server_time = CLIENT_NOW.toISOString()): ProviderHealthList => ({
  server_time,
  providers,
});

const ev = (
  seq_id: number,
  event_type: OSEvent["event_type"],
  payload: Record<string, unknown> = {},
  run_id = "r",
): OSEvent => ({
  seq_id,
  timestamp: "2026-12-14T10:00:00Z",
  run_id,
  task_id: null,
  event_type,
  payload,
});

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

function setup(initial: ProviderHealthList, onOther?: Handler) {
  // skewMs verilirse server_time her yanıtta (sahte) istemci saati + skewMs olur (sunucu saati akar).
  // queue doluysa her GET sıradakini döndürür (sonra health'e döner).
  const state = {
    health: initial as ProviderHealthList | Error,
    skewMs: null as number | null,
    queue: [] as ProviderHealthList[],
  };
  const calls: { method: string; url: string }[] = [];
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ method, url: u });
    if (method === "GET" && u.endsWith("/api/providers/health")) {
      const queued = state.queue.shift();
      if (queued) return json(200, queued);
      if (state.health instanceof Error) throw state.health;
      if (state.skewMs === null) return json(200, state.health);
      return json(200, { ...state.health, server_time: new Date(Date.now() + state.skewMs).toISOString() });
    }
    if (onOther) return onOther(u, init);
    return json(404, { code: "not_found", message: "yok" });
  });
  const client = new ApiClient({ baseUrl: "http://x", token: () => "t", fetch: fetchFn as typeof fetch });
  const ui = (events: OSEvent[] = [], runId?: string | null) => (
    <ApiContext.Provider value={client}>
      <ProviderHealthBar events={events} runId={runId} />
    </ApiContext.Provider>
  );
  const gets = () => calls.filter((c) => c.method === "GET" && c.url.endsWith("/api/providers/health")).length;
  return { state, calls, ui, gets };
}

/** Zamanlayıcıları ilerletir ve bekleyen fetch/promise zincirlerini boşaltır. */
async function tick(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** Rozetin li içindeki sr-only durum metni (eski aria-label ile aynı bilgi). */
function srLabel(text: string | RegExp) {
  return screen.getByText(text, { selector: "li > .sr-only" });
}

/** sr-only durum metni verilen rozetin li öğesi. */
function badgeOf(text: string) {
  const li = srLabel(text).closest("li");
  if (!li) throw new Error("li yok");
  return li;
}

function setVisibility(v: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => v });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(CLIENT_NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  setVisibility("visible");
});

describe("ProviderHealthBar geri sayım", () => {
  it("sunucu saatine göre geri sayar (istemci saati 5 dk geride) ve süre dolunca yeniden çeker", async () => {
    // Sunucu 10:05:00 diyor, devre 10:05:45'te kapanır → 45 sn kalır (istemci saatiyle 5:45 değil).
    // Bitiş anı (45 sn) yoklama anlarına (30/60 sn) denk gelmez: yeniden çekme bitişten gelir.
    const { state, ui, gets } = setup(
      list(
        [
          pv({
            provider: "gemini",
            driver: "google_gemini_cli",
            model_family: "google",
            state: "open",
            reason: "quota_limit",
            quota_scope: "window",
            cooldown_until: "2026-12-14T10:05:45Z",
            cooldown_remaining_sec: 45,
            active: false,
          }),
        ],
        "2026-12-14T10:05:00Z",
      ),
    );
    state.skewMs = 5 * 60_000;
    render(ui());
    await tick();
    expect(screen.getByTestId("countdown")).toHaveTextContent("0:45");
    expect(srLabel(/gemini: kota penceresi, 0:45 kaldı/)).toBeInTheDocument();

    await tick(1000);
    expect(screen.getByTestId("countdown")).toHaveTextContent("0:44");
    await tick(30_000); // t=31 sn; 30 sn yoklaması sunucu saatiyle yeniden hizalar
    expect(gets()).toBe(2);
    expect(screen.getByTestId("countdown")).toHaveTextContent("0:14");
    await tick(14_000); // t=45 sn: süre doldu, fark payı henüz geçmedi
    expect(screen.getByTestId("countdown")).toHaveTextContent("0:00");
    expect(gets()).toBe(2);

    state.health = list([
      pv({ provider: "gemini", driver: "google_gemini_cli", state: "half_open", reason: "quota_limit", quota_scope: "window" }),
    ]);
    await tick(EXPIRY_GRACE_MS);
    expect(gets()).toBe(3);
    expect(screen.queryByTestId("countdown")).toBeNull();
    expect(srLabel("gemini: deneniyor")).toBeInTheDocument();
  });

  it("cooldown_until yoksa cooldown_remaining_sec yanıt anından sayılır", async () => {
    const { ui } = setup(
      list([pv({ state: "open", reason: "unavailable", cooldown_remaining_sec: 3700, active: false })]),
    );
    render(ui());
    await tick();
    expect(screen.getByTestId("countdown")).toHaveTextContent("1:01:40");
    expect(srLabel(/claude: ulaşılamıyor/)).toBeInTheDocument();
  });
});

describe("ProviderHealthBar yoklama", () => {
  it("30 sn'de bir sorgular; sekme gizliyken durur, görünür olunca hemen sorgular", async () => {
    const { ui, gets } = setup(list([pv()]));
    render(ui());
    await tick();
    expect(gets()).toBe(1);
    expect(srLabel("claude: sağlıklı")).toBeInTheDocument();
    await tick(HEALTH_POLL_MS - 1);
    expect(gets()).toBe(1);
    await tick(1);
    expect(gets()).toBe(2);
    await tick(HEALTH_POLL_MS);
    expect(gets()).toBe(3);

    act(() => setVisibility("hidden"));
    await tick(HEALTH_POLL_MS * 3);
    expect(gets()).toBe(3);

    act(() => setVisibility("visible"));
    await tick();
    expect(gets()).toBe(4);
  });
});

describe("ProviderHealthBar olayla anında yenileme", () => {
  it("quota.circuit_opened ve pool.circuit_* yenilemeyi tetikler; diğer olaylar ve ilk geçmiş tetiklemez", async () => {
    const history = [ev(1, "quota.circuit_opened", { provider: "claude" })];
    const { ui, gets } = setup(list([pv()]));
    const { rerender } = render(ui(history));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(1); // ilk yükleme; bağlanırken gelen geçmiş ayrıca çekilmez

    // Devre olayı olmayan havuz olayı (pool.fallback) ve sıradan ilerleme → yenileme yok.
    const e2 = [...history, ev(2, "task.progress", { type: "pool.fallback", provider: "claude" }), ev(3, "task.progress", { summary: "x" })];
    rerender(ui(e2));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(1);

    // pool.circuit_opened (task.progress köprüsü) → anında yenileme.
    const e3 = [...e2, ev(4, "task.progress", { type: "pool.circuit_opened", provider: "claude", reason: "auth_error" })];
    rerender(ui(e3));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(2);

    // Aynı olay listesi yeniden çizilince tekrar tetiklenmez.
    rerender(ui([...e3]));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(2);

    // quota.circuit_opened + pool.circuit_half_open aynı partide → tek istek.
    const e4 = [...e3, ev(5, "quota.circuit_opened", { provider: "claude" }), ev(6, "task.progress", { type: "pool.circuit_half_open" })];
    rerender(ui(e4));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(3);
  });

  it("isCircuitEvent sınıflandırması", () => {
    expect(isCircuitEvent(ev(1, "quota.circuit_opened"))).toBe(true);
    expect(isCircuitEvent(ev(1, "task.progress", { type: "pool.circuit_closed" }))).toBe(true);
    expect(isCircuitEvent(ev(1, "task.progress", { type: "pool.skipped" }))).toBe(false);
    expect(isCircuitEvent(ev(1, "task.progress", { kind: "message" }))).toBe(false);
    expect(isCircuitEvent(ev(1, "run.completed", { type: "pool.circuit_opened" }))).toBe(false);
  });
});

describe("ProviderHealthBar sıfırlama", () => {
  const permanent = pv({
    provider: "gemini",
    driver: "google_gemini_cli",
    model_family: "google",
    state: "open",
    reason: "auth_error",
    permanent: true,
    active: false,
    last_error: "login required",
  });

  it("onaylanınca POST /reset gönderir ve listeyi yeniler", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    const { state, calls, ui, gets } = setup(list([permanent]), (u, init) => {
      if (init?.method === "POST" && u.endsWith("/api/providers/gemini/reset"))
        return json(200, pv({ provider: "gemini", driver: "google_gemini_cli" }));
      return json(500, {});
    });
    render(ui());
    await tick();
    expect(gets()).toBe(1);
    state.health = list([pv({ provider: "gemini", driver: "google_gemini_cli" })]);
    fireEvent.click(screen.getByRole("button", { name: "gemini devresini sıfırla" }));
    await tick();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(calls.filter((c) => c.method === "POST").map((c) => c.url)).toEqual([
      "http://x/api/providers/gemini/reset",
    ]);
    expect(gets()).toBe(2);
    expect(srLabel("gemini: sağlıklı")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /sıfırla/ })).toBeNull();
  });

  it("onay verilmezse istek gönderilmez", async () => {
    vi.stubGlobal("confirm", vi.fn(() => false));
    const { calls, ui } = setup(list([permanent]));
    render(ui());
    await tick();
    fireEvent.click(screen.getByRole("button", { name: "gemini devresini sıfırla" }));
    await tick();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("sıfırlama hatası gösterilir", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    const { ui } = setup(list([permanent]), () => json(404, { code: "not_found", message: "bilinmeyen sağlayıcı: gemini" }));
    render(ui());
    await tick();
    fireEvent.click(screen.getByRole("button", { name: "gemini devresini sıfırla" }));
    await tick();
    expect(screen.getByRole("alert")).toHaveTextContent("gemini: bilinmeyen sağlayıcı: gemini [not_found]");
  });
});

describe("ProviderHealthBar gösterim", () => {
  it("süresiz açık: 'giriş gerekli — elle sıfırla' + Sıfırla; kurulu değil gösterimi", async () => {
    const { ui } = setup(
      list([
        pv({
          provider: "gemini",
          driver: "google_gemini_cli",
          state: "open",
          reason: "auth_error",
          permanent: true,
          active: false,
        }),
        pv({ provider: "codex", driver: "openai_codex_cli", binary_found: false }),
        pv({ provider: "local", driver: "openai_compatible_http", binary_found: null }),
      ]),
    );
    render(ui());
    await tick();
    const gem = badgeOf("gemini: giriş gerekli — elle sıfırla");
    expect(gem).toHaveTextContent("giriş gerekli — elle sıfırla");
    expect(screen.getByRole("button", { name: "gemini devresini sıfırla" })).toHaveTextContent("Sıfırla");
    expect(screen.queryByTestId("countdown")).toBeNull();

    const codex = badgeOf("codex: sağlıklı, kurulu değil");
    expect(codex).toHaveTextContent("kurulu değil");
    expect(screen.queryByRole("button", { name: "codex devresini sıfırla" })).toBeNull();
    // binary_found=null (CLI olmayan sürücü) "kurulu değil" sayılmaz.
    expect(badgeOf("local: sağlıklı")).not.toHaveTextContent("kurulu değil");
  });

  it("yarı açık sağlayıcı 'deneniyor' ve Sıfırla gösterir", async () => {
    const { ui } = setup(list([pv({ state: "half_open", reason: "unavailable" })]));
    render(ui());
    await tick();
    expect(badgeOf("claude: deneniyor")).toHaveTextContent("deneniyor");
    expect(screen.getByRole("button", { name: "claude devresini sıfırla" })).toBeInTheDocument();
  });

  it("ağ hatası uyarı olarak gösterilir; sonraki başarılı yoklamada kalkar", async () => {
    const { state, ui } = setup(list([pv()]));
    state.health = new TypeError("Failed to fetch");
    render(ui());
    await tick();
    expect(screen.getByRole("alert")).toHaveTextContent("Sağlayıcı durumu alınamadı: Daemon'a ulaşılamadı");
    expect(screen.getByRole("alert")).toHaveTextContent("[network]");
    state.health = list([pv()]);
    await tick(HEALTH_POLL_MS);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(srLabel("claude: sağlıklı")).toBeInTheDocument();
  });
});

describe("ProviderHealthBar düzeltme turu (Faz 6C E)", () => {
  const openGemini = (over: Partial<ProviderHealthView> = {}) =>
    pv({
      provider: "gemini",
      driver: "google_gemini_cli",
      model_family: "google",
      state: "open",
      reason: "quota_limit",
      quota_scope: "window",
      cooldown_until: "2026-12-14T10:00:10Z",
      cooldown_remaining_sec: 10,
      active: false,
      ...over,
    });

  it("geçmiş boş listeden sonra parti olarak gelir: o parti tetiklemez, sonraki yeni olay tetikler", async () => {
    const { ui, gets } = setup(list([pv()]));
    const { rerender } = render(ui([], "r"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(1);

    // useRunView geçmişi `after_seq=0` ile sonradan doldurur.
    const history = [ev(10, "quota.circuit_opened"), ev(11, "task.progress", { type: "pool.circuit_closed" })];
    rerender(ui(history, "r"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(1);

    rerender(ui([...history, ev(12, "task.progress", { type: "pool.circuit_opened" })], "r"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(2);
  });

  it("koşu değişince yeni koşunun ilk partisi yeniden referans olur", async () => {
    const { ui, gets } = setup(list([pv()]));
    const { rerender } = render(ui([ev(1, "task.progress", { summary: "a" }, "r1")], "r1"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(1);

    // Aynı çizimde runId yeni, olaylar hâlâ eski koşunun (useRunView henüz boşaltmadı).
    rerender(ui([ev(1, "task.progress", { summary: "a" }, "r1")], "r2"));
    rerender(ui([], "r2"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    // Yeni koşunun geçmişi (daha büyük seq_id'li devre olayı) tetiklemez.
    const h2 = [ev(50, "quota.circuit_opened", {}, "r2")];
    rerender(ui(h2, "r2"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(1);

    rerender(ui([...h2, ev(51, "quota.circuit_opened", {}, "r2")], "r2"));
    await tick(EVENT_REFRESH_DEBOUNCE_MS);
    expect(gets()).toBe(2);
  });

  it("sunucu sürekli open + geçmiş cooldown_until dönerse sıkı döngü yok (anahtar provider+cooldown_until)", async () => {
    // Sunucu saati akıyor (skew her yanıtta oynar), cooldown_until hep geçmişte ve hep aynı.
    const { state, ui, gets } = setup(list([openGemini({ cooldown_until: "2026-12-14T09:59:00Z", cooldown_remaining_sec: 0 })]));
    state.skewMs = 0;
    render(ui());
    await tick();
    expect(gets()).toBe(2); // açılış + aynı açılış anahtarı için tek süre-dolumu yeniden çekmesi
    await tick(20_000);
    expect(gets()).toBe(2); // skew oynasa da aynı anahtar yeniden tetiklemez
    await tick(HEALTH_POLL_MS);
    expect(gets()).toBe(3); // yalnız 30 sn yoklaması
  });

  it("süre-dolumu yeniden çekmeleri arasında en az 5 sn bekler", async () => {
    // Her yanıtta farklı (geçmiş) cooldown_until → her biri yeni anahtar; fren yine de 5 sn'dir.
    const { state, ui, gets } = setup(list([]));
    state.queue = [
      list([openGemini({ cooldown_until: "2026-12-14T09:59:00Z" })]),
      list([openGemini({ cooldown_until: "2026-12-14T09:59:01Z" })]),
    ];
    state.health = list([openGemini({ cooldown_until: "2026-12-14T09:59:02Z" })]);
    render(ui());
    await tick();
    expect(gets()).toBe(2); // açılış + ilk süre-dolumu çekmesi (t=0); yanıtı yeni anahtar taşır
    await tick(EXPIRY_REFETCH_MIN_GAP_MS - 1000);
    expect(gets()).toBe(2);
    await tick(1000);
    expect(gets()).toBe(3); // t=5 sn
    await tick(EXPIRY_REFETCH_MIN_GAP_MS - 1000);
    expect(gets()).toBe(3);
  });

  it("sekme gizliyken sayaç durur ve süre dolsa da GET atılmaz; görünür olunca tek yükleme", async () => {
    const { state, ui, gets } = setup(list([openGemini()]));
    render(ui());
    await tick();
    expect(screen.getByTestId("countdown")).toHaveTextContent("0:10");
    act(() => setVisibility("hidden"));
    await tick(15_000); // süre + fark payı geçti
    expect(gets()).toBe(1);
    expect(screen.getByTestId("countdown")).toHaveTextContent("0:10"); // sayaç durdu

    state.health = list([pv({ provider: "gemini", driver: "google_gemini_cli", state: "half_open" })]);
    act(() => setVisibility("visible"));
    await tick();
    expect(gets()).toBe(2);
    await tick(2000);
    expect(gets()).toBe(2);
    expect(srLabel("gemini: deneniyor")).toBeInTheDocument();
  });

  it("sıfırlama sürerken düğme kapalıdır, ikinci tıklama ikinci POST göndermez; diğer sağlayıcı etkilenmez", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    let release: (() => void) | null = null;
    const { calls, ui } = setup(
      list([openGemini({ reason: "auth_error", permanent: true, cooldown_until: null }), pv({ state: "half_open" })]),
      (u, init) => {
        if (init?.method === "POST" && u.endsWith("/api/providers/gemini/reset"))
          return new Promise<Response>((res) => {
            release = () => res(json(200, pv({ provider: "gemini" })));
          });
        if (init?.method === "POST") return json(200, pv());
        return json(500, {});
      },
    );
    render(ui());
    await tick();
    const btn = screen.getByRole("button", { name: "gemini devresini sıfırla" });
    fireEvent.click(btn);
    await tick();
    expect(btn).toBeDisabled();
    expect(btn).toHaveTextContent("Sıfırlanıyor…");
    fireEvent.click(btn);
    await tick();
    const claudeBtn = screen.getByRole("button", { name: "claude devresini sıfırla" });
    expect(claudeBtn).toBeEnabled();
    fireEvent.click(claudeBtn); // eşzamanlı ikinci sağlayıcı: gemini'nin meşgul durumu bozulmaz
    await tick();
    expect(btn).toBeDisabled();
    expect(calls.filter((c) => c.method === "POST").map((c) => c.url)).toEqual([
      "http://x/api/providers/gemini/reset",
      "http://x/api/providers/claude/reset",
    ]);
    act(() => release?.());
    await tick();
    expect(btn).toBeEnabled();
  });

  it("sıfırlama hatası hemen ardındaki yenilemede kalır, sonraki başarılı yüklemede temizlenir", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    const perm = openGemini({ reason: "auth_error", permanent: true, cooldown_until: null });
    const { ui, gets } = setup(list([perm]), () => json(500, { code: "internal", message: "patladı" }));
    render(ui());
    await tick();
    fireEvent.click(screen.getByRole("button", { name: "gemini devresini sıfırla" }));
    await tick();
    expect(gets()).toBe(2);
    expect(screen.getByRole("alert")).toHaveTextContent("gemini: patladı");
    await tick(HEALTH_POLL_MS);
    expect(gets()).toBe(3);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("sıfırlama hatası ilgili sağlayıcı closed olunca (ilk yenilemede bile) temizlenir", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    const perm = openGemini({ reason: "auth_error", permanent: true, cooldown_until: null });
    const { state, ui } = setup(list([perm]), () => json(500, { code: "internal", message: "patladı" }));
    render(ui());
    await tick();
    state.health = list([pv({ provider: "gemini", driver: "google_gemini_cli" })]);
    fireEvent.click(screen.getByRole("button", { name: "gemini devresini sıfırla" }));
    await tick();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(srLabel("gemini: sağlıklı")).toBeInTheDocument();
  });

  it("durum bilgisi li içinde sr-only metin olarak bulunur (aria-label yok, bilgi kaybı yok)", async () => {
    const { ui } = setup(
      list([openGemini({ cooldown_until: "2026-12-14T10:00:45Z" }), pv({ provider: "codex", driver: "openai_codex_cli", binary_found: false })]),
    );
    render(ui());
    await tick();
    const gem = badgeOf("gemini: kota penceresi, 0:45 kaldı");
    expect(gem).not.toHaveAttribute("aria-label");
    expect(gem).toHaveAttribute("title", "gemini: kota penceresi, 0:45 kaldı");
    // Görünür tekrarlar erişilebilirlik ağacından gizli; düğme erişilebilir kalır.
    expect(within(gem).getByTestId("countdown")).toHaveAttribute("aria-hidden", "true");
    expect(within(gem).getByRole("button", { name: "gemini devresini sıfırla" })).toBeInTheDocument();
    expect(badgeOf("codex: sağlıklı, kurulu değil")).not.toHaveAttribute("aria-label");
  });
});
