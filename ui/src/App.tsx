// Kök bileşen: token kapısı + üç ekran (basit sekme durumu; router yok).
// Tarayıcıda token kullanıcıdan (TokenGate) ya da DEV env'den gelir. Tauri kabuğunda (ADR-003)
// token `daemon_token` ile otomatik alınır ve önce yetkili uçla doğrulanır (Risk 7); TokenGate
// gösterilmez. Daemon ready/external'a geçince token yenilenir ve ekran verisi yeniden yüklenir.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiClient,
  ApiRequestError,
  clearToken,
  getToken,
  setToken,
  TauriTokenProvider,
  unverifiedMessage,
} from "./api/client";
import { DaemonBanner } from "./components/DaemonBanner";
import { TokenGate } from "./components/TokenGate";
import { daemonToken, isTauri, type DaemonState, type DaemonStatus } from "./desktop/bridge";
import { QuitGuard } from "./desktop/QuitGuard";
import { I18nProvider, useT, type MsgRef } from "./i18n";
import { ApiContext, errRefText, useRunView, type ErrRef, type RunView } from "./hooks";
import { Notifier } from "./notify/Notifier";
import { Lab } from "./screens/Lab";
import { BuildView } from "./screens/build/BuildView";
import { BuildRequestPanel } from "./screens/session/BuildRequestPanel";
import { SessionDocTab } from "./screens/session/SessionDocTab";
import { SessionCommands } from "./screens/session/SessionCommands";
import { SettingsScreen } from "./screens/system/SettingsScreen";
import { SetupGate } from "./screens/system/SetupGate";
import { SessionScreen } from "./screens/session/SessionScreen";
import { AppShell } from "./layout/AppShell";
import { ShellProvider, useShell, type ShellMode } from "./layout/shellState";
import { runTab } from "./layout/tabs";
import { RunViewContext } from "./layout/runViewContext";

/** Çalışma Alanı modu (ADR-008 D14): ASK/DESIGN oturumları ya da mevcut BUILD ekranı. */
export type WorkMode = ShellMode;

/** Tauri'de token yokken gösterilen durum (TokenGate yerine). `source: "status"`: açılışta
 * `daemon_status` okunamadı (tekrar dene → banner yeniden kurulur); `"token"`: token edinilemedi. */
type DesktopAuth =
  | { kind: "waiting" }
  | { kind: "unverified" }
  | { kind: "down" }
  | { kind: "error"; source: "status" | "token"; message: ErrRef };

const USABLE: readonly DaemonState[] = ["ready", "external"];

/** Dil sağlayıcısı kabuğun ve kapıların (token / kurulum) DIŞINDA tüm ağacı sarar. */
export function App({ client }: { client?: ApiClient }) {
  return (
    <I18nProvider>
      <AppInner client={client} />
    </I18nProvider>
  );
}

