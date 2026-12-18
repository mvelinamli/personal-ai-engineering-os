// ASK/DESIGN oturum akışı (ADR-008 D10, D14): `WS /ws/sessions/{id}?since_seq=N&token=T`.
// - Bağlanma sırası: önce REST snapshot, sonra `since_seq=snapshot.last_seq` ile WS (`useSession`).
// - Kalıcı olaylar (`seq` dolu) oturum başına monotonik; `seq <= görülen` olanlar atılır.
// - `message_delta` kalıcı değildir (seq null): kopuşta kaybolur; yeniden bağlanınca snapshot'taki
//   `in_flight` + WS başındaki delta halkası metni tamamlar. Halka snapshot'ın üstünü örtebilir;
//   bu yüzden her delta `offset` (code point; Python) ile kırpılır: bilinen uçtan önce kalan kısım atılır.
// - Başlangıç `{type:"hello"|"ping", last_seq}` mesajları olay değildir.
// - Kapanış kodları (`closeDecision`, ws.ts ile ortak): 4404 dur (oturum yok); 1008 dur (yetkisiz);
//   1013 hemen yeniden bağlan (since_seq = son kalıcı seq); 1001 (daemon kapanıyor), 1011 ve anormal
//   kapanışlar üstel bekleme ile yeniden dene. `open` olmadan art arda kopuşta REST ile yoklanır.
// Bu dosyada iki parça var: saf reducer (`sessionReducer`) ve küçük bağlantı sarmalayıcısı
// (`SessionEventStream`).
import { t } from "../i18n";
import {
  backoffMs,
  CLOSE_NORMAL,
  closeDecision,
  PROBE_AFTER_FAILURES,
  type ProbeResult,
  type StreamStatus,
  type WsLike,
} from "./ws";
import type {
  ChatTurn,
  CritiqueCard,
  DecisionLedger,
  Session,
  SessionEvent,
  SessionSnapshot,
  SessionTask,
  TurnAccepted,
} from "./types";

// --- saf yardımcılar ----------------------------------------------------------------------------

/** Code point uzunluğu (daemon `offset`'i Python `len(str)`; JS `.length` UTF-16'dır). */
export function cpLength(s: string): number {
  let n = 0;
  for (const _ of s) n += 1;
  return n;
}

/** Metnin ilk `n` code point'inden sonrasını döndürür. */
export function cpSlice(s: string, n: number): string {
  if (n <= 0) return s;
  let i = 0;
  let seen = 0;
  for (const ch of s) {
    if (seen >= n) break;
    seen += 1;
    i += ch.length;
  }
  return s.slice(i);
}

/** Hata ipuçları (daemon `_hints_for` ile aynı; yeniden başlatma sonrası snapshot turları için). */
export function hintsFor(errorKind: string | null | undefined): string[] {
  if (errorKind === "workspace_refusal") return ["disable_ask_tools", "change_model"];
  if (errorKind === "quota_limit" || errorKind === "unavailable" || errorKind === "auth") return ["change_model"];
  return [];
}

// --- durum + reducer ----------------------------------------------------------------------------

export interface InFlightState {
  turnId: string;
  text: string;
  /** Şimdiye dek alınan toplam code point (bir sonraki delta bundan itibaren eklenir). */
  offset: number;
  /** Halka dışı boşluk görüldü: metin eksik olabilir; snapshot ile yeniden senkronize edilene dek bayat. */
  stale?: boolean;
}

export interface TurnFailure {
  turnId: string;
  errorKind: string;
  detail: string;
  interrupted: boolean;
  hints: string[];
}

export interface LimitWarning {
  code: string;
  message: string;
  extra: Record<string, unknown>;
}

export interface LedgerChange {
  revision: number;
  reason: string;
  added: string[];
  removed: string[];
  dropped: string[];
}

