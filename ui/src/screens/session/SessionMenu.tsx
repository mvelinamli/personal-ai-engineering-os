// Sohbet başlığındaki "⋯" menüsü (ADR-012 D5, R8): Eleştiri, Promote, Karar Defteri (+ arşivle/sil).
// Mod değil eylem. Devre dışı öğe nedenini görünür alt satırda söyler (ör. defter henüz yok).
// Klavye: ↑/↓ gezinir, Esc kapatır (odak düğmeye döner); dış tık kapatır; eylemden sonra da odak düğmede.
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useT } from "../../i18n";
import { ESC_PRIORITY, useEscapeLayer } from "../../lib/escapeStack";

export interface MenuItem {
  id: string;
  label: string;
  run: () => void;
  disabled?: boolean;
  /** Devre dışıyken görünür açıklama. */
  reason?: string | null;
  tone?: "danger";
}

export function SessionMenu({ items }: { items: MenuItem[] }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const baseId = useId();
  const reasonId = (id: string) => `${baseId}-reason-${id}`;
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const close = (refocus: boolean) => {
    setOpen(false);
    if (refocus) buttonRef.current?.focus();
  };
  useEscapeLayer(open, () => close(true), ESC_PRIORITY.drawer);
  useEffect(() => {
    if (!open) return;
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]:not([disabled])')?.focus();
    const onDown = (e: Event) => {
      if (e.target instanceof Node && rootRef.current?.contains(e.target)) return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [open]);

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const els = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not([disabled])') ?? []);
    if (!els.length) return;
    const i = els.indexOf(document.activeElement as HTMLButtonElement);
    const d = e.key === "ArrowDown" ? 1 : -1;
    els[(i + d + els.length) % els.length]!.focus();
  };

  return (
    <div ref={rootRef} className="relative shrink-0">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("session.menu.button")}
        title={t("session.menu.button")}
        onClick={() => setOpen(!open)}
        className="rounded px-1.5 text-sm leading-5 text-ink-3 hover:bg-white/10 hover:text-ink"
      >
        ⋯
      </button>
      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label={t("session.menu.button")}
          onKeyDown={onKey}
          className="absolute right-0 top-full z-30 mt-1 w-64 max-w-[calc(100vw-2rem)] space-y-0.5 rounded-lg border border-line bg-surface p-1 shadow-lg"
        >
          {items.map((it) => (
            <button
              key={it.id}
              type="button"
              role="menuitem"
              disabled={it.disabled}
              aria-describedby={it.disabled && it.reason ? reasonId(it.id) : undefined}
              onClick={() => {
                // Odak önce tetik düğmesine döner; eylem bir iletişim kutusu açarsa kutu odağı alır ve
                // kapanınca yine düğmeye bırakır.
                close(true);
                it.run();
              }}
              className={`block w-full rounded px-2 py-1.5 text-left text-sm disabled:cursor-not-allowed ${
                it.tone === "danger" ? "text-signal-red" : "text-ink"
              } hover:bg-white/10 focus:bg-white/10 focus:outline-none disabled:text-ink-3 disabled:hover:bg-transparent`}
            >
              <span className="block">{it.label}</span>
              {it.disabled && it.reason && (
                <span id={reasonId(it.id)} className="block text-xs text-ink-3">
                  {it.reason}
                </span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
