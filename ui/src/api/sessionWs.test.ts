import { describe, expect, it } from "vitest";
import {
  INITIAL_SESSION_STATE,
  MAX_RESYNC_ATTEMPTS,
  SessionEventStream,
  applyDelta,
  buildSessionWsUrl,
  cpLength,
  cpSlice,
  hintsFor,
  parseSessionMessage,
  sessionReducer,
  type SessionStreamOptions,
  type SessionViewState,
} from "./sessionWs";
import type { ChatTurn, Session, SessionEvent, SessionSnapshot } from "./types";
import type { WsLike } from "./ws";

const session = (over: Partial<Session> = {}): Session => ({
  session_id: "s1",
  mode: "design",
  title: "t",
  project_id: null,
  active_provider: "claude",
  active_model: "opus",
  model_source: "config",
  active_family: "anthropic",
  ask_tools: true,
  status: "active",
  ledger_rev: 0,
  promoted_run_id: null,
  created_at: "2026-12-15T10:00:00Z",
  updated_at: "2026-12-15T10:00:00Z",
  ...over,
});

const turn = (idx: number, role: ChatTurn["role"], over: Partial<ChatTurn> = {}): ChatTurn =>
  ({
    turn_id: `t${idx}`,
    session_id: "s1",
    idx,
    role,
    content: `c${idx}`,
    status: "complete",
    created_at: "2026-12-15T10:00:00Z",
    ...over,
  }) as ChatTurn;

const snap = (over: Partial<SessionSnapshot> = {}): SessionSnapshot => ({
  session: session(),
  turns: [],
  ledger: null,
  last_seq: 0,
  in_flight: null,
  critiques: [],
  ...over,
});

let seqCounter = 0;
const ev = (type: SessionEvent["type"], payload: Record<string, unknown>, seq: number | null = null): SessionEvent => ({
  session_id: "s1",
  type,
  seq: type === "session.message_delta" ? null : (seq ?? ++seqCounter),
  payload,
  ts: "2026-12-15T10:00:01Z",
});
const delta = (text: string, offset: number, turn_id = "a1") =>
  ev("session.message_delta", { turn_id, text, offset });
const apply = (s: SessionViewState, ...evs: SessionEvent[]) =>
  evs.reduce((st, e) => sessionReducer(st, { kind: "event", event: e }), s);
const started = (turn_id = "a1", user_idx = 0) =>
  ev("session.turn_started", { turn_id, user_idx, idx: user_idx + 1 });

const withUser = () =>
  sessionReducer(INITIAL_SESSION_STATE, { kind: "snapshot", snapshot: snap({ turns: [turn(0, "user")] }) });

describe("code point yardımcıları", () => {
  it("BMP dışı karakterler tek code point sayılır", () => {
    expect(cpLength("a😀b")).toBe(3);
    expect("a😀b".length).toBe(4);
    expect(cpSlice("a😀bc", 2)).toBe("bc");
    expect(cpSlice("abc", 0)).toBe("abc");
  });
});