export interface SessionViewState {
  session: Session | null;
  turns: ChatTurn[];
  ledger: DecisionLedger | null;
  critiques: CritiqueCard[];
  lastSeq: number;
  inFlight: InFlightState | null;
  /** Tamamlanan/başarısız asistan tur kimlikleri: sonradan gelen geç delta'lar yok sayılır. */
  closedTurns: string[];
  failure: TurnFailure | null;
  warnings: LimitWarning[];
  /** `ledger_updated` ile bildirilen ama henüz çekilmemiş revizyon (kanca `GET /ledger` ile çeker). */
  ledgerDirty: number | null;
  lastLedgerChange: LedgerChange | null;
  critiquePending: boolean;
  /** Bilinmeyen kullanıcı turu görüldü: kanca snapshot'ı yeniden çeker. */
  resync: boolean;
  /** Resync'in nedeni bilinmeyen kullanıcı turuysa o turun idx'i (tur elde olunca temizlenir). */
  missingUserIdx: number | null;
  /** Bayat snapshot sonrası art arda istenen resync sayısı (sınır: MAX_RESYNC_ATTEMPTS). */
  resyncAttempts: number;
  /** Son model değişikliği bildirimi (görüntü). */
  modelNotice: string | null;
  /** Görev önerileri / başlatılmış görevler (ADR-012 D4): snapshot `tasks` + `task_*` olayları. */
  tasks: SessionTask[];
}

export const INITIAL_SESSION_STATE: SessionViewState = {
  session: null,
  turns: [],
  ledger: null,
  critiques: [],
  lastSeq: 0,
  inFlight: null,
  closedTurns: [],
  failure: null,
  warnings: [],
  ledgerDirty: null,
  lastLedgerChange: null,
  critiquePending: false,
  resync: false,
  missingUserIdx: null,
  resyncAttempts: 0,
  modelNotice: null,
  tasks: [],
};

/** Bayat snapshot'ın ardından en fazla bu kadar yeniden çekme istenir (sonsuz döngü yok). */
export const MAX_RESYNC_ATTEMPTS = 2;

export type SessionAction =
  | { kind: "snapshot"; snapshot: SessionSnapshot }
  | { kind: "event"; event: SessionEvent }
  | { kind: "userSent"; content: string; accepted: TurnAccepted; sessionId: string; now: string }
  | { kind: "ledgerLoaded"; ledger: DecisionLedger | null }
  | { kind: "session"; session: Session }
  | { kind: "critiqueStarted" }
  | { kind: "critiqueFailed" }
  | { kind: "resyncDone" }
  | { kind: "dismissWarning"; code: string }
  /** `POST /tasks` yanıtı (olay gecikse de kart hemen koşuya bağlanır). */
  | { kind: "taskStarted"; task: Pick<SessionTask, "proposal_id" | "run_id" | "title"> & Partial<SessionTask>; now: string };

const MAX_CLOSED = 100;

function upsertTurn(turns: ChatTurn[], turn: ChatTurn): ChatTurn[] {
  const i = turns.findIndex((t) => t.turn_id === turn.turn_id || t.idx === turn.idx);
  const out = i >= 0 ? turns.map((t, k) => (k === i ? { ...t, ...turn } : t)) : [...turns, turn];
  return out.sort((a, b) => a.idx - b.idx);
}

function str(v: unknown, d = ""): string {
  return typeof v === "string" ? v : d;
}
function num(v: unknown, d = 0): number {
  return typeof v === "number" && Number.isFinite(v) ? v : d;
}
function strList(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
}

/** Görevi `proposal_id` ile birleştirir; başlatılmış (run_id dolu) kayıt başlatılmamışla ezilmez. */
export function upsertTask(tasks: SessionTask[], t: SessionTask): SessionTask[] {
  const i = tasks.findIndex((x) => x.proposal_id === t.proposal_id);
  if (i < 0) return [...tasks, t];
  const cur = tasks[i]!;
  const merged: SessionTask = {
    ...cur,
    ...t,
    run_id: t.run_id ?? cur.run_id ?? null,
    started_at: t.started_at ?? cur.started_at ?? null,
    turn_id: t.turn_id ?? cur.turn_id ?? null,
  };
  return tasks.map((x, k) => (k === i ? merged : x));
}

/** Başlatılmamış görevin kalıcı otomatik-başlatma notunu (hata/atlanma) günceller; kayıt yoksa/başlamışsa dokunmaz. */
function patchTask(tasks: SessionTask[], proposalId: string, patch: Partial<SessionTask>): SessionTask[] {
  return tasks.map((x) => (x.proposal_id === proposalId && !x.run_id ? { ...x, ...patch } : x));
}

