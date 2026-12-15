// DESIGN yan paneli: Karar Defteri (kararlar, açık sorular, spec önizlemesi) ve revizyon geri alma.
import { useState } from "react";
import type { DecisionLedger, LedgerRevisionInfo } from "../../api/types";
import type { LedgerChange } from "../../api/sessionWs";
import { Button, Empty } from "../../components/ui";
import { useT, useTn } from "../../i18n";
import { fmtTime, LEDGER_REASON_LABEL } from "../../lib/labels";

interface Props {
  ledger: DecisionLedger | null;
  revisions: LedgerRevisionInfo[];
  lastChange: LedgerChange | null;
  busy: boolean;
  onRevert: (revision: number) => void;
  /** Açılışta seçili bölüm (orta alandaki "spec" sekmesi `spec` ile açar). */
  initialTab?: "ledger" | "spec" | "revs";
}

function Section({ title, items, tone }: { title: string; items: string[]; tone?: string }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 className={`mb-1 text-xs font-semibold uppercase tracking-wide ${tone ?? "text-ink-3"}`}>{title}</h3>
      <ul className="list-disc space-y-0.5 pl-5 text-sm text-ink">
        {items.map((it, i) => (
          <li key={`${i}-${it}`} className="break-words">
            {it}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function LedgerPanel({ ledger, revisions, lastChange, busy, onRevert, initialTab = "ledger" }: Props) {
  const t = useT();
  const tn = useTn();
  const [tab, setTab] = useState<"ledger" | "spec" | "revs">(initialTab);
  const tabs: [typeof tab, string][] = [
    ["ledger", t("session.ledger.tabLedger")],
    ["spec", t("session.ledger.tabSpec")],
    ["revs", t("session.ledger.tabRevs", { n: revisions.length })],
  ];
  return (
    <div className="space-y-3" data-testid="ledger-panel">
      <h2 className="text-sm font-medium text-ink">
        {t("session.ledger.title")}
        {ledger ? ` · r${ledger.revision}` : ""}
      </h2>
      <div className="mb-2 flex gap-1" role="group" aria-label={t("session.ledger.sectionGroup")}>
        {tabs.map(([id, label]) => (
          <button
            key={id}
            type="button"
            aria-pressed={tab === id}
            onClick={() => setTab(id)}
            className={`rounded px-2 py-1 text-xs ${tab === id ? "bg-white/10 text-ink" : "text-ink-3 hover:text-ink"}`}
          >
            {label}
          </button>
        ))}
      </div>
      {lastChange && (lastChange.added.length > 0 || lastChange.removed.length > 0 || lastChange.dropped.length > 0) && (
        <p className="mb-2 text-xs text-ink-3" data-testid="ledger-change">
          {t("session.ledger.lastUpdate", {
            rev: lastChange.revision,
            added: lastChange.added.length,
            removed: lastChange.removed.length,
          })}
          {lastChange.dropped.length > 0
            ? ` · ${tn("session.ledger.dropped", lastChange.dropped.length)}`
            : ""}
        </p>
      )}
      {!ledger && tab !== "revs" && (
        <Empty>{t("session.ledger.none")}</Empty>
      )}
      {ledger && tab === "ledger" && (
        <div className="space-y-3">
          <Section title={t("session.ledger.decided")} items={ledger.decided_items ?? []} tone="text-signal-green" />
          <Section title={t("session.ledger.revised")} items={ledger.revised_decisions ?? []} tone="text-signal-amber" />
          <Section title={t("session.ledger.open")} items={ledger.open_questions ?? []} tone="text-ink-2" />
          <Section title={t("session.ledger.rejected")} items={ledger.rejected_ideas ?? []} tone="text-ink-3" />
          {(ledger.decided_items ?? []).length +
            (ledger.open_questions ?? []).length +
            (ledger.revised_decisions ?? []).length +
            (ledger.rejected_ideas ?? []).length ===
            0 && <Empty>{t("session.ledger.empty")}</Empty>}
        </div>
      )}
      {ledger && tab === "spec" &&
        (ledger.active_spec_markdown ? (
          <pre
            data-testid="spec-preview"
            className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded bg-canvas p-2 text-xs text-ink-2"
          >
            {ledger.active_spec_markdown}
          </pre>
        ) : (
          <Empty>{t("session.ledger.specEmpty")}</Empty>
        ))}
      {tab === "revs" && (
        <ul className="space-y-1" data-testid="revisions">
          {revisions.length === 0 && <Empty>{t("session.ledger.noRevs")}</Empty>}
          {[...revisions]
            .sort((a, b) => b.revision - a.revision)
            .map((r) => {
              const current = ledger?.revision === r.revision;
              return (
                <li key={r.revision} className="flex items-center justify-between gap-2 text-sm">
                  <span className="min-w-0 truncate">
                    r{r.revision} · {LEDGER_REASON_LABEL[r.reason] ?? r.reason}
                    <span className="ml-2 text-xs text-ink-3">{fmtTime(r.created_at)}</span>
                  </span>
                  {current ? (
                    <span className="text-xs text-signal-green">{t("session.ledger.current")}</span>
                  ) : (
                    <Button
                      disabled={busy}
                      aria-label={t("session.ledger.revertAria", { rev: r.revision })}
                      onClick={() => {
                        if (window.confirm(t("session.ledger.revertConfirm", { rev: r.revision })))
                          onRevert(r.revision);
                      }}
                    >
                      {t("session.ledger.revert")}
                    </Button>
                  )}
                </li>
              );
            })}
        </ul>
      )}
    </div>
  );
}
