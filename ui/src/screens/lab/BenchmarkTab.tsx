import { useEffect, useState } from "react";
import type { BenchmarkRun } from "../../api/types";
import { Button, Empty, ErrorNote, inputCls, Panel } from "../../components/ui";
import { errText, useApi, useLoader, usePageVisible } from "../../hooks";
import { useT } from "../../i18n";
import { fmtTime } from "../../lib/labels";

function modelNames(run: BenchmarkRun) {
  return [...new Set(run.results.map((row) => row.model))];
}

const categories = {
  python: "Python", typescript: "TypeScript", sql: "SQL", api: "API", git: "Git", devops: "DevOps",
};

function EngineeringResults({ run }: { run: BenchmarkRun }) {
  const t = useT();
  const labels: Record<string, string> = {
    ...categories, generate: t("lab.bench.generate"), fix: t("lab.bench.fix"),
    testing: t("lab.bench.testing"), algorithms: t("lab.bench.algorithms"),
    concurrency: t("lab.bench.concurrency"), debugging: t("lab.bench.debugging"),
  };
  const [category, setCategory] = useState("");
  const [missed, setMissed] = useState(false);
  const models = modelNames(run);
  const group = (task: string) => task.split("-")[0] ?? task;
  const groups = [...new Set(run.results.map(r => group(r.task)))];
  const tasks = run.results.filter(r => r.model === models[0])
    .map(question => ({ question, rows: run.results.filter(r => r.task === question.task) }))
    .filter(({ question, rows }) => (!category || category === group(question.task)) && (!missed || rows.some(r => !r.correct)));
  return (
    <>
      <div className="overflow-x-auto rounded-lg border border-line">
        <table className="w-full text-left text-xs tabular-nums">
          <thead className="bg-canvas text-ink-2">
            <tr><th className="p-2">{t("lab.bench.category")}</th>
              {models.map(model => <th className="p-2 font-mono" key={model}>{model}</th>)}
            </tr>
          </thead>
          <tbody>
            {groups.map(key => (
              <tr key={key} className="border-t border-line">
                <th className="p-2 font-medium">{labels[key] ?? key}</th>
                {models.map(model => {
                  const rows = run.results.filter(r => r.model === model && group(r.task) === key);
                  const score = rows.filter(r => r.correct).length;
                  return <td key={model} className="p-2">
                    <div className="flex items-center gap-2">
                      <span>{score}/{rows.length}</span>
                      <div className="h-1 w-16 rounded bg-line">
                        <div className="h-full rounded bg-signal-green" style={{ width: score * 100 / (rows.length || 1) + "%" }} />
                      </div>
                    </div>
                  </td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label>{t("lab.bench.category")}
          <select className={inputCls} value={category} onChange={e => setCategory(e.target.value)}>
            <option value="">{t("lab.bench.all")}</option>
            {groups.map(key => <option key={key} value={key}>{labels[key] ?? key}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={missed} onChange={e => setMissed(e.target.checked)} />
          {t("lab.bench.misses")}
        </label>
        <span className="ml-auto text-ink-3">{t(run.suite === "python12" ? "lab.bench.tasks" : "lab.bench.questions")} · {tasks.length}</span>
      </div>
      <div className="divide-y divide-line text-xs">
        {tasks.map(({ question, rows }) => (
          <details key={question.task} className="py-2">
            <summary className="cursor-pointer">
              <span className="font-mono font-semibold">{question.task}</span>
              {rows.map(r => <span key={r.model} className={"ml-3 inline-block " + (r.correct ? "text-signal-green" : "text-signal-red")}>
                {r.model} · {t(r.correct ? "lab.bench.correct" : r.error ? "lab.bench.error" : "lab.bench.wrong")} · {r.duration_ms} ms
              </span>)}
            </summary>
            <pre className="my-2 whitespace-pre-wrap break-words rounded bg-canvas p-3">{question.question}</pre>
            <p className="mb-1 font-medium">{t("lab.bench.expected")} · {question.expected}</p>
            {run.suite === "python12" ? (
              <div className="grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(min(100%,18rem),1fr))]">
                {rows.map(r => (
                  <article className="min-w-0 rounded border border-line p-2" key={r.model}>
                    <strong>{r.model}</strong>
                    <p className="my-1 text-ink-2">
                      {t("lab.bench.passed")} · {r.tests_passed ?? "—"}/{r.tests_total ?? "—"}
                      {r.test_ms != null && <> · {t("lab.bench.testTime")} · {r.test_ms} ms</>}
                    </p>
                    {r.error && <p className="break-words text-signal-red">{r.error}</p>}
                    {r.answer && <pre className="max-h-96 overflow-auto rounded bg-canvas p-2"><code>{r.answer}</code></pre>}
                  </article>
                ))}
              </div>
            ) : rows.map(r => <p key={r.model} className="break-words text-ink-2">{r.model} · {r.error || r.answer || "—"}</p>)}
          </details>
        ))}
      </div>
    </>
  );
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
                  [t(run.suite === "python12" ? "lab.bench.generation" : "lab.bench.time"), total + " ms"],
                  ...(run.suite === "python12" ? [
                    [t("lab.bench.passed"), rows.reduce((sum, r) => sum + (r.tests_passed ?? 0), 0)
                      + "/" + rows.reduce((sum, r) => sum + (r.tests_total ?? 0), 0)],
                    [t("lab.bench.testTime"), rows.reduce((sum, r) => sum + (r.test_ms ?? 0), 0) + " ms"],
                  ] : []),
                  [t("lab.bench.output"), tokens],
                ].map(([label, value]) => (
                  <div key={label}><dt>{label}</dt><dd className="text-base tabular-nums text-ink">{value}</dd></div>
                ))}
              </dl>
              {(run.suite ?? "quick") === "quick" && rows.map((r) => (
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
      {(run.suite ?? "quick") !== "quick" && <EngineeringResults key={run.started_at} run={run} />}
      <p className="text-xs text-ink-3">{t(run.suite === "python12" ? "lab.bench.codeNote" : "lab.bench.note")}</p>
    </div>
  );
}

export function BenchmarkTab({ refresh }: { refresh: number }) {
  const t = useT();
  const api = useApi();
  const { data, reload, error, loading } = useLoader(() => api.labBenchmarks(), [api], refresh);
  const [suite, setSuite] = useState<"quick" | "engineering50" | "python12">("engineering50");
  const [selection, setSelection] = useState<[string, string] | null>(null);
  const [selectedRun, setSelectedRun] = useState("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const visible = usePageVisible();
  const busy = pending || data?.running === true;
  useEffect(() => {
    if (!visible || !busy) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
  }, [visible, busy, reload]);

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
      const result = await api.labBenchmarkRun({ suite, models: b ? [a, b] : [a] });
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
          <p className="text-sm text-ink-2">{t(suite === "python12" ? "lab.bench.codeHelp" : "lab.bench.help")}</p>
          <ErrorNote text={failure ?? error} />
          {data && !models.length && <Empty>{t("lab.bench.missing")}</Empty>}
          {models.length > 0 && (
            <div className="flex flex-wrap items-end gap-3">
              <label className="min-w-0 flex-1 basis-56 space-y-1 text-xs text-ink-2">
                {t("lab.bench.suite")}
                <select disabled={busy} className={inputCls} value={suite}
                  onChange={e => setSuite(e.target.value === "python12" ? "python12" : e.target.value === "quick" ? "quick" : "engineering50")}>
                  <option value="engineering50">{t("lab.bench.engineering")}</option>
                  <option value="python12">{t("lab.bench.code")}</option>
                  <option value="quick">{t("lab.bench.quick")}</option>
                </select>
              </label>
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
          {busy && !!data?.total && (
            <div className="flex items-center gap-3 text-xs tabular-nums">
              <progress className="w-full" aria-label={t("lab.bench.busy")} value={data.completed ?? 0} max={data.total} />
              {data.completed ?? 0}/{data.total}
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
                {fmtTime(r.started_at)} · {t(r.suite === "python12" ? "lab.bench.code" : r.suite === "engineering50" ? "lab.bench.engineering" : "lab.bench.quick")} · {modelNames(r).join(" / ")}
              </option>)}
            </select>
            <Results run={run} />
          </>
        ) : <Empty>{t("lab.bench.empty")}</Empty>}
      </Panel>
    </>
  );
}
