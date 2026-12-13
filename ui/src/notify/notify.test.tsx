import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OSEvent } from "../api/types";
import type { WsLike } from "../api/ws";
import { EventsStream, LONG_BACKOFF_MS, NO_OPEN_LIMIT, type EventsStreamOptions } from "./eventsSocket";
import { backlogSpecs, BACKLOG_MAX, mapEvent } from "./rules";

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
  const s = new EventsStream({
    httpBase: "http://127.0.0.1:7337",
    token: "tok",
    types: ["run.completed"],
    onEvent: (e) => got.push(e),
    onBacklog: (b) => backlogs.push(b),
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
  return { s, socks, timers, delays, got, backlogs, fire };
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
  it("açılmadan 1006 (el sıkışmada 403): refresh çağrılır, yeni token'la hemen bağlanır", async () => {
    const refreshToken = vi.fn(async () => "yeni");
    const { socks, delays, fire } = mk({ refreshToken });
    socks[0]!.drop(1006);
    await flush();
    expect(refreshToken).toHaveBeenCalledTimes(1);
    expect(delays[delays.length - 1]).toBe(0);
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
  it("açılmadan kapanışta refreshToken prop'u çağrılır, yeni token'la bağlanır", async () => {
    const refreshToken = vi.fn(async () => "taze");
    render(<Notifier token="eski" refreshToken={refreshToken} />);
    socks[0]!.drop(1006);
    await vi.waitFor(() => expect(socks).toHaveLength(2));
    expect(refreshToken).toHaveBeenCalledTimes(1);
    expect(socks[1]!.url).toContain("token=taze");
  });
  it("token değişince yeniden bağlanır", () => {
    const { rerender } = render(<Notifier token="a" />);
    rerender(<Notifier token="b" />);
    expect(socks).toHaveLength(2);
    expect(socks[0]!.closed).toBe(true);
    expect(socks[1]!.url).toContain("token=b");
  });
});
