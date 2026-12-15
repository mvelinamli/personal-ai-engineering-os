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
  UNVERIFIED_MESSAGE,
} from "./api/client";
import { DaemonBanner } from "./components/DaemonBanner";
import { ProviderHealthBar } from "./components/ProviderHealthBar";
import { TokenGate } from "./components/TokenGate";
import { daemonToken, isTauri, type DaemonState, type DaemonStatus } from "./desktop/bridge";
import { QuitGuard } from "./desktop/QuitGuard";
import type { OSEvent } from "./api/types";
import { ApiContext, errText, useRunView } from "./hooks";
import { Audit } from "./screens/Audit";
import { Notifier } from "./notify/Notifier";
import { Lab } from "./screens/Lab";
import { Workspace } from "./screens/Workspace";
import { SessionsScreen } from "./screens/session/SessionsScreen";
import { Button } from "./components/ui";
import { AppShell } from "./layout/AppShell";
import { ShellProvider, useShell, type ShellMode } from "./layout/shellState";

/** Çalışma Alanı modu (ADR-008 D14): ASK/DESIGN oturumları ya da mevcut BUILD ekranı. */
export type WorkMode = ShellMode;

const MODES: { id: ShellMode; label: string }[] = [
  { id: "ask", label: "Ask" },
  { id: "design", label: "Design" },
  { id: "build", label: "Build" },
];

/** Tauri'de token yokken gösterilen durum (TokenGate yerine). `source: "status"`: açılışta
 * `daemon_status` okunamadı (tekrar dene → banner yeniden kurulur); `"token"`: token edinilemedi. */
type DesktopAuth =
  | { kind: "waiting" }
  | { kind: "unverified" }
  | { kind: "down" }
  | { kind: "error"; source: "status" | "token"; message: string };

const USABLE: readonly DaemonState[] = ["ready", "external"];

export function App({ client }: { client?: ApiClient }) {
  const desktop = !client && isTauri();
  const [token, setTok] = useState<string | null>(() =>
    client ? client.currentToken() : desktop ? null : getToken(),
  );
  const [authMsg, setAuthMsg] = useState<string | undefined>();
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
              setAuthMsg("Token geçersiz ya da daemon yeniden başladı; yeni token gerekli.");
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
          else setDeskAuth({ kind: "error", source: "token", message: errText(e) });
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

  const onStatusError = useCallback((message: string) => {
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
          <ShellProvider>
            <Shell gen={gen} />
          </ShellProvider>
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
  return (
    <div className="mx-auto mt-24 max-w-md space-y-3 rounded-lg border border-line bg-surface p-6">
      <h1 className="text-lg font-semibold">Daemon bağlantısı</h1>
      {auth.kind === "waiting" && <p className="text-sm text-ink-2">Daemon'a bağlanılıyor…</p>}
      {auth.kind === "down" && (
        <p role="alert" className="text-sm text-signal-red">
          Daemon çalışmıyor. Üstteki "Yeniden başlat" düğmesini kullanın.
        </p>
      )}
      {auth.kind === "unverified" && (
        <p role="alert" className="text-sm text-signal-red">
          {UNVERIFIED_MESSAGE}
        </p>
      )}
      {auth.kind === "error" && (
        <>
          <p role="alert" className="text-sm text-signal-amber">
            {auth.message}
          </p>
          <button
            type="button"
            className="rounded bg-elevated px-3 py-1.5 text-sm"
            onClick={onRetry}
          >
            Tekrar dene
          </button>
        </>
      )}
    </div>
  );
}

function Shell({ gen }: { gen: number }) {
  const { state, dispatch } = useShell();
  const { view: tab, mode, activeProjectId: projectId } = state;
  const runId = state.activeRunId;
  const setRunId = useCallback((id: string | null) => dispatch({ type: "setRun", runId: id }), [dispatch]);
  const view = useRunView(runId);
  // Daemon yeniden hazır olunca (gen artar) ekranlar yeniden kurulur ve seçili koşu yenilenir.
  const refreshRun = useRef(view.refresh);
  refreshRun.current = view.refresh;
  useEffect(() => {
    if (gen > 0) {
      refreshRun.current();
      dispatch({ type: "refreshSidebar" });
    }
  }, [gen, dispatch]);

  const topAction =
    tab === "workspace" && mode === "build" ? (
      <Button onClick={() => dispatch({ type: "setView", view: "audit" })}>Denetim / Diff</Button>
    ) : undefined;

  return (
    <AppShell {...(topAction ? { topBarAction: topAction } : {})}>
      <div key={gen}>
        {(tab === "workspace" || tab === "session") && (
          // GEÇİCİ (Faz 8 B1): eski çalışma alanı ekranları yeni tuvalin içinde; sonraki paketler yeniden yazar.
          <div className="space-y-4">
            <div role="group" aria-label="Çalışma modu" className="flex gap-1">
              {MODES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  aria-pressed={mode === m.id}
                  onClick={() => dispatch({ type: "setMode", mode: m.id })}
                  className={`rounded border px-3 py-1 text-sm ${
                    mode === m.id
                      ? "border-ink-2 bg-white/10 text-ink"
                      : "border-line text-ink-2 hover:text-ink"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
            {mode === "build" ? (
              <Workspace
                projectId={projectId}
                onProject={(id) => {
                  dispatch({ type: "setProject", projectId: id });
                }}
                onProjectsChanged={() => dispatch({ type: "refreshSidebar" })}
                runId={runId}
                onRun={setRunId}
                view={view}
              />
            ) : (
              <SessionsScreen
                key={mode}
                mode={mode}
                selected={state.selectedSession[mode]}
                onSelect={(id) => dispatch({ type: "selectSession", mode, id })}
                onListChanged={() => dispatch({ type: "refreshSidebar" })}
                onOpenRun={(rid, pid) => {
                  // Promote sonrası: mevcut BUILD ekranında koşuyu aç.
                  if (pid) dispatch({ type: "setProject", projectId: pid });
                  setRunId(rid);
                  dispatch({ type: "setMode", mode: "build" });
                  dispatch({ type: "setView", view: "workspace" });
                }}
              />
            )}
          </div>
        )}
        {tab === "audit" && <Audit key={runId ?? "none"} runId={runId} view={view} />}
        {tab === "lab" && <Lab />}
        {tab === "settings" && <SettingsPlaceholder events={view.events} runId={runId} />}
      </div>
    </AppShell>
  );
}

/** GEÇİCİ: Ayarlar görünümü yer tutucu; sağlayıcı sağlık çubuğu burada (sonraki paket yeniden yazar). */
function SettingsPlaceholder({ events, runId }: { events: OSEvent[]; runId: string | null }) {
  return (
    <section aria-label="Ayarlar" className="space-y-4">
      <h2 className="text-base font-semibold text-ink">Ayarlar / Sistem Sağlığı</h2>
      <p className="text-sm text-ink-2">Ayar ekranı sonraki pakette gelecek. Sağlayıcı durumu:</p>
      <ProviderHealthBar events={events} runId={runId} />
    </section>
  );
}