describe("delta birleştirme", () => {
  it("ardışık delta'ları offset sırasıyla birleştirir", () => {
    const s = apply(withUser(), started(), delta("Mer", 0), delta("haba", 3));
    expect(s.inFlight).toEqual({ turnId: "a1", text: "Merhaba", offset: 7 });
  });

  it("tekrar eden delta'yı atar (halka tekrarı)", () => {
    const s = apply(withUser(), started(), delta("Mer", 0), delta("haba", 3), delta("Mer", 0), delta("haba", 3));
    expect(s.inFlight?.text).toBe("Merhaba");
  });

  it("kısmen örtüşen delta'nın yalnız yeni kuyruğunu ekler", () => {
    const s = apply(withUser(), started(), delta("Merha", 0), delta("rhaba!", 2));
    expect(s.inFlight?.text).toBe("Merhaba!");
    expect(s.inFlight?.offset).toBe(8);
  });

  it("offset code point cinsindendir (emoji)", () => {
    const s = apply(withUser(), started(), delta("a😀", 0), delta("😀b", 1));
    expect(s.inFlight?.text).toBe("a😀b");
    expect(s.inFlight?.offset).toBe(3);
  });

  it("applyDelta: boşluk (halka dışı) durumunda metni eklemez, akışı bayat işaretler", () => {
    expect(applyDelta({ turnId: "a", text: "ab", offset: 2 }, "yz", 5)).toEqual({
      turnId: "a",
      text: "ab",
      offset: 2,
      stale: true,
    });
  });

  it("boşluklu delta resync ister; yeni snapshot bayatlığı giderir", () => {
    let s = apply(withUser(), started(), delta("ab", 0));
    s = apply(s, delta("yz", 5));
    expect(s.inFlight).toMatchObject({ text: "ab", offset: 2, stale: true });
    expect(s.resync).toBe(true);
    s = sessionReducer(s, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], last_seq: s.lastSeq, in_flight: { turn_id: "a1", text_so_far: "abcdefg", offset: 7 } }),
    });
    expect(s.inFlight?.text).toBe("abcdefg");
    expect(s.inFlight?.stale).toBeUndefined();
    expect(s.resync).toBe(false);
  });

  it("snapshot in_flight'ı ile halka tekrarı birleşir", () => {
    let s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], in_flight: { turn_id: "a1", text_so_far: "Merh", offset: 4 } }),
    });
    s = apply(s, delta("Mer", 0), delta("haba", 3), delta(" dünya", 7));
    expect(s.inFlight?.text).toBe("Merhaba dünya");
  });
});

describe("bayat snapshot (M1)", () => {
  const completed = (seq: number) =>
    ev("session.turn_completed", { turn_id: "a1", idx: 1, content: "Tam cevap" }, seq);

  function afterCompletion() {
    // Snapshot isteği uçuştayken (last_seq=3) WS turu seq 5'te tamamlar.
    let s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], last_seq: 3 }),
    });
    s = apply(s, ev("session.turn_started", { turn_id: "a1", user_idx: 0, idx: 1 }, 4), delta("Tam", 0), completed(5));
    expect(s.inFlight).toBeNull();
    expect(s.lastSeq).toBe(5);
    return s;
  }

  it("eski snapshot (last_seq < lastSeq) kapanmış turu canlı yapmaz ve tamamlanmış turu silmez", () => {
    const s0 = afterCompletion();
    const s = sessionReducer(s0, {
      kind: "snapshot",
      snapshot: snap({
        turns: [turn(0, "user")],
        last_seq: 3,
        in_flight: { turn_id: "a1", text_so_far: "Ta", offset: 2 },
      }),
    });
    expect(s.inFlight).toBeNull();
    expect(s.turns.map((t) => t.idx)).toEqual([0, 1]);
    expect(s.turns[1]?.content).toBe("Tam cevap");
    expect(s.lastSeq).toBe(5);
  });

  it("eski snapshot yalnız eksik turları birleştirir", () => {
    const s0 = afterCompletion();
    const s = sessionReducer(s0, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user"), turn(2, "user", { turn_id: "u2" })], last_seq: 4 }),
    });
    expect(s.turns.map((t) => t.idx)).toEqual([0, 1, 2]);
    expect(s.turns[1]?.content).toBe("Tam cevap");
  });

  it("eşit last_seq: kapanmış tura ait in_flight yok sayılır, snapshot uygulanır", () => {
    const s0 = afterCompletion();
    const s = sessionReducer(s0, {
      kind: "snapshot",
      snapshot: snap({
        turns: [turn(0, "user"), turn(1, "assistant", { turn_id: "a1", content: "Tam cevap" })],
        last_seq: 5,
        in_flight: { turn_id: "a1", text_so_far: "Ta", offset: 2 },
      }),
    });
    expect(s.inFlight).toBeNull();
    expect(s.turns).toHaveLength(2);
  });

  it("daha yeni snapshot normal uygulanır: yeni uçuştaki tur kabul edilir", () => {
    const s0 = afterCompletion();
    const s = sessionReducer(s0, {
      kind: "snapshot",
      snapshot: snap({
        turns: [turn(0, "user"), turn(1, "assistant", { turn_id: "a1" }), turn(2, "user", { turn_id: "u2" })],
        last_seq: 7,
        in_flight: { turn_id: "a2", text_so_far: "Yeni", offset: 4 },
      }),
    });
    expect(s.inFlight).toMatchObject({ turnId: "a2", text: "Yeni", offset: 4 });
    expect(s.lastSeq).toBe(7);
    expect(s.turns).toHaveLength(3);
  });
});

