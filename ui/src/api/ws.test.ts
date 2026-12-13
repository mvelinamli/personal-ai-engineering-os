import { describe, expect, it, vi } from "vitest";
import type { OSEvent } from "./types";
import {
  RunEventStream,
  acceptEvent,
  backoffMs,
  buildWsUrl,
  closeDecision,
  isPing,
  isTerminalEvent,
  parseEvent,
  type ProbeResult,
  type RunStreamOptions,
  type WsLike,
} from "./ws";

const ev = (seq: number): OSEvent => ({
  seq_id: seq,
  timestamp: "2026-12-13T10:00:00Z",
  run_id: "r1",
  task_id: null,
  event_type: "run.state_changed",
  payload: { from: "A", to: "B" },
});

describe("acceptEvent", () => {
  it("yalnız artan seq'leri kabul eder, tekrar ve eskiyi atar", () => {
    let st = { lastSeq: 0 };
    const seen: number[] = [];
    for (const s of [1, 2, 2, 1, 3, 5, 4, 5, 6]) {
      const r = acceptEvent(st, ev(s));
      st = r.state;
      if (r.accepted) seen.push(s);
    }
    expect(seen).toEqual([1, 2, 3, 5, 6]);
    expect(st.lastSeq).toBe(6);
  });

  it("tam sayı olmayan seq'i reddeder", () => {
    expect(acceptEvent({ lastSeq: 0 }, { seq_id: Number.NaN }).accepted).toBe(false);
  });
});

describe("parseEvent", () => {
  it("geçerli JSON'u ayrıştırır, bozuk/eksik olanı null döndürür", () => {
    expect(parseEvent(JSON.stringify(ev(3)))?.seq_id).toBe(3);
    expect(parseEvent("{bozuk")).toBeNull();
    expect(parseEvent(JSON.stringify({ seq_id: 1 }))).toBeNull();
    expect(parseEvent(42)).toBeNull();
    // ping olay değildir (event_type yok): atlanır
    expect(parseEvent(JSON.stringify({ type: "ping", last_seq: 9 }))).toBeNull();
  });
});

describe("closeDecision / backoff / url", () => {
  it("kapanış kodlarını eşler", () => {
    expect(closeDecision(1013, true)).toEqual({ kind: "reconnect", immediate: true });
    expect(closeDecision(4404, true)).toEqual({ kind: "stop", reason: "unknown_run" });
    expect(closeDecision(1008, true)).toEqual({ kind: "stop", reason: "unauthorized" });
    expect(closeDecision(1011, true)).toEqual({ kind: "reconnect", immediate: false });
    expect(closeDecision(1006, true)).toEqual({ kind: "reconnect", immediate: false });
    expect(closeDecision(1000, true)).toEqual({ kind: "stop", reason: "closed" });
    expect(closeDecision(1013, false)).toEqual({ kind: "stop", reason: "closed" });
  });

  it("üstel geri çekilme tavanlıdır", () => {
    expect(backoffMs(0)).toBe(500);
    expect(backoffMs(3)).toBe(4000);
    expect(backoffMs(20)).toBe(15000);
  });

  it("ws URL'sini after_seq ve token ile kurar", () => {
    const u = new URL(buildWsUrl("http://127.0.0.1:7337", "r/1", 7, "t k"));
    expect(u.protocol).toBe("ws:");
    expect(u.pathname).toBe("/ws/runs/r%2F1");
    expect(u.searchParams.get("after_seq")).toBe("7");
    expect(u.searchParams.get("token")).toBe("t k");
  });
});

describe("isTerminalEvent", () => {
  it("COMPLETED/ABORTED geçişini ve run.completed'ı terminal sayar", () => {
    const mk = (event_type: OSEvent["event_type"], payload: Record<string, unknown>) => ({ event_type, payload });
    expect(isTerminalEvent(mk("run.state_changed", { to: "ABORTED" }))).toBe(true);
    expect(isTerminalEvent(mk("run.state_changed", { to: "COMPLETED" }))).toBe(true);
    expect(isTerminalEvent(mk("run.completed", {}))).toBe(true);
    expect(isTerminalEvent(mk("run.state_changed", { to: "ESCALATED" }))).toBe(false);
    expect(isTerminalEvent(mk("task.progress", { to: "COMPLETED" }))).toBe(false);
  });
});

