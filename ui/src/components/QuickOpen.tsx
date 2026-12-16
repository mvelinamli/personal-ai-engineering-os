// "Dosyaya git" (⌘/Ctrl+P): etkin projenin dosya yollarını bulanık arar (`GET /api/projects/{id}/files`) ve
// seçileni kalıcı dosya sekmesi olarak açar. Sorgu kısa süre bekletilir; eski yanıtlar sıra sayacıyla atılır.
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { errText, useApi } from "../hooks";
import { useT } from "../i18n";
import { useEscapeLayer } from "../lib/escapeStack";
import { fileBaseName, fileTab } from "../layout/tabs";
import { useShell } from "../layout/shellState";
import { Button, inputCls } from "./ui";

export const QUICK_OPEN_DEBOUNCE_MS = 120;
const LIMIT = 50;

export function QuickOpen({ onClose }: { onClose: () => void }) {
  const api = useApi();
  const t = useT();
  const { state, dispatch } = useShell();
  const projectId = state.activeProjectId;
  const titleId = useId();
  const listId = useId();
  const [query, setQuery] = useState("");
  const [paths, setPaths] = useState<string[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(!!projectId);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0);
  const seq = useRef(0);
  useEscapeLayer(true, onClose);

  useEffect(() => {
    if (!projectId) return;
    const my = ++seq.current;
    setLoading(true);
    const timer = setTimeout(
      () => {
        api
          .projectFileList(projectId, { query, limit: LIMIT })
          .then((r) => {
            if (my !== seq.current) return;
            setPaths(r.paths);
            setTruncated(r.truncated);
            setError(null);
            setCursor(0);
          })
          .catch((e: unknown) => {
            if (my === seq.current) setError(errText(e));
          })
          .finally(() => {
            if (my === seq.current) setLoading(false);
          });
      },
      query === "" ? 0 : QUICK_OPEN_DEBOUNCE_MS,
    );
    return () => clearTimeout(timer);
  }, [api, projectId, query]);

  const open = (path: string) => {
    if (!projectId) return;
    dispatch({ type: "setMode", mode: "build" });
    dispatch({ type: "setView", view: "workspace" });
    dispatch({ type: "openTab", tab: fileTab(projectId, path) });
    onClose();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCursor((c) => Math.min(paths.length - 1, c + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCursor((c) => Math.max(0, c - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const p = paths[cursor];
      if (p) open(p);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 p-4 pt-[12vh]">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="quick-open"
        className="w-full max-w-xl space-y-2 rounded-lg border border-line bg-elevated p-3 shadow-xl"
      >
        <h2 id={titleId} className="sr-only">
          {t("quickOpen.title")}
        </h2>
        {!projectId ? (
          <>
            <p className="text-sm text-ink-3">{t("quickOpen.noProject")}</p>
            <Button autoFocus onClick={onClose}>
              {t("quickOpen.close")}
            </Button>
          </>
        ) : (
          <>
            <input
              autoFocus
              role="combobox"
              aria-expanded="true"
              aria-controls={listId}
              aria-activedescendant={paths[cursor] ? `${listId}-${cursor}` : undefined}
              aria-label={t("quickOpen.title")}
              placeholder={t("quickOpen.placeholder")}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onKeyDown}
              className={inputCls}
              spellCheck={false}
            />
            {error && (
              <p role="alert" className="text-sm text-signal-red">
                {t("quickOpen.err", { detail: error })}
              </p>
            )}
            <ul id={listId} role="listbox" aria-label={t("quickOpen.results")} className="max-h-72 overflow-y-auto">
              {paths.map((p, i) => (
                <li
                  key={p}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={i === cursor}
                  onMouseMove={() => setCursor(i)}
                  onClick={() => open(p)}
                  className={`flex cursor-default items-baseline gap-2 rounded px-2 py-1 text-sm ${
                    i === cursor ? "bg-white/10 text-ink" : "text-ink-2"
                  }`}
                >
                  <span className="shrink-0">{fileBaseName(p)}</span>
                  <span className="min-w-0 truncate text-xs text-ink-3">{p}</span>
                </li>
              ))}
            </ul>
            {!loading && !error && paths.length === 0 && (
              <p className="px-2 text-sm text-ink-3">{t("quickOpen.empty")}</p>
            )}
            {loading && <p className="px-2 text-xs text-ink-3">{t("quickOpen.loading")}</p>}
            {truncated && <p className="px-2 text-xs text-ink-3">{t("quickOpen.truncated")}</p>}
          </>
        )}
      </div>
    </div>
  );
}
