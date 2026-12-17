// `/ws/events` istemcisi (ADR-003 §7–§8). Uygulama oturumu boyunca TEK akış nesnesi yaşar; token
// değişince `setToken` ile yeniden bağlanır ve son görülen seq korunur.
//
// Bağlanma kipleri:
// - "hello": oturumdaki ilk bağlantı (son seq bilinmiyor). after_seq verilmez; hello'daki last_seq
//   başlangıç noktasıdır, geçmiş için bildirim yok.
// - "probe": token değişti (daemon yeniden başlamış olabilir) ve son seq S biliniyor. after_seq
//   VERİLMEDEN bağlanılır (hello M gelsin diye): M < S ise runs.db değişmiş (ör. farklı AIOS_HOME)
//   → S = M, bu soket canlı akış olarak sürer; M == S → kaçan yok, sürer; M > S → kaçan olaylar
//   var (ör. açılış reconcile'ının yazdığı run.interrupted): soket bırakılır ve after_seq=S ile
//   "catchup" bağlantısı açılır. Bu bağlantıda seq_id <= M olan olaylar GEÇMİŞTİR (`onBacklog`).
// - "resume": aynı token ile kopuş sonrası after_seq=S (geçmiş canlı gibi teslim edilir).
//
// Kimlik reddi: daemon WS'yi accept'ten ÖNCE reddeder → uvicorn el sıkışmada HTTP 403 döner →
// tarayıcı/WKWebView bunu 1008 değil 1006 olarak görür. Bu yüzden `open` görmeden kapanan her
// bağlantıda `refreshToken()` ile taze token istenir. Yeniden bağlanma kuralları (ADR-003 §8):
// - Açılmadan kapanışlar arasında en az MIN_RETRY_MS ve üstel artan bekleme (token değişse de).
// - Refresh kaynaklı token değişimleri ayrıca sayılır: TOKEN_CHANGE_WINDOW_MS içinde
//   TOKEN_CHANGE_LIMIT'ten fazlası → LONG_BACKOFF_MS.
// - Token değişmeden art arda NO_OPEN_LIMIT kez açılamazsa LONG_BACKOFF_MS.
// - `noOpen` yalnız sunucudan ilk mesaj (hello, olay ya da ping) gelince, üstel `attempt` ise ilk
//   mesajdan en az STABLE_MS sonra kapanan sokette sıfırlanır: açılıp mesajsız (1011/1013) ya da
//   hello'dan hemen sonra kapanan soket beklemeyi sıfırlamaz.
// - Açık soket 1012 (uvicorn kapanışı: daemon yeniden başlıyor) ile kapanırsa refresh + kısa
//   bekleme (RESTART_RETRY_MS) ile RESTART_GRACE_TRIES deneme yapılır (pencere başına bir kez).
// Açık soket 1008/1000 ile kapanırsa (ör. bilinmeyen tür) durulur; `setToken` yeni token ile uyandırır.
import { backoffMs, CLOSE_POLICY, parseEvent, type WsLike } from "../api/ws";
import type { OSEvent } from "../api/types";

/** Açılmadan art arda bu kadar kapanış (token değişmeden) sonrası uzun bekleme. */
export const NO_OPEN_LIMIT = 3;
export const LONG_BACKOFF_MS = 60_000;
/** Açılmadan kapanan bağlantılar arasında en az bu kadar beklenir (token değişse de). */
export const MIN_RETRY_MS = 1_000;
/** Refresh kaynaklı token değişimi: pencere içinde bu sayıdan fazlası → LONG_BACKOFF_MS. */
export const TOKEN_CHANGE_LIMIT = 5;
export const TOKEN_CHANGE_WINDOW_MS = 60_000;
/** uvicorn kapanırken açık sokete gönderdiği kod (daemon yeniden başlıyor). */
export const CLOSE_SERVICE_RESTART = 1012;
export const RESTART_RETRY_MS = 1_000;
/** 1012 sonrası kısa beklemeli deneme sayısı; RESTART_GRACE_WINDOW_MS içinde en fazla bir kez. */
export const RESTART_GRACE_TRIES = 15;
export const RESTART_GRACE_WINDOW_MS = 60_000;
/** İlk mesajdan en az bu kadar sonra kapanan soket kararlı sayılır (üstel bekleme sıfırlanır). */
export const STABLE_MS = 5_000;
/** Catch-up geçmişi bu kadar sessizlikten sonra tek parti olarak teslim edilir. */
export const BACKLOG_FLUSH_MS = 300;