class FakeSocket implements WsLike {
  onopen: WsLike["onopen"] = null;
  onmessage: WsLike["onmessage"] = null;
  onclose: WsLike["onclose"] = null;
  onerror: WsLike["onerror"] = null;
  closed = false;
  constructor(public url: string) {}
  close() {
    this.closed = true;
  }
  open() {
    this.onopen?.(new Event("open"));
  }
  send(e: OSEvent | Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(e) } as MessageEvent);
  }
  drop(code: number) {
    this.onclose?.({ code } as CloseEvent);
  }
}

function harness(extra: Partial<RunStreamOptions> = {}) {
  const sockets: FakeSocket[] = [];
  const timers: { fn: () => void; ms: number; cleared?: boolean }[] = [];
  const got: number[] = [];
  const statuses: string[] = [];
  const stream = new RunEventStream({
    httpBase: "http://127.0.0.1:7337",
    runId: "r1",
    token: () => "tok",
    onEvent: (e) => got.push(e.seq_id),
    onStatus: (s, d) => statuses.push(d ? `${s}:${d}` : s),
    createSocket: (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s;
    },
    setTimer: (fn, ms) => timers.push({ fn, ms }) - 1,
    clearTimer: (h) => {
      timers[h as number]!.cleared = true;
    },
    ...extra,
  });
  return { stream, sockets, timers, got, statuses };
}

