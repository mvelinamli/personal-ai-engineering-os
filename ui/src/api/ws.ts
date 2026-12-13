// Koşu olay akışı: `WS /ws/runs/{id}?after_seq=N&token=T` (daemon/api/ws.py).
// - Her mesaj OSEvent JSON'udur. `seq_id` artar ama ARDIŞIK DEĞİLDİR (küresel sayaç): boşluk
//   varsayımı yapılmaz, yalnız son görülenden büyük olaylar kabul edilir.
// - `event_type` alanı olmayan mesajlar (ör. {"type":"ping","last_seq":N}) olay değildir, atlanır.
// - Kapanış kodları: 1008 yetki/origin (yeniden bağlanma, token iste); 4404 bilinmeyen koşu (dur);
//   1013 geride kalındı (son seq_id ile hemen yeniden bağlan); 1011 daemon hazır değil (üstel
//   bekleme); 1000 normal kapanış (yeniden bağlanma).
// - DİKKAT: daemon yetki/origin reddini el sıkışmada HTTP 403 ile yapar; tarayıcı bunu 1008 değil
//   1006 (anormal kapanış) olarak bildirir. Bu yüzden `open` görmeden art arda
//   PROBE_AFTER_FAILURES kopuşta REST snapshot ile yoklanır (`probe`): 401 → yetkisiz (token kapısı),
//   404 → bilinmeyen koşu (dur). 1008 dalı yine de kalır (sunucu açık soketi 1008 ile kapatabilir).
// - Koşu terminal duruma geçince istemci bağlantıyı kendisi kapatır (sunucu açık tutar); ama hemen
//   değil: terminal olaydan sonra gelen olaylar (run.completed, kept_worktrees uyarısı) kaybolmasın
//   diye ilk `ping`e ya da TERMINAL_GRACE_MS sessizliğe kadar bekler.
// Saf mantık (`acceptEvent`, `closeDecision`, `isTerminalEvent`, `backoffMs`, `buildWsUrl`) ayrı ve test edilir.
import { TERMINAL_RUN_STATES, type OSEvent, type RunState } from "./types";

export const CLOSE_NORMAL = 1000;
export const CLOSE_POLICY = 1008; // güvenlik ara katmanı reddi (token/origin)
export const CLOSE_TRY_AGAIN = 1013;
export const CLOSE_INTERNAL = 1011; // daemon hazır değil
export const CLOSE_UNKNOWN_RUN = 4404;
/** `open` görülmeden bu kadar art arda kopuşta REST ile yoklanır (tarayıcıda 403 → 1006). */
export const PROBE_AFTER_FAILURES = 2;
/** Terminal olaydan sonra kapanmadan önce beklenen sessizlik (ms). */
export const TERMINAL_GRACE_MS = 3000;

// --- saf mantık ---------------------------------------------------------------------------------

export interface SeqState {
  lastSeq: number;
}

/** Olay yeni mi? Yeniyse güncel durumu döndürür; tekrar/eski ise `accepted: false`. */
export function acceptEvent(
  state: SeqState,
  ev: Pick<OSEvent, "seq_id">,
): { accepted: boolean; state: SeqState } {
  if (!Number.isInteger(ev.seq_id) || ev.seq_id <= state.lastSeq) {
    return { accepted: false, state };
  }
  return { accepted: true, state: { lastSeq: ev.seq_id } };
}

/** Ham mesajı OSEvent'e çevirir; olay olmayan (ping vb. `event_type`sız) ya da bozuk mesajda null. */
export function parseEvent(data: unknown): OSEvent | null {
  if (typeof data !== "string") return null;
  let v: unknown;
  try {
    v = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof v !== "object" || v === null) return null;
  const o = v as Partial<OSEvent>;
  if (typeof o.seq_id !== "number" || typeof o.event_type !== "string") return null;
  return { ...o, payload: o.payload ?? {} } as OSEvent;
}

