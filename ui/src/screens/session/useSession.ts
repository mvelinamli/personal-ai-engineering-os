// Oturum kancası: snapshot → WS (since_seq = snapshot.last_seq) → reducer. Yeniden bağlanınca
// snapshot tazelenir (kaçan delta/in_flight için). Durum kararları daemon'dadır; burada yalnız gösterim.
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { ApiRequestError } from "../../api/client";
import {
  INITIAL_SESSION_STATE,
  SessionEventStream,
  sessionReducer,
  type SessionViewState,
} from "../../api/sessionWs";
import type { LedgerRevisionInfo, SessionSnapshot, StartTaskRequest, StartTaskResponse } from "../../api/types";
import type { ProbeResult, StreamStatus, WsLike } from "../../api/ws";
import { errRefText, errText, useApi, type ErrRef } from "../../hooks";
import { useT } from "../../i18n";
import { emitLedgerChanged, onLedgerReverted } from "./ledgerBus";

export interface SessionApi {
  state: SessionViewState;
  loading: boolean;
  /** Yükleme/akış düzeyi hata (snapshot alınamadı, oturum yok...). */
  error: string | null;
  /** Son kullanıcı eylemi hatası (gönder, model, eleştiri...). */
  actionError: string | null;
  status: StreamStatus;
  statusDetail?: string;
  revisions: LedgerRevisionInfo[];
  busy: boolean;
  send: (content: string) => Promise<boolean>;
  cancel: () => Promise<void>;
  changeModel: (provider: string, model: string) => Promise<boolean>;
  setAskTools: (on: boolean) => Promise<void>;
  startCritique: () => Promise<void>;
  applyFinding: (critiqueId: string, index: number) => Promise<{ added: boolean; message: string } | null>;
  revert: (revision: number) => Promise<void>;
  /** Sohbetten görev (ADR-012 D4). Hata fırlatır (çağıran koda göre iletiyi eşler). */
  startTask: (body: StartTaskRequest) => Promise<StartTaskResponse>;
  dismissWarning: (code: string) => void;
  reload: () => void;
}

