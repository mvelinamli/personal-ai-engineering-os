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
import { circuitReason, fmtCountdown, PROVIDER_HEALTH_LABEL as L } from "../lib/labels";

export const HEALTH_POLL_MS = 30_000;
/** Olay patlamalarını tek isteğe toplar. */
export const EVENT_REFRESH_DEBOUNCE_MS = 250;
/** Geri sayım bittikten bu kadar sonra yeniden çekilir (ağ gecikmesi kaynaklı fark payı). */
export const EXPIRY_GRACE_MS = 1_000;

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
    return { view, deadline };
  });
}

function maxSeq(events: readonly OSEvent[]): number {
  let m = -1;
  for (const e of events) if (e.seq_id > m) m = e.seq_id;
  return m;
}

export function ProviderHealthBar({ events = [] }: { events?: readonly OSEvent[] }) {
  const api = useApi();
  const visible = usePageVisible();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [resetErr, setResetErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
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

  // (b) Olayla anında yenileme. seq_id küreseldir ve artar: yalnız daha önce görülmemiş olaylara
  // bakılır (ilk bağlamadaki geçmiş, açılış yüklemesiyle zaten kapsanır).
  const lastSeq = useRef<number | null>(null);
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    const seen = lastSeq.current;
    if (seen === null) {
      lastSeq.current = maxSeq(events);
      return;
    }
    let hit = false;
    let top = seen;
    for (const e of events) {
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
  }, [events, load]);
  useEffect(
    () => () => {
      if (debounce.current) clearTimeout(debounce.current);
    },
    [],
  );

  // (c) Saniyelik geri sayım + süre dolunca yeniden çekme (her bitiş anı için bir kez).
  const deadlines = useMemo(
    () => (rows ?? []).flatMap((r) => (r.deadline === null ? [] : [r.deadline])),
    [rows],
  );
  const fired = useRef(new Set<number>());
  useEffect(() => {
    if (deadlines.length === 0) return;
    const iv = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(iv);
  }, [deadlines]);
  useEffect(() => {
    const due = deadlines.filter((d) => now >= d + EXPIRY_GRACE_MS && !fired.current.has(d));
    if (due.length === 0) return;
    due.forEach((d) => fired.current.add(d));
    load();
  }, [now, deadlines, load]);

  const reset = async (provider: string) => {
    if (!confirm(`${provider} sağlayıcısının devresi sıfırlansın mı? (Sorun giderilmediyse yeniden açılabilir.)`)) return;
    setBusy(provider);
    setResetErr(null);
    try {
      await api.resetProvider(provider);
    } catch (e) {
      setResetErr(`${provider}: ${errText(e)}`);
    } finally {
      setBusy(null);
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
            busy={busy === r.view.provider}
            onReset={() => void reset(r.view.provider)}
          />
        ))}
      </ul>
      {loadErr && (
        <p role="alert" className="text-rose-400">
          {L.loadError}: {loadErr}
        </p>
      )}
      {resetErr && (
        <p role="alert" className="text-rose-400">
          {resetErr}
        </p>
      )}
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
  if (lk.timer) parts.push(`${lk.timer} kaldı`);
  if (notInstalled) parts.push(L.notInstalled);
  const label = `${v.provider}: ${parts.join(", ")}`;
  const tone = healthy && notInstalled ? "border-zinc-700 text-zinc-400" : lk.tone;

  return (
    <li
      aria-label={label}
      title={v.last_error ? `${label} — ${v.last_error}` : label}
      data-provider={v.provider}
      className={`flex items-center gap-1 rounded border px-1.5 py-0.5 ${tone}`}
    >
      <span aria-hidden="true">{healthy && notInstalled ? "∅" : lk.icon}</span>
      <span className="font-medium">{v.provider}</span>
      {/* Sağlıklı ve kurulu sağlayıcıda metin yalnız erişilebilirlik ağacında (çubuk sade kalır). */}
      {healthy && !notInstalled ? (
        <span className="sr-only">{lk.text}</span>
      ) : (
        !healthy && <span>{lk.text}</span>
      )}
      {lk.timer && (
        <span role="timer" className="tabular-nums">
          {lk.timer}
        </span>
      )}
      {notInstalled && <span className="text-zinc-400">{L.notInstalled}</span>}
      {lk.canReset && (
        <button
          type="button"
          disabled={busy}
          onClick={onReset}
          aria-label={`${v.provider} devresini sıfırla`}
          className="ml-1 rounded bg-zinc-700 px-1.5 text-zinc-100 hover:bg-zinc-600 disabled:opacity-40"
        >
          {busy ? L.resetting : L.reset}
        </button>
      )}
    </li>
  );
}