describe("bayat snapshot + resync (T3)", () => {
  const gapState = () => {
    // seq 1: snapshot; seq 2: tur başladı; delta "ab"; halka dışı delta (offset 4) -> bayat + resync.
    let s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], last_seq: 1 }),
    });
    s = apply(s, ev("session.turn_started", { turn_id: "a1", user_idx: 0, idx: 1 }, 2), delta("ab", 0), delta("ef", 4));
    expect(s.inFlight?.stale).toBe(true);
    expect(s.resync).toBe(true);
    return sessionReducer(s, { kind: "resyncDone" }); // kanca resync bayrağını tüketir
  };
  const staleSnap = (flight: SessionSnapshot["in_flight"]) =>
    snap({ turns: [turn(0, "user")], last_seq: 2, in_flight: flight });

  it("(a) araya kalıcı olay girerse bayat snapshot'ın taze in_flight'ı alınır, stale temizlenir", () => {
    let s = gapState();
    s = apply(s, ev("session.ledger_updated", { revision: 1, reason: "x", added: [], removed: [], dropped: [] }, 3));
    expect(s.lastSeq).toBe(3);
    s = sessionReducer(s, {
      kind: "snapshot",
      snapshot: staleSnap({ turn_id: "a1", text_so_far: "abcdef", offset: 6 }),
    });
    expect(s.inFlight).toEqual({ turnId: "a1", text: "abcdef", offset: 6 });
    expect(s.inFlight?.stale).toBeUndefined();
    expect(s.resync).toBe(false);
    expect(s.lastSeq).toBe(3);
    // Sonraki gap yeniden resync ister.
    s = apply(s, delta("zz", 10));
    expect(s.inFlight?.stale).toBe(true);
    expect(s.resync).toBe(true);
  });

  it("(a) bayat snapshot daha geride ise in_flight alınmaz; resync sınırlı yeniden istenir", () => {
    let s = apply(gapState(), ev("session.ledger_updated", { revision: 1, reason: "x", added: [], removed: [], dropped: [] }, 3));
    s = sessionReducer(s, { kind: "snapshot", snapshot: staleSnap({ turn_id: "a1", text_so_far: "ab", offset: 2 }) });
    expect(s.inFlight?.stale).toBe(true);
    expect(s.resync).toBe(true);
  });

  it("(b) eksik kullanıcı turu bayat snapshot'ta yoksa resync en fazla MAX_RESYNC_ATTEMPTS kez istenir", () => {
    let s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], last_seq: 1 }),
    });
    s = apply(s, ev("session.turn_started", { turn_id: "a5", user_idx: 4, idx: 5 }, 5));
    expect(s.resync).toBe(true);
    let requests = 0;
    for (let i = 0; i < 10; i++) {
      s = sessionReducer(s, { kind: "resyncDone" });
      s = sessionReducer(s, { kind: "snapshot", snapshot: snap({ turns: [turn(0, "user")], last_seq: 3 }) });
      if (!s.resync) break;
      requests++;
    }
    expect(requests).toBe(MAX_RESYNC_ATTEMPTS);
    expect(s.resync).toBe(false);
  });

  it("(b) eksik tur sonraki bayat snapshot'ta gelirse resync durur", () => {
    let s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], last_seq: 1 }),
    });
    s = apply(s, ev("session.turn_started", { turn_id: "a5", user_idx: 4, idx: 5 }, 5));
    s = sessionReducer(s, { kind: "resyncDone" });
    s = sessionReducer(s, { kind: "snapshot", snapshot: snap({ turns: [turn(0, "user")], last_seq: 3 }) });
    expect(s.resync).toBe(true);
    s = sessionReducer(s, { kind: "resyncDone" });
    s = sessionReducer(s, { kind: "snapshot", snapshot: snap({ turns: [turn(0, "user"), turn(4, "user")], last_seq: 3 }) });
    expect(s.resync).toBe(false);
    expect(s.turns.map((t) => t.idx)).toEqual([0, 4]);
  });

  it("(c) normal akış: bilinen tur ve boşluksuz delta resync istemez; taze snapshot sayaçları sıfırlar", () => {
    let s = withUser();
    s = apply(s, started(), delta("ab", 0), delta("cd", 2));
    expect(s.resync).toBe(false);
    expect(s.inFlight).toEqual({ turnId: "a1", text: "abcd", offset: 4 });
    const g = apply(gapState());
    const fresh = sessionReducer(g, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user")], last_seq: 9, in_flight: { turn_id: "a1", text_so_far: "abcdef", offset: 6 } }),
    });
    expect(fresh.resyncAttempts).toBe(0);
    expect(fresh.missingUserIdx).toBeNull();
    expect(fresh.resync).toBe(false);
  });
});

