import type { ButtonHTMLAttributes, ReactNode } from "react";

// Monokrom primitifler (Faz 8, plan 1.1/1.2): renk yalnızca sinyaldir. Birincil eylem nötr/beyaz;
// "danger" kırmızı ve "success" yeşil yalnızca gerçek sinyal anlarında kullanılır.
type Tone = "primary" | "danger" | "neutral" | "success";

const TONE: Record<Tone, string> = {
  primary: "bg-ink text-canvas hover:bg-white",
  danger: "bg-signal-red/15 text-signal-red border border-signal-red/40 hover:bg-signal-red/25",
  success: "bg-signal-green/15 text-signal-green border border-signal-green/40 hover:bg-signal-green/25",
  neutral: "bg-elevated text-ink border border-line hover:bg-white/10",
};

export function Button({
  tone = "neutral",
  className = "",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: Tone }) {
  return (
    <button
      type="button"
      {...rest}
      className={`rounded px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-40 ${TONE[tone]} ${className}`}
    />
  );
}

export function Panel({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="min-w-0 rounded-lg border border-line bg-surface">
      <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-line px-3 py-2">
        <h2 className="min-w-0 truncate text-sm font-semibold text-ink-2">{title}</h2>
        {actions && <div className="min-w-0">{actions}</div>}
      </header>
      <div className="min-w-0 p-3">{children}</div>
    </section>
  );
}

export function ErrorNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return (
    <p
      role="alert"
      className="rounded border border-signal-red/40 bg-signal-red/10 px-2 py-1 text-sm text-signal-red"
    >
      {text}
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-sm text-ink-3">{children}</p>;
}

export const inputCls =
  "w-full rounded border border-line bg-canvas px-2 py-1.5 text-sm text-ink placeholder:text-ink-3 focus:border-ink-2 focus:outline-none";
