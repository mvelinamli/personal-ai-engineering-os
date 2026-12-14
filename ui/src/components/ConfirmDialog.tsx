// Uygulama içi onay iletişim kutusu (yazan işlemler için; window.confirm içerik gösteremez).
import { type ReactNode, useEffect, useId, useRef } from "react";
import { Button, ErrorNote } from "./ui";

interface Props {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  tone?: "primary" | "danger" | "success";
  busy?: boolean;
  error?: string | null;
  /** Promise döndürürse çift gönderim kilidi o promise bitince (finally) açılır; yoksa `busy` düşünce. */
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
}

export function ConfirmDialog({ title, children, confirmLabel, tone = "primary", busy, error, onConfirm, onCancel }: Props) {
  const titleId = useId();
  const boxRef = useRef<HTMLDivElement>(null);
  const busyRef = useRef(false);
  const lockRef = useRef(false);
  const cancelRef = useRef(onCancel);
  busyRef.current = !!busy;
  cancelRef.current = onCancel;

  // Promise döndürmeyen onConfirm için yedek: busy düşünce kilit açılır.
  const lockedByPromise = useRef(false);
  useEffect(() => {
    if (!busy && !lockedByPromise.current) lockRef.current = false;
  }, [busy]);

  // İşlem bitince (özellikle hatadan sonra) odak, devre dışı kalan düğmeden "Vazgeç"e döner.
  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy) boxRef.current?.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    wasBusy.current = !!busy;
  }, [busy]);

  // Açılışta odak "Vazgeç"te; kapanınca tetikleyen öğeye döner; Escape ve Tab tuzağı.
  useEffect(() => {
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    boxRef.current?.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    function onKey(ev: KeyboardEvent) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        // Aynı düğümdeki (document) sonradan kayıtlı dinleyiciler ile üst düğümler (window) tetiklenmesin.
        ev.stopImmediatePropagation();
        if (!busyRef.current) cancelRef.current();
        return;
      }
      if (ev.key !== "Tab" || !boxRef.current) return;
      const items = Array.from(
        boxRef.current.querySelectorAll<HTMLElement>("button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])"),
      );
      if (items.length === 0) {
        ev.preventDefault();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      const active = document.activeElement;
      if (!boxRef.current.contains(active)) {
        ev.preventDefault();
        first.focus();
      } else if (ev.shiftKey && active === first) {
        ev.preventDefault();
        last.focus();
      } else if (!ev.shiftKey && active === last) {
        ev.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (trigger?.isConnected) trigger.focus();
    };
  }, []);

  function handleConfirm() {
    if (busy || lockRef.current) return;
    lockRef.current = true;
    let result: void | Promise<void>;
    try {
      result = onConfirm();
    } catch (e) {
      lockRef.current = false;
      throw e;
    }
    if (result && typeof result.then === "function") {
      lockedByPromise.current = true;
      const release = () => {
        lockedByPromise.current = false;
        lockRef.current = false;
      };
      result.then(release, release);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div
        ref={boxRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-lg border border-zinc-700 bg-zinc-900 p-4 shadow-xl"
      >
        <h2 id={titleId} className="mb-3 text-base font-semibold text-zinc-100">{title}</h2>
        <div className="space-y-3 text-sm text-zinc-300">{children}</div>
        <div className="mt-3">
          <ErrorNote text={error} />
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <Button data-autofocus onClick={onCancel} disabled={busy}>
            Vazgeç
          </Button>
          <Button tone={tone} onClick={handleConfirm} disabled={busy}>
            {busy ? "İşleniyor…" : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
