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
import { Insufficient, RateCell, significance, td, th, writeErrText } from "./shared";

export const SHADOW_PAGE_SIZE = 25;

export function ShadowTab({ filter, refresh = 0 }: { filter: LabFilter; refresh?: number }) {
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
      setDone(st.enabled ? "Gölge deneyleri kapatıldı." : "Gölge deneyleri açıldı.");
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
        title="Gölge durumu"
        actions={
          st && (
            <Button
              tone={st.enabled ? "danger" : "neutral"}
              disabled={!policy.data || busy}
              onClick={() => void openConfirm()}
            >
              {st.enabled ? "Gölgeyi kapat" : "Gölgeyi aç"}
            </Button>
          )
        }
      >
        <ErrorNote text={status.error ?? policy.error ?? (confirming ? null : toggleErr)} />
        {done && <p role="status" className="mb-2 text-sm text-signal-green">{done}</p>}
        {!st && !status.error && <Empty>Yükleniyor…</Empty>}
        {st && (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
            <dt className="text-ink-3">Durum</dt>
            <dd className={st.enabled ? "text-ink" : "text-ink-3"}>{st.enabled ? "açık" : "kapalı"}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">Bugünkü deney</dt>
            <dd>
              {st.today_count} / {st.max_per_day} (günlük sınır)
            </dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">Bugünkü model çağrısı</dt>
            <dd>{st.today_llm_calls}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">Sırada bekleyen</dt>
            <dd>{st.queue_len}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">Şu an çalışan</dt>
            <dd>{st.running ?? "yok"}</dd>
            <dd className="hidden sm:block" />
            <dt className="text-ink-3">Son atlama nedeni</dt>
            <dd>{shadowReasonLabel(st.last_skip_reason)}</dd>
          </dl>
        )}
      </Panel>

      <Panel title="Liderlik tablosu (aday ve birincil model)">
        <ErrorNote text={page.error} />
        {(page.data?.leaderboard ?? []).length === 0 ? (
          <Empty>Henüz karşılaştırma yok.</Empty>
        ) : (
          <Leaderboard rows={page.data?.leaderboard ?? []} />
        )}
      </Panel>

      <Panel
        title="Gölge deneyleri"
        actions={
          <div className="flex items-center gap-2 text-xs text-ink-2">
            <span>
              {items.length > 0 ? `${offset + 1}–${offset + items.length}` : "0"}
              {total !== undefined && ` / ${total}`}
            </span>
            <Button disabled={offset === 0 || page.loading} onClick={() => setOffset(Math.max(0, offset - SHADOW_PAGE_SIZE))}>
              Önceki
            </Button>
            <Button disabled={!hasNext || page.loading} onClick={() => setOffset(offset + SHADOW_PAGE_SIZE)}>
              Sonraki
            </Button>
          </div>
        }
      >
        {!page.loading && items.length === 0 && <Empty>Kayıt yok.</Empty>}
        {items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr>
                  <th className={th}>Zaman</th>
                  <th className={th}>Proje / görev</th>
                  <th className={th}>Tür</th>
                  <th className={th}>Aday</th>
                  <th className={th}>Birincil</th>
                  <th className={th}>Durum</th>
                  <th className={th}>Kazanan</th>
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
                        <span className="text-signal-amber" title="Aday kendi değişikliğiyle başka bir denetim kademesi seçerdi">
                          {" "}
                          · kademe farkı ({TIER_LABEL[e.verify_tier] ?? e.verify_tier} → {TIER_LABEL[e.candidate_tier_would_be] ?? e.candidate_tier_would_be})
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
          title={st.enabled ? "Gölge deneyleri kapatılsın mı?" : "Gölge deneyleri açılsın mı?"}
          confirmLabel={st.enabled ? "Kapat" : "Aç"}
          tone={st.enabled ? "danger" : "primary"}
          busy={busy}
          error={toggleErr}
          onConfirm={toggle}
          onCancel={() => setConfirming(false)}
        >
          <p>
            {st.enabled
              ? "Yeni koşular için gölge deneyleri durdurulur. Sürmekte olan deney bitirilir."
              : `Boştaki kapasitede, günde en fazla ${st.max_per_day} deney çalıştırılır. Bu deneyler kota ve token harcar; asıl işi hiçbir zaman engellemez.`}
          </p>
          <p className="text-xs text-ink-3">
            Politika dosyasında yeni bir revizyon oluşur; Danışman sekmesinden geri alınabilir.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

function Leaderboard({ rows }: { rows: ShadowLeaderboardRow[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr>
            <th className={th}>Aday</th>
            <th className={th}>Birincil</th>
            <th className={th}>Tür</th>
            <th className={`${th} text-right`}>Çift</th>
            <th className={th}>Aday ilk geçiş</th>
            <th className={th}>Birincil ilk geçiş</th>
            <th className={`${th} text-right`}>McNemar p</th>
            <th className={`${th} text-right`}>Kademe uyuşmazlığı</th>
            <th className={`${th} text-right`}>Token oranı</th>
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
                <td className={td}>{r.task_category ? (CATEGORY_LABEL[r.task_category] ?? r.task_category) : "tümü"}</td>
                <td className={`${td} text-right`}>{r.n}</td>
                <td className={td}>{low ? <Insufficient n={r.n} /> : <RateCell rate={r.candidate_fpy} min={0} />}</td>
                <td className={td}>{low ? <Insufficient /> : <RateCell rate={r.primary_fpy} min={0} />}</td>
                <td
                  className={`${td} text-right ${sig === "better" ? "text-signal-green" : sig === "worse" ? "text-signal-red" : ""}`}
                  title={
                    sig === "better"
                      ? "Aday istatistiksel olarak anlamlı biçimde daha iyi"
                      : sig === "worse"
                        ? "Aday istatistiksel olarak anlamlı biçimde daha kötü"
                        : undefined
                  }
                  data-significance={sig ?? undefined}
                >
                  {low ? "—" : fmtP(r.mcnemar_p)}
                </td>
                <td className={`${td} text-right`}>{r.tier_mismatch}</td>
                <td className={`${td} text-right`} title={`${r.token_ratio_n} çiftte ölçüldü`}>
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
