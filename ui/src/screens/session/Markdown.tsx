// Sohbet iletisi çizici (ADR-012 R5): `lib/markdown` ayrıştırıcısının bloklarını React öğelerine çevirir
// (ham HTML yok; satır içi stil yok). Kod blokları "Kopyala" düğmeli; ` ```aios-task ` blokları
// `renderTask` ile kart olarak çizilir (ham kod olarak değil).
import { Fragment, useMemo, useState, type ReactNode } from "react";
import { useT } from "../../i18n";
import { parseInline, parseMarkdown, type Block, type Inline } from "../../lib/markdown";

export type TaskBlock = Extract<Block, { kind: "task" }>;

/** Panoya kopyalar; başarıda true. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function CopyButton({ text, label, className = "" }: { text: string; label: string; className?: string }) {
  const t = useT();
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle");
  return (
    <button
      type="button"
      aria-label={label}
      className={`text-xs text-ink-3 hover:text-ink ${className}`}
      onClick={() => {
        void copyText(text).then((ok) => {
          setState(ok ? "ok" : "fail");
          setTimeout(() => setState("idle"), 1500);
        });
      }}
    >
      {state === "ok" ? t("session.msg.copied") : state === "fail" ? t("session.msg.copyFailed") : t("session.msg.copy")}
    </button>
  );
}

function InlineView({ nodes }: { nodes: Inline[] }) {
  return (
    <>
      {nodes.map((n, i) => {
        switch (n.k) {
          case "text":
            return <Fragment key={i}>{n.v}</Fragment>;
          case "code":
            return (
              <code key={i} className="rounded bg-white/5 px-1 font-mono text-[0.85em]">
                {n.v}
              </code>
            );
          case "strong":
            return (
              <strong key={i} className="font-semibold">
                <InlineView nodes={n.c} />
              </strong>
            );
          case "em":
            return (
              <em key={i}>
                <InlineView nodes={n.c} />
              </em>
            );
          case "link":
            // Bağlantı açılmaz (webview içinde gezinme yok); hedef ipucu olarak gösterilir.
            return (
              <span key={i} className="underline decoration-ink-3" title={n.href}>
                <InlineView nodes={n.c} />
              </span>
            );
        }
      })}
    </>
  );
}

function Text({ text }: { text: string }) {
  const nodes = useMemo(() => parseInline(text), [text]);
  return <InlineView nodes={nodes} />;
}

const HEADING_CLASS = ["", "text-base font-semibold", "text-base font-semibold", "text-sm font-semibold", "text-sm font-semibold", "text-sm font-medium", "text-sm font-medium"];

export function Markdown({
  text,
  blocks: given,
  renderTask,
}: {
  text: string;
  /** Çağıran zaten ayrıştırdıysa (ör. görev bloğu var mı diye) aynı bloklar; ikinci ayrıştırma olmaz. */
  blocks?: readonly Block[];
  /** `index`: bu blok metindeki kaçıncı görev bloğu; `last`: son görev bloğu mu (daemon sonuncuyu okur). */
  renderTask?: (block: TaskBlock, index: number, last: boolean) => ReactNode;
}) {
  const t = useT();
  const parsed = useMemo(() => (given ? null : parseMarkdown(text)), [given, text]);
  const blocks = given ?? parsed ?? [];
  const taskCount = blocks.filter((b) => b.kind === "task").length;
  let taskIdx = -1;
  return (
    <div className="min-w-0 space-y-2 break-words">
      {blocks.map((b, i) => {
        switch (b.kind) {
          case "heading": {
            const cls = HEADING_CLASS[b.level] ?? "text-sm font-semibold";
            return (
              <p key={i} role="heading" aria-level={b.level} className={cls}>
                <Text text={b.text} />
              </p>
            );
          }
          case "para":
            return (
              <p key={i} className="whitespace-pre-wrap">
                {b.plain ? b.text : <Text text={b.text} />}
              </p>
            );
          case "list": {
            const Tag = b.ordered ? "ol" : "ul";
            return (
              <Tag key={i} className={`space-y-0.5 pl-5 ${b.ordered ? "list-decimal" : "list-disc"}`}>
                {b.items.map((it, k) => (
                  <li key={k} className="whitespace-pre-wrap">
                    <Text text={it} />
                  </li>
                ))}
              </Tag>
            );
          }
          case "quote":
            return (
              <blockquote key={i} className="whitespace-pre-wrap border-l-2 border-line pl-3 text-ink-2">
                <Text text={b.text} />
              </blockquote>
            );
          case "hr":
            return <hr key={i} className="border-line" />;
          case "code":
            return (
              <div key={i} className="group relative min-w-0 rounded border border-line bg-canvas" data-testid="code-block">
                <div className="flex items-center justify-between gap-2 border-b border-line px-2 py-0.5 text-[11px] text-ink-3">
                  <span>{b.lang || t("session.msg.code")}</span>
                  <CopyButton text={b.code} label={t("session.msg.copyCode")} />
                </div>
                <pre className="overflow-x-auto p-2 font-mono text-xs leading-relaxed text-ink">
                  <code>{b.code}</code>
                </pre>
              </div>
            );
          case "task": {
            taskIdx += 1;
            return <Fragment key={i}>{renderTask ? renderTask(b, taskIdx, taskIdx === taskCount - 1) : null}</Fragment>;
          }
        }
      })}
    </div>
  );
}
