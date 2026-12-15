// Arama paneli (ADR-010 D7, P7b): etkin projede içerik araması (`GET /api/projects/{id}/search`). Sorgu 300 ms
// bekletilir (Enter hemen arar); eski yanıtlar sıra sayacıyla atılır. Sonuçlar dosyaya göre gruplanır; eşleşme
// `<mark>` ile vurgulanır (HTML enjekte edilmez). Tek tık: ön izleme sekmesi; çift tık/Enter: kalıcı.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ApiRequestError } from "../api/client";
import type { ProjectSearch, SearchMatch } from "../api/types";
import { errText, useApi } from "../hooks";
import { useT, type MessageKey } from "../i18n";
import { useShell } from "./shellState";
import { fileTab } from "./tabs";

export const DEBOUNCE_MS = 300;
/** ⇧⌘F: kabuk bu olayı yayar; panel girdiye odaklanır. */
export const FOCUS_SEARCH_EVENT = "aios:focus-search";

const KNOWN_ERRORS = new Set(["invalid_query", "regex_unsupported", "path_hidden", "invalid_path", "symlink_rejected", "not_found"]);

type Status = "idle" | "loading" | "ok" | "error";

interface Group {
  path: string;
  matches: SearchMatch[];
}

export function groupMatches(matches: readonly SearchMatch[]): Group[] {
  const by = new Map<string, Group>();
  for (const m of matches) {
    const g = by.get(m.path);
    if (g) g.matches.push(m);
    else by.set(m.path, { path: m.path, matches: [m] });
  }
  return [...by.values()];
}

/** Sabit dizge aramasında eşleşmeyi (sütun + sorgu uzunluğu) üçe böler; düzenli ifadede/belirsizse `null`. */
export function splitMatch(text: string, column: number | null | undefined, query: string, regex: boolean, caseSens: boolean) {
  if (regex || !column || column < 1 || query === "") return null;
  const start = column - 1;
  const hit = text.slice(start, start + query.length);
  if (hit.length !== query.length) return null;
  if (caseSens ? hit !== query : hit.toLowerCase() !== query.toLowerCase()) return null;
  return { before: text.slice(0, start), hit, after: text.slice(start + query.length) };
}

function Highlighted({ m, query, regex, caseSens }: { m: SearchMatch; query: string; regex: boolean; caseSens: boolean }): ReactNode {
  const s = splitMatch(m.text, m.column, query, regex, caseSens);
  if (!s) return <>{m.text}</>;
  return (
    <>
      {s.before}
      <mark className="rounded bg-white/20 text-ink">{s.hit}</mark>
      {s.after}
    </>
  );
}

const toggleCls = (on: boolean) =>
  `rounded border px-1.5 py-0.5 font-mono text-xs ${on ? "border-ink-3 bg-white/10 text-ink" : "border-line text-ink-3 hover:bg-white/5"}`;