export function useSession(
  sessionId: string,
  opts: { createSocket?: (url: string) => WsLike } = {},
): SessionApi {
  const api = useApi();
  const [state, dispatch] = useReducer(sessionReducer, INITIAL_SESSION_STATE);
  const [loading, setLoading] = useState(true);
  useT(); // dil değişince saklanan hata yeniden çevrilsin
  const [errorRef, setError] = useState<ErrRef | null>(null);
  const error = errorRef ? errRefText(errorRef) : null;
  const [actionError, setActionError] = useState<string | null>(null);
  const [status, setStatus] = useState<StreamStatus>("stopped");
  const [statusDetail, setStatusDetail] = useState<string | undefined>();
  const [revisions, setRevisions] = useState<LedgerRevisionInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const createSocket = useRef(opts.createSocket);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const fetchSnapshot = useCallback(async (): Promise<SessionSnapshot> => {
    const s = await api.sessionSnapshot(sessionId);
    if (alive.current) dispatch({ kind: "snapshot", snapshot: s });
    return s;
  }, [api, sessionId]);

  // Snapshot önce; sonra since_seq=snapshot.last_seq ile WS.
  useEffect(() => {
    let cancelled = false;
    let stream: SessionEventStream | null = null;
    setLoading(true);
    setError(null);
    const probe = async (): Promise<ProbeResult> => {
      try {
        await fetchSnapshot();
        return "ok";
      } catch (e) {
        if (e instanceof ApiRequestError && e.isUnauthorized) return "unauthorized";
        if (e instanceof ApiRequestError && e.status === 404) return "unknown_run";
        throw e;
      }
    };
    fetchSnapshot()
      .then((snap) => {
        if (cancelled) return;
        setLoading(false);
        stream = new SessionEventStream({
          httpBase: api.baseUrl,
          sessionId,
          sinceSeq: snap.last_seq ?? 0,
          token: () => api.currentToken(),
          probe,
          ...(createSocket.current ? { createSocket: createSocket.current } : {}),
          onEvent: (event) => dispatch({ kind: "event", event }),
          onStatus: (s, d, reconnect) => {
            setStatus(s);
            setStatusDetail(d);
            if (s === "open" && reconnect) void fetchSnapshot().catch(() => undefined);
            if (s === "stopped" && d === "unauthorized") api.notifyUnauthorized();
            if (s === "stopped" && d === "unknown_run") setError({ key: "session.notFound" });
          },
        });
        stream.start();
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setLoading(false);
        setError({ err: e });
      });
    return () => {
      cancelled = true;
      stream?.stop();
    };
  }, [api, sessionId, fetchSnapshot, tick]);

  // Bilinmeyen kullanıcı turu (başka sekmeden gönderim): snapshot'ı yeniden çek.
  useEffect(() => {
    if (!state.resync) return;
    dispatch({ kind: "resyncDone" });
    void fetchSnapshot().catch(() => undefined);
  }, [state.resync, fetchSnapshot]);

  // `ledger_updated` yalnız revizyon bildirir; gövdeyi ve revizyon listesini çek.
  const ledgerRev = state.session?.ledger_rev ?? 0;
  const dirty = state.ledgerDirty;
  const mode = state.session?.mode;
  // Orta alan sekmesinde yapılan geri alma: gövde yeniden çekilir (`ledger_updated` gelmeyebilir).
  const [revertTick, setRevertTick] = useState(0);
  const handledRevertTick = useRef(0);
  useEffect(
    () =>
      onLedgerReverted((sid) => {
        if (sid === sessionId) setRevertTick((n) => n + 1);
      }),
    [sessionId],
  );
  useEffect(() => {
    // Karar Defteri DESIGN ve CHAT oturumlarında tutulur (ADR-012 D3); ASK'ta yoktur.
    if (mode !== "design" && mode !== "chat") return;
    let live = true;
    // Geri alma işareti yalnız bir kez işlenir; sonraki tazelemelerde gereksiz defter çekimi olmaz.
    const reverted = revertTick !== handledRevertTick.current;
    handledRevertTick.current = revertTick;
    if (dirty !== null || reverted) {
      api
        .sessionLedger(sessionId)
        .then((l) => live && dispatch({ kind: "ledgerLoaded", ledger: l }))
        .catch((e: unknown) => live && setActionError(errText(e)));
    }
    api
      .ledgerRevisions(sessionId)
      .then((r) => live && setRevisions(r))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [api, sessionId, mode, dirty, ledgerRev, revertTick]);

  // Orta alandaki Karar Defteri/spec sekmesi aynı oturumun defteri değişince tazelensin.
  const ledgerRevision = state.ledger?.revision ?? null;
  useEffect(() => {
    if (ledgerRevision !== null) emitLedgerChanged(sessionId);
  }, [sessionId, ledgerRevision]);

  const run = useCallback(
    async <T,>(fn: () => Promise<T>): Promise<T | null> => {
      setActionError(null);
      setBusy(true);
      try {
        return await fn();
      } catch (e) {
        if (alive.current) setActionError(errText(e));
        return null;
      } finally {
        if (alive.current) setBusy(false);
      }
    },
    [],
  );

  const send = useCallback(
    async (content: string) => {
      setActionError(null);
      try {
        const accepted = await api.sendTurn(sessionId, content);
        dispatch({ kind: "userSent", content, accepted, sessionId, now: new Date().toISOString() });
        return true;
      } catch (e) {
        if (alive.current) setActionError(errText(e));
        return false;
      }
    },
    [api, sessionId],
  );

  const cancel = useCallback(async () => {
    await run(() => api.cancelTurn(sessionId));
  }, [api, sessionId, run]);

  const changeModel = useCallback(
    async (provider: string, model: string) => {
      const s = await run(() => api.changeModel(sessionId, { provider, model }));
      if (s) dispatch({ kind: "session", session: s });
      return s !== null;
    },
    [api, sessionId, run],
  );

  const setAskTools = useCallback(
    async (on: boolean) => {
      const s = await run(() => api.updateSession(sessionId, { ask_tools: on }));
      if (s) dispatch({ kind: "session", session: s });
    },
    [api, sessionId, run],
  );

  const startCritique = useCallback(async () => {
    dispatch({ kind: "critiqueStarted" });
    const r = await run(() => api.startCritique(sessionId));
    if (r === null) dispatch({ kind: "critiqueFailed" });
  }, [api, sessionId, run]);

  const applyFinding = useCallback(
    async (critiqueId: string, index: number) => {
      const r = await run(() => api.applyFinding(sessionId, critiqueId, index));
      if (!r) return null;
      dispatch({ kind: "ledgerLoaded", ledger: r.ledger });
      return { added: r.added, message: r.message };
    },
    [api, sessionId, run],
  );

  const revert = useCallback(
    async (revision: number) => {
      const l = await run(() => api.revertLedger(sessionId, revision));
      if (l) dispatch({ kind: "ledgerLoaded", ledger: l });
    },
    [api, sessionId, run],
  );

  const startTask = useCallback(
    async (body: StartTaskRequest) => {
      const r = await api.startSessionTask(sessionId, body);
      if (alive.current)
        dispatch({
          kind: "taskStarted",
          task: { proposal_id: r.proposal_id, run_id: r.run_id, title: r.title, ...(body.turn_id ? { turn_id: body.turn_id } : {}) },
          now: new Date().toISOString(),
        });
      return r;
    },
    [api, sessionId],
  );

  return {
    state,
    loading,
    error,
    actionError,
    status,
    ...(statusDetail !== undefined ? { statusDetail } : {}),
    revisions,
    busy,
    send,
    cancel,
    changeModel,
    setAskTools,
    startCritique,
    applyFinding,
    revert,
    startTask,
    dismissWarning: (code) => dispatch({ kind: "dismissWarning", code }),
    reload: () => setTick((n) => n + 1),
  };
}