function mergeTasks(base: SessionTask[], add: readonly SessionTask[]): SessionTask[] {
  return add.reduce((acc, t) => upsertTask(acc, t), base);
}

function close(state: SessionViewState, turnId: string): string[] {
  const c = state.closedTurns.includes(turnId) ? state.closedTurns : [...state.closedTurns, turnId];
  return c.length > MAX_CLOSED ? c.slice(c.length - MAX_CLOSED) : c;
}

/** Bir delta'yı mevcut metne ekler: bilinen uçtan önce kalan (tekrar eden) kısım atılır. */
export function applyDelta(
  cur: InFlightState,
  text: string,
  offset: number,
): InFlightState {
  const n = cpLength(text);
  const end = offset + n;
  if (end <= cur.offset) return cur; // tamamen tekrar
  const fresh = offset < cur.offset ? cpSlice(text, cur.offset - offset) : text;
  // offset > cur.offset: halka dışında kalmış boşluk. Metni boşluksuz birleştirmek akışı bozar;
  // delta eklenmez, akış bayat işaretlenir (reducer `resync` ister; kanca snapshot'ı yeniden çeker).
  if (offset > cur.offset) return cur.stale ? cur : { ...cur, stale: true };
  return { ...cur, text: cur.text + fresh, offset: end };
}

