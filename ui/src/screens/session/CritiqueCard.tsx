// Çapraz aile eleştiri kartı: özet, bulgular ve "Karar Defterine İşle".
import { useState } from "react";
import type { CritiqueCard } from "../../api/types";
import { Card } from "../../components/InlineCards";
import { Button } from "../../components/ui";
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
    <Card label="Eleştiri" testId={`critique-${card.critique_id}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-medium text-ink">Eleştiri</h3>
        <span className="text-xs text-ink-3">
          {card.critic_model_name} · {card.critic_model_family} · r{card.based_on_ledger_rev} · {fmtTime(card.created_at)}
        </span>
      </div>
      <p className="whitespace-pre-wrap break-words text-sm text-ink-2" data-testid="critique-summary">
        {card.summary}
      </p>
      <ul className="space-y-2">
        {(card.findings ?? []).map((f, i) => {
          const r = results[i];
          return (
            <li key={i} className="rounded border border-line p-2" data-testid={`finding-${i}`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className={`rounded px-1.5 py-0.5 text-xs ${CRITIQUE_SEVERITY_CLASS[f.severity] ?? "bg-white/10 text-ink-2"}`}>
                  {CRITIQUE_SEVERITY_LABEL[f.severity] ?? f.severity}
                </span>
                <span className="text-sm font-medium">{f.title}</span>
              </div>
              {f.detail && <p className="mt-1 whitespace-pre-wrap break-words text-sm text-ink-2">{f.detail}</p>}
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
                    className={`text-xs ${r.added ? "text-signal-green" : "text-signal-amber"}`}
                    data-testid={`finding-result-${i}`}
                  >
                    {r.added ? r.message : `Zaten var: ${r.message}`}
                  </span>
                )}
              </div>
            </li>
          );
        })}
        {(card.findings ?? []).length === 0 && <li className="text-sm text-ink-3">Bulgu yok.</li>}
      </ul>
    </Card>
  );
}