function AppInner({ client }: { client?: ApiClient }) {
  useT();
  const desktop = !client && isTauri();
  const [token, setTok] = useState<string | null>(() =>
    client ? client.currentToken() : desktop ? null : getToken(),
  );
  const [authMsg, setAuthMsg] = useState<MsgRef | undefined>();
  const [deskAuth, setDeskAuth] = useState<DesktopAuth>({ kind: "waiting" });
  const [gen, setGen] = useState(0);
  const [statusTry, setStatusTry] = useState(0);

  const provider = useMemo(
    () =>
      desktop
        ? new TauriTokenProvider({
            readToken: daemonToken,
            onChange: (t, st) => {
              setTok(t);
              if (st === "unverified") setDeskAuth({ kind: "unverified" });
            },
          })
        : null,
    [desktop],
  );

  const api = useMemo(
    () =>
      client ??
      new ApiClient({
        ...(provider ? { tokenProvider: provider } : {}),
        onUnauthorized: provider
          ? () => {
              // Tauri: taze token ile tekrar da 401 → sağlayıcı "doğrulanamadı"ya geçti.
              setTok(provider.current());
              if (provider.state === "unverified") setDeskAuth({ kind: "unverified" });
            }
          : () => {
              // Girilen token silinir ve (geliştirme) env token'ı oturum boyunca yok sayılır;
              // aksi halde kapıya girilen yeni token yerine eski env token kullanılıp döngü oluşur.
              clearToken();
              setAuthMsg({ key: "shell.gate.tokenInvalid" });
              setTok(null);
            },
      }),
    [client, provider],
  );

  /** Tauri: token'ı edin (doğrulamalı). `reload` ise başarıdan sonra ekran verisi yenilenir. */
  const acquire = useCallback(
    (reload: boolean) => {
      if (!provider) return;
      provider
        .get()
        .then((t) => {
          setTok(t);
          if (t) {
            setDeskAuth({ kind: "waiting" });
            if (reload) setGen((g) => g + 1);
          }
        })
        .catch((e: unknown) => {
          if (e instanceof ApiRequestError && e.code === "unverified") setDeskAuth({ kind: "unverified" });
          else setDeskAuth({ kind: "error", source: "token", message: { err: e } });
        });
    },
    [provider],
  );

  const lastState = useRef<DaemonState | null>(null);
  const onStatus = useCallback(
    (s: DaemonStatus) => {
      const prev = lastState.current;
      lastState.current = s.state;
      const usable = USABLE.includes(s.state);
      // Token yokken "bağlanılıyor"da takılmasın: düşmüş daemon için banner'a yönlendir.
      if (s.state === "failed" || s.state === "stopped") setDeskAuth({ kind: "down" });
      if (!usable || (prev !== null && USABLE.includes(prev))) return;
      // Daemon (yeniden) hazır: token değişmiş olabilir; "doğrulanamadı" kararı da sıfırlanır.
      provider?.reset();
      setDeskAuth({ kind: "waiting" });
      acquire(prev !== null);
    },
    [provider, acquire],
  );

  const onStatusError = useCallback((message: ErrRef) => {
    setDeskAuth({ kind: "error", source: "status", message });
  }, []);

  const retry = () => {
    if (deskAuth.kind === "error" && deskAuth.source === "status") {
      // Banner yeniden kurulur → daemon_status yeniden okunur → onStatus token'ı edinir.
      setDeskAuth({ kind: "waiting" });
      setStatusTry((n) => n + 1);
    } else acquire(false);
  };

  // Masaüstü bağlama noktaları (ADR-003): token kapısında da görünür/etkin kalırlar.
  return (
    <>
      <DaemonBanner
        key={statusTry}
        onStatus={desktop ? onStatus : undefined}
        onStatusError={desktop ? onStatusError : undefined}
      />
      {token ? (
        <ApiContext.Provider value={api}>
          <SetupGate>
            <ShellProvider>
              <Shell gen={gen} />
            </ShellProvider>
          </SetupGate>
        </ApiContext.Provider>
      ) : desktop ? (
        <DesktopGate auth={deskAuth} onRetry={retry} />
      ) : (
        <TokenGate
          reason={authMsg}
          onSubmit={(t) => {
            setToken(t);
            setAuthMsg(undefined);
            setTok(t);
          }}
        />
      )}
      <Notifier token={token} refreshToken={provider ? () => provider.refresh() : undefined} />
      <QuitGuard api={token ? api : null} />
    </>
  );
}

/** Tauri'de token yokken: bekleme, hata (tekrar dene) ya da Risk 7 "doğrulanamadı". */
function DesktopGate({ auth, onRetry }: { auth: DesktopAuth; onRetry: () => void }) {
  const t = useT();
  return (
    <div className="mx-auto mt-24 max-w-md space-y-3 rounded-lg border border-line bg-surface p-6">
      <h1 className="text-lg font-semibold">{t("shell.gate.title")}</h1>
      {auth.kind === "waiting" && <p className="text-sm text-ink-2">{t("shell.gate.connecting")}</p>}
      {auth.kind === "down" && (
        <p role="alert" className="text-sm text-signal-red">
          {t("shell.gate.down")}
        </p>
      )}
      {auth.kind === "unverified" && (
        <p role="alert" className="text-sm text-signal-red">
          {unverifiedMessage()}
        </p>
      )}
      {auth.kind === "error" && (
        <>
          <p role="alert" className="text-sm text-signal-amber">
            {errRefText(auth.message)}
          </p>
          <button
            type="button"
            className="rounded bg-elevated px-3 py-1.5 text-sm"
            onClick={onRetry}
          >
            {t("shell.gate.retry")}
          </button>
        </>
      )}
    </div>
  );
}