function onEvent(state: SessionViewState, ev: SessionEvent): SessionViewState {
  const p = ev.payload ?? {};
  // Kalıcı olay tekrarı (yeniden bağlanma / snapshot ile örtüşme).
  if (ev.seq !== null && ev.seq !== undefined) {
    if (ev.seq <= state.lastSeq) return state;
    state = { ...state, lastSeq: ev.seq };
  }
  switch (ev.type) {
    case "session.turn_started": {
      const turnId = str(p.turn_id);
      const userIdx = num(p.user_idx, -1);
      // user_idx yoksa/negatifse "eksik kullanıcı turu" izi tutulmaz (gereksiz resync döngüsü olmasın).
      const known = userIdx < 0 || state.turns.some((t) => t.idx === userIdx);
      return {
        ...state,
        inFlight: { turnId, text: "", offset: 0 },
        failure: null,
        resyncAttempts: 0, // yeni tur: sınırlı resync sayacı sıfırlanır
        resync: state.resync || !known,
        missingUserIdx: known ? state.missingUserIdx : userIdx,
      };
    }
    case "session.message_delta": {
      const turnId = str(p.turn_id);
      if (state.closedTurns.includes(turnId)) return state; // tur bitti: geç delta
      const text = str(p.text);
      const offset = num(p.offset, state.inFlight?.turnId === turnId ? state.inFlight.offset : 0);
      const cur =
        state.inFlight && state.inFlight.turnId === turnId
          ? state.inFlight
          : { turnId, text: "", offset: 0 };
      const next = applyDelta(cur, text, offset);
      if (next === state.inFlight) return state;
      const gap = next.stale === true && cur.stale !== true;
      return { ...state, inFlight: next, resync: state.resync || gap };
    }
    case "session.turn_completed": {
      const turnId = str(p.turn_id);
      const turn: ChatTurn = {
        turn_id: turnId,
        session_id: ev.session_id,
        idx: num(p.idx),
        role: "assistant",
        content: str(p.content),
        provider: typeof p.provider === "string" ? p.provider : null,
        model_name: typeof p.model === "string" ? p.model : null,
        referenced_files: strList(p.referenced_files),
        tokens_in: typeof p.tokens_in === "number" ? p.tokens_in : null,
        tokens_out: typeof p.tokens_out === "number" ? p.tokens_out : null,
        status: "complete",
        error_kind: null,
        created_at: ev.ts,
      } as ChatTurn;
      return {
        ...state,
        turns: upsertTurn(state.turns, turn),
        inFlight: state.inFlight?.turnId === turnId ? null : state.inFlight,
        closedTurns: close(state, turnId),
        failure: null,
        resyncAttempts: 0,
      };
    }
    case "session.turn_failed": {
      const turnId = str(p.turn_id);
      const interrupted = p.interrupted === true;
      const kind = str(p.error_kind, "unknown");
      const partial = str(p.partial_text) || (state.inFlight?.turnId === turnId ? state.inFlight.text : "");
      const turn: ChatTurn = {
        turn_id: turnId,
        session_id: ev.session_id,
        idx: num(p.idx),
        role: "assistant",
        content: partial,
        status: interrupted ? "interrupted" : "failed",
        error_kind: kind,
        created_at: ev.ts,
      } as ChatTurn;
      return {
        ...state,
        turns: upsertTurn(state.turns, turn),
        inFlight: state.inFlight?.turnId === turnId ? null : state.inFlight,
        closedTurns: close(state, turnId),
        resyncAttempts: 0,
        failure: {
          turnId,
          errorKind: kind,
          detail: str(p.detail),
          interrupted,
          hints: strList(p.hints),
        },
      };
    }
    case "session.ledger_updated": {
      const rev = num(p.revision);
      return {
        ...state,
        ledgerDirty: Math.max(rev, state.ledgerDirty ?? 0),
        lastLedgerChange: {
          revision: rev,
          reason: str(p.reason),
          added: strList(p.added),
          removed: strList(p.removed),
          dropped: strList(p.dropped),
        },
        session: state.session ? { ...state.session, ledger_rev: Math.max(rev, state.session.ledger_rev ?? 0) } : null,
      };
    }
    case "session.critique_ready": {
      const card = p.card as CritiqueCard | undefined;
      if (!card || typeof card.critique_id !== "string") return { ...state, critiquePending: false };
      const rest = state.critiques.filter((c) => c.critique_id !== card.critique_id);
      return { ...state, critiques: [...rest, card], critiquePending: false };
    }
    case "session.model_changed": {
      const provider = str(p.provider);
      const model = str(p.model);
      return {
        ...state,
        session: state.session
          ? {
              ...state.session,
              active_provider: provider || state.session.active_provider,
              active_model: model || state.session.active_model,
              active_family: (typeof p.family === "string" ? p.family : state.session.active_family) as Session["active_family"],
            }
          : null,
        modelNotice: t(p.family_changed === true ? "system.session.modelChangedFamily" : "system.session.modelChanged", { provider, model }),
        failure: null,
      };
    }
    case "session.task_proposed": {
      const proposalId = str(p.proposal_id);
      if (!proposalId) return state;
      const task: SessionTask = {
        proposal_id: proposalId,
        session_id: ev.session_id,
        turn_id: typeof p.turn_id === "string" ? p.turn_id : null,
        source: "model",
        title: str(p.title),
        request: str(p.request),
        run_id: null,
        created_at: ev.ts,
        started_at: null,
        start_error: null,
        skip_reason: null,
      };
      return { ...state, tasks: upsertTask(state.tasks, task) };
    }
    case "session.task_started": {
      const proposalId = str(p.proposal_id);
      const runId = str(p.run_id);
      if (!proposalId || !runId) return state;
      const prev = state.tasks.find((x) => x.proposal_id === proposalId);
      const task: SessionTask = {
        proposal_id: proposalId,
        session_id: ev.session_id,
        turn_id: typeof p.turn_id === "string" ? p.turn_id : (prev?.turn_id ?? null),
        source: p.source === "manual" ? "manual" : "model",
        title: str(p.title, prev?.title ?? ""),
        request: prev?.request ?? "",
        run_id: runId,
        created_at: prev?.created_at ?? ev.ts,
        started_at: ev.ts,
        start_error: null,
        skip_reason: null,
      };
      const runs = state.session?.task_run_ids ?? [];
      return {
        ...state,
        tasks: upsertTask(state.tasks, task),
        session:
          state.session && !runs.includes(runId)
            ? { ...state.session, task_run_ids: [...runs, runId] }
            : state.session,
      };
    }
    case "session.task_start_failed": {
      const proposalId = str(p.proposal_id);
      if (!proposalId) return state;
      const prev = state.tasks.find((x) => x.proposal_id === proposalId);
      if (prev?.run_id) return state;
      return { ...state, tasks: patchTask(state.tasks, proposalId, { start_error: str(p.code, "unknown") }) };
    }
    case "session.task_auto_skipped": {
      const proposalId = str(p.proposal_id);
      if (!proposalId) return state;
      const reason = p.reason;
      if (reason !== "session_not_active" && reason !== "task_running" && reason !== "auto_limit") return state;
      return { ...state, tasks: patchTask(state.tasks, proposalId, { skip_reason: reason }) };
    }
    case "session.limit_warning": {
      const code = str(p.code, "unknown");
      const { code: _c, message, ...extra } = p;
      const w: LimitWarning = { code, message: str(message), extra };
      return {
        ...state,
        warnings: [...state.warnings.filter((x) => x.code !== code), w],
        critiquePending: code === "critique_failed" ? false : state.critiquePending,
      };
    }
    default:
      return state;
  }
}

