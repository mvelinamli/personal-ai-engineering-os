import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OSEvent } from "../api/types";
import type { WsLike } from "../api/ws";
import {
  CLOSE_SERVICE_RESTART,
  EventsStream,
  LONG_BACKOFF_MS,
  MIN_RETRY_MS,
  NO_OPEN_LIMIT,
  RESTART_RETRY_MS,
  STABLE_MS,
  TOKEN_CHANGE_LIMIT,
  type EventsStreamOptions,
} from "./eventsSocket";
import { backlogSpecs, BACKLOG_MAX, mapEvent, newBacklogBudget } from "./rules";

const m = vi.hoisted(() => ({
  isTauri: vi.fn(() => true),
  granted: vi.fn(async () => true),
  request: vi.fn(async () => "granted"),
  send: vi.fn(),
}));
vi.mock("../desktop/bridge", () => ({ isTauri: m.isTauri }));
vi.mock("@tauri-apps/plugin-notification", () => ({
  isPermissionGranted: m.granted,
  requestPermission: m.request,
  sendNotification: m.send,
}));

import { Notifier } from "./Notifier";

class FakeSock implements WsLike {
  onopen: WsLike["onopen"] = null;
  onmessage: WsLike["onmessage"] = null;
  onclose: WsLike["onclose"] = null;
  onerror: WsLike["onerror"] = null;
  closed = false;
  constructor(public url: string) {}
  close() {
    this.closed = true;
  }
  msg(o: unknown) {
    this.onmessage?.({ data: JSON.stringify(o) } as MessageEvent);
  }
  drop(code: number) {
    this.onclose?.({ code } as CloseEvent);
  }
  open() {
    this.onopen?.({} as Event);
  }
}

const ev = (seq_id: number, event_type: OSEvent["event_type"], payload = {}, run_id = "run12345678"): OSEvent => ({
  seq_id,
  timestamp: "t",
  run_id,
  event_type,
  payload,
});

function mk(extra: Partial<EventsStreamOptions> = {}) {
  const socks: FakeSock[] = [];
  const timers: (() => void)[] = [];
  const delays: number[] = [];
  const got: OSEvent[] = [];
  const backlogs: OSEvent[][] = [];
  const sessions: number[] = [];
  const s = new EventsStream({
    httpBase: "http://127.0.0.1:7337",
    token: "tok",
    types: ["run.completed"],
    onEvent: (e) => got.push(e),
    onBacklog: (b, session) => {
      backlogs.push(b);
      sessions.push(session);
    },
    createSocket: (u) => {
      const f = new FakeSock(u);
      socks.push(f);
      return f;
    },
    setTimer: (fn, ms) => {
      delays.push(ms);
      return timers.push(fn);
    },
    clearTimer: () => {},
    ...extra,
  }).start();
  /** Son kurulan zamanlayıcıyı çalıştırır. */
  const fire = () => timers[timers.length - 1]!();
  return { s, socks, timers, delays, got, backlogs, sessions, fire };
}

const flush = () => new Promise((r) => setTimeout(r, 0));
const last = (a: FakeSock[]) => a[a.length - 1]!;

