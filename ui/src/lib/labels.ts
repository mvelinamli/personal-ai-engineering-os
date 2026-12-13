// Türkçe görüntü etiketleri ve küçük biçimlendiriciler (iş mantığı yok).
import type { EscalationReason, OSEvent, RunState, Severity, TaskState } from "../api/types";
import { isFinalGate } from "./dag";

export const RUN_STATE_LABEL: Record<RunState, string> = {
  INTAKE: "Alındı",
  TRIAGING: "Sınıflandırılıyor",
  FAST_PATH: "Hızlı yol",
  PLANNING: "Planlanıyor",
  AWAITING_PLAN_APPROVAL: "Plan onayı bekliyor",
  EXECUTING_TASKS: "Görevler yürütülüyor",
  INTEGRATING: "Entegre ediliyor",
  AWAITING_MERGE_APPROVAL: "Merge onayı bekliyor",
  COMPLETED: "Tamamlandı",
  ESCALATED: "Karar bekliyor",
  ABORTED: "İptal edildi",
  INTERRUPTED: "Yarıda kaldı",
};

export const TASK_STATE_LABEL: Record<TaskState, string> = {
  PENDING: "Bekliyor",
  WORKTREE_READY: "Worktree hazır",
  WORKING: "Çalışıyor",
  PRECHECK: "Ön kontrol",
  AUTOFIX: "Otomatik düzeltme",
  GATE_CHECKING: "Kapı kontrolü",
  COMPRESSING_ERR: "Hata özetleniyor",
  VERIFYING: "Denetleniyor",
  RETRY_CHECK: "Yeniden deneme kontrolü",
  STAGING: "Staging'e uygulanıyor",
  APPROVED: "Onaylandı",
  ESCALATED: "Karar bekliyor",
  SKIPPED: "Atlandı",
  INTERRUPTED: "Yarıda kaldı",
  BLOCKED_UPSTREAM: "Üst görev bekleniyor",
};

export const ESCALATION_LABEL: Record<EscalationReason, string> = {
  blocked: "İşçi engellendi",
  no_progress: "İlerleme yok",
  infra: "Altyapı hatası",
  repeated_fingerprint: "Aynı hata tekrarlandı",
  max_attempts: "Deneme hakkı bitti",
  base_moved: "Ana dal ilerledi",
  worktree_dirty: "Çalışma ağacı kirli",
  integration_conflict: "Entegrasyon çakışması",
  integration_gate_failed: "Entegrasyon kapısı kırmızı",
  plan_invalid: "Plan geçersiz",
  no_approved_tasks: "Onaylı görev yok",
};

/** Daemon ApiError.code → anlamlı Türkçe mesaj (yoksa daemon'un mesajı gösterilir). */
export const ERROR_CODE_LABEL: Record<string, string> = {
  run_not_resumable: "Bu koşu artık sürdürülemiyor; yalnızca iptal edilebilir.",
};

/** INTERRUPTED koşu için açıklama (yalnız iptal mümkün). */
export const INTERRUPTED_HINT =
  "Daemon yeniden başladı; bu koşu sürdürülemez, iptal edip temizleyebilirsiniz.";

export const SEVERITY_ORDER: Severity[] = ["blocker", "major", "minor", "nit"];

export const SEVERITY_CLASS: Record<Severity, string> = {
  blocker: "bg-rose-600 text-white",
  major: "bg-orange-500 text-black",
  minor: "bg-yellow-400 text-black",
  nit: "bg-zinc-600 text-white",
};

export function stateTone(s: RunState | TaskState): string {
  switch (s) {
    case "COMPLETED":
    case "APPROVED":
      return "text-emerald-400";
    case "ESCALATED":
    case "AWAITING_PLAN_APPROVAL":
    case "AWAITING_MERGE_APPROVAL":
      return "text-amber-400";
    case "BLOCKED_UPSTREAM":
      return "text-orange-400";
    case "ABORTED":
    case "INTERRUPTED":
    case "SKIPPED":
      return "text-zinc-500";
    default:
      return "text-sky-400";
  }
}

export function fmtTime(iso: string | undefined | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("tr-TR");
}

export function fmtMs(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} sn`;
}

const COMPLEXITY_LABEL: Record<string, string> = {
  trivial: "önemsiz",
  simple: "basit",
  moderate: "orta",
  complex: "karmaşık",
};

/** Triage ajanının ham JSON özetini (sürücü 200 karakterde kırpabilir, ```json çiti olabilir)
 *  okunur satıra çevirir. Kategori bulunamazsa null (ham özet gösterilir). */
