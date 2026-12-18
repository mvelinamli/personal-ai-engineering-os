import { useEffect, useState } from "react";
import type { BenchmarkRun } from "../../api/types";
import { Button, Empty, ErrorNote, inputCls, Panel } from "../../components/ui";
import { errText, useApi, useLoader, usePageVisible } from "../../hooks";
import { useT } from "../../i18n";
import { fmtTime } from "../../lib/labels";

function modelNames(run: BenchmarkRun) {
  return [...new Set(run.results.map((row) => row.model))];
}

function Results({ run }: { run: BenchmarkRun }) {
  const t = useT();
  const models = modelNames(run);
  return (
    <div className="space-y-3">
      <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(100%,17rem),1fr))]">
        {models.map((model) => {
          const rows = run.results.filter((row) => row.model === model);
          const load = run.load_ms?.[model];
          const total = rows.reduce((sum, r) => sum + r.duration_ms, 0);
          const tokens = rows.some((r) => r.tokens_out == null)
            ? "—" : rows.reduce((sum, r) => sum + (r.tokens_out ?? 0), 0);
          return (
            <article key={model} className="min-w-0 rounded-lg border border-line bg-canvas p-3">
              <h3 className="break-all font-mono text-sm font-semibold">{model}</h3>
              <dl className="my-3 flex flex-wrap justify-between gap-2 text-xs text-ink-3">
                {[
                  [t("lab.bench.correct"), rows.filter((r) => r.correct).length + "/" + rows.length],
                  [t("lab.bench.load"), load == null ? "—" : load + " ms"],
                  [t("lab.bench.time"), total + " ms"],
                  [t("lab.bench.output"), tokens],
                ].map(([label, value]) => (
                  <div key={label}><dt>{label}</dt><dd className="text-base tabular-nums text-ink">{value}</dd></div>
                ))}
              </dl>
              {rows.map((r) => (
                <div key={r.task} className="space-y-1 border-t border-line py-2 text-xs">
                  <div className="flex flex-wrap items-baseline gap-2">
                    <strong className="mr-auto">{r.task === "turkish" ? t("lab.bench.turkish")
                      : r.task === "python" ? t("lab.bench.python") : r.task === "logic" ? t("lab.bench.logic") : r.task}</strong>
                    <span className="tabular-nums text-ink-2">{r.duration_ms} ms</span>
                    <span className={r.correct ? "text-signal-green" : "text-signal-red"}>
                      {r.error ? t("lab.bench.error") : r.correct ? t("lab.bench.correct") : t("lab.bench.wrong")}
                    </span>
                  </div>
                  <p className="break-words text-ink-2">{r.error || (t("lab.bench.answer") + " · " + (r.answer || "—"))}</p>
                  {!r.correct && <p className="break-words text-ink-3">{t("lab.bench.expected")} · {r.expected}</p>}
                </div>
              ))}
            </article>
          );
        })}
      </div>
      <p className="text-xs text-ink-3">{t("lab.bench.note")}</p>
    </div>
  );
}

export function BenchmarkTab({ refresh }: { refresh: number }) {
  const t = useT();
  const api = useApi();
  const { data, reload, error, loading } = useLoader(() => api.labBenchmarks(), [api], refresh);
  const [selection, setSelection] = useState<[string, string] | null>(null);
  const [selectedRun, setSelectedRun] = useState("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const visible = usePageVisible();
  const busy = pending || data?.running === true;
  useEffect(() => {
    if (!visible || !data?.running || pending) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
  }, [visible, data?.running, pending, reload]);

  const models = data?.models ?? [];
  const a = selection && models.includes(selection[0]) ? selection[0] : models[0] ?? "";
  const b = selection ? (selection[1] !== a && models.includes(selection[1]) ? selection[1] : "") : models[1] ?? "";
  const runs = data?.runs ?? [];
  const run = runs.find((r) => r.started_at === selectedRun) ?? runs[0];

  async function start() {
    if (busy || !a) return;
    setFailure(null);
    setPending(true);
    try {
      const result = await api.labBenchmarkRun({ models: b ? [a, b] : [a] });
      setSelectedRun(result.started_at);
    } catch (e) {
      setFailure(errText(e));
    } finally {
      setPending(false);
      reload();
    }
  }

  return (
    <>
      <Panel title={t("lab.bench.title")} actions={
        <Button disabled={loading || pending} onClick={reload}>{t("lab.bench.refresh")}</Button>
      }>
        <div className="space-y-3">
          <p className="text-sm text-ink-2">{t("lab.bench.help")}</p>
          <ErrorNote text={failure ?? error} />
          {data && !models.length && <Empty>{t("lab.bench.missing")}</Empty>}
          {models.length > 0 && (
            <div className="flex flex-wrap items-end gap-3">
              {([a, b] as const).map((value, i) => (
                <label key={i} className="min-w-0 flex-1 basis-40 space-y-1 text-xs text-ink-2">
                  {t("lab.bench.model")} {i ? "B" : "A"}
                  <select className={inputCls} disabled={busy} value={value} onChange={(e) => {
                    const next = e.target.value;
                    setSelection(i ? [a, next] : [next, next === b ? a : b]);
                  }}>
                    {i === 1 && <option value="">{t("lab.bench.single")}</option>}
                    {models.filter((m) => !i || m !== a).map((m) => <option key={m}>{m}</option>)}
                  </select>
                </label>
              ))}
              <Button tone="primary" disabled={busy || !a || loading} onClick={start}>{t("lab.bench.start")}</Button>
            </div>
          )}
          {busy && <p role="status" className="text-sm text-ink-2">{t("lab.bench.busy")}</p>}
        </div>
      </Panel>
      <Panel title={t("lab.bench.history")}>
        {run ? (
          <>
            <select aria-label={t("lab.bench.history")} className={inputCls + " mb-3"}
              value={run.started_at} onChange={(e) => setSelectedRun(e.target.value)}>
              {runs.map((r) => <option key={r.started_at} value={r.started_at}>
                {fmtTime(r.started_at)} · {modelNames(r).join(" / ")}
              </option>)}
            </select>
            <Results run={run} />
          </>
        ) : <Empty>{t("lab.bench.empty")}</Empty>}
      </Panel>
    </>
  );
}