describe("rules", () => {
  it("eşler", () => {
    expect(mapEvent(ev(1, "plan.proposed"))?.title).toBe("Plan onayınızı bekliyor");
    expect(mapEvent(ev(1, "run.ready_to_merge"))?.title).toBe("Birleştirme onayı bekleniyor");
    expect(mapEvent(ev(1, "run.escalation_needed", { reason: "infra" }))?.body).toContain("Altyapı hatası");
    expect(mapEvent(ev(1, "run.completed"))?.title).toBe("Koşu tamamlandı");
    expect(mapEvent(ev(1, "run.interrupted"))?.title).toBe("Koşu yarıda kaldı");
    expect(mapEvent(ev(1, "run.state_changed", { to: "ABORTED" }))?.title).toBe("Koşu iptal edildi");
    expect(mapEvent(ev(1, "run.state_changed", { to: "EXECUTING_TASKS" }))).toBeNull();
    expect(mapEvent(ev(1, "task.progress"))).toBeNull();
  });
  it("konu: gerçek payload anahtarları (plan.summary), yoksa koşu kimliği", () => {
    // core/orchestrator.py: plan.proposed payload'ı {plan: PlanProposal}.
    const plan = { summary: "Login ekle", tasks: [] };
    expect(mapEvent(ev(1, "plan.proposed", { plan }))!.body).toBe("Koşu run12345 · Login ekle");
    // run.completed yalnız {head}; tahmin edilen anahtarlar (title/project) kullanılmaz.
    const done = mapEvent(ev(1, "run.completed", { head: "abc", title: "X", project_name: "Y" }))!;
    expect(done.body).toBe("Koşu run12345");
    expect(mapEvent(ev(1, "run.ready_to_merge", { head: "abc", applied_tasks: ["T1"] }))!.body).toBe(
      "Koşu run12345",
    );
  });
  it("yol içeren özet gövdeye girmez", () => {
    const s = mapEvent(ev(1, "plan.proposed", { plan: { summary: "/Users/x/repo düzelt" } }))!;
    expect(s.body).toBe("Koşu run12345");
    expect(s.body).not.toContain("/");
  });
});

describe("backlogSpecs", () => {
  it("aynı (run_id, event_type) tek bildirim", () => {
    const specs = backlogSpecs([ev(1, "run.interrupted"), ev(2, "run.interrupted"), ev(3, "run.completed"), ev(4, "task.progress")]);
    expect(specs.map((x) => x.title)).toEqual(["Koşu yarıda kaldı", "Koşu tamamlandı"]);
  });
  it(`en fazla ${BACKLOG_MAX}; fazlası tek özet`, () => {
    const evs = Array.from({ length: 8 }, (_, i) => ev(i + 1, "run.interrupted", {}, `run${i}aaaaaa`));
    const specs = backlogSpecs(evs);
    expect(specs).toHaveLength(BACKLOG_MAX);
    expect(specs[BACKLOG_MAX - 1]!.body).toBe("4 koşu güncellendi");
    expect(backlogSpecs(evs.slice(0, BACKLOG_MAX))).toHaveLength(BACKLOG_MAX);
  });
  it("aynı oturum bütçesi partiler arasında paylaşılır: toplam en fazla BACKLOG_MAX", () => {
    const evs = Array.from({ length: 9 }, (_, i) => ev(i + 1, "run.interrupted", {}, `run${i}aaaaaa`));
    const b = newBacklogBudget();
    const a1 = backlogSpecs(evs.slice(0, 3), b);
    const a2 = backlogSpecs([evs[2]!, ...evs.slice(3, 7)], b); // tekrar eden (run2) sayılmaz
    const a3 = backlogSpecs(evs.slice(7), b);
    expect(a1).toHaveLength(3);
    expect(a2.map((x) => x.title)).toEqual(["Koşu yarıda kaldı", "Koşular güncellendi"]);
    expect(a2[1]!.body).toBe("3 koşu güncellendi");
    expect(a3).toHaveLength(0);
    expect(a1.length + a2.length + a3.length).toBe(BACKLOG_MAX);
  });
});

