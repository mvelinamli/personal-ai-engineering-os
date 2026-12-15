// Sistem sağlığı raporu (ADR-009 D3/D9): genel durum + kategoriye göre kontroller + düzeltme ipuçları.
import { useCallback, useEffect, useRef, useState } from "react";
import type { DoctorCheckItem, DoctorReport } from "../../api/types";
import { Button, ErrorNote } from "../../components/ui";
import { useApi } from "../../hooks";
import { useT } from "../../i18n";
import {
  categoryLabel,
  CATEGORY_ORDER,
  CHECK_STATUS_CLS,
  checkStatusLabel,
  doctorErrorText,
  OVERALL_CLS,
  overallHelp,
  overallLabel,
} from "./systemText";

function CopyHint({ text }: { text: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  return (
    <span className="flex items-start gap-2">
      <code className="min-w-0 flex-1 break-all rounded bg-canvas px-1.5 py-0.5 font-mono text-xs text-ink-2">{text}</code>
      <button
        type="button"
        aria-label={t("system.doctor.copyAria", { text })}
        className="shrink-0 text-xs text-ink-3 hover:text-ink"
        onClick={() => {
          void navigator.clipboard?.writeText(text).then(
            () => setCopied(true),
            () => undefined,
          );
        }}
      >
        {copied ? t("system.doctor.copied") : t("system.doctor.copy")}
      </button>
    </span>
  );
}

function CheckRow({ c }: { c: DoctorCheckItem }) {
  const t = useT();
  return (
    <li className="space-y-1 py-2" data-testid={`check-${c.id}`}>
      <div className="flex items-baseline gap-2">
        <span className={`w-12 shrink-0 text-xs font-medium ${CHECK_STATUS_CLS[c.status]}`}>{checkStatusLabel(c.status)}</span>
        <span className="min-w-0 text-sm text-ink">{c.name}</span>
      </div>
      {c.detail && <p className="pl-14 text-xs text-ink-3">{c.detail}</p>}
      {c.fix_hint && (
        <p className="pl-14 text-xs text-ink-2">
          <span className="mr-1">{t("system.doctor.fix")}</span>
          <CopyHint text={c.fix_hint} />
        </p>
      )}
    </li>
  );
}

export function DoctorReportView({ report }: { report: DoctorReport }) {
  useT();
  const checks = report.checks ?? [];
  const groups = CATEGORY_ORDER.map((cat) => ({ cat, items: checks.filter((c) => c.category === cat) })).filter(
    (g) => g.items.length > 0,
  );
  return (
    <div className="space-y-4">
      <p data-testid="doctor-overall" className="text-sm">
        <span className={`font-medium ${OVERALL_CLS[report.overall_status]}`}>{overallLabel(report.overall_status)}</span>
        <span className="ml-2 text-ink-3">{overallHelp(report.overall_status)}</span>
      </p>
      {groups.map((g) => (
        <section key={g.cat} aria-label={categoryLabel(g.cat)}>
          <h3 className="text-xs font-medium uppercase tracking-wide text-ink-3">{categoryLabel(g.cat)}</h3>
          <ul className="divide-y divide-line">
            {g.items.map((c) => (
              <CheckRow key={c.id} c={c} />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

/**
 * Teşhisi çalıştırır. `autoRun`: açılışta çalıştır; `runSeq` değişince yeniden çalıştırır (Cmd+K komutu).
 * `onReport`: sonuç geldiğinde üst bileşene haber verir.
 */
export function DoctorPanel({
  autoRun = true,
  runSeq = 0,
  onReport,
}: {
  autoRun?: boolean;
  runSeq?: number;
  onReport?: (r: DoctorReport) => void;
}) {
  const api = useApi();
  const t = useT();
  const [report, setReport] = useState<DoctorReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const token = useRef(0);
  const onReportRef = useRef(onReport);
  onReportRef.current = onReport;

  const run = useCallback(() => {
    const mine = ++token.current;
    setLoading(true);
    setError(null);
    api
      .systemDoctor()
      .then((r) => {
        if (token.current !== mine) return;
        setReport(r);
        onReportRef.current?.(r);
      })
      .catch((e: unknown) => {
        if (token.current === mine) setError(doctorErrorText(e));
      })
      .finally(() => {
        if (token.current === mine) setLoading(false);
      });
  }, [api]);

  useEffect(() => {
    if (autoRun) run();
    return () => {
      token.current++; // kapanınca havadaki yanıt atılır
    };
  }, [autoRun, run, runSeq]);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <Button onClick={run} disabled={loading}>
          {autoRun || report || error ? t("system.doctor.rerun") : t("system.doctor.check")}
        </Button>
        {loading && <span className="text-xs text-ink-3">{t("system.doctor.checking")}</span>}
      </div>
      <ErrorNote text={error} />
      {report && <DoctorReportView report={report} />}
    </div>
  );
}