/** Kullanıcı kararı bekleyen koşu durumları (dar pencerede orta alan öne geçer). */
function needsAttention(state: string | undefined): boolean {
  return state === "AWAITING_PLAN_APPROVAL" || state === "AWAITING_MERGE_APPROVAL" || state === "ESCALATED" || state === "INTERRUPTED";
}

/** Kabuk içeriği (test için dışa açık). */
export function Shell({ gen }: { gen: number }) {
  useT(); // dil değişince yeniden çiz
  const { state, dispatch } = useShell();
  const { view: tab, mode } = state;
  const runId = state.activeRunId;
  const setRunId = useCallback((id: string | null) => dispatch({ type: "setRun", runId: id }), [dispatch]);
  const rv = useRunView(runId);
  // Bağlam değeri yalnız alanlar değişince yenilenir (alt panel her Shell çiziminde sorunları yeniden hesaplamasın).
  const view = useMemo<RunView>(
    () => ({ snapshot: rv.snapshot, events: rv.events, status: rv.status, statusDetail: rv.statusDetail, error: rv.error, refresh: rv.refresh }),
    [rv.snapshot, rv.events, rv.status, rv.statusDetail, rv.error, rv.refresh],
  );
  // Daemon yeniden hazır olunca (gen artar) ekranlar yeniden kurulur ve seçili koşu yenilenir.
  const refreshRun = useRef(view.refresh);
  refreshRun.current = view.refresh;
  useEffect(() => {
    if (gen > 0) {
      refreshRun.current();
      dispatch({ type: "refreshSidebar" });
    }
  }, [gen, dispatch]);

  // Ajan paneli (sağ): BUILD'de istek kutusu; ASK/DESIGN'da oturum. Panel kapanınca da bağlı kalır
  // (AppShell gizler); bu yüzden ekran/görünüm değişiminde sohbet, yazılan metin ve WebSocket korunur.
  const agentPane =
    mode === "build" ? (
      <BuildRequestPanel />
    ) : (
      <SessionScreen
        key={`${mode}-${gen}`}
        mode={mode}
        selected={state.selectedSession[mode]}
        onSelect={(id) => dispatch({ type: "selectSession", mode, id })}
        onListChanged={() => dispatch({ type: "refreshSidebar" })}
        onOpenRun={(rid, pid) => {
          // Promote sonrası: BUILD ekranında koşuyu aç (koşu sekmesi `ref.projectId` taşır).
          if (pid) {
            dispatch({ type: "setProject", projectId: pid });
            dispatch({ type: "openTab", tab: runTab(pid, rid) });
          }
          setRunId(rid);
          dispatch({ type: "setMode", mode: "build" });
          dispatch({ type: "setView", view: "workspace" });
        }}
      />
    );

  // Orta alan: Karar Defteri/spec sekmesi etkinse o; aksi halde mevcut ekran (Aşama 4'te sekme türüne göre).
  const activeTab = state.tabs.find((x) => x.id === state.activeTabId) ?? null;
  const docTab = tab === "workspace" && activeTab?.kind === "spec" ? activeTab : null;

  return (
    <RunViewContext.Provider value={view}>
    <AppShell agent={agentPane} centerFirst={mode === "build" && tab === "workspace" && needsAttention(view.snapshot?.state)}>
      <SessionCommands />
      <div key={gen}>
        {docTab && <SessionDocTab key={docTab.id} tab={docTab} />}
        {tab === "workspace" && !docTab && <BuildView view={view} />}
        {tab === "lab" && <Lab />}
        {tab === "settings" && <SettingsScreen events={view.events} runId={runId} />}
      </div>
    </AppShell>
    </RunViewContext.Provider>
  );
}