export function SearchPanel() {
  const t = useT();
  const api = useApi();
  const { state, dispatch } = useShell();
  const projectId = state.activeProjectId;
  const [query, setQuery] = useState("");
  const [path, setPath] = useState("");
  const [caseSens, setCaseSens] = useState(false);
  const [regex, setRegex] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [result, setResult] = useState<ProjectSearch | null>(null);
  const [error, setError] = useState<unknown>(null);
  // Sonuç alındığı andaki seçenekler (vurgu, kullanıcı yazmaya devam etse de sonuçla tutarlı kalsın).
  const [used, setUsed] = useState({ query: "", regex: false, caseSens: false });
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const seq = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const run = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    const my = ++seq.current;
    const q = query;
    if (!projectId || q.trim() === "") {
      setStatus("idle");
      setResult(null);
      return;
    }
    setStatus("loading");
    api
      .projectSearch(projectId, { q, path: path.trim(), regex, case: caseSens })
      .then((r) => {
        if (seq.current !== my) return;
        setResult(r);
        setUsed({ query: q, regex, caseSens });
        setCollapsed(new Set());
        setError(null);
        setStatus("ok");
      })
      .catch((e: unknown) => {
        if (seq.current !== my) return;
        setResult(null);
        setError(e);
        setStatus("error");
      });
  }, [api, projectId, query, path, regex, caseSens]);

  // Girdi/seçenek değişince bekletmeli arama; `run` bu bağımlılıkların hepsini kapsar.
  useEffect(() => {
    if (query.trim() === "" || !projectId) {
      seq.current += 1;
      setStatus("idle");
      setResult(null);
      return;
    }
    timer.current = setTimeout(run, DEBOUNCE_MS);
    return () => {
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    };
  }, [run, query, projectId]);

  // Proje değişince eski sonuçlar yeni projeyle açılamasın: sayaç artar, zamanlayıcı ve sonuç temizlenir.
  const prevProject = useRef(projectId);
  useEffect(() => {
    if (prevProject.current === projectId) return;
    prevProject.current = projectId;
    seq.current += 1;
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setResult(null);
    setError(null);
    setStatus("idle");
    setCollapsed(new Set());
  }, [projectId]);

  // Odak: açılışta, proje hazır olunca (girdi o zaman çizilir) ve ⇧⌘F olayında girdiye.
  useEffect(() => {
    inputRef.current?.focus();
  }, [projectId]);
  useEffect(() => {
    const on = () => inputRef.current?.focus();
    window.addEventListener(FOCUS_SEARCH_EVENT, on);
    return () => window.removeEventListener(FOCUS_SEARCH_EVENT, on);
  }, []);

  const groups = useMemo(() => groupMatches(result?.matches ?? []), [result]);

  const open = (m: SearchMatch, preview: boolean) => {
    if (!projectId) return;
    dispatch({ type: "openTab", tab: fileTab(projectId, m.path, { preview, line: m.line }) });
  };
  const toggleGroup = (p: string) =>
    setCollapsed((c) => {
      const n = new Set(c);
      if (n.has(p)) n.delete(p);
      else n.add(p);
      return n;
    });

  const navItems = () => [...(listRef.current?.querySelectorAll<HTMLElement>("[data-nav]") ?? [])];
  const onListKey = (ev: KeyboardEvent<HTMLDivElement>) => {
    if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
    const items = navItems();
    const at = items.indexOf(ev.target as HTMLElement);
    if (at < 0) return;
    ev.preventDefault();
    if (ev.key === "ArrowUp" && at === 0) inputRef.current?.focus();
    else items[Math.max(0, Math.min(items.length - 1, at + (ev.key === "ArrowDown" ? 1 : -1)))]?.focus();
  };
  const onInputKey = (ev: KeyboardEvent<HTMLInputElement>) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      run();
    } else if (ev.key === "ArrowDown") {
      const first = navItems()[0];
      if (first) {
        ev.preventDefault();
        first.focus();
      }
    }
  };

  const errMessage = () => {
    if (error instanceof ApiRequestError && KNOWN_ERRORS.has(error.code)) {
      return t(`shell.search.err.${error.code}` as MessageKey);
    }
    return t("shell.search.err.generic", { detail: errText(error) });
  };

  return (
    <section aria-label={t("shell.search.title")} className="min-h-0 space-y-2" data-testid="search-panel">
      <h2 className="px-2 text-xs font-medium uppercase tracking-wide text-ink-3">{t("shell.search.title")}</h2>
      {!projectId ? (
        <p className="px-2 text-xs text-ink-3">{t("shell.search.pickProject")}</p>
      ) : (
        <>
          <div className="space-y-1 px-1">
            <div className="flex items-center gap-1">
              <input
                ref={inputRef}
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={onInputKey}
                aria-label={t("shell.search.input")}
                placeholder={t("shell.search.placeholder")}
                className="min-w-0 flex-1 rounded border border-line bg-elevated px-2 py-1 text-sm text-ink"
              />
              <button
                type="button"
                aria-pressed={caseSens}
                aria-label={t("shell.search.case")}
                title={t("shell.search.case")}
                onClick={() => setCaseSens((v) => !v)}
                className={toggleCls(caseSens)}
              >
                Aa
              </button>
              <button
                type="button"
                aria-pressed={regex}
                aria-label={t("shell.search.regex")}
                title={t("shell.search.regex")}
                onClick={() => setRegex((v) => !v)}
                className={toggleCls(regex)}
              >
                .*
              </button>
            </div>
            <input
              type="text"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  run();
                }
              }}
              aria-label={t("shell.search.path")}
              placeholder={t("shell.search.pathPlaceholder")}
              className="w-full rounded border border-line bg-elevated px-2 py-1 text-xs text-ink"
            />
          </div>
          <div role="status" className="px-2 text-xs text-ink-3">
            {status === "idle" && t("shell.search.hint")}
            {status === "loading" && t("shell.search.searching")}
            {status === "ok" && result && result.matches.length === 0 && t("shell.search.noResults")}
            {status === "ok" && result && result.matches.length > 0 &&
              t("shell.search.summary", { n: result.matches.length, files: groups.length })}
          </div>
          {status === "error" && (
            <p role="alert" className="break-words px-2 text-xs text-signal-red">
              {errMessage()}
            </p>
          )}
          {status === "ok" && result?.truncated && (
            <p className="px-2 text-xs text-signal-amber">{t("shell.search.truncated")}</p>
          )}
          {status === "ok" && result?.engine === "walk" && (
            <p className="px-2 text-xs text-ink-3">{t("shell.search.walkNotice")}</p>
          )}
          {groups.length > 0 && (
            <div ref={listRef} role="group" aria-label={t("shell.search.results")} onKeyDown={onListKey} className="text-sm">
              {groups.map((g) => {
                const isCollapsed = collapsed.has(g.path);
                return (
                  <div key={g.path} data-testid="search-group">
                    <button
                      type="button"
                      data-nav=""
                      aria-expanded={!isCollapsed}
                      title={g.path}
                      onClick={() => toggleGroup(g.path)}
                      className="flex w-full items-center gap-1 rounded px-1 py-0.5 text-left text-ink-2 hover:bg-white/5 focus:bg-white/10 focus:outline-none"
                    >
                      <span aria-hidden="true" className="shrink-0 text-ink-3">
                        {isCollapsed ? "▸" : "▾"}
                      </span>
                      <span className="truncate">{t("shell.search.group", { path: g.path, n: g.matches.length })}</span>
                    </button>
                    {!isCollapsed &&
                      g.matches.map((m) => (
                        <button
                          key={`${m.line}:${m.column ?? 0}`}
                          type="button"
                          data-nav=""
                          data-closes-overlay=""
                          aria-label={t("shell.search.line", { line: m.line, text: m.text })}
                          title={`${g.path}:${m.line}`}
                          onClick={() => open(m, true)}
                          onDoubleClick={() => open(m, false)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              open(m, false);
                            }
                          }}
                          className="flex w-full items-baseline gap-2 truncate rounded py-0.5 pl-5 pr-1 text-left text-xs text-ink-2 hover:bg-white/5 focus:bg-white/10 focus:outline-none"
                        >
                          <span aria-hidden="true" className="shrink-0 text-ink-3">
                            {m.line}
                          </span>
                          <span aria-hidden="true" className="truncate whitespace-pre font-mono">
                            <Highlighted m={m} query={used.query} regex={used.regex} caseSens={used.caseSens} />
                          </span>
                        </button>
                      ))}
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}
    </section>
  );
}
