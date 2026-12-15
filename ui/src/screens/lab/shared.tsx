// Lab sekmeleri için ortak parçalar: süzgeç çubuğu, oran gösterimi, yazma hatası metni.
import { useState } from "react";
import { ApiRequestError } from "../../api/client";
import type { LabFilter } from "../../api/client";
import type { PolicyRevision, Rate } from "../../api/types";
import { Button, inputCls } from "../../components/ui";
import { errText } from "../../hooks";
import { fmtPct } from "../../lib/labels";
import { t, useT } from "../../i18n";

export const th = "px-2 py-1 text-left font-medium text-ink-2";
export const td = "px-2 py-1";
/** Gölge karşılaştırmasında "anlamlı" sayılan McNemar p eşiği (yalnız renk sinyali için; karar eşiği değildir). */
export const SIGNIFICANCE_ALPHA = 0.05;

/** Aday ile birincil ilk-geçiş oranı farkı anlamlı mı? "better": aday daha iyi, "worse": daha kötü. */
export function significance(r: {
  insufficient_data: boolean;
  mcnemar_p?: number | null;
  candidate_fpy?: Rate | null;
  primary_fpy?: Rate | null;
}): "better" | "worse" | null {
  if (r.insufficient_data || r.mcnemar_p == null || r.mcnemar_p >= SIGNIFICANCE_ALPHA) return null;
  const c = r.candidate_fpy?.value;
  const p = r.primary_fpy?.value;
  if (c == null || p == null || c === p) return null;
  return c > p ? "better" : "worse";
}

export const DAY_OPTIONS = [7, 30, 90] as const;
export const DEFAULT_FILTER: LabFilter = { days: 30 };

/** Yazma uçlarının hata metni: 409 → yenile mesajı, 422 → daemon'un açıklaması. */
export function writeErrText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    if (e.status === 409) return t("lab.shared.staleMessage");
    if (e.status === 422) return t("lab.shared.rejected", { message: e.message });
  }
  return errText(e);
}

export function FilterBar({ value, onApply }: { value: LabFilter; onApply: (f: LabFilter) => void }) {
  const t = useT();
  const [project, setProject] = useState(value.project ?? "");
  const [days, setDays] = useState(value.days ?? 30);
  const [revision, setRevision] = useState(value.revision ?? "");
  return (
    <form
      className="flex flex-wrap items-end gap-3 text-xs text-ink-2" aria-label={t("lab.filter.aria")}
      onSubmit={(e) => {
        e.preventDefault();
        onApply({ project: project.trim() || undefined, days, revision: revision.trim() || undefined });
      }}
    >
      <label className="flex flex-col gap-1">
        {t("lab.filter.project")}
        <input className={`${inputCls} w-40`} value={project} onChange={(e) => setProject(e.target.value)} />
      </label>
      <label className="flex flex-col gap-1">
        {t("lab.filter.period")}
        <select className={`${inputCls} w-32`} value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {DAY_OPTIONS.map((d) => (
            <option key={d} value={d}>
              {t("lab.filter.days", { d })}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        {t("lab.filter.revision")}
        <input className={`${inputCls} w-40`} value={revision} onChange={(e) => setRevision(e.target.value)} />
      </label>
      <Button type="submit">{t("lab.filter.apply")}</Button>
    </form>
  );
}

export function Insufficient({ n }: { n?: number }) {
  const t = useT();
  return (
    <span className="text-ink-3" title={t("lab.shared.insufficientTitle")}>
      {t("lab.shared.insufficient")}{n !== undefined ? ` (${n})` : ""}
    </span>
  );
}

/** k/n oranı + Wilson %95 aralığı; örnek sayısı `min` altındaysa sayı gösterilmez. */
export function RateCell({ rate, min }: { rate: Rate | null | undefined; min: number }) {
  if (!rate) return <span className="text-ink-3">—</span>;
  if (rate.insufficient_data || rate.n < min || rate.value == null) return <Insufficient n={rate.n} />;
  const ci =
    rate.ci_low != null && rate.ci_high != null ? ` (${fmtPct(rate.ci_low)}–${fmtPct(rate.ci_high)})` : "";
  return (
    <span title={`${rate.k}/${rate.n}`}>
      {fmtPct(rate.value)}
      <span className="text-ink-3">{ci}</span>
      <span className="text-ink-3"> · {rate.k}/{rate.n}</span>
    </span>
  );
}

/** Politika farkı satırı: yol, eski → yeni. */
export function DiffLine({ path, oldValue, newValue }: { path: string; oldValue?: string | null; newValue?: string | null }) {
  const t = useT();
  return (
    <li className="rounded border border-line bg-canvas px-2 py-1 font-mono text-xs">
      <div className="text-ink-2">{path}</div>
      <div>
        <span className="text-ink-3 line-through decoration-ink-3/60">{oldValue ?? t("lab.shared.none")}</span>
        <span className="text-ink-3"> → </span>
        <span className="text-ink">{newValue ?? t("lab.shared.none")}</span>
      </div>
    </li>
  );
}

export function revisionDiffs(diff: PolicyRevision["diff"]) {
  return (diff ?? []).map((d) => (
    <DiffLine key={d.yaml_path} path={d.yaml_path} oldValue={d.old_value} newValue={d.new_value} />
  ));
}
