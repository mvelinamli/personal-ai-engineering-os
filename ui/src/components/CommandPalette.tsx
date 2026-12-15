// Cmd+K komut paleti (Faz 8 B1): modal, odak tuzağı, ok tuşları + Enter + Esc, bulanık arama.
import { Fragment, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useEscapeLayer } from "../lib/escapeStack";
import { useT } from "../i18n";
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
  const t = useT();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const listId = useId();
  // Sonuçlar grup başlıkları altında toplanır (grup sırası ilk görünüme göre; grup içi sıra korunur).
  // Klavye gezintisi bu düzleştirilmiş sıraya göre çalışır.
  const results = useMemo(() => {
    const found = filterCommands(commands, query);
    const order: string[] = [];
    for (const c of found) {
      const g = c.group ?? "";
      if (!order.includes(g)) order.push(g);
    }
    return order.flatMap((g) => found.filter((c) => (c.group ?? "") === g));
  }, [commands, query]);
  const idx = Math.min(active, Math.max(results.length - 1, 0));

  // Tetikleyici ilk render'da yakalanır: arka plan `inert` olunca odak bu commit'te kaybolabilir.
  const [trigger] = useState(() => document.activeElement as HTMLElement | null);
  useEffect(() => {
    inputRef.current?.focus();
    return () => trigger?.focus?.();
  }, [trigger]);

  // Esc yığını: odak diyalog dışına düşse de, en üstteki katman olarak paleti kapatır.
  useEscapeLayer(true, onClose);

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
        aria-label={t("shell.palette.label")}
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
          aria-label={t("shell.palette.search")}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          placeholder={t("shell.palette.placeholder")}
          className="w-full border-b border-line bg-transparent px-4 py-3 text-sm text-ink placeholder:text-ink-3 focus:outline-none"
        />
        <ul id={listId} role="listbox" aria-label={t("shell.palette.list")} className="max-h-[320px] overflow-y-auto py-1">
          {results.length === 0 && <li className="px-4 py-3 text-sm text-ink-3">{t("shell.palette.empty")}</li>}
          {results.map((c, i) => (
            <Fragment key={c.id}>
            {(i === 0 || (results[i - 1]?.group ?? "") !== (c.group ?? "")) && (
              <li role="presentation" className="px-4 pb-1 pt-2 text-xs uppercase tracking-wide text-ink-3">
                {c.group ?? t("shell.palette.misc")}
              </li>
            )}
            <li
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
            </li>
            </Fragment>
          ))}
        </ul>
        <p className="flex gap-3 border-t border-line px-4 py-2 text-xs text-ink-3">
          <span>{t("shell.palette.hintNav")}</span>
          <span>{t("shell.palette.hintOpen")}</span>
          <span>{t("shell.palette.hintClose")}</span>
        </p>
      </div>
    </div>
  );
}