describe("EventsStream", () => {
  it("ilk bağlantıda after_seq yok; hello sonrası yalnız yeni olaylar", () => {
    const { socks, got } = mk();
    expect(socks[0]!.url).not.toContain("after_seq");
    expect(socks[0]!.url).toContain("token=tok");
    socks[0]!.msg({ type: "hello", last_seq: 10 });
    socks[0]!.msg(ev(9, "run.completed"));
    socks[0]!.msg(ev(11, "run.completed"));
    socks[0]!.msg(ev(11, "run.completed"));
    socks[0]!.msg({ type: "ping", last_seq: 11 });
    expect(got.map((e) => e.seq_id)).toEqual([11]);
  });
  it("yeniden bağlanmada son seq ile devam eder, tekrar yok", () => {
    const { socks, timers, got } = mk();
    socks[0]!.msg({ type: "hello", last_seq: 5 });
    socks[0]!.msg(ev(6, "run.completed"));
    socks[0]!.drop(1006);
    timers[0]!();
    expect(socks[1]!.url).toContain("after_seq=6");
    socks[1]!.msg(ev(6, "run.completed"));
    socks[1]!.msg(ev(8, "run.completed"));
    expect(got.map((e) => e.seq_id)).toEqual([6, 8]);
  });
  it("açık soket 1008 ile kapanırsa döngüye girmez; setToken uyandırır", async () => {
    const { s, socks, timers } = mk();
    socks[0]!.open();
    socks[0]!.drop(1008);
    await flush();
    expect(timers).toHaveLength(0);
    expect(socks).toHaveLength(1);
    s.setToken("tok");
    expect(socks).toHaveLength(2);
  });
  it("açılmadan 1006 (el sıkışmada 403): refresh çağrılır, yeni token'la kısa beklemeyle bağlanır", async () => {
    const refreshToken = vi.fn(async () => "yeni");
    const { socks, delays, fire } = mk({ refreshToken });
    socks[0]!.drop(1006);
    await flush();
    expect(refreshToken).toHaveBeenCalledTimes(1);
    expect(delays[delays.length - 1]).toBe(MIN_RETRY_MS);
    fire();
    expect(socks).toHaveLength(2);
    expect(socks[1]!.url).toContain("token=yeni");
  });
  it("token değişmezse açılmadan kapanış döngüsü sınırlı: NO_OPEN_LIMIT sonrası uzun bekleme", async () => {
    const refreshToken = vi.fn(async () => "tok");
    const { socks, delays, fire } = mk({ refreshToken });
    for (let i = 0; i < NO_OPEN_LIMIT; i++) {
      last(socks).drop(1006);
      await flush();
      if (i < NO_OPEN_LIMIT - 1) {
        expect(delays[delays.length - 1]).toBeLessThan(LONG_BACKOFF_MS);
        fire();
      }
    }
    expect(delays[delays.length - 1]).toBe(LONG_BACKOFF_MS);
    expect(refreshToken).toHaveBeenCalledTimes(NO_OPEN_LIMIT);
    expect(socks).toHaveLength(NO_OPEN_LIMIT);
    // refresh null dönse de (token edinilemedi) aynı sınır geçerli
    fire();
    last(socks).drop(1006);
    await flush();
    expect(delays[delays.length - 1]).toBe(LONG_BACKOFF_MS);
  });
  it("refresh yoksa da açılmadan kapanış sınırlı", async () => {
    const { socks, delays, fire } = mk();
    for (let i = 0; i < NO_OPEN_LIMIT; i++) {
      last(socks).drop(1006);
      await flush();
      if (i < NO_OPEN_LIMIT - 1) fire();
    }
    expect(delays[delays.length - 1]).toBe(LONG_BACKOFF_MS);
  });
  it("açık soket kopunca refresh istenmez, normal backoff", async () => {
    const refreshToken = vi.fn(async () => "yeni");
    const { socks, delays } = mk({ refreshToken });
    socks[0]!.open();
    socks[0]!.drop(1006);
    await flush();
    expect(refreshToken).not.toHaveBeenCalled();
    expect(delays[delays.length - 1]).toBe(500);
  });
  it("refresh sürerken setToken gelirse bayat refresh sonucu yok sayılır", async () => {
    let resolve!: (t: string) => void;
    const refreshToken = vi.fn(() => new Promise<string | null>((r) => (resolve = r)));
    const { s, socks, timers } = mk({ refreshToken });
    socks[0]!.drop(1006);
    s.setToken("b");
    expect(socks).toHaveLength(2);
    resolve("c");
    await flush();
    expect(timers).toHaveLength(0);
    expect(socks).toHaveLength(2);
  });
  it("token değişince seq korunur: hello M > son → after_seq=son ile geçmiş yakalanır (backlog)", () => {
    const { s, socks, got, backlogs } = mk();
    socks[0]!.msg({ type: "hello", last_seq: 10 });
    socks[0]!.msg(ev(12, "run.completed"));
    s.setToken("t2");
    // probe: after_seq YOK (hello gelsin)
    expect(socks[1]!.url).not.toContain("after_seq");
    expect(socks[1]!.url).toContain("token=t2");
    socks[1]!.msg({ type: "hello", last_seq: 20 });
    expect(socks[1]!.closed).toBe(true);
    expect(socks[2]!.url).toContain("after_seq=12");
    socks[2]!.msg(ev(15, "run.interrupted"));
    socks[2]!.msg(ev(20, "run.completed"));
    socks[2]!.msg(ev(21, "run.completed"));
    expect(backlogs.map((b) => b.map((e) => e.seq_id))).toEqual([[15, 20]]);
    expect(got.map((e) => e.seq_id)).toEqual([12, 21]);
  });
  it("hello M < son (runs.db değişti) → seq sıfırlanır, soket canlı sürer", () => {
    const { s, socks, got, backlogs } = mk();
    socks[0]!.msg({ type: "hello", last_seq: 100 });
    s.setToken("t2");
    socks[1]!.msg({ type: "hello", last_seq: 3 });
    expect(socks).toHaveLength(2);
    expect(socks[1]!.closed).toBe(false);
    socks[1]!.msg(ev(4, "run.completed"));
    expect(got.map((e) => e.seq_id)).toEqual([4]);
    expect(backlogs).toHaveLength(0);
  });
  it("hello M == son → yeniden bağlanmaz", () => {
    const { s, socks } = mk();
    socks[0]!.msg({ type: "hello", last_seq: 7 });
    s.setToken("t2");
    socks[1]!.msg({ type: "hello", last_seq: 7 });
    expect(socks).toHaveLength(2);
  });
  it("refresh'ten gelen yeni token da probe ile seq'i doğrular", async () => {
    const { socks, fire } = mk({ refreshToken: async () => "yeni" });
    socks[0]!.msg({ type: "hello", last_seq: 5 });
    socks[0]!.drop(1006); // açılmış sayılır (mesaj geldi) → normal backoff
    fire();
    socks[1]!.drop(1006); // açılmadan → refresh
    await flush();
    fire();
    expect(socks[2]!.url).toContain("token=yeni");
    expect(socks[2]!.url).not.toContain("after_seq");
  });
  it("token null → bağlantı kapanır; yeni token ile seq korunarak döner", () => {
    const { s, socks } = mk();
    socks[0]!.msg({ type: "hello", last_seq: 5 });
    s.setToken(null);
    expect(socks[0]!.closed).toBe(true);
    expect(socks).toHaveLength(1);
    s.setToken("t3");
    expect(socks[1]!.url).not.toContain("after_seq");
    socks[1]!.msg({ type: "hello", last_seq: 9 });
    expect(socks[2]!.url).toContain("after_seq=5");
  });
  it("stop soketi kapatır", () => {
    const { s, socks } = mk();
    s.stop();
    expect(socks[0]!.closed).toBe(true);
  });
});

