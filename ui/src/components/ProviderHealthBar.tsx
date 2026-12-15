// Üst çubukta sağlayıcı devre durumu (ADR-006 D9, K8). Durum kararları daemon'dadır; burada yalnız
// gösterim + elle sıfırlama isteği vardır.
//
// Güncelleme: (a) sekme görünürken HEALTH_POLL_MS'de bir `GET /api/providers/health`; (b) seçili
// koşunun olay akışında devre olayı görülünce anında yeniden çekme — `quota.circuit_opened`
// (OSEvent türü) ya da yükünde `type: "pool.circuit_*"` taşıyan `task.progress` (havuz köprüsü,
// core/agents.py `_pool_bridge`); (c) geri sayım bitince yeniden çekme (GET tembel `tick` ile
// süresi dolan devreyi `half_open` yapar).
//
// Geri sayım sunucu saatine göredir: `server_time` ile istemci saati arasındaki fark yanıt anında
// ölçülür ve `cooldown_until` istemci saatine çevrilir; istemci saati kaymış olsa da süre doğru
// akar. `cooldown_until` yoksa `cooldown_remaining_sec` yanıt anından itibaren sayılır.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OSEvent, ProviderHealthView } from "../api/types";
import { errText, useApi, usePageVisible } from "../hooks";
import { t, useT } from "../i18n";
import { circuitReason, fmtCountdown, PROVIDER_HEALTH_LABEL as L } from "../lib/labels";

export const HEALTH_POLL_MS = 30_000;
/** Olay patlamalarını tek isteğe toplar. */
export const EVENT_REFRESH_DEBOUNCE_MS = 250;
/** Geri sayım bittikten bu kadar sonra yeniden çekilir (ağ gecikmesi kaynaklı fark payı). */
export const EXPIRY_GRACE_MS = 1_000;
/** Süre-dolumu yeniden çekmeleri arasında en az bu kadar beklenir (hatalı sunucuya karşı döngü freni). */
export const EXPIRY_REFETCH_MIN_GAP_MS = 5_000;

/** Bu olay sağlayıcı devre durumunu değiştirdi mi (anında yenileme tetikleyicisi). */
export function isCircuitEvent(ev: OSEvent): boolean {
  if (ev.event_type === "quota.circuit_opened") return true;
  if (ev.event_type !== "task.progress") return false;
  const t = ev.payload?.type;
  return typeof t === "string" && t.startsWith("pool.circuit_");
}

interface Row {
  view: ProviderHealthView;
  /** Devrenin kapanacağı an (istemci saatiyle, ms); yoksa null. */
  deadline: number | null;
  /**
   * Bu açılışın kararlı kimliği (süre-dolumu yeniden çekmesi bir kez yapılsın diye). Sunucu
   * değerlerinden türetilir; istemci saat farkı (skew) her yanıtta oynadığından `deadline` kullanılmaz.
   */
  key: string;
}

function toRows(providers: ProviderHealthView[], serverTime: string, receivedAt: number): Row[] {
  const server = Date.parse(serverTime);
  const skew = Number.isNaN(server) ? 0 : server - receivedAt; // sunucu − istemci
  return providers.map((view) => {
    let deadline: number | null = null;
    if (view.state === "open" && !view.permanent) {
      const until = view.cooldown_until ? Date.parse(view.cooldown_until) : Number.NaN;
      if (!Number.isNaN(until)) deadline = until - skew;
      else if (view.cooldown_remaining_sec != null) deadline = receivedAt + view.cooldown_remaining_sec * 1000;
    }
    const key = `${view.provider}|${view.cooldown_until ?? `upd:${view.updated_at ?? ""}`}`;
    return { view, deadline, key };
  });
}

interface ResetError {
  text: string;
  /** Bu sıra numarasından SONRA başlayan başarılı yükleme hatayı temizler. */
  keepThroughSeq: number;
}

