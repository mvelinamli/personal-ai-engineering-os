// Danışman sekmesi (ADR-007 D9/D10): analiz, öneriler, tek tek / grup halinde onaylı uygulama,
// politika geçmişi ve geri alma. "Hepsini uygula" bilerek YOKTUR (kullanıcı kararı K5).
import { useEffect, useRef, useState } from "react";
import type { LabFilter } from "../../api/client";
import type { AdvisorReport, PolicyDocument, PolicyMutation, PolicyRevision } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Button, Empty, ErrorNote, Panel } from "../../components/ui";
import { errText, useApi, useLoader } from "../../hooks";
import { fmtTime, POLICY_SOURCE_LABEL } from "../../lib/labels";
import { useT, useTn, type MsgRef } from "../../i18n";
import { DiffLine, revisionDiffs, writeErrText } from "./shared";

type Pending =
  | { kind: "apply"; mutations: PolicyMutation[]; groupId: string | null; base: PolicyDocument }
  | { kind: "rollback"; revision: PolicyRevision; base: PolicyDocument };

export function AdvisorTab({
  filter,
  refresh = 0,
  analyzeRequested = false,
  onAnalyzeHandled,
  onPendingChange,
}: {
  filter: LabFilter;
  /** Artınca politika geçmişi/güncel revizyon yeniden okunur (Cmd+K "Yenile"). */
  refresh?: number;
  /** true olunca analiz bir kez çalışır (Cmd+K "Analizi çalıştır"); sonra `onAnalyzeHandled` çağrılır. */
  analyzeRequested?: boolean;
  onAnalyzeHandled?: () => void;
  /** Analiz sonucu / uygulama sonrası bekleyen (uygulanmamış) öneri sayısı; sol şerit noktası bundan türer. */
  onPendingChange?: (value: { count: number; reportId: string } | null) => void;
}) {
  const t = useT();
  const tn = useTn();
  const api = useApi();
  const revisions = useLoader(() => api.labPolicyRevisions(), [api], refresh);
  const live = useLoader(() => api.labPolicy(), [api], refresh);
  const [report, setReport] = useState<AdvisorReport | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeErr, setAnalyzeErr] = useState<string | null>(null);
  const [applied, setApplied] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [dialogErr, setDialogErr] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<MsgRef | null>(null);
  const notice = noticeMsg ? t(noticeMsg.key, noticeMsg.params) : null;
  const [prepErr, setPrepErr] = useState<string | null>(null);

  async function analyze() {
    setAnalyzing(true);
    setAnalyzeErr(null);
    setNoticeMsg(null);
    try {
      setReport(await api.labAdvisorAnalyze({ project: filter.project, days: filter.days ?? 30, revision: filter.revision }));
      setApplied(new Set());
    } catch (e) {
      setAnalyzeErr(errText(e));
    } finally {
      setAnalyzing(false);
    }
  }

  const analyzeRef = useRef(analyze);
  analyzeRef.current = analyze;
  const handledRef = useRef(onAnalyzeHandled);
  handledRef.current = onAnalyzeHandled;
  // Tek çağrı garantisi: StrictMode efekti çift çalıştırsa da istek başına yalnız bir analiz gider
  // (bayrak, istek bayrağı düşünce yeniden silahlanır).
  const requestStarted = useRef(false);
  useEffect(() => {
    if (!analyzeRequested) {
      requestStarted.current = false;
      return;
    }
    if (requestStarted.current) return;
    requestStarted.current = true;
    handledRef.current?.();
    void analyzeRef.current();
  }, [analyzeRequested]);

  // Başarıdan sonra tetikleyen düğme devre dışı kalmış olabilir ("Uygulandı"): odak gövdeye düşmesin,
  // sonuç bildirimine (tabIndex=-1) taşınır. Tetikleyen hâlâ odaklanabiliyorsa dokunulmaz.
  const noticeRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (!notice) return;
    const active = document.activeElement;
    if (!active || active === document.body) noticeRef.current?.focus();
  }, [notice]);

  // Onay kutusundan hemen önce diskteki politika taze okunur: iyimser kilidin taban değeri budur.
  const preparing = useRef(false);
  async function prepare(make: (base: PolicyDocument) => Pending) {
    if (preparing.current) return;
    preparing.current = true;
    setPrepErr(null);
    setDialogErr(null);
    setNoticeMsg(null);
    try {
      setPending(make(await api.labPolicy()));
    } catch (e) {
      setPrepErr(errText(e));
    } finally {
      preparing.current = false;
    }
  }

  async function confirm() {
    if (!pending) return;
    setBusy(true);
    setDialogErr(null);
    try {
      if (pending.kind === "apply" && report) {
        const res = await api.labPolicyApply({
          report_id: report.report_id,
          mutation_ids: pending.mutations.map((m) => m.mutation_id),
          group_id: pending.groupId,
          base_revision: pending.base.revision,
          base_sha256: pending.base.sha256,
        });
        setApplied((prev) => new Set([...prev, ...pending.mutations.map((m) => m.mutation_id)]));
        setNoticeMsg({ key: "lab.advisor.noticeApplied", params: { rev: res.revision.revision } });
      } else if (pending.kind === "rollback") {
        const res = await api.labPolicyRollback(pending.revision.revision, {
          base_revision: pending.base.revision,
          base_sha256: pending.base.sha256,
        });
        setNoticeMsg({ key: "lab.advisor.noticeRolledBack", params: { old: pending.revision.revision, rev: res.revision.revision } });
      }
      setPending(null);
      revisions.reload();
      live.reload();
    } catch (e) {
      setDialogErr(writeErrText(e));
    } finally {
      setBusy(false);
    }
  }

  const mutations = report?.mutations ?? [];
  const groups = new Map<string, PolicyMutation[]>();
  const singles: PolicyMutation[] = [];
  for (const m of mutations) {
    if (m.group_id) groups.set(m.group_id, [...(groups.get(m.group_id) ?? []), m]);
    else singles.push(m);
  }
  const pendingCount = mutations.filter((m) => !applied.has(m.mutation_id)).length;
  const currentRevision = live.data?.revision;

  // Kabuğa bildir: yalnız kullanıcının yaptığı analizin sonucu; uygulanan öneriler sayılmaz.
  const pendingChangeRef = useRef(onPendingChange);
  pendingChangeRef.current = onPendingChange;
  const reportId = report?.report_id;
  useEffect(() => {
    if (reportId === undefined) return;
    pendingChangeRef.current?.({ count: pendingCount, reportId });
  }, [reportId, pendingCount]);

  return (
    <div className="space-y-4">
      <Panel
        title={t("lab.advisor.title")}
        actions={
          <Button tone="primary" disabled={analyzing} onClick={() => void analyze()}>
            {analyzing ? t("lab.advisor.analyzing") : t("lab.advisor.analyze")}
          </Button>
        }
      >
        <p className="text-xs text-ink-3">
          {t("lab.advisor.intro")}
        </p>
        <ErrorNote text={analyzeErr ?? prepErr} />
        {notice && (
          <p ref={noticeRef} tabIndex={-1} role="status" className="mt-2 text-sm text-signal-green outline-none">
            {notice}
          </p>
        )}
        {!report && !analyzing && !analyzeErr && <Empty>{t("lab.advisor.notYet")}</Empty>}
        {report && (
          <div className="mt-3 space-y-3">
            <p className="text-sm text-ink">{report.executive_summary}</p>
            {report.insufficient_data_slices > 0 && (
              <p className="text-xs text-ink-3">
                {t("lab.advisor.insufficientSlices", { n: report.insufficient_data_slices })}
              </p>
            )}
            {(report.warnings ?? []).map((w, i) => (
              <p key={i} className="rounded border border-signal-amber/40 bg-signal-amber/10 px-2 py-1 text-xs text-signal-amber">
                {w.message} <span className="text-signal-amber/70">({w.metric})</span>
              </p>
            ))}
            {mutations.length === 0 && <Empty>{t("lab.advisor.noMutations")}</Empty>}
            {mutations.length > 0 && pendingCount > 0 && (
              <p className="text-xs text-signal-amber" data-testid="pending-count">
                {tn("lab.advisor.pending", pendingCount)}
              </p>
            )}

            {[...groups.entries()].map(([gid, ms]) => {
              const done = ms.every((m) => applied.has(m.mutation_id));
              return (
                <div key={gid} className={`space-y-2 rounded border p-2 ${done ? "border-line" : "border-signal-amber/40"}`} data-testid="mutation-group">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-ink-2">
                      {t("lab.advisor.groupTitle", { n: ms.length })}
                    </span>
                    <Button
                      tone="primary"
                      disabled={done}
                      onClick={() => void prepare((base) => ({ kind: "apply", mutations: ms, groupId: gid, base }))}
                    >
                      {done ? t("lab.advisor.applied") : t("lab.advisor.applyGroup")}
                    </Button>
                  </div>
                  {ms.map((m) => (
                    <MutationCard key={m.mutation_id} m={m} />
                  ))}
                </div>
              );
            })}

            {singles.map((m) => {
              const done = applied.has(m.mutation_id);
              return (
                <div key={m.mutation_id} className={`space-y-2 rounded border p-2 ${done ? "border-line" : "border-signal-amber/40"}`} data-testid="mutation-single">
                  <MutationCard m={m} />
                  <div className="flex justify-end">
                    <Button
                      tone="primary"
                      disabled={done}
                      onClick={() => void prepare((base) => ({ kind: "apply", mutations: [m], groupId: null, base }))}
                    >
                      {done ? t("lab.advisor.applied") : t("lab.advisor.apply")}
                    </Button>
                  </div>
                </div>
              );
            })}

            {(report.context_suggestions ?? []).length > 0 && (
              <div>
                <h3 className="mb-1 text-xs font-semibold text-ink-2">{t("lab.advisor.contextTitle")}</h3>
                <ul className="list-disc space-y-1 pl-5 text-xs text-ink">
                  {(report.context_suggestions ?? []).map((c, i) => (
                    <li key={i}>
                      <b>{c.target_project}</b>: {c.reason}
                      {(c.paths ?? []).length > 0 && <span className="text-ink-3"> ({(c.paths ?? []).join(", ")})</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </Panel>

      <Panel title={t("lab.advisor.history")}>
        <ErrorNote text={revisions.error} />
        {(revisions.data?.items ?? []).length === 0 && !revisions.error && <Empty>{t("lab.advisor.noRevisions")}</Empty>}
        <ul className="space-y-2">
          {(revisions.data?.items ?? []).map((r) => (
            <li key={r.revision} className="rounded border border-line p-2 text-sm" data-testid="revision-row">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <code>{r.revision}</code>{" "}
                  <span className="text-ink-3">
                    · {fmtTime(r.applied_at)} · {POLICY_SOURCE_LABEL[r.source] ?? r.source}
                  </span>
                  {r.revision === currentRevision && <span className="ml-2 text-xs text-ink-2">{t("lab.advisor.current")}</span>}
                  {r.summary && <div className="text-xs text-ink-2">{r.summary}</div>}
                </div>
                <Button
                  disabled={r.revision === currentRevision}
                  aria-label={t("lab.advisor.rollbackAria", { rev: r.revision })}
                  onClick={() => void prepare((base) => ({ kind: "rollback", revision: r, base }))}
                >
                  {t("lab.advisor.rollback")}
                </Button>
              </div>
              {(r.diff ?? []).length > 0 && <ul className="mt-2 space-y-1">{revisionDiffs(r.diff)}</ul>}
            </li>
          ))}
        </ul>
      </Panel>

      {pending?.kind === "apply" && (
        <ConfirmDialog
          title={pending.groupId ? t("lab.advisor.confirmGroupTitle") : t("lab.advisor.confirmTitle")}
          confirmLabel={t("lab.advisor.confirmApply")}
          busy={busy}
          error={dialogErr}
          onConfirm={confirm}
          onCancel={() => setPending(null)}
        >
          <p>{t("lab.advisor.willChange")}</p>
          <ul className="space-y-1">
            {pending.mutations.map((m) => (
              <DiffLine key={m.mutation_id} path={m.yaml_path} oldValue={m.old_value} newValue={m.new_value} />
            ))}
          </ul>
          <RevisionNote pending={pending} report={report} />
        </ConfirmDialog>
      )}
      {pending?.kind === "rollback" && (
        <ConfirmDialog
          title={t("lab.advisor.rollbackTitle")}
          confirmLabel={t("lab.advisor.confirmRollback")}
          tone="danger"
          busy={busy}
          error={dialogErr}
          onConfirm={confirm}
          onCancel={() => setPending(null)}
        >
          <p>{rich(t("lab.advisor.rollbackBody", { rev: "\u0000" }), pending.revision.revision)}</p>
          {pending.revision.summary && <p className="text-xs text-ink-2">{pending.revision.summary}</p>}
          <p className="text-xs text-ink-3">{rich(t("lab.advisor.currentPolicy", { rev: "\u0000" }), pending.base.revision)}</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

/** Çevrilmiş cümlede `\u0000` yer tutucusunu <code> öğesiyle değiştirir. */
function rich(msg: string, code: string) {
  const [a = "", b = ""] = msg.split("\u0000");
  return (
    <>
      {a}
      <code>{code}</code>
      {b}
    </>
  );
}

function RevisionNote({ pending, report }: { pending: Extract<Pending, { kind: "apply" }>; report: AdvisorReport | null }) {
  const t = useT();
  const stale = report && report.based_on_policy_revision !== pending.base.revision;
  return (
    <p className={`text-xs ${stale ? "text-signal-amber" : "text-ink-3"}`}>
      {rich(t("lab.advisor.currentPolicy", { rev: "\u0000" }), pending.base.revision)}
      {stale && t("lab.advisor.staleNote")}
    </p>
  );
}

function MutationCard({ m }: { m: PolicyMutation }) {
  const t = useT();
  return (
    <div className="space-y-1 text-sm">
      <ul>
        <DiffLine path={m.yaml_path} oldValue={m.old_value} newValue={m.new_value} />
      </ul>
      <dl className="grid grid-cols-[auto,1fr] gap-x-3 gap-y-0.5 text-xs">
        <dt className="text-ink-3">{t("lab.advisor.rationale")}</dt>
        <dd>
          {m.supporting_metric} <span className="text-ink-3">({m.window})</span>
        </dd>
        <dt className="text-ink-3">{t("lab.advisor.expectedImpact")}</dt>
        <dd>{m.expected_impact}</dd>
        <dt className="text-ink-3">{t("lab.advisor.risk")}</dt>
        <dd>{m.risk}</dd>
        <dt className="text-ink-3">{t("lab.advisor.howToRollback")}</dt>
        <dd>{m.rollback_hint}</dd>
      </dl>
    </div>
  );
}