/** Sahte saat + zamanlayıcı kuyruğu: gerçek bekleme sürelerini simüle eder. */
function clocked(opts: {
  refreshToken?: () => Promise<string | null>;
  /** Her yeni sokete ne olacağı (mikro görevde çalışır). */
  behavior: (s: FakeSock, n: number) => void;
}) {
  let now = 0;
  let id = 0;
  const timers = new Map<number, { fn: () => void; at: number }>();
  const socks: FakeSock[] = [];
  const backlogs: { evs: OSEvent[]; session: number }[] = [];
  const s = new EventsStream({
    httpBase: "http://127.0.0.1:7337",
    token: "t0",
    types: ["run.completed"],
    onEvent: () => {},
    onBacklog: (evs, session) => backlogs.push({ evs, session }),
    refreshToken: opts.refreshToken,
    createSocket: (u) => {
      const f = new FakeSock(u);
      socks.push(f);
      const n = socks.length;
      queueMicrotask(() => opts.behavior(f, n));
      return f;
    },
    setTimer: (fn, ms) => {
      timers.set(++id, { fn, at: now + ms });
      return id;
    },
    clearTimer: (h) => {
      timers.delete(h as number);
    },
    now: () => now,
  });
  const advance = async (ms: number) => {
    const end = now + ms;
    for (let guard = 0; guard < 5000; guard++) {
      await flush();
      let next: [number, { fn: () => void; at: number }] | null = null;
      for (const e of timers) if (e[1].at <= end && (!next || e[1].at < next[1].at)) next = e;
      if (!next) break;
      timers.delete(next[0]);
      now = next[1].at;
      next[1].fn();
    }
    now = end;
  };
  const at = () => now;
  return { s, socks, backlogs, advance, at };
}