export function ProviderHealthBar({
  events = [],
  runId,
}: {
  events?: readonly OSEvent[];
  /** Olayların ait olduğu koşu; değişince olay referansı sıfırlanır (yeni koşunun geçmişi tetiklemez). */
  runId?: string | null;
}) {
  const api = useApi();
  useT(); // dil değişince yeniden çiz
  const visible = usePageVisible();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [resetErrs, setResetErrs] = useState<Record<string, ResetError>>({});
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());
  const busyRef = useRef(new Set<string>()); // çift tıklamaya karşı eşzamanlı koruma
  const [now, setNow] = useState(() => Date.now());
  const seq = useRef(0);

  const load = useCallback(() => {
    const my = ++seq.current;
    api
      .providersHealth()
      .then((d) => {
        if (my !== seq.current) return; // daha yeni bir istek var: bayat yanıt
        const at = Date.now();
        const list = Array.isArray(d?.providers) ? d.providers : [];
        setRows(toRows(list, d?.server_time ?? "", at));
        setNow(at);
        setLoadErr(null);
        // Sıfırlama hatası: sağlayıcı kapandıysa/listede yoksa ya da hatadan sonraki ilk yükleme
        // değilse temizlenir (hatanın hemen ardındaki yenileme onu silmesin).
        setResetErrs((prev) => {
          let changed = false;
          const next: Record<string, ResetError> = {};
          for (const [provider, err] of Object.entries(prev)) {
            const v = list.find((p) => p.provider === provider);
            if (!v || v.state === "closed" || my > err.keepThroughSeq) changed = true;
            else next[provider] = err;
          }
          return changed ? next : prev;
        });
      })
      .catch((e: unknown) => {
        if (my === seq.current) setLoadErr(errText(e));
      });
  }, [api]);

  // Unmount sonrası gelen yanıtlar yazılmasın.
  useEffect(
    () => () => {
      seq.current += 1;
    },
    [],
  );

  // (a) Yoklama: görünürken hemen + her HEALTH_POLL_MS; gizliyken durur.
  useEffect(() => {
    if (!visible) return;
    load();
    const iv = setInterval(load, HEALTH_POLL_MS);
    return () => clearInterval(iv);
  }, [visible, load]);

  // (b) Olayla anında yenileme. useRunView bağlanınca geçmişi (`after_seq=0`) boş listeden SONRA
  // bir parti olarak doldurur: koşu başına ilk boş olmayan parti referanstır (tetiklemez; açılış
  // yüklemesi kapsar), yalnız ondan sonra gelen yeni seq_id'ler tetikler. Koşu değişince referans
  // sıfırlanır; eski koşunun (aynı çizimde hâlâ duran) olayları run_id ile elenir.
  const lastSeq = useRef<number | null>(null);
  const seqRun = useRef<string | null | undefined>(runId);
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (seqRun.current !== runId) {
      seqRun.current = runId;
      lastSeq.current = null;
    }
    const mine = typeof runId === "string" ? events.filter((e) => e.run_id === runId) : events;
    const seen = lastSeq.current;
    if (seen === null) {
      if (mine.length > 0) lastSeq.current = mine.reduce((m, e) => (e.seq_id > m ? e.seq_id : m), -1);
      return;
    }
    let hit = false;
    let top = seen;
    for (const e of mine) {
      if (e.seq_id <= seen) continue;
      if (e.seq_id > top) top = e.seq_id;
      if (isCircuitEvent(e)) hit = true;
    }
    lastSeq.current = top;
    if (!hit) return;
    if (debounce.current) clearTimeout(debounce.current);
    debounce.current = setTimeout(() => {
      debounce.current = null;
      load();
    }, EVENT_REFRESH_DEBOUNCE_MS);
  }, [events, runId, load]);
  useEffect(
    () => () => {
      if (debounce.current) clearTimeout(debounce.current);
    },
    [],
  );

  // (c) Saniyelik geri sayım + süre dolunca yeniden çekme (her açılış anahtarı için bir kez, aralarında
  // en az EXPIRY_REFETCH_MIN_GAP_MS). Gizli sekmede ikisi de durur; görünür olunca (a) hemen yükler.
  const timed = useMemo(() => (rows ?? []).filter((r) => r.deadline !== null), [rows]);
  const fired = useRef(new Set<string>());
  const lastExpiryFetch = useRef(Number.NEGATIVE_INFINITY);
  useEffect(() => {
    // Listede artık olmayan açılış anahtarlarını buda.
    const live = new Set((rows ?? []).map((r) => r.key));
    for (const k of fired.current) if (!live.has(k)) fired.current.delete(k);
  }, [rows]);
  useEffect(() => {
    if (!visible || timed.length === 0) return;
    const iv = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(iv);
  }, [timed, visible]);
  useEffect(() => {
    if (!visible) return;
    const due = timed.filter(
      (r) => r.deadline !== null && now >= r.deadline + EXPIRY_GRACE_MS && !fired.current.has(r.key),
    );
    if (due.length === 0) return;
    if (now - lastExpiryFetch.current < EXPIRY_REFETCH_MIN_GAP_MS) return; // sonraki saniyede yeniden bakılır
    due.forEach((r) => fired.current.add(r.key));
    lastExpiryFetch.current = now;
    load();
  }, [now, timed, visible, load]);

  const reset = async (provider: string) => {
    if (busyRef.current.has(provider)) return;
    if (!confirm(t("build.providerHealth.resetConfirm", { provider }))) return;
    busyRef.current.add(provider);
    setBusy(new Set(busyRef.current));
    setResetErrs((prev) => {
      if (!(provider in prev)) return prev;
      const { [provider]: _drop, ...rest } = prev;
      return rest;
    });
    try {
      await api.resetProvider(provider);
    } catch (e) {
      // finally'deki yükleme seq.current + 1 alır: o yükleme hatayı silmez, sonrakiler siler.
      // (Değer burada hesaplanır; setState güncelleyicisi tembel çalışır, o an seq çoktan artmış olur.)
      const err: ResetError = { text: `${provider}: ${errText(e)}`, keepThroughSeq: seq.current + 1 };
      setResetErrs((prev) => ({ ...prev, [provider]: err }));
    } finally {
      busyRef.current.delete(provider);
      setBusy(new Set(busyRef.current));
      load();
    }
  };

  if (rows === null && !loadErr) return null;

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs" data-testid="provider-health">
      <ul aria-label={L.title} className="flex flex-wrap items-center gap-1.5">
        {(rows ?? []).map((r) => (
          <ProviderBadge
            key={r.view.provider}
            row={r}
            now={now}
            busy={busy.has(r.view.provider)}
            onReset={() => void reset(r.view.provider)}
          />
        ))}
      </ul>
      {loadErr && (
        <p role="alert" className="text-rose-400">
          {L.loadError}: {loadErr}
        </p>
      )}
      {Object.entries(resetErrs).map(([provider, err]) => (
        <p key={provider} role="alert" className="text-rose-400">
          {err.text}
        </p>
      ))}
    </div>
  );
}