export type CloseDecision =
  | { kind: "reconnect"; immediate: boolean }
  | { kind: "stop"; reason: "unknown_run" | "unauthorized" | "closed" };

/** Sunucunun canlılık mesajı mı? (`{"type":"ping","last_seq":N}`) */
export function isPing(data: unknown): boolean {
  if (typeof data !== "string") return false;
  try {
    const v: unknown = JSON.parse(data);
    return typeof v === "object" && v !== null && (v as { type?: unknown }).type === "ping";
  } catch {
    return false;
  }
}

/** Olay koşuyu terminal duruma (COMPLETED/ABORTED) geçirdi mi? */
export function isTerminalEvent(ev: Pick<OSEvent, "event_type" | "payload">): boolean {
  if (ev.event_type === "run.completed") return true;
  if (ev.event_type !== "run.state_changed") return false;
  return TERMINAL_RUN_STATES.includes(ev.payload.to as RunState);
}

/** Kapanış koduna göre ne yapılacağı. `wanted=false` ise kullanıcı kapattı: dur. */
export function closeDecision(code: number, wanted: boolean): CloseDecision {
  if (!wanted) return { kind: "stop", reason: "closed" };
  if (code === CLOSE_UNKNOWN_RUN) return { kind: "stop", reason: "unknown_run" };
  if (code === CLOSE_POLICY) return { kind: "stop", reason: "unauthorized" };
  if (code === CLOSE_TRY_AGAIN) return { kind: "reconnect", immediate: true };
  if (code === CLOSE_NORMAL) return { kind: "stop", reason: "closed" };
  // 1011 ve anormal kapanışlar (1006 vb.): üstel bekleme ile yeniden dene.
  return { kind: "reconnect", immediate: false };
}

/** Üstel geri çekilme: 500ms, 1s, 2s, ... en fazla 15s. */
export function backoffMs(attempt: number, base = 500, max = 15_000): number {
  return Math.min(max, base * 2 ** Math.max(0, attempt));
}

export function buildWsUrl(httpBase: string, runId: string, afterSeq: number, token: string | null) {
  const u = new URL(`/ws/runs/${encodeURIComponent(runId)}`, httpBase);
  u.protocol = u.protocol === "https:" ? "wss:" : "ws:";
  u.searchParams.set("after_seq", String(afterSeq));
  if (token) u.searchParams.set("token", token);
  return u.toString();
}

// --- bağlantı yöneticisi ------------------------------------------------------------------------

export type StreamStatus = "connecting" | "open" | "reconnecting" | "stopped";

/** REST yoklamasının sonucu: `ok` → yeniden bağlanmaya devam, diğerleri → dur. */
export type ProbeResult = "ok" | "unauthorized" | "unknown_run";

export interface WsLike {
  onopen: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  close(code?: number): void;
}

export interface RunStreamOptions {
  httpBase: string;
  runId: string;
  afterSeq?: number;
  token: () => string | null;
  onEvent: (ev: OSEvent) => void;
  onStatus?: (s: StreamStatus, detail?: string) => void;
  createSocket?: (url: string) => WsLike;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (h: unknown) => void;
  /** 1013'te bekleme (ms); son seq_id ile hemen yeniden bağlanılır. */
  tryAgainDelayMs?: number;
  /** `open` olmadan art arda kopuşta çağrılır (REST snapshot yoklaması). */
  probe?: () => Promise<ProbeResult>;
  /** Terminal olay sonrası sessizlik bekleme süresi (ms). */
  terminalGraceMs?: number;
}

export class RunEventStream {
  private seq: SeqState;
  private sock: WsLike | null = null;
  private wanted = true;
  private attempt = 0;
  private failsWithoutOpen = 0;
  private timer: unknown = null;
  private graceTimer: unknown = null;
  private ending = false;
  private readonly o: Required<
    Pick<RunStreamOptions, "createSocket" | "setTimer" | "clearTimer" | "tryAgainDelayMs" | "terminalGraceMs">
  > &
    RunStreamOptions;

