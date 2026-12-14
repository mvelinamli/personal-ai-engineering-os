// Lab sekmeleri için ortak parçalar: süzgeç çubuğu, oran gösterimi, yazma hatası metni.
import { useState } from "react";
import { ApiRequestError } from "../../api/client";
import type { LabFilter } from "../../api/client";
import type { PolicyRevision, Rate } from "../../api/types";
import { Button, inputCls } from "../../components/ui";
import { errText } from "../../hooks";
import { fmtPct } from "../../lib/labels";

export const th = "px-2 py-1 text-left font-medium text-zinc-400";
export const td = "px-2 py-1";
export const DAY_OPTIONS = [7, 30, 90] as const;
export const DEFAULT_FILTER: LabFilter = { days: 30 };

export const STALE_MESSAGE =
  "Ayar başka yerde değişti. Sayfayı yenileyip (ya da analizi yeniden çalıştırıp) tekrar deneyin.";

/** Yazma uçlarının hata metni: 409 → yenile mesajı, 422 → daemon'un açıklaması. */
export function writeErrText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    if (e.status === 409) return STALE_MESSAGE;
    if (e.status === 422) return `Değişiklik kabul edilmedi: ${e.message}`;
  }
  return errText(e);
}

export function FilterBar({ value, onApply }: { value: LabFilter; onApply: (f: LabFilter) => void }) {
  const [project, setProject] = useState(value.project ?? "");
  const [days, setDays] = useState(value.days ?? 30);
  const [revision, setRevision] = useState(value.revision ?? "");
  return (
    <form
      className="flex flex-wrap items-end gap-3 text-xs text-zinc-400"
      onSubmit={(e) => {
        e.preventDefault();
        onApply({ project: project.trim() || undefined, days, revision: revision.trim() || undefined });
      }}
    >
      <label className="flex flex-col gap-1">
        Proje adı
        <input className={`${inputCls} w-40`} value={project} onChange={(e) => setProject(e.target.value)} />
      </label>
      <label className="flex flex-col gap-1">
        Dönem
        <select className={`${inputCls} w-32`} value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {DAY_OPTIONS.map((d) => (
            <option key={d} value={d}>
              Son {d} gün
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        Politika revizyonu
        <input className={`${inputCls} w-40`} value={revision} onChange={(e) => setRevision(e.target.value)} />
      </label>
      <Button type="submit">Süz</Button>
    </form>
  );
}

export function Insufficient({ n }: { n?: number }) {
  return (
    <span className="text-zinc-600" title="Güvenilir bir sonuç için örnek sayısı yetersiz">
      yetersiz veri{n !== undefined ? ` (${n})` : ""}
    </span>
  );
}

/** k/n oranı + Wilson %95 aralığı; örnek sayısı `min` altındaysa sayı gösterilmez. */
export function RateCell({ rate, min }: { rate: Rate | null | undefined; min: number }) {
  if (!rate) return <span className="text-zinc-600">—</span>;
  if (rate.insufficient_data || rate.n < min || rate.value == null) return <Insufficient n={rate.n} />;
  const ci =
    rate.ci_low != null && rate.ci_high != null ? ` (${fmtPct(rate.ci_low)}–${fmtPct(rate.ci_high)})` : "";
  return (
    <span title={`${rate.k}/${rate.n}`}>
      {fmtPct(rate.value)}
      <span className="text-zinc-500">{ci}</span>
      <span className="text-zinc-600"> · {rate.k}/{rate.n}</span>
    </span>
  );
}

/** Politika farkı satırı: yol, eski → yeni. */
export function DiffLine({ path, oldValue, newValue }: { path: string; oldValue?: string | null; newValue?: string | null }) {
  return (
    <li className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1 font-mono text-xs">
      <div className="text-zinc-400">{path}</div>
      <div>
        <span className="text-rose-300">{oldValue ?? "(yok)"}</span>
        <span className="text-zinc-500"> → </span>
        <span className="text-emerald-300">{newValue ?? "(yok)"}</span>
      </div>
    </li>
  );
}

export function revisionDiffs(diff: PolicyRevision["diff"]) {
  return (diff ?? []).map((d) => (
    <DiffLine key={d.yaml_path} path={d.yaml_path} oldValue={d.old_value} newValue={d.new_value} />
  ));
}
