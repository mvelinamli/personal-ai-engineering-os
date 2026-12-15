// DESIGN yan paneli: Karar Defteri (kararlar, açık sorular, spec önizlemesi) ve revizyon geri alma.
import { useState } from "react";
import type { DecisionLedger, LedgerRevisionInfo } from "../../api/types";
import type { LedgerChange } from "../../api/sessionWs";
import { Button, Empty, Panel } from "../../components/ui";
import { fmtTime, LEDGER_REASON_LABEL } from "../../lib/labels";

interface Props {
  ledger: DecisionLedger | null;
  revisions: LedgerRevisionInfo[];
  lastChange: LedgerChange | null;
  busy: boolean;
  onRevert: (revision: number) => void;
}

function Section({ title, items, tone }: { title: string; items: string[]; tone?: string }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 className={`mb-1 text-xs font-semibold uppercase tracking-wide ${tone ?? "text-zinc-400"}`}>{title}</h3>
      <ul className="list-disc space-y-0.5 pl-5 text-sm text-zinc-200">
        {items.map((it, i) => (
          <li key={`${i}-${it}`} className="break-words">
            {it}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function LedgerPanel({ ledger, revisions, lastChange, busy, onRevert }: Props) {
  const [tab, setTab] = useState<"ledger" | "spec" | "revs">("ledger");
  const tabs: [typeof tab, string][] = [
    ["ledger", "Defter"],
    ["spec", "Spec önizleme"],
    ["revs", `Revizyonlar (${revisions.length})`],
  ];
  return (
    <Panel title={`Karar Defteri${ledger ? ` · r${ledger.revision}` : ""}`}>
      <div className="mb-2 flex gap-1" role="group" aria-label="Defter bölümü">
        {tabs.map(([id, label]) => (
          <button
            key={id}
            type="button"
            aria-pressed={tab === id}
            onClick={() => setTab(id)}
            className={`rounded px-2 py-1 text-xs ${tab === id ? "bg-zinc-700 text-zinc-100" : "text-zinc-400 hover:text-zinc-200"}`}
          >
            {label}
          </button>
        ))}
      </div>
      {lastChange && (lastChange.added.length > 0 || lastChange.removed.length > 0 || lastChange.dropped.length > 0) && (
        <p className="mb-2 text-xs text-zinc-400" data-testid="ledger-change">
          Son güncelleme (r{lastChange.revision}): +{lastChange.added.length} / −{lastChange.removed.length}
          {lastChange.dropped.length > 0 ? ` · ${lastChange.dropped.length} karar sıkıştırmada düşürüldü` : ""}
        </p>
      )}
      {!ledger && tab !== "revs" && (
        <Empty>Henüz Karar Defteri yok; birkaç tur konuştuktan sonra oluşur.</Empty>
      )}
      {ledger && tab === "ledger" && (
        <div className="space-y-3">
          <Section title="Kararlar" items={ledger.decided_items ?? []} tone="text-emerald-400" />
          <Section title="Değişen kararlar" items={ledger.revised_decisions ?? []} tone="text-amber-400" />
          <Section title="Açık sorular" items={ledger.open_questions ?? []} tone="text-sky-400" />
          <Section title="Reddedilen fikirler" items={ledger.rejected_ideas ?? []} tone="text-zinc-500" />
          {(ledger.decided_items ?? []).length +
            (ledger.open_questions ?? []).length +
            (ledger.revised_decisions ?? []).length +
            (ledger.rejected_ideas ?? []).length ===
            0 && <Empty>Defter boş.</Empty>}
        </div>
      )}
      {ledger && tab === "spec" &&
        (ledger.active_spec_markdown ? (
          <pre
            data-testid="spec-preview"
            className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded bg-zinc-950 p-2 text-xs text-zinc-300"
          >
            {ledger.active_spec_markdown}
          </pre>
        ) : (
          <Empty>Spec henüz boş.</Empty>
        ))}
      {tab === "revs" && (
        <ul className="space-y-1" data-testid="revisions">
          {revisions.length === 0 && <Empty>Revizyon yok.</Empty>}
          {[...revisions]
            .sort((a, b) => b.revision - a.revision)
            .map((r) => {
              const current = ledger?.revision === r.revision;
              return (
                <li key={r.revision} className="flex items-center justify-between gap-2 text-sm">
                  <span className="min-w-0 truncate">
                    r{r.revision} · {LEDGER_REASON_LABEL[r.reason] ?? r.reason}
                    <span className="ml-2 text-xs text-zinc-500">{fmtTime(r.created_at)}</span>
                  </span>
                  {current ? (
                    <span className="text-xs text-emerald-400">geçerli</span>
                  ) : (
                    <Button
                      disabled={busy}
                      aria-label={`r${r.revision} revizyonuna dön`}
                      onClick={() => {
                        if (window.confirm(`Defter r${r.revision} revizyonuna döndürülsün mü? (Yeni bir revizyon olarak kaydedilir.)`))
                          onRevert(r.revision);
                      }}
                    >
                      Geri al
                    </Button>
                  )}
                </li>
              );
            })}
        </ul>
      )}
    </Panel>
  );
}
