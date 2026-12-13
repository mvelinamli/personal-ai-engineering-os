import type { ButtonHTMLAttributes, ReactNode } from "react";

type Tone = "primary" | "danger" | "neutral" | "success";

const TONE: Record<Tone, string> = {
  primary: "bg-sky-600 hover:bg-sky-500 text-white",
  danger: "bg-rose-700 hover:bg-rose-600 text-white",
  success: "bg-emerald-700 hover:bg-emerald-600 text-white",
  neutral: "bg-zinc-700 hover:bg-zinc-600 text-zinc-100",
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
    <section className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-900/60">
      <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-zinc-800 px-3 py-2">
        <h2 className="min-w-0 truncate text-sm font-semibold text-zinc-300">{title}</h2>
        {actions && <div className="min-w-0">{actions}</div>}
      </header>
      <div className="min-w-0 p-3">{children}</div>
    </section>
  );
}

export function ErrorNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return (
    <p role="alert" className="rounded border border-rose-800 bg-rose-950/50 px-2 py-1 text-sm text-rose-300">
      {text}
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-sm text-zinc-500">{children}</p>;
}

export const inputCls =
  "w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-600 focus:outline-none";