export function buildEventsUrl(httpBase: string, token: string, afterSeq: number | null, types: readonly string[]): string {
  const u = new URL("/ws/events", httpBase);
  u.protocol = u.protocol === "https:" ? "wss:" : "ws:";
  if (afterSeq !== null) u.searchParams.set("after_seq", String(afterSeq));
  u.searchParams.set("token", token);
  u.searchParams.set("types", types.join(","));
  return u.toString();
}

export interface EventsStreamOptions {
  httpBase: string;
  /** null: bağlanılmaz (`setToken` ile verilir). */
  token: string | null;
  types: readonly string[];
  onEvent: (ev: OSEvent) => void;
  /** Her bağlantıda sunucunun `hello`'su geldi (ilk bağlantı ve yeniden bağlanmalar): bu andan sonraki
   *  olaylar akışa gelir; anlık görüntü burada alınırsa aradaki olay kaçmaz. */
  onHello?: () => void;
  /**
   * Token değişiminden sonra yakalanan geçmiş olaylar. Bir catch-up oturumu (token değişimi →
   * canlıya geçiş, kopuşlar dahil) birden çok partiye bölünebilir; hepsi aynı `session` ile gelir
   * (bildirim bütçesi oturum başına tutulur). Verilmezse `onEvent`'e gider.
   */
  onBacklog?: (evs: OSEvent[], session: number) => void;
  /** Açılmadan kapanışta taze token (ör. `TauriTokenProvider.refresh`). null: edinilemedi. */
  refreshToken?: () => Promise<string | null>;
  createSocket?: (url: string) => WsLike;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (h: unknown) => void;
  /** Saat (ms); token değişim penceresi ve 1012 penceresi için. Varsayılan `Date.now`. */
  now?: () => number;
}

type Mode = "hello" | "probe" | "after";

export class EventsStream {
  private lastSeq: number | null = null;
  /** Token değişti ve son seq daemon'a karşı doğrulanmalı (probe). */
  private verifySeq = false;
  /** catchup kipinde geçmişin üst sınırı (hello'daki M). */
  private backlogUntil: number | null = null;
  private backlog: OSEvent[] = [];
  private backlogTimer: unknown = null;
  /** Geçerli catch-up oturumu kimliği (`onBacklog`'a gider). */
  private session = 0;
  private token: string | null;
  private sock: WsLike | null = null;
  private timer: unknown = null;
  private attempt = 0;
  private noOpen = 0;
  /** Refresh kaynaklı token değişimlerinin zamanları (pencere içi). */
  private tokenChanges: number[] = [];
  /** 1012 sonrası kalan kısa beklemeli deneme; son 1012 ödeneğinin zamanı. */
  private restartGrace = 0;
  private restartGrantedAt: number | null = null;
  private wanted = false;
  private disposed = false;
  /** Her bağlan/durdur/token değişiminde artar; bayat refresh sonuçlarını ayıklar. */
  private gen = 0;
  private readonly o: Required<Omit<EventsStreamOptions, "onBacklog" | "refreshToken" | "onHello">> &
    Pick<EventsStreamOptions, "onBacklog" | "refreshToken" | "onHello">;

  constructor(opts: EventsStreamOptions) {
    this.o = {
      createSocket: (url) => new WebSocket(url) as unknown as WsLike,
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
      now: () => Date.now(),
      ...opts,
    };
    this.token = opts.token;
  }

  start(): this {
    this.wanted = true;
    this.connect();
    return this;
  }

  /** Token değişimi: aynı token ve akış etkinse bir şey yapmaz; null → bağlantı kapanır. */
  setToken(token: string | null): void {
    if (this.disposed) return;
    if (token === this.token && (this.wanted || token === null)) return;
    const changed = token !== this.token;
    this.token = token;
    this.disconnect();
    if (changed) this.tokenChanged();
    this.wanted = true;
    this.connect();
  }

