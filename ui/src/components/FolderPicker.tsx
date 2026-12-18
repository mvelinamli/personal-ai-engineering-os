// Klasör seçici (IDE'deki "Gözat" iletişim kutusu): ev dizini içinde klasörlere gezinir (`GET /api/fs/dirs`),
// yalnız klasör gösterir. Klavye: ↑/↓ gezinir, Enter açar, Backspace yukarı çıkar; çift tık açar.
// Elle yol yazma gelişmiş yedek olarak kalır. Tauri eklentisi gerekmez: tarayıcıda da masaüstünde de aynıdır.
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { ApiRequestError } from "../api/client";
import type { FsListing } from "../api/types";
import { useApi } from "../hooks";
import { useT, type MessageKey } from "../i18n";
import { useEscapeLayer } from "../lib/escapeStack";
import { baseName } from "./pathUtils";
import { Button, ErrorNote, inputCls } from "./ui";

export interface PickedFolder {
  path: string;
  name: string;
  /** `null` = bilgi alınamadı (ör. ev dizini dışı); arayüz git satırını göstermez. */
  isGitRepo: boolean | null;
  isRegistered: boolean | null;
}

const KNOWN_ERRORS = new Set([
  "path_outside_home",
  "forbidden_path",
  "dir_unreadable",
  "not_found",
  "invalid_path",
  "not_a_directory",
]);

