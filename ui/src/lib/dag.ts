// Görev bağımlılıkları ve kapı olayları için küçük saf yardımcılar (gösterim içindir; zamanlama
// kararı daemon'dadır, ADR-005 D7/D8). I/O, saat, rastgelelik yok.
import { t } from "../i18n";
import type { DependencyEdge, OSEvent, RunSnapshot } from "../api/types";

function isStringArray(v: unknown): v is string[] {
  return Array.isArray(v) && v.every((x) => typeof x === "string");
}

function toEdges(v: unknown): DependencyEdge[] {
  if (!Array.isArray(v)) return [];
  const out: DependencyEdge[] = [];
  for (const e of v) {
    if (!e || typeof e !== "object") continue;
    const r = e as Record<string, unknown>;
    if (typeof r.from_task !== "string" || typeof r.to_task !== "string") continue;
    out.push({ from_task: r.from_task, to_task: r.to_task, patterns: isStringArray(r.patterns) ? r.patterns : [] });
  }
  return out;
}

/** Otomatik kenarlar: önce `RunSnapshot.auto_edges`; boşsa son `plan.proposed` yükündeki
 *  `auto_edges` (snapshot alanı henüz dolmamış eski/ara durumlar için). */
export function autoEdgesOf(snap: RunSnapshot | null, events: readonly OSEvent[]): DependencyEdge[] {
  const fromSnap = toEdges(snap?.auto_edges);
  if (fromSnap.length > 0) return fromSnap;
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev?.event_type === "plan.proposed") return toEdges(ev.payload.auto_edges);
  }
  return [];
}

export interface TaskDeps {
  /** Planlayıcının yazdığı (asıl) bağımlılıklar. */
  explicit: string[];
  /** Çekirdeğin eklediği otomatik sıralama kenarları (bu görev `to_task`). */
  auto: DependencyEdge[];
}

/** Görev başına asıl ve otomatik bağımlılıklar. Çekirdek otomatik kenarı `depends_on`'a da
 *  yazmış olabilir: otomatik kenarın kaynağı asıl listeden düşülür, böylece iki kez görünmez. */
export function taskDeps(
  tasks: readonly { task_id: string; depends_on?: readonly string[] }[],
  autoEdges: readonly DependencyEdge[],
): Map<string, TaskDeps> {
  const out = new Map<string, TaskDeps>();
  for (const t of tasks) {
    const auto = autoEdges.filter((e) => e.to_task === t.task_id);
    const autoFrom = new Set(auto.map((e) => e.from_task));
    out.set(t.task_id, { explicit: (t.depends_on ?? []).filter((d) => !autoFrom.has(d)), auto });
  }
  return out;
}

/** `task_id`'nin doğrudan ve dolaylı alt görevleri (asıl + otomatik kenarlar), `order` sırasında. */
export function downstreamOf(taskId: string, deps: ReadonlyMap<string, TaskDeps>, order: readonly string[]): string[] {
  const children = new Map<string, string[]>();
  for (const [id, d] of deps) {
    for (const parent of [...d.explicit, ...d.auto.map((e) => e.from_task)]) {
      const list = children.get(parent) ?? [];
      list.push(id);
      children.set(parent, list);
    }
  }
  const seen = new Set<string>();
  const stack = [...(children.get(taskId) ?? [])];
  while (stack.length > 0) {
    const id = stack.pop() as string;
    if (id === taskId || seen.has(id)) continue;
    seen.add(id);
    stack.push(...(children.get(id) ?? []));
  }
  return order.filter((id) => seen.has(id));
}

/** "W2 → W3 (ortak dosya: src/**)" */
export function describeAutoEdge(e: DependencyEdge): string {
  const pats = e.patterns.length > 0 ? t("build.autoEdge.shared", { patterns: e.patterns.join(", ") }) : "";
  return `${e.from_task} → ${e.to_task}${pats}`;
}

/** Koşu sonundaki son kapı: `scope: "staging"` ve `task_id` yok; eski koşularda `"integration"`. */
export function isFinalGate(ev: OSEvent): boolean {
  if (ev.event_type !== "gate.completed") return false;
  const scope = ev.payload.scope;
  return scope === "integration" || (scope === "staging" && !ev.task_id);
}

/** Görevin uygulanması sonrası staging'de koşan kapı (`scope: "staging"` + `task_id`). */
export function isTaskStagingGate(ev: OSEvent): boolean {
  return ev.event_type === "gate.completed" && ev.payload.scope === "staging" && !!ev.task_id;
}

/** Koşu ESCALATED ve son kapı (en son `isFinalGate` olayı) kırmızı mı? (ADR-005 D6: bu durumda
 *  yalnız ABORT kabul edilir ve ABORT staging içeriğini de siler.) */
export function finalGateRed(snap: RunSnapshot | null, events: readonly OSEvent[]): boolean {
  if (snap?.state !== "ESCALATED") return false;
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev && isFinalGate(ev)) return ev.payload.passed === false;
  }
  return false;
}

/** Kabuk kaçışı gerektirmeyen, dal adına güvenle girebilen koşu kimliği biçimi. */
const SAFE_RUN_ID = /^[a-z0-9][a-z0-9_-]{0,63}$/;

/** ABORT'tan önce staging içeriğini korumak için elle kurtarma komutu (`aios/` dışı dal).
 *  runId güvenli biçimde değilse (kaçışsız kabuğa konamaz) `null` döner; komut gösterilmez. */
export function stagingRecoveryCommand(runId: string): string | null {
  if (!SAFE_RUN_ID.test(runId)) return null;
  return `git branch ${t("build.recovery.branch")}/${runId} aios/${runId}/_staging`;
}
