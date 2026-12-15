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
import { ApiContext, errText, useRunView } from "./hooks";
import { Audit } from "./screens/Audit";
import { Notifier } from "./notify/Notifier";
import { Lab } from "./screens/Lab";
import { Workspace } from "./screens/Workspace";
import { SessionsScreen } from "./screens/session/SessionsScreen";

type Tab = "workspace" | "audit" | "lab";
/** Çalışma Alanı modu (ADR-008 D14): ASK/DESIGN oturumları ya da mevcut BUILD ekranı. */
export type WorkMode = "ask" | "design" | "build";

const MODES: { id: WorkMode; label: string }[] = [
  { id: "ask", label: "Ask" },
  { id: "design", label: "Design" },
  { id: "build", label: "Build" },
];

const TABS: { id: Tab; label: string }[] = [
  { id: "workspace", label: "Çalışma Alanı" },
  { id: "audit", label: "Denetim / Diff" },
  { id: "lab", label: "Lab" },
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
          <Shell gen={gen} />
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
    <div className="mx-auto mt-24 max-w-md space-y-3 rounded-lg border border-zinc-800 bg-zinc-900 p-6">
      <h1 className="text-lg font-semibold">Daemon bağlantısı</h1>
      {auth.kind === "waiting" && <p className="text-sm text-zinc-400">Daemon'a bağlanılıyor…</p>}
      {auth.kind === "down" && (
        <p role="alert" className="text-sm text-rose-400">
          Daemon çalışmıyor. Üstteki "Yeniden başlat" düğmesini kullanın.
        </p>
      )}
      {auth.kind === "unverified" && (
        <p role="alert" className="text-sm text-rose-400">
          {UNVERIFIED_MESSAGE}
        </p>
      )}
      {auth.kind === "error" && (
        <>
          <p role="alert" className="text-sm text-amber-400">
            {auth.message}
          </p>
          <button
            type="button"
            className="rounded bg-zinc-700 px-3 py-1.5 text-sm"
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
  const [tab, setTab] = useState<Tab>("workspace");
  const [projectId, setProjectId] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [mode, setMode] = useState<WorkMode>("build");
  // Mod başına seçili oturum (mod değişince kaybolmaz).
  const [sessionSel, setSessionSel] = useState<{ ask: string | null; design: string | null }>({
    ask: null,
    design: null,
  });
  const view = useRunView(runId);
  // Daemon yeniden hazır olunca (gen artar) ekranlar yeniden kurulur ve seçili koşu yenilenir.
  const refreshRun = useRef(view.refresh);
  refreshRun.current = view.refresh;
  useEffect(() => {
    if (gen > 0) refreshRun.current();
  }, [gen]);

  return (
    <div className="mx-auto max-w-7xl p-4">
      <header className="mb-4 flex flex-wrap items-center gap-x-6 gap-y-2">
        <h1 className="text-lg font-semibold">AI Engineering OS</h1>
        <nav className="flex gap-1" role="tablist">
          {TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              id={`tab-${t.id}`}
              aria-selected={tab === t.id}
              aria-controls={tab === t.id ? `panel-${t.id}` : undefined}
              type="button"
              onClick={() => setTab(t.id)}
              className={`rounded px-3 py-1.5 text-sm ${
                tab === t.id ? "bg-zinc-800 text-zinc-100" : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              {t.label}
            </button>
          ))}
        </nav>
        <div className="ml-auto min-w-0">
          <ProviderHealthBar events={view.events} runId={runId} />
        </div>
      </header>
      <div key={gen} role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "workspace" && (
          <div className="space-y-4">
            <div role="group" aria-label="Çalışma modu" className="flex gap-1">
              {MODES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  aria-pressed={mode === m.id}
                  onClick={() => setMode(m.id)}
                  className={`rounded border px-3 py-1 text-sm ${
                    mode === m.id
                      ? "border-sky-700 bg-sky-900/50 text-sky-100"
                      : "border-zinc-800 text-zinc-400 hover:text-zinc-200"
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
                  setProjectId(id);
                  setRunId(null);
                }}
                runId={runId}
                onRun={setRunId}
                view={view}
              />
            ) : (
              <SessionsScreen
                key={mode}
                mode={mode}
                selected={sessionSel[mode]}
                onSelect={(id) => setSessionSel((s) => ({ ...s, [mode]: id }))}
                onOpenRun={(rid, pid) => {
                  // Promote sonrası: mevcut BUILD ekranında koşuyu aç.
                  if (pid) setProjectId(pid);
                  setRunId(rid);
                  setMode("build");
                }}
              />
            )}
          </div>
        )}
        {tab === "audit" && <Audit key={runId ?? "none"} runId={runId} view={view} />}
        {tab === "lab" && <Lab />}
      </div>
    </div>
  );
}