describe("RunEventStream", () => {
  it("1013'te son seq ile yeniden bağlanır ve tekrarları atar", () => {
    const h = harness();
    h.stream.start();
    const s1 = h.sockets[0]!;
    expect(new URL(s1.url).searchParams.get("after_seq")).toBe("0");
    s1.open();
    s1.send(ev(1));
    s1.send(ev(2));
    s1.drop(1013);
    expect(h.timers).toHaveLength(1);
    expect(h.timers[0]!.ms).toBe(250);
    h.timers[0]!.fn();
    const s2 = h.sockets[1]!;
    expect(new URL(s2.url).searchParams.get("after_seq")).toBe("2");
    s2.open();
    s2.send(ev(2)); // sunucu tekrar gönderdi
    s2.send(ev(3));
    expect(h.got).toEqual([1, 2, 3]);
    expect(h.stream.lastSeq).toBe(3);
  });

  it("anormal kapanışta artan geri çekilme uygular, açılınca sıfırlar", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(1006);
    h.timers[0]!.fn();
    h.sockets[1]!.drop(1006);
    expect(h.timers.map((t) => t.ms)).toEqual([500, 1000]);
    h.timers[1]!.fn();
    h.sockets[2]!.open();
    h.sockets[2]!.drop(1006);
    expect(h.timers[2]!.ms).toBe(500);
  });

  it("4404'te durur ve yeniden bağlanmaz", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(4404);
    expect(h.timers).toHaveLength(0);
    expect(h.statuses).toContain("stopped:unknown_run");
  });

  it("seq boşluklarını kabul eder ve ping mesajlarını atlar", () => {
    const h = harness();
    h.stream.start();
    const s = h.sockets[0]!;
    s.open();
    s.send(ev(10));
    s.send({ type: "ping", last_seq: 10 });
    s.send(ev(37));
    expect(h.got).toEqual([10, 37]);
    expect(h.stream.lastSeq).toBe(37);
  });

  it("1011'de üstel beklemeyle, 1000'de hiç yeniden bağlanmaz", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(1011);
    h.timers[0]!.fn();
    h.sockets[1]!.drop(1011);
    expect(h.timers.map((t) => t.ms)).toEqual([500, 1000]);
    h.timers[1]!.fn();
    h.sockets[2]!.drop(1000);
    expect(h.timers).toHaveLength(2);
    expect(h.statuses.at(-1)).toBe("stopped:closed");
  });

  it("1008'de durur (token iste), yeniden bağlanmaz", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(1008);
    expect(h.timers).toHaveLength(0);
    expect(h.statuses.at(-1)).toBe("stopped:unauthorized");
  });

  it("terminal olaydan sonra hemen kapatmaz; sonraki olayları alır, sessizlikte kapatır", () => {
    const h = harness();
    h.stream.start();
    const s = h.sockets[0]!;
    s.open();
    s.send(ev(1));
    s.send({ ...ev(2), payload: { from: "INTEGRATING", to: "COMPLETED" } });
    expect(s.closed).toBe(false);
    s.send({ ...ev(3), event_type: "run.completed", payload: {} });
    s.send({ ...ev(4), event_type: "task.progress", payload: { kind: "warning", kept_worktrees: ["/w/T1"] } });
    expect(h.got).toEqual([1, 2, 3, 4]);
    expect(s.closed).toBe(false);
    // her olay bekleme sayacını yeniler: yalnız sonuncusu etkin
    const live = h.timers.filter((t) => !t.cleared);
    expect(live).toHaveLength(1);
    expect(live[0]!.ms).toBe(3000);
    live[0]!.fn();
    expect(s.closed).toBe(true);
    expect(h.statuses.at(-1)).toBe("stopped:terminal");
  });

  it("terminal olaydan sonra ilk ping'de kapatır", () => {
    const h = harness();
    h.stream.start();
    const s = h.sockets[0]!;
    s.open();
    s.send({ type: "ping", last_seq: 0 }); // terminal öncesi ping kapatmaz
    expect(s.closed).toBe(false);
    s.send({ ...ev(1), payload: { from: "EXECUTING_TASKS", to: "ABORTED" } });
    s.send({ type: "ping", last_seq: 1 });
    expect(s.closed).toBe(true);
    expect(h.statuses.at(-1)).toBe("stopped:terminal");
  });

  it("terminal sonrası kopuşta yeniden bağlanmaz", () => {
    const h = harness();
    h.stream.start();
    const s = h.sockets[0]!;
    s.open();
    s.send({ ...ev(1), payload: { from: "X", to: "COMPLETED" } });
    s.drop(1006);
    expect(h.sockets).toHaveLength(1);
    expect(h.statuses.at(-1)).toBe("stopped:terminal");
  });

  it("endSoon(): INTERRUPTED koşuda geçmişi aldıktan sonra sessizlikte kapatır", () => {
    const h = harness();
    h.stream.start();
    const s = h.sockets[0]!;
    s.open();
    s.send(ev(1));
    h.stream.endSoon("interrupted");
    expect(s.closed).toBe(false);
    h.timers.filter((t) => !t.cleared).at(-1)!.fn();
    expect(s.closed).toBe(true);
  });

  it("open olmadan 2 kopuşta REST ile yoklar; 401 → yetkisiz, durur", async () => {
    const probe = vi.fn(async (): Promise<ProbeResult> => "unauthorized");
    const h = harness({ probe });
    h.stream.start();
    h.sockets[0]!.drop(1006); // tarayıcıda 403 el sıkışması 1006 görünür
    expect(probe).not.toHaveBeenCalled();
    h.timers[0]!.fn();
    h.sockets[1]!.drop(1006);
    expect(probe).toHaveBeenCalledOnce();
    await vi.waitFor(() => expect(h.statuses.at(-1)).toBe("stopped:unauthorized"));
    expect(h.timers[1]!.cleared).toBe(true);
    h.timers[1]!.fn(); // iptal edilmiş olsa bile çalışırsa yeni soket açmamalı
    expect(h.sockets).toHaveLength(2);
  });

  it("yoklamada 404 → bilinmeyen koşu, ok → yeniden bağlanmaya devam", async () => {
    const h404 = harness({ probe: async () => "unknown_run" });
    h404.stream.start();
    h404.sockets[0]!.drop(1006);
    h404.timers[0]!.fn();
    h404.sockets[1]!.drop(1006);
    await vi.waitFor(() => expect(h404.statuses.at(-1)).toBe("stopped:unknown_run"));

    const probe = vi.fn(async (): Promise<ProbeResult> => "ok");
    const ok = harness({ probe });
    ok.stream.start();
    ok.sockets[0]!.drop(1006);
    ok.timers[0]!.fn();
    ok.sockets[1]!.drop(1006);
    await Promise.resolve();
    expect(ok.statuses.at(-1)).toBe("reconnecting");
    ok.timers[1]!.fn();
    expect(ok.sockets).toHaveLength(3);
  });

  it("açılan bağlantı yoklama sayacını sıfırlar", () => {
    const probe = vi.fn(async (): Promise<ProbeResult> => "ok");
    const h = harness({ probe });
    h.stream.start();
    h.sockets[0]!.drop(1006);
    h.timers[0]!.fn();
    h.sockets[1]!.open();
    h.sockets[1]!.drop(1006);
    expect(probe).not.toHaveBeenCalled();
  });

  it("isPing yalnız ping mesajını tanır", () => {
    expect(isPing(JSON.stringify({ type: "ping", last_seq: 3 }))).toBe(true);
    expect(isPing(JSON.stringify(ev(1)))).toBe(false);
    expect(isPing("{bozuk")).toBe(false);
  });

  it("stop() sonrası kapanış yeniden bağlanma tetiklemez", () => {
    const h = harness();
    h.stream.start();
    const s = h.sockets[0]!;
    h.stream.stop();
    expect(s.closed).toBe(true);
    s.onclose?.({ code: 1006 } as CloseEvent);
    expect(h.timers).toHaveLength(0);
  });
});
