// Bağlantılar paneli (ADR-011): abonelik CLI'ları (Claude Code, Codex, Antigravity, Gemini API anahtarı)
// ve yerel model sunucuları tespit edilir; "Bağla" daemon'un yönettiği providers.local.yaml katmanına yazar.
// Kurulum ekranı ve Ayarlar paylaşır. Kararlar/doğrulama daemon'dadır; burada yalnız gösterim.
// 0 token: tespit ve denetim hiçbir model çağırmaz.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError } from "../../api/client";
import type {
  ConfiguredProvider,
  DetectedCli,
  DetectedLocalServer,
  ProviderCheck,
  ProviderDetection,
  ProviderMutation,
} from "../../api/types";
import { Button, ErrorNote } from "../../components/ui";
import { isTauri, restartDaemon } from "../../desktop/bridge";
import { useApi } from "../../hooks";
import { t as tNow, useT, type MessageKey } from "../../i18n";

const DEFAULT_NAME: Record<DetectedCli["id"], string> = {
  claude: "claude_cli",
  codex: "codex_cli",
  agy: "antigravity_cli",
  gemini: "google_cli",
};
const MAX_DEFAULT_MODELS = 4;

function errMessage(e: unknown): string {
  if (e instanceof ApiRequestError) {
    if (e.code === "provider_in_config") return tNow("connections.err.provider_in_config");
    return tNow("connections.err.generic", { message: e.message });
  }
  return tNow("connections.err.generic", { message: e instanceof Error ? e.message : String(e) });
}

function uniqueName(base: string, taken: ReadonlySet<string>): string {
  if (!taken.has(base)) return base;
  let n = 2;
  while (taken.has(`${base}_${n}`)) n += 1;
  return `${base}_${n}`;
}