export function FolderPicker({
  initialPath,
  onSelect,
  onCancel,
}: {
  /** Açılış klasörü (mutlak yol); geçersizse ev dizinine düşülür. */
  initialPath?: string | undefined;
  onSelect: (folder: PickedFolder) => void;
  onCancel: () => void;
}) {
  const api = useApi();
  const t = useT();
  const titleId = useId();
  const listId = useId();
  const [listing, setListing] = useState<FsListing | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showHidden, setShowHidden] = useState(false);
  const [cursor, setCursor] = useState(0);
  const [advanced, setAdvanced] = useState(false);
  const [manual, setManual] = useState("");
  const seq = useRef(0);
  const listRef = useRef<HTMLUListElement>(null);
  useEscapeLayer(true, onCancel);

  const load = useCallback(
    async (path: string | undefined, hidden: boolean, fallbackHome = false) => {
      const my = ++seq.current;
      setLoading(true);
      try {
        const l = await api.listDirs({ ...(path ? { path } : {}), show_hidden: hidden });
        if (my !== seq.current) return;
        setListing(l);
        setManual(l.path);
        setCursor(0);
        setError(null);
      } catch (e) {
        if (my !== seq.current) return;
        if (fallbackHome) {
          void load(undefined, hidden);
          return;
        }
        const code = e instanceof ApiRequestError ? e.code : "";
        setError(
          KNOWN_ERRORS.has(code)
            ? t(`folderPicker.err.${code}` as MessageKey)
            : t("folderPicker.err.generic", { detail: e instanceof Error ? e.message : String(e) }),
        );
      } finally {
        if (my === seq.current) setLoading(false);
      }
    },
    [api, t],
  );

  useEffect(() => {
    void load(initialPath?.startsWith("/") ? initialPath : undefined, false, true);
    // yalnız açılışta
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    listRef.current?.focus();
  }, [listing?.path]);

  const entries = listing?.entries ?? [];
  const open = (path: string) => void load(path, showHidden);
  const up = () => {
    if (listing?.parent) open(listing.parent);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLUListElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCursor((c) => Math.min(entries.length - 1, c + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCursor((c) => Math.max(0, c - 1));
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      setCursor(e.key === "Home" ? 0 : Math.max(0, entries.length - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const en = entries[cursor];
      if (en) open(en.path);
    } else if (e.key === "Backspace") {
      e.preventDefault();
      up();
    }
  };

  useEffect(() => {
    document.getElementById(`${listId}-${cursor}`)?.scrollIntoView?.({ block: "nearest" });
  }, [cursor, listId]);

  const select = () => {
    if (!listing) return;
    onSelect({
      path: listing.path,
      name: baseName(listing.path),
      isGitRepo: listing.is_git_repo,
      isRegistered: listing.is_registered,
    });
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="folder-picker"
        className="flex max-h-[90vh] w-full max-w-xl flex-col gap-3 rounded-lg border border-line bg-elevated p-4 shadow-xl"
      >
        <h2 id={titleId} className="text-base font-semibold text-ink">
          {t("folderPicker.title")}
        </h2>
        <div className="flex items-center gap-2">
          <Button onClick={up} disabled={!listing?.parent || loading} aria-label={t("folderPicker.upAria")}>
            {t("folderPicker.up")}
          </Button>
          <nav aria-label={t("folderPicker.crumbs")} className="min-w-0 flex-1">
            <ol className="flex flex-wrap items-center gap-1 text-sm text-ink-2">
              {(listing?.breadcrumbs ?? []).map((c, i, all) => (
                <li key={c.path} className="flex items-center gap-1">
                  {i > 0 && <span className="text-ink-3">/</span>}
                  <button
                    type="button"
                    aria-current={i === all.length - 1 ? "location" : undefined}
                    onClick={() => open(c.path)}
                    className="rounded px-1 hover:bg-white/10 hover:text-ink"
                  >
                    {c.name}
                  </button>
                </li>
              ))}
            </ol>
          </nav>
        </div>
        <ErrorNote text={error} />
        <ul
          ref={listRef}
          id={listId}
          role="listbox"
          tabIndex={0}
          aria-label={t("folderPicker.list")}
          aria-activedescendant={entries[cursor] ? `${listId}-${cursor}` : undefined}
          aria-busy={loading}
          onKeyDown={onKeyDown}
          className="min-h-[12rem] flex-1 overflow-y-auto rounded border border-line bg-canvas p-1 focus:border-ink-2 focus:outline-none"
        >
          {loading && entries.length === 0 && <li className="px-2 py-1 text-sm text-ink-3">{t("folderPicker.loading")}</li>}
          {!loading && listing && entries.length === 0 && (
            <li className="px-2 py-1 text-sm text-ink-3">{t("folderPicker.empty")}</li>
          )}
          {entries.map((en, i) => (
            <li
              key={en.path}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === cursor}
              onClick={() => setCursor(i)}
              onDoubleClick={() => open(en.path)}
              className={`flex cursor-default items-center gap-2 rounded px-2 py-1 text-sm ${
                i === cursor ? "bg-white/10 text-ink" : "text-ink-2 hover:bg-white/5"
              }`}
            >
              <span className="min-w-0 flex-1 truncate">{en.name}</span>
              {en.is_git_repo && (
                <span className="rounded border border-line px-1 text-xs text-ink-3">{t("folderPicker.gitBadge")}</span>
              )}
              {en.is_registered && (
                <span className="rounded border border-line px-1 text-xs text-signal-green">
                  {t("folderPicker.registeredBadge")}
                </span>
              )}
            </li>
          ))}
        </ul>
        {listing?.truncated && <p className="text-xs text-signal-amber">{t("folderPicker.truncated")}</p>}
        {listing && (
          <p role="status" className="text-xs text-ink-3">
            {listing.is_git_repo ? t("folderPicker.gitRepo") : t("folderPicker.notGit")}
            {listing.is_registered ? ` ${t("folderPicker.registered")}` : ""}
          </p>
        )}
        <p className="text-xs text-ink-3">{t("folderPicker.hint")}</p>
        <label className="flex items-center gap-2 text-sm text-ink">
          <input
            type="checkbox"
            checked={showHidden}
            onChange={(e) => {
              setShowHidden(e.target.checked);
              void load(listing?.path, e.target.checked);
            }}
          />
          {t("folderPicker.showHidden")}
        </label>
        <div className="space-y-1">
          <button
            type="button"
            aria-expanded={advanced}
            onClick={() => setAdvanced((a) => !a)}
            className="text-xs text-ink-2 underline hover:text-ink"
          >
            {t("folderPicker.advanced")}
          </button>
          {advanced && (
            <form
              className="flex items-center gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (manual.trim()) open(manual.trim());
              }}
            >
              <input
                aria-label={t("folderPicker.pathLabel")}
                value={manual}
                onChange={(e) => setManual(e.target.value)}
                className={inputCls}
                spellCheck={false}
              />
              <Button type="submit" disabled={!manual.trim()}>
                {t("folderPicker.go")}
              </Button>
            </form>
          )}
        </div>
        <div className="flex justify-end gap-2">
          <Button onClick={onCancel}>{t("folderPicker.cancel")}</Button>
          <Button tone="primary" onClick={select} disabled={!listing || loading}>
            {t("folderPicker.select")}
          </Button>
        </div>
      </div>
    </div>
  );
}