describe("tur yaşam döngüsü", () => {
  it("turn_completed canlı metni tam metinle değiştirir ve geç delta'yı yok sayar", () => {
    let s = apply(withUser(), started(), delta("Mer", 0));
    s = apply(s, ev("session.turn_completed", { turn_id: "a1", idx: 1, content: "Merhaba", model: "opus" }));
    expect(s.inFlight).toBeNull();
    expect(s.turns.map((t) => t.content)).toEqual(["c0", "Merhaba"]);
    expect(s.turns[1]!.status).toBe("complete");
    s = apply(s, delta("haba", 3));
    expect(s.inFlight).toBeNull();
    expect(s.turns).toHaveLength(2);
  });

  it("turn_completed akış tamponunu tam metinle değiştirir; çelişen delta metni kalmaz", () => {
    let s = apply(withUser(), started(), delta("YANLIŞ", 0));
    expect(s.inFlight?.text).toBe("YANLIŞ");
    s = apply(s, ev("session.turn_completed", { turn_id: "a1", idx: 1, content: "Doğru cevap" }));
    expect(s.inFlight).toBeNull();
    expect(s.turns[1]!.content).toBe("Doğru cevap");
    expect(JSON.stringify(s)).not.toContain("YANLIŞ");
  });

  it("resyncAttempts yeni tur başlayınca ve tur bitince sıfırlanır", () => {
    let s = { ...withUser(), resyncAttempts: 2 };
    s = apply(s, started());
    expect(s.resyncAttempts).toBe(0);
    s = { ...s, resyncAttempts: 2 };
    s = apply(s, ev("session.turn_completed", { turn_id: "a1", idx: 1, content: "x" }));
    expect(s.resyncAttempts).toBe(0);
    s = { ...s, resyncAttempts: 1 };
    s = apply(s, started("a2", 2), ev("session.turn_failed", { turn_id: "a2", idx: 3, error_kind: "infra" }));
    expect(s.resyncAttempts).toBe(0);
  });

  it("turn_started'ta user_idx yok/negatifse eksik tur izi ve resync oluşmaz", () => {
    let s = withUser();
    s = apply(s, ev("session.turn_started", { turn_id: "a1", idx: 1 }));
    expect(s.missingUserIdx).toBeNull();
    expect(s.resync).toBe(false);
    s = apply(s, ev("session.turn_started", { turn_id: "a2", user_idx: -5, idx: 2 }));
    expect(s.missingUserIdx).toBeNull();
    expect(s.resync).toBe(false);
  });

  it("turn_failed kısmi metni saklar, hata ve ipuçlarını yüzeye çıkarır", () => {
    let s = apply(withUser(), started(), delta("Yarım", 0));
    s = apply(
      s,
      ev("session.turn_failed", {
        turn_id: "a1",
        idx: 1,
        error_kind: "quota_limit",
        detail: "kota",
        partial_text: "Yarım",
        interrupted: false,
        hints: ["change_model"],
      }),
    );
    expect(s.inFlight).toBeNull();
    expect(s.turns[1]).toMatchObject({ status: "failed", content: "Yarım", error_kind: "quota_limit" });
    expect(s.failure).toMatchObject({ errorKind: "quota_limit", hints: ["change_model"], interrupted: false });
    s = apply(s, delta("x", 5));
    expect(s.inFlight).toBeNull();
  });

  it("iptal edilen tur interrupted olur; yeni turn_started hatayı temizler", () => {
    let s = apply(
      withUser(),
      started(),
      ev("session.turn_failed", { turn_id: "a1", idx: 1, error_kind: "cancelled", partial_text: "", interrupted: true, hints: [] }),
    );
    expect(s.turns[1]!.status).toBe("interrupted");
    expect(s.failure?.interrupted).toBe(true);
    s = apply(s, started("a2", 2));
    expect(s.failure).toBeNull();
    expect(s.inFlight?.turnId).toBe("a2");
  });

  it("restart sonrası interrupted/daemon_restart tur snapshot'tan okunur", () => {
    const s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({
        turns: [turn(0, "user"), turn(1, "assistant", { status: "interrupted", error_kind: "daemon_restart", content: "x" })],
      }),
    });
    expect(s.failure).toMatchObject({ errorKind: "daemon_restart", interrupted: true, hints: [] });
    expect(s.inFlight).toBeNull();
  });

  it("snapshot'tan türetilen ipuçları: quota/unavailable → change_model; workspace_refusal → ikisi", () => {
    expect(hintsFor("unavailable")).toEqual(["change_model"]);
    expect(hintsFor("workspace_refusal")).toEqual(["disable_ask_tools", "change_model"]);
    expect(hintsFor("timeout")).toEqual([]);
    const s = sessionReducer(INITIAL_SESSION_STATE, {
      kind: "snapshot",
      snapshot: snap({ turns: [turn(0, "user"), turn(1, "assistant", { status: "failed", error_kind: "unavailable" })] }),
    });
    expect(s.failure?.hints).toEqual(["change_model"]);
  });

  it("bilinmeyen kullanıcı turu için resync işaretler; userSent ile işaretlemez", () => {
    expect(apply(INITIAL_SESSION_STATE, started("a1", 0)).resync).toBe(true);
    expect(apply(withUser(), started("a1", 0)).resync).toBe(false);
  });

  it("userSent iyimser olarak kullanıcı turunu ekler (tekrar eklemez)", () => {
    const acc = { turn_id: "a1", user_turn_id: "u1", user_idx: 0, assistant_idx: 1 };
    let s = sessionReducer(INITIAL_SESSION_STATE, { kind: "userSent", content: "selam", accepted: acc, sessionId: "s1", now: "x" });
    s = sessionReducer(s, { kind: "userSent", content: "selam", accepted: acc, sessionId: "s1", now: "x" });
    expect(s.turns).toHaveLength(1);
    expect(s.turns[0]).toMatchObject({ role: "user", content: "selam" });
  });
});

