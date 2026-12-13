// Kök bileşen: token kapısı + üç ekran (basit sekme durumu; router yok).
import { useMemo, useState } from "react";
import { ApiClient, clearToken, getToken, setToken } from "./api/client";
import { TokenGate } from "./components/TokenGate";
import { ApiContext, useRunView } from "./hooks";
import { Audit } from "./screens/Audit";
import { Lab } from "./screens/Lab";
import { Workspace } from "./screens/Workspace";

type Tab = "workspace" | "audit" | "lab";

const TABS: { id: Tab; label: string }[] = [
  { id: "workspace", label: "Çalışma Alanı" },
  { id: "audit", label: "Denetim / Diff" },
  { id: "lab", label: "Lab" },
];

export function App({ client }: { client?: ApiClient }) {
  const [token, setTok] = useState<string | null>(() => (client ? client.currentToken() : getToken()));
  const [authMsg, setAuthMsg] = useState<string | undefined>();
  const api = useMemo(
    () =>
      client ??
      new ApiClient({
        onUnauthorized: () => {
          // Girilen token silinir ve (geliştirme) env token'ı oturum boyunca yok sayılır;
          // aksi halde kapıya girilen yeni token yerine eski env token kullanılıp döngü oluşur.
          clearToken();
          setAuthMsg("Token geçersiz ya da daemon yeniden başladı; yeni token gerekli.");
          setTok(null);
        },
      }),
    [client],
  );

  if (!token) {
    return (
      <TokenGate
        reason={authMsg}
        onSubmit={(t) => {
          setToken(t);
          setAuthMsg(undefined);
          setTok(t);
        }}
      />
    );
  }
  return (
    <ApiContext.Provider value={api}>
      <Shell />
    </ApiContext.Provider>
  );
}

function Shell() {
  const [tab, setTab] = useState<Tab>("workspace");
  const [projectId, setProjectId] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const view = useRunView(runId);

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
      </header>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "workspace" && (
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
        )}
        {tab === "audit" && <Audit key={runId ?? "none"} runId={runId} view={view} />}
        {tab === "lab" && <Lab />}
      </div>
    </div>
  );
}