  stop(): void {
    this.disposed = true;
    this.wanted = false;
    this.backlog = []; // kapanırken bildirim atılmaz
    this.disconnect();
  }

  /** Dışarıdan (`setToken`) gelen token değişimi: yeni token'a taze bekleme sayaçları. */
  private tokenChanged(): void {
    this.noOpen = 0;
    this.attempt = 0;
    this.restartGrace = 0;
    if (this.lastSeq !== null) this.verifySeq = true;
  }

  private disconnect(): void {
    this.gen += 1;
    if (this.timer !== null) this.o.clearTimer(this.timer);
    this.timer = null;
    this.flushBacklog();
    const s = this.sock;
    this.sock = null;
    if (s) {
      s.onopen = s.onmessage = s.onclose = s.onerror = null;
      s.close(1000);
    }
  }

  private schedule(ms: number): void {
    const g = this.gen;
    this.timer = this.o.setTimer(() => {
      if (g === this.gen) this.connect();
    }, ms);
  }

  private connect(): void {
    this.timer = null;
    if (!this.wanted || this.disposed || !this.token) return;
    this.gen += 1;
    let mode: Mode;
    if (this.lastSeq === null) mode = "hello";
    else if (this.verifySeq) mode = "probe";
    else mode = "after"; // catch-up ya da resume: ikisi de after_seq=son
    const after = mode === "after" ? this.lastSeq : null;
    const sock = this.o.createSocket(buildEventsUrl(this.o.httpBase, this.token, after, this.o.types));
    this.sock = sock;
    let opened = false;
    let liveAt: number | null = null;
    sock.onopen = () => {
      opened = true;
    };
    sock.onerror = () => {};
    sock.onmessage = (m) => {
      opened = true;
      if (liveAt === null) {
        // Sunucudan ilk mesaj: token ve akış çalışıyor → açılamama sayaçları sıfırlanır.
        liveAt = this.o.now();
        this.noOpen = 0;
        this.restartGrace = 0;
        // attempt burada sıfırlanmaz: ilk mesajdan sonra STABLE_MS dolmadan kapanan soket
        // (hello + anında kapanış) üstel beklemeyi sürdürür; yoksa 500 ms'lik döngü olur.
      }
      this.handle(sock, m.data);
    };
    sock.onclose = (c) => {
      if (this.sock !== sock) return;
      this.sock = null;
      if (liveAt !== null && this.o.now() - liveAt >= STABLE_MS) this.attempt = 0; // kararlıydı
      this.flushBacklog();
      if (!this.wanted) return;
      if (opened && (c.code === CLOSE_POLICY || c.code === 1000)) {
        this.wanted = false; // açık soketin bilinçli kapatılması: setToken uyandırır
        return;
      }
      if (opened && c.code === CLOSE_SERVICE_RESTART && this.grantRestartGrace()) {
        void this.retryWithRefresh(); // daemon yeniden başlıyor: token değişmiş olabilir
        return;
      }
      if (opened) {
        this.schedule(backoffMs(this.attempt++));
        return;
      }
      // Açılmadan kapandı: büyük olasılıkla el sıkışmada 403 (bayat token) ya da daemon kapalı.
      this.noOpen += 1;
      void this.retryWithRefresh();
    };
  }

  /** 1012 için kısa beklemeli deneme ödeneği (pencere başına bir kez). */
  private grantRestartGrace(): boolean {
    const now = this.o.now();
    if (this.restartGrantedAt !== null && now - this.restartGrantedAt < RESTART_GRACE_WINDOW_MS) return false;
    this.restartGrantedAt = now;
    this.restartGrace = RESTART_GRACE_TRIES;
    return true;
  }