describe("kalıcı olaylar", () => {
  it("seq tekrarını ve eski seq'i atar", () => {
    let s = apply(withUser(), ev("session.limit_warning", { code: "daily_calls", message: "m" }, 5));
    expect(s.lastSeq).toBe(5);
    s = apply(s, ev("session.limit_warning", { code: "prompt_over_budget", message: "m" }, 5));
    s = apply(s, ev("session.limit_warning", { code: "prompt_over_budget", message: "m" }, 3));
    expect(s.warnings.map((w) => w.code)).toEqual(["daily_calls"]);
  });

  it("snapshot last_seq'i altındaki olaylar atılır", () => {
    let s = sessionReducer(INITIAL_SESSION_STATE, { kind: "snapshot", snapshot: snap({ last_seq: 10 }) });
    s = apply(s, ev("session.ledger_updated", { revision: 2, reason: "llm" }, 9));
    expect(s.ledgerDirty).toBeNull();
    s = apply(s, ev("session.ledger_updated", { revision: 3, reason: "llm" }, 11));
    expect(s.ledgerDirty).toBe(3);
  });

  it("ledger_updated revizyonu işaretler; ledgerLoaded temizler", () => {
    let s = apply(
      withUser(),
      ev("session.ledger_updated", { revision: 4, reason: "llm", added: ["a"], removed: [], dropped: [] }),
    );
    expect(s.ledgerDirty).toBe(4);
    expect(s.session?.ledger_rev).toBe(4);
    expect(s.lastLedgerChange).toMatchObject({ revision: 4, added: ["a"] });
    s = sessionReducer(s, {
      kind: "ledgerLoaded",
      ledger: { revision: 4, updated_at: "x", based_on_turn_idx: 1, active_spec_markdown: "" } as never,
    });
    expect(s.ledgerDirty).toBeNull();
    expect(s.ledger?.revision).toBe(4);
  });

  it("critique_ready kartı ekler ve bekleyen durumu kapatır; critique_failed uyarısı da kapatır", () => {
    let s = sessionReducer(withUser(), { kind: "critiqueStarted" });
    expect(s.critiquePending).toBe(true);
    const card = { critique_id: "c1", session_id: "s1", findings: [], summary: "ö" };
    s = apply(s, ev("session.critique_ready", { critique_id: "c1", card }));
    expect(s.critiques).toEqual([card]);
    expect(s.critiquePending).toBe(false);
    s = sessionReducer(s, { kind: "critiqueStarted" });
    s = apply(s, ev("session.limit_warning", { code: "critique_failed", message: "hata", error_code: "x" }));
    expect(s.critiquePending).toBe(false);
    expect(s.warnings[0]).toMatchObject({ code: "critique_failed", extra: { error_code: "x" } });
  });

  it("model_changed oturumu günceller", () => {
    const s = apply(
      withUser(),
      ev("session.model_changed", { provider: "gemini", model: "pro", family: "google", family_changed: true }),
    );
    expect(s.session).toMatchObject({ active_provider: "gemini", active_model: "pro", active_family: "google" });
    expect(s.modelNotice).toContain("gemini");
  });

  it("limit_warning aynı kodu tekleştirir, dismiss kaldırır", () => {
    let s = apply(
      withUser(),
      ev("session.limit_warning", { code: "prompt_over_budget", message: "a", chars: 1 }),
      ev("session.limit_warning", { code: "prompt_over_budget", message: "b", chars: 2 }),
    );
    expect(s.warnings).toHaveLength(1);
    expect(s.warnings[0]!.extra).toEqual({ chars: 2 });
    s = sessionReducer(s, { kind: "dismissWarning", code: "prompt_over_budget" });
    expect(s.warnings).toHaveLength(0);
  });
});

