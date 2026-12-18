// Gezgin dosya ağacı (ADR-010 D7): etkin projenin dizinleri `GET /api/projects/{id}/tree?path=` ile tembel
// yüklenir (tıklayınca bir seviye). Salt okunur. Klavye: ↑↓ gezin, → aç/ilk çocuğa, ← kapat/ebeveyne,
// Enter dosyayı kalıcı açar / klasörü aç-kapar, Home/End. Tek tık: ön izleme sekmesi; çift tık: kalıcı.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { TreeEntry } from "../api/types";
import { errText, useApi } from "../hooks";
import { useT } from "../i18n";
import { useShell } from "./shellState";
import { fileTab } from "./tabs";

interface Dir {
  status: "loading" | "ok" | "error";
  entries: TreeEntry[];
  truncated: boolean;
  error: string;
}

const ROOT = "";
const parentOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ROOT);

export function FileTree({ projectId, projectName }: { projectId: string; projectName: string }) {
  const t = useT();
  const api = useApi();
  const { dispatch, state } = useShell();
  const [dirs, setDirs] = useState<Record<string, Dir>>({});
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const [focus, setFocus] = useState<string | null>(null);
  const treeRef = useRef<HTMLUListElement>(null);
  const alive = useRef(0);

  const load = useCallback(
    (path: string) => {
      const epoch = alive.current;
      setDirs((d) => ({ ...d, [path]: { status: "loading", entries: d[path]?.entries ?? [], truncated: false, error: "" } }));
      api
        .projectTree(projectId, path)
        .then((r) => {
          if (alive.current !== epoch) return;
          const entries = Array.isArray(r?.entries) ? r.entries : [];
          setDirs((d) => ({ ...d, [path]: { status: "ok", entries, truncated: r?.truncated === true, error: "" } }));
        })
        .catch((e: unknown) => {
          if (alive.current !== epoch) return;
          setDirs((d) => ({ ...d, [path]: { status: "error", entries: [], truncated: false, error: errText(e) } }));
        });
    },
    [api, projectId],
  );

  // Proje değişince ağaç sıfırlanır; kök hemen yüklenir.
  useEffect(() => {
    alive.current += 1;
    setDirs({});
    setOpen(new Set());
    setFocus(null);
    load(ROOT);
    return () => {
      alive.current += 1;
    };
  }, [load]);

  const toggle = (path: string) => {
    const isOpen = open.has(path);
    setOpen((o) => {
      const n = new Set(o);
      if (isOpen) n.delete(path);
      else n.add(path);
      return n;
    });
    if (!isOpen && !dirs[path]) load(path);
  };

  const openFile = (path: string, preview: boolean) =>
    dispatch({ type: "openTab", tab: fileTab(projectId, path, { preview }) });

  // Görünür düğümlerin düz sırası (klavye gezinmesi).
  const visible = useMemo(() => {
    const out: TreeEntry[] = [];
    const walk = (dir: string) => {
      for (const e of dirs[dir]?.entries ?? []) {
        out.push(e);
        if (e.kind === "dir" && open.has(e.path)) walk(e.path);
      }
    };
    walk(ROOT);
    return out;
  }, [dirs, open]);

  const focusPath = focus && visible.some((e) => e.path === focus) ? focus : (visible[0]?.path ?? null);
  const moveTo = (path: string | undefined) => {
    if (path === undefined) return;
    setFocus(path);
    requestAnimationFrame(() =>
      [...(treeRef.current?.querySelectorAll<HTMLElement>("[data-path]") ?? [])].find((el) => el.dataset.path === path)?.focus(),
    );
  };

  const onKeyDown = (ev: KeyboardEvent<HTMLUListElement>) => {
    const el = ev.target instanceof HTMLElement ? ev.target.closest<HTMLElement>("[data-path]") : null;
    if (!el || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    const path = el.dataset.path ?? "";
    const at = visible.findIndex((e) => e.path === path);
    const entry = visible[at];
    if (!entry) return;
    const stop = () => {
      ev.preventDefault();
      ev.stopPropagation();
    };
    switch (ev.key) {
      case "ArrowDown":
        stop();
        moveTo(visible[Math.min(visible.length - 1, at + 1)]?.path);
        break;
      case "ArrowUp":
        stop();
        moveTo(visible[Math.max(0, at - 1)]?.path);
        break;
      case "Home":
        stop();
        moveTo(visible[0]?.path);
        break;
      case "End":
        stop();
        moveTo(visible[visible.length - 1]?.path);
        break;
      case "ArrowRight":
        if (entry.kind !== "dir") break;
        stop();
        if (!open.has(path)) toggle(path);
        else moveTo(dirs[path]?.entries[0]?.path);
        break;
      case "ArrowLeft":
        stop();
        if (entry.kind === "dir" && open.has(path)) toggle(path);
        else if (parentOf(path) !== ROOT) moveTo(parentOf(path));
        break;
      case "Enter":
      case " ":
        stop();
        if (entry.kind === "dir") toggle(path);
        else openFile(path, false);
        break;
      default:
    }
  };

  const root = dirs[ROOT];
  const activeFile = state.tabs.find((x) => x.id === state.activeTabId && x.kind === "file")?.ref.path;
  return (
    <div className="min-h-0" data-testid="file-tree">
      {(!root || root.status === "loading") && !root?.entries.length && (
        <p className="px-2 text-xs text-ink-3">{t("shell.tree.loading")}</p>
      )}
      {root?.status === "error" && <TreeError text={root.error} onRetry={() => load(ROOT)} />}
      {root?.status === "ok" && root.entries.length === 0 && <p className="px-2 text-xs text-ink-3">{t("shell.tree.empty")}</p>}
      {root && root.entries.length > 0 && (
        <ul ref={treeRef} role="tree" aria-label={t("shell.tree.aria", { name: projectName })} onKeyDown={onKeyDown} className="text-sm">
          <Level
            dir={ROOT}
            depth={1}
            dirs={dirs}
            open={open}
            focusPath={focusPath}
            activeFile={activeFile}
            onFocus={setFocus}
            onToggle={toggle}
            onOpenFile={openFile}
            onRetry={load}
          />
        </ul>
      )}
      {root?.truncated && <p className="px-2 pt-1 text-xs text-signal-amber">{t("shell.tree.truncated")}</p>}
    </div>
  );
}

function TreeError({ text, onRetry }: { text: string; onRetry: () => void }) {
  const t = useT();
  return (
    <div role="alert" className="space-y-1 px-2 text-xs text-signal-red">
      <p className="break-words">{t("shell.tree.error", { detail: text })}</p>
      <button type="button" onClick={onRetry} className="rounded border border-line px-1.5 py-0.5 text-ink-2 hover:bg-white/10">
        {t("shell.tree.retry")}
      </button>
    </div>
  );
}

interface LevelProps {
  dir: string;
  depth: number;
  dirs: Record<string, Dir>;
  open: ReadonlySet<string>;
  focusPath: string | null;
  activeFile: string | undefined;
  onFocus: (path: string) => void;
  onToggle: (path: string) => void;
  onOpenFile: (path: string, preview: boolean) => void;
  onRetry: (path: string) => void;
}

function Level(p: LevelProps) {
  const t = useT();
  const d = p.dirs[p.dir];
  return (
    <>
      {(d?.entries ?? []).map((e) => {
        const isDir = e.kind === "dir";
        const expanded = isDir && p.open.has(e.path);
        const child = p.dirs[e.path];
        return (
          <li
            key={e.path}
            role="treeitem"
            data-path={e.path}
            aria-level={p.depth}
            aria-expanded={isDir ? expanded : undefined}
            aria-selected={!isDir && p.activeFile === e.path}
            tabIndex={p.focusPath === e.path ? 0 : -1}
            onFocus={(ev) => {
              if (ev.target === ev.currentTarget) p.onFocus(e.path);
            }}
            data-closes-overlay={isDir ? undefined : ""}
            className="list-none focus:outline-none [&:focus>div]:bg-white/10"
          >
            <div
              onClick={() => (isDir ? p.onToggle(e.path) : p.onOpenFile(e.path, true))}
              onDoubleClick={() => {
                if (!isDir) p.onOpenFile(e.path, false);
              }}
              className={`flex cursor-pointer items-center gap-1 truncate rounded py-0.5 pr-2 hover:bg-white/5 ${
                !isDir && p.activeFile === e.path ? "bg-white/10 text-ink" : "text-ink-2"
              }`}
              // Girinti: sabit sınıf basamakları (JSX `style=` yok; CSP).
              data-depth={p.depth}
            >
              <span aria-hidden="true" className={`shrink-0 text-ink-3 ${indent(p.depth)}`}>
                {isDir ? (expanded ? "▾" : "▸") : ""}
              </span>
              <span className="truncate">{e.name}</span>
            </div>
            {expanded && (
              <ul role="group">
                {child?.status === "loading" && (
                  <li role="none" className={`py-0.5 text-xs text-ink-3 ${indent(p.depth + 1)}`}>
                    {t("shell.tree.loading")}
                  </li>
                )}
                {child?.status === "error" && (
                  <li role="none" className="pl-4">
                    <TreeError text={child.error} onRetry={() => p.onRetry(e.path)} />
                  </li>
                )}
                {child?.status === "ok" && child.entries.length === 0 && (
                  <li role="none" className={`py-0.5 text-xs text-ink-3 ${indent(p.depth + 1)}`}>
                    {t("shell.tree.empty")}
                  </li>
                )}
                <Level {...p} dir={e.path} depth={p.depth + 1} />
                {child?.truncated && (
                  <li role="none" className="pl-4 text-xs text-signal-amber">
                    {t("shell.tree.truncated")}
                  </li>
                )}
              </ul>
            )}
          </li>
        );
      })}
    </>
  );
}

/** Derinliğe göre girinti (Tailwind sabit sınıfları; dinamik sınıf adı üretilmez). */
const INDENT = [
  "ml-0 w-3",
  "ml-3 w-3",
  "ml-6 w-3",
  "ml-9 w-3",
  "ml-12 w-3",
  "ml-14 w-3",
  "ml-16 w-3",
  "ml-20 w-3",
] as const;

const indent = (depth: number) => INDENT[Math.min(Math.max(depth - 1, 0), INDENT.length - 1)];