  /** Açılmadan (ya da 1012 ile) kapanış sonrası: taze token iste, kurallara göre bekle. */
  private async retryWithRefresh(): Promise<void> {
    const g = this.gen;
    const before = this.token;
    let fresh: string | null = null;
    if (this.o.refreshToken) {
      try {
        fresh = await this.o.refreshToken();
      } catch {
        fresh = null;
      }
    }
    if (g !== this.gen || !this.wanted || this.disposed) return; // arada setToken/stop
    let delay: number;
    if (fresh && fresh !== before) {
      this.token = fresh;
      this.noOpen = 0; // yeni token'ın kendi NO_OPEN_LIMIT hakkı var
      if (this.lastSeq !== null) this.verifySeq = true;
      const now = this.o.now();
      this.tokenChanges = this.tokenChanges.filter((t) => now - t < TOKEN_CHANGE_WINDOW_MS);
      this.tokenChanges.push(now);
      delay = this.tokenChanges.length > TOKEN_CHANGE_LIMIT ? LONG_BACKOFF_MS : this.retryDelay();
    } else if (this.restartGrace > 0) {
      this.restartGrace -= 1;
      delay = RESTART_RETRY_MS;
    } else if (this.noOpen >= NO_OPEN_LIMIT) {
      delay = LONG_BACKOFF_MS;
    } else {
      delay = this.retryDelay();
    }
    this.schedule(delay);
  }

  private retryDelay(): number {
    return Math.max(MIN_RETRY_MS, backoffMs(this.attempt++));
  }

  private handle(sock: WsLike, data: unknown): void {
    if (typeof data !== "string") return;
    let v: unknown;
    try {
      v = JSON.parse(data);
    } catch {
      return;
    }
    if (typeof v !== "object" || v === null) return;
    const o = v as { type?: unknown; last_seq?: unknown };
    if (o.type === "hello") {
      if (typeof o.last_seq !== "number") return;
      this.onHello(sock, o.last_seq);
      if (this.sock === sock) this.o.onHello?.();
      return;
    }
    const ev = parseEvent(data);
    if (!ev) return;
    // hello gelmeden olay gelmez; yine de güvenli: başlangıç yoksa bu olayı baz al ama bildirme.
    if (this.lastSeq === null) {
      this.lastSeq = ev.seq_id;
      return;
    }
    if (ev.seq_id <= this.lastSeq) return;
    this.lastSeq = ev.seq_id;
    if (this.backlogUntil !== null && ev.seq_id <= this.backlogUntil) {
      this.backlog.push(ev);
      if (ev.seq_id === this.backlogUntil) this.flushBacklog();
      else this.armBacklogFlush();
      return;
    }
    this.flushBacklog();
    this.o.onEvent(ev);
  }

  private onHello(sock: WsLike, m: number): void {
    if (this.lastSeq === null) {
      this.lastSeq = m;
      return;
    }
    if (!this.verifySeq) return;
    this.verifySeq = false;
    if (m <= this.lastSeq) {
      // m < son: runs.db değişti (seq geri gitti) → sıfırla; m == son: kaçan yok. Soket canlı sürer.
      this.lastSeq = m;
      this.backlogUntil = null;
      return;
    }
    // Kaçan olaylar var: after_seq ile yeni catch-up oturumu.
    this.backlogUntil = m;
    this.session += 1;
    if (this.sock === sock) {
      this.sock = null;
      sock.onopen = sock.onmessage = sock.onclose = sock.onerror = null;
      sock.close(1000);
    }
    this.connect();
  }

  private armBacklogFlush(): void {
    if (this.backlogTimer !== null) this.o.clearTimer(this.backlogTimer);
    this.backlogTimer = this.o.setTimer(() => {
      this.backlogTimer = null;
      this.flushBacklog();
    }, BACKLOG_FLUSH_MS);
  }

  /** Bekleyen geçmiş partisini teslim eder (sınır `backlogUntil` kalır: kopuşta sınıflama sürer). */
  private flushBacklog(): void {
    if (this.backlogTimer !== null) this.o.clearTimer(this.backlogTimer);
    this.backlogTimer = null;
    const evs = this.backlog;
    if (evs.length === 0) return;
    this.backlog = [];
    if (this.o.onBacklog) this.o.onBacklog(evs, this.session);
    else evs.forEach((e) => this.o.onEvent(e));
  }
}