  constructor(opts: RunStreamOptions) {
    this.o = {
      createSocket: (url) => new WebSocket(url) as unknown as WsLike,
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
      tryAgainDelayMs: 250,
      terminalGraceMs: TERMINAL_GRACE_MS,
      ...opts,
    };
    this.seq = { lastSeq: opts.afterSeq ?? 0 };
  }

  get lastSeq(): number {
    return this.seq.lastSeq;
  }

  start(): this {
    this.wanted = true;
    this.connect("connecting");
    return this;
  }

  stop(): void {
    this.finish("closed");
  }

  /** Bağlantıyı yakında kapat: ilk ping'de ya da `terminalGraceMs` sessizlikte (birikmiş olaylar
   *  kaybolmaz). Terminal olayda ve sürdürülemez (INTERRUPTED) koşuda kullanılır. */
  endSoon(reason = "terminal"): void {
    if (!this.wanted) return;
    this.ending = true;
    this.armGrace(reason);
  }

  private armGrace(reason: string): void {
    if (this.graceTimer !== null) this.o.clearTimer(this.graceTimer);
    this.graceTimer = this.o.setTimer(() => this.finish(reason), this.o.terminalGraceMs);
  }

  private finish(reason: string): void {
    if (!this.wanted && this.sock === null && this.timer === null && this.graceTimer === null) return;
    this.wanted = false;
    if (this.timer !== null) this.o.clearTimer(this.timer);
    if (this.graceTimer !== null) this.o.clearTimer(this.graceTimer);
    this.timer = null;
    this.graceTimer = null;
    const s = this.sock;
    this.sock = null;
    if (s) {
      s.onclose = null;
      s.onmessage = null;
      s.onerror = null;
      s.close(CLOSE_NORMAL);
    }
    this.o.onStatus?.("stopped", reason);
  }

  private connect(status: StreamStatus): void {
    this.timer = null;
    if (!this.wanted) return;
    this.o.onStatus?.(status);
    const url = buildWsUrl(this.o.httpBase, this.o.runId, this.seq.lastSeq, this.o.token());
    const sock = this.o.createSocket(url);
    this.sock = sock;
    sock.onopen = () => {
      this.attempt = 0;
      this.failsWithoutOpen = 0;
      this.o.onStatus?.("open");
    };
    sock.onmessage = (m) => {
      const ev = parseEvent(m.data);
      if (!ev) {
        // Terminal sonrası ilk ping: sunucu kuyruğu boşalttı, artık kapatılabilir.
        if (this.ending && isPing(m.data)) this.finish("terminal");
        return;
      }
      const r = acceptEvent(this.seq, ev);
      this.seq = r.state;
      if (!r.accepted) return;
      this.o.onEvent(ev);
      if (isTerminalEvent(ev)) this.ending = true;
      if (this.ending) this.armGrace("terminal");
    };
    sock.onerror = () => {
      /* onclose her zaman ardından gelir */
    };
    sock.onclose = (c) => {
      if (this.sock !== sock) return;
      this.sock = null;
      if (this.ending) {
        this.finish("terminal");
        return;
      }
      const d = closeDecision(c.code, this.wanted);
      if (d.kind === "stop") {
        this.finish(d.reason);
        return;
      }
      const delay = d.immediate ? this.o.tryAgainDelayMs : backoffMs(this.attempt);
      this.attempt += 1;
      this.failsWithoutOpen += 1;
      this.o.onStatus?.("reconnecting");
      this.timer = this.o.setTimer(() => this.connect("reconnecting"), delay);
      if (this.failsWithoutOpen >= PROBE_AFTER_FAILURES && this.o.probe) void this.runProbe();
    };
  }

  private async runProbe(): Promise<void> {
    let r: ProbeResult;
    try {
      r = await this.o.probe!();
    } catch {
      return; // ağ hatası vb.: üstel beklemeyle denemeye devam
    }
    if (!this.wanted || r === "ok") return;
    this.finish(r);
  }
}