interface Look {
  icon: string;
  text: string;
  tone: string;
  canReset: boolean;
  timer?: string;
}

function look(r: Row, now: number): Look {
  const v = r.view;
  if (v.state === "half_open") {
    return { icon: "◐", text: L.halfOpen, tone: "border-sky-700 text-sky-300", canReset: true };
  }
  if (v.state === "open") {
    if (v.permanent) {
      return { icon: "⛔", text: L.permanent, tone: "border-rose-700 text-rose-300", canReset: true };
    }
    const reason = circuitReason(v.reason, v.quota_scope);
    const tone =
      v.reason === "quota_limit" ? "border-amber-700 text-amber-300" : "border-rose-700 text-rose-300";
    if (r.deadline === null) return { icon: "⏸", text: `${L.open} · ${reason}`, tone, canReset: true };
    const timer = fmtCountdown((r.deadline - now) / 1000);
    return { icon: "⏳", text: reason, tone, canReset: true, timer };
  }
  return { icon: "✓", text: L.healthy, tone: "border-emerald-800 text-emerald-300", canReset: false };
}

function ProviderBadge({
  row,
  now,
  busy,
  onReset,
}: {
  row: Row;
  now: number;
  busy: boolean;
  onReset: () => void;
}) {
  const v = row.view;
  const lk = look(row, now);
  const notInstalled = v.binary_found === false;
  const healthy = v.state === "closed";
  const parts = [lk.text];
  if (lk.timer) parts.push(t("build.providerHealth.remaining", { time: lk.timer }));
  if (notInstalled) parts.push(L.notInstalled);
  const label = `${v.provider}: ${parts.join(", ")}`;
  const tone = healthy && notInstalled ? "border-zinc-700 text-zinc-400" : lk.tone;

  // Durum metni li'nin İÇİNDE sr-only olarak verilir (li üzerindeki aria-label bazı okuyucularda
  // okunmuyor); görünür parçalar aynı bilgiyi tekrarladığı için erişilebilirlik ağacından gizlenir.
  return (
    <li
      title={v.last_error ? `${label} — ${v.last_error}` : label}
      data-provider={v.provider}
      className={`flex items-center gap-1 rounded border px-1.5 py-0.5 ${tone}`}
    >
      <span className="sr-only">{label}</span>
      <span aria-hidden="true">{healthy && notInstalled ? "∅" : lk.icon}</span>
      <span aria-hidden="true" className="font-medium">
        {v.provider}
      </span>
      {/* Sağlıklı sağlayıcıda durum metni yalnız sr-only etikette (çubuk sade kalır). */}
      {!healthy && <span aria-hidden="true">{lk.text}</span>}
      {lk.timer && (
        <span aria-hidden="true" data-testid="countdown" className="tabular-nums">
          {lk.timer}
        </span>
      )}
      {notInstalled && (
        <span aria-hidden="true" className="text-zinc-400">
          {L.notInstalled}
        </span>
      )}
      {lk.canReset && (
        <button
          type="button"
          disabled={busy}
          onClick={onReset}
          aria-label={t("build.providerHealth.resetAria", { provider: v.provider })}
          className="ml-1 rounded bg-zinc-700 px-1.5 text-zinc-100 hover:bg-zinc-600 disabled:opacity-40"
        >
          {busy ? L.resetting : L.reset}
        </button>
      )}
    </li>
  );
}
