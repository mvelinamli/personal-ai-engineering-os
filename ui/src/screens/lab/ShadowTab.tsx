// Gölge sekmesi: durum, aç/kapa (onaylı), liderlik tablosu ve sayfalı deney listesi (ADR-007 D3/D8/D11).
import { useRef, useState } from "react";
import type { LabFilter } from "../../api/client";
import type { PolicyDocument, ShadowLeaderboardRow } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Button, Empty, ErrorNote, Panel } from "../../components/ui";
import { useApi, useLoader } from "../../hooks";
import {
  CATEGORY_LABEL,
  fmtP,
  fmtRatio,
  fmtTime,
  SHADOW_STATUS_LABEL,
  SHADOW_WINNER_LABEL,
  shadowReasonLabel,
  TIER_LABEL,
} from "../../lib/labels";
import { useT } from "../../i18n";
import { Insufficient, RateCell, significance, td, th, writeErrText } from "./shared";

export const SHADOW_PAGE_SIZE = 25;

export function ShadowTab({ filter, refresh = 0 }: { filter: LabFilter; refresh?: number }) {
  const t = useT();
  const api = useApi();
  const status = useLoader(() => api.labShadowStatus(), [api], refresh);
  const policy = useLoader(() => api.labPolicy(), [api], refresh);
  // Ofset süzgeçle birlikte tutulur: süzgeç değişince (yeni nesne) ofset kendiliğinden 0 olur, fazladan istek gitmez.
  const [pos, setPos] = useState<{ filter: LabFilter; offset: number }>({ filter, offset: 0 });
  const offset = pos.filter === filter ? pos.offset : 0;
  const setOffset = (o: number) => setPos({ filter, offset: o });
  const page = useLoader(
    () => api.labShadow({ ...filter, limit: SHADOW_PAGE_SIZE, offset }),
    [api, filter, offset],
    refresh,
  );
  const [confirming, setConfirming] = useState(false);
  const [base, setBase] = useState<PolicyDocument | null>(null);
  const preparing = useRef(false);
  const [busy, setBusy] = useState(false);
  const [toggleErr, setToggleErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const st = status.data;
  const items = page.data?.items ?? [];
  const total = page.data?.total;
  const hasNext = total !== undefined && offset + SHADOW_PAGE_SIZE < total;

  // Onay kutusundan hemen önce diskteki politika taze okunur: iyimser kilidin taban değeri budur.
  async function openConfirm() {
    if (preparing.current) return;
    preparing.current = true;
    setToggleErr(null);
    setDone(null);
    try {
      setBase(await api.labPolicy());
      setConfirming(true);
    } catch (e) {
      setToggleErr(writeErrText(e));
    } finally {
      preparing.current = false;
    }
  }

  async function toggle() {
    if (!st || !base) return;
    setBusy(true);
    setToggleErr(null);
    try {
      await api.labShadowToggle({
        enabled: !st.enabled,
        base_revision: base.revision,
        base_sha256: base.sha256,
      });
      setConfirming(false);
      setDone(st.enabled ? t("lab.shadow.doneOff") : t("lab.shadow.doneOn"));
      status.reload();
      policy.reload();
    } catch (e) {
      setToggleErr(writeErrText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <Panel
        title={t("lab.shadow.statusPanel")}
        actions={
          st && (
            <Button
              tone={st.enabled ? "danger" : "neutral"}
              disabled={!policy.data || busy}
              onClick={() => void openConfirm()}
            >
              {st.enabled ? t("lab.shadow.turnOff") : t("lab.shadow.turnOn")}
            </Button>
          )
        }
      >
        <ErrorNote text={status.error ?? policy.error ?? (confirming ? null : toggleErr)} />
        {done && <p role="status" className="mb-2 text-sm text-signal-green">{done}</p>}
        {!st && !status.error && <Empty>{t("lab.shadow.loading")}</Empty>}
        {st && (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
            <dt className="text-ink-3">{t("lab.shadow.status")}</dt>
            <dd className={st.enabled ? "text-ink" : "text-ink-3"}>{st.enabled ? t("lab.shadow.on") : t("lab.shadow.off")}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">{t("lab.shadow.today")}</dt>
            <dd>
              {t("lab.shadow.dailyLimit", { count: st.today_count, max: st.max_per_day })}
            </dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">{t("lab.shadow.todayCalls")}</dt>
            <dd>{st.today_llm_calls}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">{t("lab.shadow.queue")}</dt>
            <dd>{st.queue_len}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">{t("lab.shadow.running")}</dt>
            <dd>{st.running ?? t("lab.shadow.none")}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">{t("lab.shadow.lastSkip")}</dt>
            <dd>{shadowReasonLabel(st.last_skip_reason)}</dd>
          </dl>
        )}
      </Panel>

      <Panel title={t("lab.shadow.leaderboard")}>
        <ErrorNote text={page.error} />
        {(page.data?.leaderboard ?? []).length === 0 ? (
          <Empty>{t("lab.shadow.noComparisons")}</Empty>
        ) : (
          <Leaderboard rows={page.data?.leaderboard ?? []} />
        )}
      </Panel>

      <Panel
        title={t("lab.shadow.experiments")}
        actions={
          <div className="flex items-center gap-2 text-xs text-ink-2">
            <span>
              {items.length > 0 ? `${offset + 1}–${offset + items.length}` : "0"}
              {total !== undefined && ` / ${total}`}
            </span>
            <Button disabled={offset === 0 || page.loading} onClick={() => setOffset(Math.max(0, offset - SHADOW_PAGE_SIZE))}>
              {t("lab.general.prev")}
            </Button>
            <Button disabled={!hasNext || page.loading} onClick={() => setOffset(offset + SHADOW_PAGE_SIZE)}>
              {t("lab.general.next")}
            </Button>
          </div>
        }
      >
        {!page.loading && items.length === 0 && <Empty>{t("lab.general.noRecords")}</Empty>}
        {items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr>
                  <th className={th}>{t("lab.general.col.time")}</th>
                  <th className={th}>{t("lab.shadow.col.projectTask")}</th>
                  <th className={th}>{t("lab.shadow.col.type")}</th>
                  <th className={th}>{t("lab.shadow.col.candidate")}</th>
                  <th className={th}>{t("lab.shadow.col.primary")}</th>
                  <th className={th}>{t("lab.shadow.col.status")}</th>
                  <th className={th}>{t("lab.shadow.col.winner")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((e) => (
                  <tr key={e.experiment_id} className="border-t border-line">
                    <td className={td}>{fmtTime(e.created_at)}</td>
                    <td className={td}>
                      {e.project_name} <code className="text-ink-3">{e.task_id}</code>
                    </td>
                    <td className={td}>{CATEGORY_LABEL[e.task_category] ?? e.task_category}</td>
                    <td className={td}>
                      {e.candidate_provider}/{e.candidate_model}
                    </td>
                    <td className={td}>
                      {e.primary_provider}/{e.primary_model}
                    </td>
                    <td className={td}>
                      {SHADOW_STATUS_LABEL[e.status] ?? e.status}
                      {e.status_reason && (
                        <span className="text-ink-3"> · {shadowReasonLabel(e.status_reason)}</span>
                      )}
                      {e.candidate_tier_would_be && e.verify_tier && e.candidate_tier_would_be !== e.verify_tier && (
                        <span className="text-signal-amber" title={t("lab.shadow.tierDiffTitle")}>
                          {" "}
                          {t("lab.shadow.tierDiff", { from: TIER_LABEL[e.verify_tier] ?? e.verify_tier, to: TIER_LABEL[e.candidate_tier_would_be] ?? e.candidate_tier_would_be })}
                        </span>
                      )}
                    </td>
                    <td className={td}>{SHADOW_WINNER_LABEL[e.winner] ?? e.winner}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {confirming && st && (
        <ConfirmDialog
          title={st.enabled ? t("lab.shadow.confirmOffTitle") : t("lab.shadow.confirmOnTitle")}
          confirmLabel={st.enabled ? t("lab.shadow.confirmOff") : t("lab.shadow.confirmOn")}
          tone={st.enabled ? "danger" : "primary"}
          busy={busy}
          error={toggleErr}
          onConfirm={toggle}
          onCancel={() => setConfirming(false)}
        >
          <p>
            {st.enabled
              ? t("lab.shadow.offBody")
              : t("lab.shadow.onBody", { max: st.max_per_day })}
          </p>
          <p className="text-xs text-ink-3">
            {t("lab.shadow.revisionNote")}
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

function Leaderboard({ rows }: { rows: ShadowLeaderboardRow[] }) {
  const t = useT();
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr>
            <th className={th}>{t("lab.shadow.col.candidate")}</th>
            <th className={th}>{t("lab.shadow.col.primary")}</th>
            <th className={th}>{t("lab.shadow.col.type")}</th>
            <th className={`${th} text-right`}>{t("lab.shadow.col.pairs")}</th>
            <th className={th}>{t("lab.shadow.col.candFpy")}</th>
            <th className={th}>{t("lab.shadow.col.primFpy")}</th>
            <th className={`${th} text-right`}>{t("lab.shadow.col.mcnemar")}</th>
            <th className={`${th} text-right`}>{t("lab.shadow.col.tierMismatch")}</th>
            <th className={`${th} text-right`}>{t("lab.shadow.col.tokenRatio")}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const low = r.insufficient_data;
            const sig = significance(r);
            return (
              <tr key={i} className={`border-t border-line ${low ? "opacity-60" : ""}`} data-testid="leader-row">
                <td className={td}>
                  {r.candidate_provider}/{r.candidate_model}
                </td>
                <td className={td}>
                  {r.primary_provider}/{r.primary_model}
                </td>
                <td className={td}>{r.task_category ? (CATEGORY_LABEL[r.task_category] ?? r.task_category) : t("lab.stats.all")}</td>
                <td className={`${td} text-right`}>{r.n}</td>
                <td className={td}>{low ? <Insufficient n={r.n} /> : <RateCell rate={r.candidate_fpy} min={0} />}</td>
                <td className={td}>{low ? <Insufficient /> : <RateCell rate={r.primary_fpy} min={0} />}</td>
                <td
                  className={`${td} text-right ${sig === "better" ? "text-signal-green" : sig === "worse" ? "text-signal-red" : ""}`}
                  title={
                    sig === "better"
                      ? t("lab.shadow.sigBetter")
                      : sig === "worse"
                        ? t("lab.shadow.sigWorse")
                        : undefined
                  }
                  data-significance={sig ?? undefined}
                >
                  {low ? "—" : fmtP(r.mcnemar_p)}
                </td>
                <td className={`${td} text-right`}>{r.tier_mismatch}</td>
                <td className={`${td} text-right`} title={t("lab.shadow.tokenRatioTitle", { n: r.token_ratio_n })}>
                  {low ? "—" : fmtRatio(r.median_token_ratio)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
