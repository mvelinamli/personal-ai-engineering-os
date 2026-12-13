// Olay -> bildirim eşlemesi (saf). Metne token/yol konmaz; yalnız kısa Türkçe başlık ve
// payload'daki güvenli alanlar (plan özeti/neden) kullanılır.
import type { OSEvent } from "../api/types";
import { ESCALATION_LABEL } from "../lib/labels";

export const NOTIFY_TYPES = [
  "plan.proposed",
  "run.ready_to_merge",
  "run.escalation_needed",
  "run.completed",
  "run.interrupted",
  "run.state_changed",
] as const;

export interface NotificationSpec {
  title: string;
  body: string;
}

function str(p: Record<string, unknown>, k: string): string {
  const v = p[k];
  return typeof v === "string" ? v.trim() : "";
}

/** Mutlak yol ya da token benzeri metni gövdeye almamak için kısa ve güvenli metin. */
function safe(s: string): string {
  if (!s || s.includes("/") || s.includes("\\")) return "";
  return s.length > 80 ? `${s.slice(0, 77)}...` : s;
}

/**
 * Daemon olay payload'larında proje adı ya da görev başlığı YOKTUR (core/orchestrator.py,
 * core/reconciler.py): `run.completed` {head}, `run.ready_to_merge` {head, applied_tasks,
 * minor_findings}, `run.interrupted` {previous_state}, `run.escalation_needed` {reason, detail},
 * `run.state_changed` {from, to, reason?}. Okunur tek metin `plan.proposed` {plan: PlanProposal}
 * içindeki `plan.summary`'dir. Bu yüzden konu = kısa koşu kimliği (+ varsa plan özeti).
 */
function subject(ev: OSEvent): string {
  const run = `Koşu ${ev.run_id.slice(0, 8)}`;
  const plan = ev.payload.plan;
  const summary =
    plan && typeof plan === "object" && !Array.isArray(plan) ? safe(str(plan as Record<string, unknown>, "summary")) : "";
  return summary ? `${run} · ${summary}` : run;
}

/** Bildirim gerektirmeyen olayda null. */
export function mapEvent(ev: OSEvent): NotificationSpec | null {
  switch (ev.event_type) {
    case "plan.proposed":
      return { title: "Plan onayınızı bekliyor", body: subject(ev) };
    case "run.ready_to_merge":
      return { title: "Birleştirme onayı bekleniyor", body: subject(ev) };
    case "run.escalation_needed": {
      const reason = str(ev.payload, "reason");
      const label = ESCALATION_LABEL[reason as keyof typeof ESCALATION_LABEL];
      return { title: "Koşu yardım istiyor", body: label ? `${subject(ev)} — ${label}` : subject(ev) };
    }
    case "run.completed":
      return { title: "Koşu tamamlandı", body: subject(ev) };
    case "run.interrupted":
      return { title: "Koşu yarıda kaldı", body: subject(ev) };
    case "run.state_changed":
      return ev.payload.to === "ABORTED" ? { title: "Koşu iptal edildi", body: subject(ev) } : null;
    default:
      return null;
  }
}

/** Catch-up geçmişinden en fazla bu kadar bildirim (özet dahil). */
export const BACKLOG_MAX = 5;

/**
 * Token değişiminden sonra yakalanan geçmiş olaylar (ör. açılış reconcile'ının yazdığı
 * `run.interrupted`): aynı (run_id, event_type) için tek bildirim; BACKLOG_MAX'ı aşarsa ilk
 * BACKLOG_MAX-1 bildirim + kalanlar için tek özet ("N koşu güncellendi").
 */
export function backlogSpecs(evs: readonly OSEvent[]): NotificationSpec[] {
  const seen = new Set<string>();
  const items: { run: string; spec: NotificationSpec }[] = [];
  for (const ev of evs) {
    const spec = mapEvent(ev);
    if (!spec) continue;
    const key = `${ev.run_id}\u0000${ev.event_type}`;
    if (seen.has(key)) continue;
    seen.add(key);
    items.push({ run: ev.run_id, spec });
  }
  if (items.length <= BACKLOG_MAX) return items.map((i) => i.spec);
  const head = items.slice(0, BACKLOG_MAX - 1);
  const runs = new Set(items.slice(BACKLOG_MAX - 1).map((i) => i.run));
  return [
    ...head.map((i) => i.spec),
    { title: "Koşular güncellendi", body: `${runs.size} koşu güncellendi` },
  ];
}