export function describeTriage(summary: string): string | null {
  const str = (k: string) => new RegExp(`"${k}"\\s*:\\s*"([^"]*)"`).exec(summary)?.[1];
  const category = str("category");
  if (!category) return null;
  const complexity = str("complexity");
  const fast = /"fast_path_eligible"\s*:\s*(true|false)/.exec(summary)?.[1];
  const parts = [`kategori ${category}`];
  if (complexity) parts.push(`karmaşıklık ${COMPLEXITY_LABEL[complexity] ?? complexity}`);
  if (fast) parts.push(`hızlı yol ${fast === "true" ? "evet" : "hayır"}`);
  return `Triage: ${parts.join(" · ")}`;
}

/** Metindeki mutlak worktree yollarını (`<kök>/src/a.py`) köke göreli yazar (`src/a.py`).
 *  En uzun kök önce denenir; kökün kendisi (sonunda `/` yoksa) olduğu gibi kalır. */
export function shortenPaths(text: string, roots: readonly string[]): string {
  let out = text;
  const sorted = [...new Set(roots.map((r) => r.replace(/\/+$/, "")).filter(Boolean))].sort(
    (a, b) => b.length - a.length,
  );
  for (const root of sorted) out = out.split(`${root}/`).join("");
  return out;
}

/** Zaman çizelgesi için tek satırlık olay açıklaması. */
export function describeEvent(ev: OSEvent): string {
  const p = ev.payload;
  const s = (k: string) => (typeof p[k] === "string" || typeof p[k] === "number" ? String(p[k]) : "");
  const list = (k: string) => (Array.isArray(p[k]) ? (p[k] as unknown[]).map(String) : null);
  switch (ev.event_type) {
    case "run.state_changed":
      return `Koşu: ${s("from")} → ${s("to")}`;
    case "task.state_changed": {
      const by = list("blocked_by");
      const byText = by && by.length > 0 ? by.join(", ") : "—";
      // ADR-005 D8: durum aynı kalıp yalnız engelleyen listesi değişti (öz-geçiş değil).
      if (s("from") === "BLOCKED_UPSTREAM" && s("to") === "BLOCKED_UPSTREAM") {
        return `Görev ${ev.task_id ?? ""}: engelleyen güncellendi: ${byText}`;
      }
      const blocked = s("to") === "BLOCKED_UPSTREAM" ? ` (engelleyen: ${byText})` : "";
      return `Görev ${ev.task_id ?? ""}: ${s("from")} → ${s("to")}${s("attempt") ? ` (deneme ${s("attempt")})` : ""}${blocked}`;
    }
    case "plan.proposed":
      return "Plan önerildi";
    case "task.progress": {
      const kept = list("kept_worktrees");
      if (kept && kept.length > 0) return `Uyarı: temizlenemeyen worktree'ler korundu: ${kept.join(", ")}`;
      const modified = list("gate_modified_tracked");
      if (modified && modified.length > 0) {
        const msg = `Kapı izlenen dosyaları değiştirdi, geri alındı: ${modified.join(", ")}`;
        return ev.task_id ? `Görev ${ev.task_id}: ${msg}` : msg;
      }
      // pool.* köprüsü (ör. pool.circuit_opened) summary taşımaz: type/reason'a düş.
      const pool = [s("type"), s("provider"), s("reason")].filter(Boolean).join(" · ");
      const triage = p.role === "triage" ? describeTriage(s("summary")) : null;
      if (triage) return triage;
      const what = s("summary") || pool || s("kind");
      return ev.task_id ? `Görev ${ev.task_id}: ${what}` : what;
    }
    case "gate.completed": {
      // Son kapı: scope "staging" + task_id yok (eski koşularda "integration"); ADR-005 D4/D6.
      const where = isFinalGate(ev)
        ? `Son kapı (${p.scope === "integration" ? "entegrasyon" : "staging"})`
        : p.scope === "staging"
          ? `Kapı (staging, ${ev.task_id ?? ""})`
          : `Kapı ${ev.task_id ?? ""}`;
      return `${where}: ${p.passed ? "geçti" : `kırmızı ${s("failed_gate")}`}`;
    }
    case "verifier.completed":
      return `Denetim ${ev.task_id ?? ""}: ${p.error ? `hata ${s("error")}` : p.approved ? "onay" : "değişiklik istendi"}${s("tier") ? ` [${s("tier")}]` : ""}`;
    case "quota.circuit_opened":
      return `Kota devresi açıldı: ${s("provider")}`;
    case "run.ready_to_merge":
      return "Merge'e hazır";
    case "run.escalation_needed":
      return `Karar gerekli: ${s("reason")} ${s("detail")}`;
    case "run.completed":
      return "Koşu tamamlandı";
    case "run.interrupted":
      return "Koşu yarıda kaldı";
    case "integration.skipped_empty":
      return "Boş görevler entegrasyonda atlandı";
    default:
      return ev.event_type;
  }
}