describe("EventsStream yeniden bağlanma sınırları (sahte saat)", () => {
  it("refresh her seferinde FARKLI token döndürse de 10 dakikada bağlantı sayısı sınırlı", async () => {
    let n = 0;
    const h = clocked({ refreshToken: async () => `tok${++n}`, behavior: (f) => f.drop(1006) });
    h.s.start();
    await h.advance(10 * 60_000);
    // Dakikada en fazla TOKEN_CHANGE_LIMIT değişim (≥1 sn, üstel), sonra 60 sn: ~41 (eskiden 3001+).
    expect(h.socks.length).toBeLessThanOrEqual(10 * (TOKEN_CHANGE_LIMIT + 1));
    expect(h.socks.length).toBeGreaterThan(TOKEN_CHANGE_LIMIT);
    h.s.stop();
  });
  it("açılmadan kapanışlar arası en az MIN_RETRY_MS (token değişse de)", async () => {
    let n = 0;
    const opened: number[] = [];
    const h = clocked({
      refreshToken: async () => `tok${++n}`,
      behavior: (f) => {
        opened.push(h.at());
        f.drop(1006);
      },
    });
    h.s.start();
    await h.advance(60_000);
    for (let i = 1; i < opened.length; i++) expect(opened[i]! - opened[i - 1]!).toBeGreaterThanOrEqual(MIN_RETRY_MS);
    h.s.stop();
  });
  it("aynı token ve açılamama: 10 dakikada sınırlı", async () => {
    const h = clocked({ refreshToken: async () => "t0", behavior: (f) => f.drop(1006) });
    h.s.start();
    await h.advance(10 * 60_000);
    expect(h.socks.length).toBeLessThan(20);
    h.s.stop();
  });
  it("açılıp mesajsız 1011/1013 ile kapanan soket attempt'i sıfırlamaz (üstel bekleme)", async () => {
    const h = clocked({
      behavior: (f, n) => {
        f.open();
        f.drop(n % 2 ? 1011 : 1013);
      },
    });
    h.s.start();
    await h.advance(60_000);
    // 0.5+1+2+4+8+15+15+15 sn → ~8 bağlantı (eskiden ~121).
    expect(h.socks.length).toBeLessThanOrEqual(10);
    h.s.stop();
  });
  it("hello gelip STABLE_MS'ten önce kapanan soket beklemeyi sıfırlamaz; kararlı soket sıfırlar", async () => {
    let holdOpen = false;
    let sock5: FakeSock | null = null;
    const h = clocked({
      behavior: (f, n) => {
        f.open();
        f.msg({ type: "hello", last_seq: 1 });
        if (n === 5) {
          sock5 = f;
          holdOpen = true;
        } else if (!holdOpen) f.drop(1011);
      },
    });
    h.s.start();
    await h.advance(0.5e3 + 1e3 + 2e3 + 4e3); // 500, 1000, 2000, 4000 → 5. soket
    expect(h.socks).toHaveLength(5);
    await h.advance(STABLE_MS);
    holdOpen = false;
    sock5!.drop(1011); // kararlıydı → ilk bekleme yeniden 500
    await h.advance(500);
    expect(h.socks).toHaveLength(6);
    h.s.stop();
  });
  it("açık soket 1012 (daemon yeniden başlıyor): refresh + kısa beklemeyle 10 sn içinde yeni token'la bağlanır", async () => {
    let restarted = false;
    const refreshToken = vi.fn(async () => (restarted ? "t1" : null)); // daemon kapalıyken edinilemez
    const h = clocked({
      refreshToken,
      behavior: (f, n) => {
        if (n === 1) {
          f.open();
          f.msg({ type: "hello", last_seq: 3 });
          f.drop(CLOSE_SERVICE_RESTART);
        } else if (!f.url.includes("token=t1")) f.drop(1006);
        else f.open();
      },
    });
    h.s.start();
    await h.advance(7_000);
    restarted = true; // daemon ~7 sn sonra yeni token ile döndü
    await h.advance(3_000);
    const ok = h.socks.find((f) => f.url.includes("token=t1"));
    expect(ok).toBeDefined();
    expect(ok!.url).not.toContain("after_seq"); // probe: seq doğrulanır
    // Ardışık denemeler RESTART_RETRY_MS aralıklı, LONG_BACKOFF'a düşülmedi.
    expect(h.socks.length).toBeLessThanOrEqual(Math.ceil(10_000 / RESTART_RETRY_MS) + 2);
    h.s.stop();
  });
  it("hello sonrası sürekli 1012 ile kapanan sunucu sıcak döngüye sokmaz", async () => {
    const h = clocked({
      refreshToken: async () => "t0",
      behavior: (f) => {
        f.open();
        f.msg({ type: "hello", last_seq: 1 });
        f.drop(CLOSE_SERVICE_RESTART);
      },
    });
    h.s.start();
    await h.advance(10 * 60_000);
    // Dakikada en fazla bir 1012 ödeneği; geri kalanı normal üstel bekleme.
    expect(h.socks.length).toBeLessThan(10 * 15);
    h.s.stop();
  });
  it("catch-up ortasında kopuş: partiler aynı oturum kimliğiyle gelir; yeni token yeni oturum", async () => {
    const { s, socks, timers, backlogs, sessions } = mk();
    socks[0]!.msg({ type: "hello", last_seq: 10 });
    s.setToken("t2");
    socks[1]!.msg({ type: "hello", last_seq: 30 });
    socks[2]!.msg(ev(11, "run.interrupted"));
    socks[2]!.msg(ev(12, "run.interrupted"));
    socks[2]!.drop(1006); // açılmıştı (mesaj geldi) → normal backoff, parti teslim edilir
    timers[timers.length - 1]!();
    expect(socks[3]!.url).toContain("after_seq=12");
    socks[3]!.msg(ev(20, "run.interrupted"));
    socks[3]!.msg(ev(30, "run.completed"));
    expect(backlogs.map((b) => b.map((e) => e.seq_id))).toEqual([[11, 12], [20, 30]]);
    expect(sessions[0]).toBe(sessions[1]);
    // Yeni token değişimi → yeni catch-up oturumu.
    s.setToken("t3");
    last(socks).msg({ type: "hello", last_seq: 40 });
    last(socks).msg(ev(40, "run.completed"));
    expect(sessions).toHaveLength(3);
    expect(sessions[2]).not.toBe(sessions[0]);
  });
});