export function sessionReducer(state: SessionViewState, action: SessionAction): SessionViewState {
  switch (action.kind) {
    case "snapshot": {
      const s = action.snapshot;
      const prevSame = state.session?.session_id === s.session.session_id;
      const base = prevSame ? state : INITIAL_SESSION_STATE;
      const snapSeq = s.last_seq ?? 0;
      if (prevSame && snapSeq < state.lastSeq) {
        // Bayat snapshot (istek uçuştayken WS daha yeni olay işledi): turları/in_flight'ı/defteri
        // ezmez; yalnız elde olmayan turları birleştirir.
        const missing = s.turns.filter(
          (t) => !state.turns.some((x) => x.turn_id === t.turn_id || x.idx === t.idx),
        );
        const turns =
          missing.length === 0
            ? state.turns
            : [...state.turns, ...missing].sort((a, b) => a.idx - b.idx);
        // Yerel in_flight bayatsa ve snapshot aynı turun daha ilerisini taşıyorsa yalnız in_flight alınır
        // (araya giren kalıcı olay snapshot'ı bayat göstermiş olabilir); stale temizlenir.
        let inFlight = state.inFlight;
        const sf = s.in_flight;
        if (
          inFlight?.stale &&
          sf &&
          sf.turn_id === inFlight.turnId &&
          !state.closedTurns.includes(sf.turn_id) &&
          sf.offset > inFlight.offset &&
          cpLength(sf.text_so_far) >= cpLength(inFlight.text)
        ) {
          inFlight = { turnId: sf.turn_id, text: sf.text_so_far, offset: sf.offset };
        }
        const missingUserIdx =
          state.missingUserIdx !== null && !turns.some((t) => t.idx === state.missingUserIdx)
            ? state.missingUserIdx
            : null;
        const needResync = inFlight?.stale === true || missingUserIdx !== null;
        const retry = needResync && state.resyncAttempts < MAX_RESYNC_ATTEMPTS;
        const attempts = needResync ? state.resyncAttempts + (retry ? 1 : 0) : 0;
        const tasks = (s.tasks ?? []).some((x) => !state.tasks.some((y) => y.proposal_id === x.proposal_id && (y.run_id || !x.run_id)))
          ? mergeTasks(state.tasks, s.tasks ?? [])
          : state.tasks;
        if (
          tasks === state.tasks &&
          turns === state.turns &&
          inFlight === state.inFlight &&
          missingUserIdx === state.missingUserIdx &&
          attempts === state.resyncAttempts &&
          state.resync === retry
        )
          return state;
        return {
          ...state,
          turns,
          tasks,
          inFlight,
          missingUserIdx,
          resyncAttempts: attempts,
          resync: retry,
        };
      }
      // Snapshot'taki in_flight, elimizdekinden ilerideyse kullanılır (aynı tur: daha uzun olan kazanır).
      // Yerelde kapanmış bir tura ait in_flight yok sayılır.
      let inFlight: InFlightState | null = base.inFlight;
      const snapFlight = s.in_flight && !base.closedTurns.includes(s.in_flight.turn_id) ? s.in_flight : null;
      if (snapFlight) {
        const snapIn: InFlightState = {
          turnId: snapFlight.turn_id,
          text: snapFlight.text_so_far,
          offset: snapFlight.offset,
        };
        inFlight =
          base.inFlight &&
          base.inFlight.turnId === snapIn.turnId &&
          base.inFlight.offset >= snapIn.offset &&
          !base.inFlight.stale
            ? base.inFlight
            : snapIn;
      } else if (inFlight && !s.in_flight) {
        // Snapshot'ta uçuşta tur yok ama elimizde var: tur bitmiş olabilir; snapshot'taki tur listesine bak.
        if (s.turns.some((t) => t.turn_id === inFlight!.turnId && t.status !== "streaming")) inFlight = null;
      }
      const lastFailed = [...s.turns].reverse().find((t) => t.role === "assistant");
      const failure =
        !snapFlight && lastFailed && (lastFailed.status === "failed" || lastFailed.status === "interrupted")
          ? {
              turnId: lastFailed.turn_id,
              errorKind: lastFailed.error_kind ?? "unknown",
              detail: "",
              interrupted: lastFailed.status === "interrupted",
              hints: hintsFor(lastFailed.error_kind),
            }
          : null;
      const ledgerDirty =
        s.ledger && (base.ledgerDirty === null || s.ledger.revision >= base.ledgerDirty) ? null : base.ledgerDirty;
      return {
        ...base,
        session: s.session,
        turns: s.turns.slice().sort((a, b) => a.idx - b.idx),
        ledger: s.ledger ?? null,
        critiques: s.critiques ?? [],
        // Snapshot görev listesi esastır; yerelde (POST yanıtı/olay) bilinen başlatma bilgisi korunur.
        tasks: mergeTasks(s.tasks ?? [], base.tasks.filter((x) => x.run_id)),
        lastSeq: Math.max(base.lastSeq, snapSeq),
        inFlight,
        failure: base.failure && base.failure.turnId === failure?.turnId ? base.failure : failure,
        ledgerDirty,
        resync: false,
        missingUserIdx: null,
        resyncAttempts: 0,
      };
    }
    case "event":
      return onEvent(state, action.event);
    case "userSent": {
      const turn = {
        turn_id: action.accepted.user_turn_id,
        session_id: action.sessionId,
        idx: action.accepted.user_idx,
        role: "user",
        content: action.content,
        status: "complete",
        created_at: action.now,
      } as ChatTurn;
      if (state.turns.some((t) => t.idx === turn.idx)) return state;
      return { ...state, turns: upsertTurn(state.turns, turn), failure: null, resync: false, missingUserIdx: state.missingUserIdx === turn.idx ? null : state.missingUserIdx };
    }
    case "ledgerLoaded": {
      const l = action.ledger;
      if (!l) return { ...state, ledger: null, ledgerDirty: null };
      const stillDirty = state.ledgerDirty !== null && state.ledgerDirty > l.revision;
      return { ...state, ledger: l, ledgerDirty: stillDirty ? state.ledgerDirty : null };
    }
    case "session":
      return { ...state, session: action.session };
    case "critiqueStarted":
      return { ...state, critiquePending: true };
    case "critiqueFailed":
      return { ...state, critiquePending: false };
    case "resyncDone":
      return { ...state, resync: false };
    case "dismissWarning":
      return { ...state, warnings: state.warnings.filter((w) => w.code !== action.code) };
    case "taskStarted": {
      const prev = state.tasks.find((x) => x.proposal_id === action.task.proposal_id);
      const task: SessionTask = {
        session_id: state.session?.session_id ?? "",
        source: "manual",
        request: "",
        turn_id: null,
        created_at: action.now,
        ...prev,
        ...action.task,
        started_at: prev?.started_at ?? action.task.started_at ?? action.now,
        start_error: null,
        skip_reason: null,
      };
      return { ...state, tasks: upsertTask(state.tasks, task) };
    }
  }
}