function CopyText({ text }: { text: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  return (
    <span className="flex items-start gap-2">
      <code className="min-w-0 flex-1 break-all rounded bg-canvas px-1.5 py-0.5 font-mono text-xs text-ink-2">{text}</code>
      <button
        type="button"
        aria-label={t("connections.copyAria", { text })}
        className="shrink-0 text-xs text-ink-3 hover:text-ink"
        onClick={() => {
          void navigator.clipboard?.writeText(text).then(
            () => setCopied(true),
            () => undefined,
          );
        }}
      >
        {copied ? t("connections.copied") : t("connections.copy")}
      </button>
    </span>
  );
}

function Badge({ text, tone }: { text: string; tone: "green" | "amber" | "muted" }) {
  const cls = tone === "green" ? "text-signal-green" : tone === "amber" ? "text-signal-amber" : "text-ink-3";
  return <span className={`shrink-0 text-xs font-medium ${cls}`}>{text}</span>;
}

function cliBadge(c: DetectedCli, t: ReturnType<typeof useT>) {
  if ((c.configured_as ?? []).length > 0) return <Badge tone="green" text={t("connections.status.connected")} />;
  if (!c.installed) return <Badge tone="muted" text={t("connections.status.notInstalled")} />;
  if (c.auth === "signed_in") return <Badge tone="green" text={t("connections.status.signedIn")} />;
  if (c.auth === "signed_out") return <Badge tone="amber" text={t("connections.status.signedOut")} />;
  return <Badge tone="muted" text={t("connections.status.installed")} />;
}

const CLI_NOTE: Partial<Record<DetectedCli["id"], MessageKey>> = {
  claude: "connections.note.claude",
  codex: "connections.note.codex",
  agy: "connections.note.agy",
  gemini: "connections.note.gemini",
};

type GenerationOptions = { thinking?: boolean | null; max_tokens?: number | null };

function LocalOptions({ provider, disabled, children, onSave }: {
  provider?: ConfiguredProvider;
  disabled: boolean;
  children: React.ReactNode;
  onSave: (options: GenerationOptions) => void;
}) {
  const t = useT();
  const fallback = t("connections.local.default");
  const field = "mt-1 block w-full rounded border border-line bg-canvas px-2 py-1 text-ink";
  return (
    <form className="space-y-2" onSubmit={(event) => {
      event.preventDefault();
      if (disabled) return;
      const data = new FormData(event.currentTarget);
      const thinking = data.get("thinking");
      const tokens = data.get("tokens");
      const reset = provider ? null : undefined;
      onSave({
        thinking: thinking ? thinking === "true" : reset,
        max_tokens: tokens ? Number(tokens) : reset,
      });
    }}>
      <fieldset disabled={disabled} className="flex flex-wrap gap-3 text-xs text-ink-2">
        <label>
          {t("connections.local.thinking")}
          <select className={field} name="thinking" defaultValue={String(provider?.thinking ?? "")}>
            <option value="">{fallback}</option>
            <option value="true">{t("connections.local.on")}</option>
            <option value="false">{t("connections.local.off")}</option>
          </select>
        </label>
        <label>
          {t("connections.local.tokens")}
          <input className={field} type="number" name="tokens" min={1} max={Number.MAX_SAFE_INTEGER}
            step={1} placeholder={fallback} defaultValue={provider?.max_tokens ?? ""} />
        </label>
      </fieldset>
      {children}
    </form>
  );
}

export function ConnectionsPanel() {
  const api = useApi();
  const t = useT();
  const [detection, setDetection] = useState<ProviderDetection | null>(null);
  const [providers, setProviders] = useState<ConfiguredProvider[]>([]);
  const [overlayErrors, setOverlayErrors] = useState<string[]>([]);
  const [scanning, setScanning] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [checks, setChecks] = useState<Record<string, ProviderCheck | "pending">>({});
  const [selected, setSelected] = useState<Record<string, string[]>>({});
  const [scanUrls, setScanUrls] = useState<string[]>([]);
  const [scanInput, setScanInput] = useState("");
  const [restartNeeded, setRestartNeeded] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [restartError, setRestartError] = useState<string | null>(null);
  const [snippet, setSnippet] = useState<{ name: string; text: string } | null>(null);
  const seq = useRef(0);

  const load = useCallback(
    async (urls: readonly string[]) => {
      const my = ++seq.current;
      setScanning(true);
      setError(null);
      try {
        const [det, list] = await Promise.all([api.systemProvidersDetect(urls), api.systemProviders()]);
        if (my !== seq.current) return;
        setDetection(det);
        setProviders(list.providers ?? []);
        setOverlayErrors(list.overlay_errors ?? []);
        if (list.restart_pending) setRestartNeeded(true);
      } catch (e) {
        if (my === seq.current) setError(tNow("connections.loadError", { message: errMessage(e) }));
      } finally {
        if (my === seq.current) setScanning(false);
      }
    },
    [api],
  );

  useEffect(() => {
    void load([]);
    return () => {
      seq.current += 1;
    };
  }, [load]);

  async function mutate(key: string, fn: () => Promise<ProviderMutation>) {
    setBusy(key);
    setError(null);
    try {
      const r = await fn();
      if (r.restart_required) setRestartNeeded(true);
      setSnippet(r.routing_snippet && r.provider ? { name: r.provider.name, text: r.routing_snippet } : null);
      await load(scanUrls);
    } catch (e) {
      setError(errMessage(e));
    } finally {
      setBusy(null);
    }
  }

  function connectCli(c: DetectedCli) {
    const name = uniqueName(DEFAULT_NAME[c.id], new Set(providers.map((p) => p.name)));
    const ids = (c.available_models ?? []).slice(0, MAX_DEFAULT_MODELS);
    void mutate(`cli:${c.id}`, () =>
      api.systemProviderUpsert({
        name,
        kind: "cli",
        driver: c.driver,
        ...(ids.length > 0 ? { model_ids: ids } : {}),
      }),
    );
  }

  function connectLocal(s: DetectedLocalServer, options: GenerationOptions) {
    const ids = selected[s.id] ?? [];
    if (ids.length === 0) return;
    const name = uniqueName(`local_${s.id.replace(/\W/g, "")}`, new Set(providers.map((p) => p.name)));
    void mutate(`local:${s.id}`, () =>
      api.systemProviderUpsert({ name, kind: "local", base_url: s.base_url, model_ids: ids, ...options }),
    );
  }

  async function check(name: string) {
    setChecks((c) => ({ ...c, [name]: "pending" }));
    try {
      const r = await api.systemProviderCheck(name);
      setChecks((c) => ({ ...c, [name]: r }));
    } catch (e) {
      setChecks((c) => ({ ...c, [name]: { name, status: "fail", detail: errMessage(e) } }));
    }
  }

  function toggleModel(serverId: string, model: string) {
    setSelected((cur) => {
      const list = cur[serverId] ?? [];
      return { ...cur, [serverId]: list.includes(model) ? list.filter((m) => m !== model) : [...list, model] };
    });
  }

  function scan() {
    const url = scanInput.trim();
    if (!url) return;
    const next = scanUrls.includes(url) ? scanUrls : [...scanUrls, url];
    setScanUrls(next);
    setScanInput("");
    void load(next);
  }

  async function doRestart() {
    setRestarting(true);
    setRestartError(null);
    try {
      await restartDaemon();
    } catch (e) {
      setRestartError(tNow("connections.restart.failed", { message: e instanceof Error ? e.message : String(e) }));
    } finally {
      setRestarting(false);
    }
  }

  const clis = detection?.clis ?? [];
  const servers = detection?.local_servers ?? [];

  return (
    <section aria-label={t("connections.aria")} data-testid="connections-panel" className="space-y-5">
      <div className="space-y-2">
        <p className="text-sm text-ink-2">{t("connections.intro")}</p>
        <Button disabled={scanning} onClick={() => void load(scanUrls)}>
          {scanning ? t("connections.scanning") : t("connections.rescan")}
        </Button>
      </div>
      <ErrorNote text={error} />
      {overlayErrors.length > 0 && (
        <p role="status" className="text-xs text-signal-amber">
          {t("connections.overlayErrors", { errors: overlayErrors.join("; ") })}
        </p>
      )}

      {restartNeeded && (
        <div role="status" data-testid="restart-banner" className="space-y-2 rounded border border-signal-amber/40 bg-signal-amber/10 p-3 text-sm text-signal-amber">
          <p>{t("connections.restart.needed")}</p>
          {isTauri() ? (
            <Button disabled={restarting} onClick={() => void doRestart()}>
              {restarting ? t("connections.restart.restarting") : t("connections.restart.button")}
            </Button>
          ) : (
            <p className="text-xs">{t("connections.restart.browser")}</p>
          )}
          <ErrorNote text={restartError} />
        </div>
      )}

      <section aria-label={t("connections.subs.title")} className="space-y-2">
        <h4 className="text-sm font-medium text-ink">{t("connections.subs.title")}</h4>
        <ul className="space-y-2">
          {clis.map((c) => {
            const connected = (c.configured_as ?? []).length > 0;
            const note = CLI_NOTE[c.id];
            return (
              <li key={c.id} data-testid={`cli-${c.id}`} className="space-y-2 rounded-lg border border-line bg-surface p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-ink">{t(`connections.name.${c.id}` as MessageKey)}</span>
                  {cliBadge(c, t)}
                  {c.version && <span className="text-xs text-ink-3">{t("connections.version", { version: c.version })}</span>}
                  <span className="ml-auto" />
                  {!connected && (
                    <Button
                      tone="primary"
                      aria-label={t("connections.connectAria", { name: t(`connections.name.${c.id}` as MessageKey) })}
                      disabled={!c.installed || busy !== null}
                      onClick={() => connectCli(c)}
                    >
                      {busy === `cli:${c.id}` ? t("connections.connecting") : t("connections.connect")}
                    </Button>
                  )}
                </div>
                {note && <p className="text-xs text-ink-3">{t(note)}</p>}
                {!c.installed && c.id !== "gemini" && (
                  <p className="space-y-1 text-xs text-ink-2">
                    <span className="mr-1">{t("connections.install")}</span>
                    <CopyText text={c.install_hint} />
                  </p>
                )}
                {c.installed && c.auth === "signed_out" && (
                  <p className="space-y-1 text-xs text-ink-2">
                    <span className="mr-1">{t("connections.login")}</span>
                    <CopyText text={c.login_hint} />
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      <section aria-label={t("connections.local.title")} className="space-y-2">
        <h4 className="text-sm font-medium text-ink">{t("connections.local.title")}</h4>
        <p className="text-xs text-ink-3">{t("connections.local.help")}</p>
        <ul className="space-y-2">
          {servers.map((s) => {
            const connected = (s.configured_as ?? []).length > 0;
            const models = s.models ?? [];
            const chosen = selected[s.id] ?? [];
            return (
              <li key={s.id} data-testid={`server-${s.id}`} className="space-y-2 rounded-lg border border-line bg-surface p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-ink">{s.label}</span>
                  <span className="font-mono text-xs text-ink-3">{s.base_url}</span>
                  {connected ? (
                    <Badge tone="green" text={t("connections.status.connected")} />
                  ) : s.reachable ? (
                    <Badge tone="green" text={t("connections.status.running")} />
                  ) : (
                    <Badge tone="muted" text={t("connections.status.notRunning")} />
                  )}
                </div>
                {s.reachable && !connected && (
                  <div className="space-y-2">
                    {models.length === 0 ? (
                      <p className="text-xs text-ink-3">{t("connections.noModels")}</p>
                    ) : (
                      <fieldset className="space-y-1">
                        <legend className="text-xs text-ink-3">{t("connections.models")}</legend>
                        {models.map((m) => (
                          <label key={m} className="flex items-center gap-2 text-sm text-ink-2">
                            <input type="checkbox" checked={chosen.includes(m)} onChange={() => toggleModel(s.id, m)} />
                            <span className="font-mono text-xs">{m}</span>
                          </label>
                        ))}
                      </fieldset>
                    )}
                    <LocalOptions disabled={busy !== null} onSave={(options) => connectLocal(s, options)}>
                      <div className="flex items-center gap-2">
                        <Button
                          tone="primary"
                          aria-label={t("connections.connectAria", { name: s.label })}
                          disabled={chosen.length === 0 || busy !== null}
                          type="submit"
                        >
                          {busy === `local:${s.id}` ? t("connections.connecting") : t("connections.connect")}
                        </Button>
                        {chosen.length === 0 && models.length > 0 && (
                          <span className="text-xs text-ink-3">{t("connections.selectModels")}</span>
                        )}
                      </div>
                    </LocalOptions>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
        <div className="space-y-1">
          <label htmlFor="connections-scan" className="text-xs text-ink-3">
            {t("connections.scanLabel")}
          </label>
          <div className="flex gap-2">
            <input
              id="connections-scan"
              value={scanInput}
              placeholder={t("connections.scanPlaceholder")}
              onChange={(e) => setScanInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") scan();
              }}
              className="min-w-0 flex-1 rounded border border-line bg-canvas px-2 py-1 font-mono text-xs text-ink"
            />
            <Button disabled={scanning || scanInput.trim() === ""} onClick={scan}>
              {t("connections.scanButton")}
            </Button>
          </div>
          <p className="text-xs text-ink-3">{t("connections.scanHelp")}</p>
        </div>
      </section>

      <section aria-label={t("connections.connected.title")} className="space-y-2">
        <h4 className="text-sm font-medium text-ink">{t("connections.connected.title")}</h4>
        {providers.length === 0 ? (
          <p className="text-xs text-ink-3">{t("connections.connected.none")}</p>
        ) : (
          <ul className="space-y-2">
            {providers.map((p) => {
              const res = checks[p.name];
              return (
                <li key={p.name} data-testid={`provider-${p.name}`} className="space-y-1 rounded-lg border border-line bg-surface p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-ink">{p.name}</span>
                    <span className="text-xs text-ink-3">{p.source === "overlay" ? t("connections.source.overlay") : t("connections.source.config")}</span>
                    <span className="ml-auto" />
                    <Button
                      aria-label={t("connections.checkAria", { name: p.name })}
                      disabled={res === "pending"}
                      onClick={() => void check(p.name)}
                    >
                      {res === "pending" ? t("connections.checking") : t("connections.check")}
                    </Button>
                    {p.removable && (
                      <Button
                        tone="danger"
                        aria-label={t("connections.removeAria", { name: p.name })}
                        disabled={busy !== null}
                        onClick={() => void mutate(`rm:${p.name}`, () => api.systemProviderRemove(p.name))}
                      >
                        {t("connections.remove")}
                      </Button>
                    )}
                  </div>
                  {p.kind === "local" && (
                    <LocalOptions
                      key={JSON.stringify([p.thinking, p.max_tokens])}
                      provider={p}
                      disabled={!p.removable || busy !== null}
                      onSave={(options) => void mutate(`save:${p.name}`, () =>
                        api.systemProviderUpsert({
                          name: p.name, kind: "local", base_url: p.base_url, models: p.models, ...options,
                        }),
                      )}
                    >
                      {p.removable && (
                        <Button type="submit" disabled={busy !== null}>{t("connections.local.save")}</Button>
                      )}
                    </LocalOptions>
                  )}
                  {!p.removable && <p className="text-xs text-ink-3">{t("connections.readOnly")}</p>}
                  {res && res !== "pending" && (
                    <p role="status" className="text-xs text-ink-2">
                      <span className={res.status === "ok" ? "text-signal-green" : res.status === "warn" ? "text-signal-amber" : "text-signal-red"}>
                        {t(`connections.checkResult.${res.status}` as MessageKey)}
                      </span>
                      {": "}
                      {res.detail}
                      {res.hint && (
                        <span className="mt-1 block">
                          <CopyText text={res.hint} />
                        </span>
                      )}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {snippet && (
        <section aria-label={t("connections.routing.title")} data-testid="routing-snippet" className="space-y-1">
          <h4 className="text-sm font-medium text-ink">{t("connections.routing.title")}</h4>
          <p className="text-xs text-ink-3">{t("connections.routing.help")}</p>
          <pre className="overflow-x-auto rounded bg-canvas p-2 font-mono text-xs text-ink-2">{snippet.text}</pre>
          <CopyText text={snippet.text} />
        </section>
      )}
    </section>
  );
}