describe("parseSessionMessage / url", () => {
  it("hello/ping kontrol mesajıdır, olay değildir", () => {
    expect(parseSessionMessage(JSON.stringify({ type: "hello", last_seq: 4 }))).toEqual({
      kind: "control",
      type: "hello",
      lastSeq: 4,
    });
    expect(parseSessionMessage(JSON.stringify({ type: "ping", last_seq: 4 }))?.kind).toBe("control");
    expect(parseSessionMessage("{bozuk")).toBeNull();
    const m = parseSessionMessage(JSON.stringify(ev("session.turn_started", { turn_id: "a" }, 1)));
    expect(m?.kind).toBe("event");
  });

  it("URL since_seq ve token içerir, ws şemasına çevrilir", () => {
    const u = new URL(buildSessionWsUrl("http://127.0.0.1:7337", "s 1", 12, "T"));
    expect(u.protocol).toBe("ws:");
    expect(u.pathname).toBe("/ws/sessions/s%201");
    expect(u.searchParams.get("since_seq")).toBe("12");
    expect(u.searchParams.get("token")).toBe("T");
  });
});

// --- bağlantı sarmalayıcısı -------------------------------------------------------------------

class FakeSocket implements WsLike {
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  closed: number | null = null;
  constructor(readonly url: string) {}
  close(code?: number) {
    this.closed = code ?? 1000;
  }
  open() {
    this.onopen?.(new Event("open"));
  }
  send(o: unknown) {
    this.onmessage?.({ data: JSON.stringify(o) } as MessageEvent);
  }
  drop(code: number) {
    this.onclose?.({ code } as CloseEvent);
  }
}