// --- WS mesajı ayrıştırma -----------------------------------------------------------------------

export type SessionMessage =
  | { kind: "event"; event: SessionEvent }
  | { kind: "control"; type: "hello" | "ping"; lastSeq: number }
  | null;

export function parseSessionMessage(data: unknown): SessionMessage {
  if (typeof data !== "string") return null;
  let v: unknown;
  try {
    v = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof v !== "object" || v === null) return null;
  const o = v as Record<string, unknown>;
  if ((o.type === "hello" || o.type === "ping") && typeof o.last_seq === "number") {
    return { kind: "control", type: o.type, lastSeq: o.last_seq };
  }
  if (typeof o.type === "string" && o.type.startsWith("session.")) {
    return {
      kind: "event",
      event: {
        session_id: str(o.session_id),
        type: o.type as SessionEvent["type"],
        seq: typeof o.seq === "number" ? o.seq : null,
        payload: typeof o.payload === "object" && o.payload !== null ? (o.payload as Record<string, unknown>) : {},
        ts: str(o.ts),
      },
    };
  }
  return null;
}

export function buildSessionWsUrl(httpBase: string, sessionId: string, sinceSeq: number, token: string | null) {
  const u = new URL(`/ws/sessions/${encodeURIComponent(sessionId)}`, httpBase);
  u.protocol = u.protocol === "https:" ? "wss:" : "ws:";
  u.searchParams.set("since_seq", String(sinceSeq));
  if (token) u.searchParams.set("token", token);
  return u.toString();
}

