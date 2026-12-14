// Uygulama içi onay iletişim kutusu (yazan işlemler için; window.confirm içerik gösteremez).
import type { ReactNode } from "react";
import { Button, ErrorNote } from "./ui";

interface Props {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  tone?: "primary" | "danger" | "success";
  busy?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({ title, children, confirmLabel, tone = "primary", busy, error, onConfirm, onCancel }: Props) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-lg border border-zinc-700 bg-zinc-900 p-4 shadow-xl"
      >
        <h2 className="mb-3 text-base font-semibold text-zinc-100">{title}</h2>
        <div className="space-y-3 text-sm text-zinc-300">{children}</div>
        <div className="mt-3">
          <ErrorNote text={error} />
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={onCancel} disabled={busy}>
            Vazgeç
          </Button>
          <Button tone={tone} onClick={onConfirm} disabled={busy}>
            {busy ? "İşleniyor…" : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
