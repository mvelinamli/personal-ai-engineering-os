// Cmd+K komut paleti (Faz 8 B1): modal, odak tuzağı, ok tuşları + Enter + Esc, bulanık arama.
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { filterCommands, type Command } from "../commands/registry";

export function CommandPalette({
  open,
  commands,
  onClose,
  onRun,
}: {
  open: boolean;
  commands: readonly Command[];
  onClose: () => void;
  onRun: (c: Command) => void;
}) {
  if (!open) return null;
  return <PaletteDialog commands={commands} onClose={onClose} onRun={onRun} />;
}

function PaletteDialog({
  commands,
  onClose,
  onRun,
}: {
  commands: readonly Command[];
  onClose: () => void;
  onRun: (c: Command) => void;
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const listId = useId();
  const results = useMemo(() => filterCommands(commands, query), [commands, query]);
  const idx = Math.min(active, Math.max(results.length - 1, 0));

  // Tetikleyici ilk render'da yakalanır: arka plan `inert` olunca odak bu commit'te kaybolabilir.
  const [trigger] = useState(() => document.activeElement as HTMLElement | null);
  useEffect(() => {
    inputRef.current?.focus();
    return () => trigger?.focus?.();
  }, [trigger]);

  // Esc, odak diyalog dışına düşse de paleti kapatır.
  useEffect(() => {
    const onDocKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", onDocKey);
    return () => document.removeEventListener("keydown", onDocKey);
  }, [onClose]);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive(results.length ? (idx + 1) % results.length : 0);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive(results.length ? (idx - 1 + results.length) % results.length : 0);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const c = results[idx];
      if (c) onRun(c);
    } else if (e.key === "Tab") {
      // Odak tuzağı: diyalog içinde yalnız giriş kutusu odaklanabilir; Tab yutulur.
      const focusables = dialogRef.current?.querySelectorAll<HTMLElement>("input, button, [tabindex='0']");
      if (!focusables || focusables.length <= 1) {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 pt-[15vh]" onMouseDown={onClose}>
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Komut paleti"
        onKeyDown={onKeyDown}
        onMouseDown={(e) => e.stopPropagation()}
        className="w-full max-w-[560px] overflow-hidden rounded-lg border border-line bg-elevated"
      >
        <input
          ref={inputRef}
          role="combobox"
          aria-expanded="true"
          aria-autocomplete="list"
          aria-haspopup="listbox"
          aria-controls={listId}
          aria-activedescendant={results[idx] ? `${listId}-${idx}` : undefined}
          aria-label="Komut ara"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          placeholder="Komut ara…"
          className="w-full border-b border-line bg-transparent px-4 py-3 text-sm text-ink placeholder:text-ink-3 focus:outline-none"
        />
        <ul id={listId} role="listbox" aria-label="Komutlar" className="max-h-[320px] overflow-y-auto py-1">
          {results.length === 0 && <li className="px-4 py-3 text-sm text-ink-3">Eşleşen komut yok.</li>}
          {results.map((c, i) => (
            <li
              key={c.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === idx}
              onMouseDown={(e) => e.preventDefault()}
              onMouseMove={() => setActive(i)}
              onClick={() => onRun(c)}
              className={`flex cursor-pointer items-center justify-between px-4 py-2 text-sm ${
                i === idx ? "bg-white/10 text-ink" : "text-ink-2"
              }`}
            >
              <span className="truncate">{c.title}</span>
              {c.group && <span className="ml-3 shrink-0 text-xs text-ink-3">{c.group}</span>}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