// --- bağlantı sarmalayıcısı ---------------------------------------------------------------------

export type SessionStopReason = "closed" | "unknown_run" | "unauthorized";

export interface SessionStreamOptions {
  httpBase: string;
  sessionId: string;
  /** Snapshot'ın `last_seq`'i. */
  sinceSeq: number;
  token: () => string | null;
  onEvent: (ev: SessionEvent) => void;
  /** `open` durumunda `reconnect` = ilk bağlantıdan sonraki bir (yeniden) bağlanma → snapshot tazelenmeli. */
  onStatus?: (s: StreamStatus, detail?: string, reconnect?: boolean) => void;
  createSocket?: (url: string) => WsLike;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (h: unknown) => void;
  /** 1013'te bekleme (ms). */
  tryAgainDelayMs?: number;
  probe?: () => Promise<ProbeResult>;
}

export class SessionEventStream {
  private seq: number;
  private sock: WsLike | null = null;
  private wanted = true;
  private attempt = 0;
  private failsWithoutOpen = 0;
  private opens = 0;
  private timer: unknown = null;
  private readonly o: Required<
    Pick<SessionStreamOptions, "createSocket" | "setTimer" | "clearTimer" | "tryAgainDelayMs">
  > &
    SessionStreamOptions;

  constructor(opts: SessionStreamOptions) {
    this.o = {
      createSocket: (url) => new WebSocket(url) as unknown as WsLike,
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
      tryAgainDelayMs: 250,
      ...opts,
    };
    this.seq = opts.sinceSeq;
  }

  get lastSeq(): number {
    return this.seq;
  }

  start(): this {
    this.wanted = true;
    this.connect("connecting");
    return this;
  }

  stop(): void {
    this.finish("closed");
  }

  private finish(reason: string): void {
    if (!this.wanted && this.sock === null && this.timer === null) return;
    this.wanted = false;
    if (this.timer !== null) this.o.clearTimer(this.timer);
    this.timer = null;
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
    const sock = this.o.createSocket(
      buildSessionWsUrl(this.o.httpBase, this.o.sessionId, this.seq, this.o.token()),
    );
    this.sock = sock;
    sock.onopen = () => {
      this.attempt = 0;
      this.failsWithoutOpen = 0;
      this.opens += 1;
      this.o.onStatus?.("open", undefined, this.opens > 1);
    };
    sock.onmessage = (m) => {
      const msg = parseSessionMessage(m.data);
      if (!msg || msg.kind === "control") return;
      const ev = msg.event;
      if (ev.seq !== null) {
        if (ev.seq <= this.seq) return; // kalıcı olay tekrarı
        this.seq = ev.seq;
      }
      this.o.onEvent(ev);
    };
    sock.onerror = () => {
      /* onclose her zaman ardından gelir */
    };
    sock.onclose = (c) => {
      if (this.sock !== sock) return;
      this.sock = null;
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
      return;
    }
    if (!this.wanted || r === "ok") return;
    this.finish(r);
  }
}
