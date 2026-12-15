// Çapraz aile eleştiri kartı: özet, bulgular ve "Karar Defterine İşle".
import { useState } from "react";
import type { CritiqueCard } from "../../api/types";
import { Button, Panel } from "../../components/ui";
import { CRITIQUE_SEVERITY_CLASS, CRITIQUE_SEVERITY_LABEL, fmtTime } from "../../lib/labels";

interface Props {
  card: CritiqueCard;
  busy: boolean;
  /** Bulguyu deftere işler; `null` dönerse hata (üst bileşen gösterir). */
  onApply: (critiqueId: string, index: number) => Promise<{ added: boolean; message: string } | null>;
}

export function CritiqueCardView({ card, busy, onApply }: Props) {
  // Sonuç iletileri: "zaten var" (added=false) ile "eklendi" ayrı gösterilir.
  const [results, setResults] = useState<Record<number, { added: boolean; message: string }>>({});
  return (
    <Panel
      title={`Eleştiri · ${card.critic_provider}/${card.critic_model_name} (${card.critic_model_family})`}
      actions={<span className="text-xs text-zinc-500">r{card.based_on_ledger_rev} · {fmtTime(card.created_at)}</span>}
    >
      <p className="mb-2 whitespace-pre-wrap break-words text-sm text-zinc-300" data-testid="critique-summary">
        {card.summary}
      </p>
      <ul className="space-y-2">
        {(card.findings ?? []).map((f, i) => {
          const r = results[i];
          return (
            <li key={i} className="rounded border border-zinc-800 p-2" data-testid={`finding-${i}`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className={`rounded px-1.5 py-0.5 text-xs ${CRITIQUE_SEVERITY_CLASS[f.severity] ?? "bg-zinc-800"}`}>
                  {CRITIQUE_SEVERITY_LABEL[f.severity] ?? f.severity}
                </span>
                <span className="text-sm font-medium">{f.title}</span>
              </div>
              {f.detail && <p className="mt-1 whitespace-pre-wrap break-words text-sm text-zinc-400">{f.detail}</p>}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button
                  disabled={busy}
                  onClick={() =>
                    void onApply(card.critique_id, i).then((res) => {
                      if (res) setResults((m) => ({ ...m, [i]: res }));
                    })
                  }
                >
                  Karar Defterine İşle
                </Button>
                {r && (
                  <span
                    role="status"
                    className={`text-xs ${r.added ? "text-emerald-400" : "text-amber-400"}`}
                    data-testid={`finding-result-${i}`}
                  >
                    {r.added || /zaten/i.test(r.message) ? r.message : `Zaten var: ${r.message}`}
                  </span>
                )}
              </div>
            </li>
          );
        })}
        {(card.findings ?? []).length === 0 && <li className="text-sm text-zinc-500">Bulgu yok.</li>}
      </ul>
    </Panel>
  );
}