function harness(over: Partial<SessionStreamOptions> = {}) {
  const sockets: FakeSocket[] = [];
  const timers: { fn: () => void; ms: number; id: number }[] = [];
  const events: SessionEvent[] = [];
  const statuses: string[] = [];
  const reconnects: boolean[] = [];
  let n = 0;
  const stream = new SessionEventStream({
    httpBase: "http://x",
    sessionId: "s1",
    sinceSeq: 5,
    token: () => "T",
    createSocket: (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s;
    },
    setTimer: (fn, ms) => {
      const id = ++n;
      timers.push({ fn, ms, id });
      return id;
    },
    clearTimer: (h) => {
      const i = timers.findIndex((t) => t.id === h);
      if (i >= 0) timers.splice(i, 1);
    },
    onEvent: (e) => events.push(e),
    onStatus: (s, d, r) => {
      statuses.push(d ? `${s}:${d}` : s);
      if (s === "open") reconnects.push(!!r);
    },
    ...over,
  });
  const fire = () => timers.shift()!.fn();
  return { stream, sockets, timers, events, statuses, reconnects, fire };
}

describe("SessionEventStream", () => {
  it("since_seq ile bağlanır; hello/ping'i yok sayar; kalıcı tekrarı atar, delta'yı geçirir", () => {
    const h = harness();
    h.stream.start();
    expect(new URL(h.sockets[0]!.url).searchParams.get("since_seq")).toBe("5");
    h.sockets[0]!.open();
    h.sockets[0]!.send({ type: "hello", last_seq: 7 });
    h.sockets[0]!.send({ type: "ping", last_seq: 7 });
    h.sockets[0]!.send(ev("session.turn_started", { turn_id: "a" }, 6));
    h.sockets[0]!.send(ev("session.turn_started", { turn_id: "a" }, 6)); // tekrar
    h.sockets[0]!.send(ev("session.turn_started", { turn_id: "b" }, 4)); // eski
    h.sockets[0]!.send(delta("x", 0));
    h.sockets[0]!.send(delta("x", 0)); // delta tekrarı reducer'a bırakılır
    expect(h.events.map((e) => e.seq)).toEqual([6, null, null]);
    expect(h.stream.lastSeq).toBe(6);
  });

  it("1013: hemen, son seq ile yeniden bağlanır ve yeniden bağlanma olarak bildirir", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.open();
    h.sockets[0]!.send(ev("session.turn_started", { turn_id: "a" }, 9));
    h.sockets[0]!.drop(1013);
    expect(h.timers[0]!.ms).toBe(250);
    h.fire();
    expect(new URL(h.sockets[1]!.url).searchParams.get("since_seq")).toBe("9");
    h.sockets[1]!.open();
    expect(h.reconnects).toEqual([false, true]);
  });

  it("1001 ve 1011: üstel geri çekilmeyle yeniden dener; başarılı açılış sayacı sıfırlar", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(1001);
    expect(h.timers[0]!.ms).toBe(500);
    h.fire();
    h.sockets[1]!.drop(1011);
    expect(h.timers[0]!.ms).toBe(1000);
    h.fire();
    h.sockets[2]!.open();
    h.sockets[2]!.drop(1001);
    expect(h.timers[0]!.ms).toBe(500);
  });

  it("4404: yeniden bağlanmaz, unknown_run ile durur", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.open();
    h.sockets[0]!.drop(4404);
    expect(h.timers).toHaveLength(0);
    expect(h.statuses.at(-1)).toBe("stopped:unknown_run");
  });

  it("1008: yetkisiz olarak durur", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(1008);
    expect(h.timers).toHaveLength(0);
    expect(h.statuses.at(-1)).toBe("stopped:unauthorized");
  });

  it("stop() zamanlayıcıyı ve soketi temizler", () => {
    const h = harness();
    h.stream.start();
    h.sockets[0]!.drop(1006);
    expect(h.timers).toHaveLength(1);
    h.stream.stop();
    expect(h.timers).toHaveLength(0);
    expect(h.statuses.at(-1)).toBe("stopped:closed");
  });

  it("open görmeden art arda kopuşta REST yoklaması 404 → durur", async () => {
    const h = harness({ probe: async () => "unknown_run" });
    h.stream.start();
    h.sockets[0]!.drop(1006);
    h.fire();
    h.sockets[1]!.drop(1006);
    await Promise.resolve();
    await Promise.resolve();
    expect(h.statuses.at(-1)).toBe("stopped:unknown_run");
    expect(h.timers).toHaveLength(0);
  });
});