describe("Notifier", () => {
  let socks: FakeSock[];
  beforeEach(() => {
    socks = [];
    m.isTauri.mockReturnValue(true);
    m.granted.mockResolvedValue(true);
    m.send.mockClear();
    vi.stubGlobal(
      "WebSocket",
      class extends FakeSock {
        constructor(u: string) {
          super(u);
          socks.push(this);
        }
      },
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it("tarayıcıda bağlanmaz", () => {
    m.isTauri.mockReturnValue(false);
    render(<Notifier token="t" />);
    expect(socks).toHaveLength(0);
  });
  it("token yoksa bağlanmaz", () => {
    render(<Notifier token={null} />);
    expect(socks).toHaveLength(0);
  });
  it("yeni olayda bildirim atar, aynı seq tek kez", async () => {
    render(<Notifier token="t" />);
    socks[0]!.msg({ type: "hello", last_seq: 1 });
    socks[0]!.msg(ev(2, "run.completed"));
    socks[0]!.msg(ev(2, "run.completed"));
    await vi.waitFor(() => expect(m.send).toHaveBeenCalledTimes(1));
    expect(m.send.mock.calls[0]![0].title).toBe("Koşu tamamlandı");
  });
  it("izin reddedilirse bildirim yok", async () => {
    m.granted.mockResolvedValue(false);
    m.request.mockResolvedValue("denied");
    render(<Notifier token="t" />);
    socks[0]!.msg({ type: "hello", last_seq: 1 });
    socks[0]!.msg(ev(2, "run.completed"));
    await vi.waitFor(() => expect(m.request).toHaveBeenCalled());
    await Promise.resolve();
    expect(m.send).not.toHaveBeenCalled();
  });
  it("yeni token'da run.interrupted after_seq ile yakalanıp bildirilir", async () => {
    const { rerender } = render(<Notifier token="a" />);
    socks[0]!.msg({ type: "hello", last_seq: 10 });
    rerender(<Notifier token="b" />);
    socks[1]!.msg({ type: "hello", last_seq: 11 });
    expect(socks[2]!.url).toContain("after_seq=10");
    socks[2]!.msg(ev(11, "run.interrupted"));
    await vi.waitFor(() => expect(m.send).toHaveBeenCalledTimes(1));
    expect(m.send.mock.calls[0]![0].title).toBe("Koşu yarıda kaldı");
  });
  it("catch-up ortasında kopuş: geçmiş bildirimleri oturum boyunca toplam BACKLOG_MAX", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      const { rerender } = render(<Notifier token="a" />);
      socks[0]!.msg({ type: "hello", last_seq: 10 });
      rerender(<Notifier token="b" />);
      socks[1]!.msg({ type: "hello", last_seq: 30 });
      for (let i = 0; i < 4; i++) socks[2]!.msg(ev(11 + i, "run.interrupted", {}, `runA${i}xxxx`));
      socks[2]!.drop(1006); // kopuş: ilk parti (4) teslim
      await vi.advanceTimersByTimeAsync(500);
      for (let i = 0; i < 5; i++) last(socks).msg(ev(20 + i, "run.interrupted", {}, `runB${i}xxxx`));
      last(socks).msg(ev(30, "run.completed", {}, "runCxxxxxx"));
      await vi.advanceTimersByTimeAsync(1);
      await vi.waitFor(() => expect(m.send).toHaveBeenCalledTimes(BACKLOG_MAX));
      await vi.advanceTimersByTimeAsync(1000);
      expect(m.send).toHaveBeenCalledTimes(BACKLOG_MAX);
      expect(m.send.mock.calls[BACKLOG_MAX - 1]![0].body).toBe("6 koşu güncellendi");
    } finally {
      vi.useRealTimers();
    }
  });
  it("açılmadan kapanışta refreshToken prop'u çağrılır, yeni token'la bağlanır", async () => {
    // Gerçek zamanlı geri çekilmeye (1 s) ve sabit zaman aşımına bağlı değil: sahte zamanlayıcı.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      const refreshToken = vi.fn(async () => "taze");
      render(<Notifier token="eski" refreshToken={refreshToken} />);
      socks[0]!.drop(1006);
      await vi.advanceTimersByTimeAsync(5000);
      expect(socks).toHaveLength(2);
      expect(refreshToken).toHaveBeenCalledTimes(1);
      expect(socks[1]!.url).toContain("token=taze");
    } finally {
      vi.useRealTimers();
    }
  });
  it("token değişince yeniden bağlanır", () => {
    const { rerender } = render(<Notifier token="a" />);
    rerender(<Notifier token="b" />);
    expect(socks).toHaveLength(2);
    expect(socks[0]!.closed).toBe(true);
    expect(socks[1]!.url).toContain("token=b");
  });
});
