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
  // ASK/DESIGN oturumları (ADR-008 D11, D12, D15)
  turn_in_progress: "Bu oturumda bir yanıt hâlâ üretiliyor; bitmesini bekleyin ya da iptal edin.",
  critique_in_progress: "Bu oturumda zaten bir eleştiri sürüyor.",
  session_deleting: "Oturum siliniyor; işlem yapılamaz.",
  no_cross_family:
    "Eleştiri için farklı model ailesinden kullanılabilir bir sağlayıcı yok; yalnızca tek aile açık.",
  already_promoted:
    "Bu oturum zaten Build'e aktarılmış. Bilinçli olarak yeniden aktarmak için \"Yeniden aktar\" kutusunu işaretleyin.",
  message_too_large: "Mesaj çok uzun; kısaltıp yeniden gönderin.",
  too_many_turns: "Bu oturum tur sınırına ulaştı; yeni bir oturum açın.",
  shutting_down: "Daemon kapanıyor; birazdan yeniden deneyin.",
  empty_message: "Boş mesaj gönderilemez.",
  session_not_found: "Oturum bulunamadı (silinmiş olabilir).",
  session_archived: "Oturum arşivlenmiş; önce etkinleştirin.",
  project_required: "ASK oturumu için bir proje seçmelisiniz.",
  project_not_found: "Seçilen proje bulunamadı.",
  project_dir_missing: "Proje dizini bulunamadı.",
  model_required: "Sağlayıcı seçildiğinde model adı da girilmelidir.",
  unknown_provider: "Bilinmeyen sağlayıcı.",
  unknown_model: "Bilinmeyen model.",
  no_turn_in_progress: "İptal edilecek bir yanıt yok.",
  not_design_session: "Bu işlem yalnızca DESIGN oturumlarında yapılır.",
  no_ledger: "Henüz Karar Defteri yok; birkaç tur konuştuktan sonra oluşur.",
  ledger_full: "Karar Defteri sınırına ulaştı.",
  revision_not_found: "Defter revizyonu bulunamadı.",
  critique_not_found: "Eleştiri bulunamadı.",
  finding_index_out_of_range: "Bulgu bulunamadı.",
  critique_failed: "Eleştiri üretilemedi.",
  critique_schema_error: "Eleştirmen geçersiz biçimde yanıt verdi; yeniden deneyin.",
  forbidden_mode: "Bu çağrı kipi oturumlarda yasak.",
  promote_unavailable: "Build'e aktarma bu daemon'da kullanılamıyor.",
  // Promote (D12)
  empty_spec: "Karar Defterinde aktarılacak bir spec yok.",
  invalid_spec_filename: "Spec dosya adı yalnızca harf, rakam, . _ - içerebilir ve .md ile bitmelidir.",
  invalid_path: "Hedef yol geçersiz (mutlak bir dizin yolu olmalı).",
  symlink_not_allowed: "Hedef yolda sembolik bağ olamaz.",
  forbidden_path: "Bu hedef yol yasak (ev dizini, ~/.aios vb.).",
  project_not_registered: "Hedef dizin kayıtlı bir proje değil; \"projeyi kaydet\" seçeneğini işaretleyin.",
  plan_not_found: "Aktarma planı bulunamadı ya da süresi doldu; yeniden hazırlayın.",
  not_git_repo: "Hedef dizin bir git deposu değil; \"git init\" seçeneğini işaretleyin.",
  dir_not_empty: "Hedef dizin dolu ve git deposu değil; boş bir dizin seçin.",
  not_repo_root: "Hedef, git deposunun kökü olmalı.",
  spec_exists: "Bu adda bir spec dosyası zaten var; başka ad seçin ya da \"Yeniden aktar\"ı işaretleyin.",
  backup_too_large: "Mevcut dosya yedeklenemeyecek kadar büyük.",
  spec_tracked: "Bu spec dosyası git tarafından izleniyor; başka bir ad seçin.",
  target_changed: "Hedef dizin onaydan sonra değişti; planı yeniden hazırlayın.",
  promote_write_failed: "Dosyalar yazılamadı; hiçbir şey değiştirilmedi.",
  register_failed: "Proje kaydedilemedi; yazılan dosyalar duruyor.",
  build_start_failed: "Koşu başlatılamadı; spec dosyası hedef projede duruyor.",
  network: "Daemon'a ulaşılamadı.",
};

/** Oturum turu `error_kind` → kullanıcı mesajı (turn_failed ve başarısız tur). */
export const SESSION_ERROR_KIND_LABEL: Record<string, string> = {
  quota_limit: "Sağlayıcının kotası doldu.",
  unavailable: "Sağlayıcı şu an kullanılamıyor (kota sonrası da böyle olabilir).",
  auth: "Sağlayıcı kimlik doğrulaması başarısız.",
  auth_error: "Sağlayıcı kimlik doğrulaması başarısız.",
  timeout: "Yanıt zaman aşımına uğradı.",
  schema_error: "Model beklenmeyen biçimde yanıt verdi.",
  crash: "Sağlayıcı süreci çöktü.",
  workspace_refusal: "Model çalışma dizinini reddetti (ör. gizli dosyalar nedeniyle).",
  internal_error: "Beklenmeyen bir iç hata oluştu.",
  daemon_restart: "Daemon yeniden başladığı için yanıt yarıda kaldı.",
  cancelled: "Yanıt iptal edildi.",
  user_cancel: "Yanıt iptal edildi.",
  user_cancelled: "Yanıt iptal edildi.",
  shutdown: "Daemon kapandığı için yanıt yarıda kaldı.",
};

export function sessionErrorKindLabel(kind: string | null | undefined): string {
  if (!kind) return "Yanıt başarısız oldu.";
  return SESSION_ERROR_KIND_LABEL[kind] ?? `Yanıt başarısız oldu (${kind}).`;
}

export const SESSION_HINT_LABEL: Record<string, string> = {
  change_model: "Bu oturumun modelini değiştirmeyi deneyin.",
  disable_ask_tools: "Dosya araçlarını kapatıp yeniden deneyin (oturum ayarı).",
};

export const SESSION_WARNING_LABEL: Record<string, string> = {
  ledger_degraded: "Karar Defteri sıkıştırması başarısız oldu; kayan pencereye geçildi.",
  ledger_update_rejected: "Defter güncellemesi karar kaybettireceği için reddedildi; eski defter korundu.",
  prompt_over_budget: "İstem bütçeyi aşıyor (defter ya da mesaj çok büyük); yanıt kalitesi düşebilir.",
  critique_failed: "Eleştiri üretilemedi.",
  session_est_tokens: "Oturum tahmini token sınırını aştı; yeni bir oturum açmayı düşünün.",
  daily_calls: "Günlük çağrı uyarı sınırı aşıldı (kota tükenebilir).",
};

export const SESSION_MODE_LABEL: Record<string, string> = { ask: "Ask", design: "Design" };

export const CRITIQUE_SEVERITY_LABEL: Record<string, string> = {
  critical: "Kritik",
  tradeoff: "Ödünleşim",
  simplification: "Sadeleştirme",
};

export const CRITIQUE_SEVERITY_CLASS: Record<string, string> = {
  critical: "bg-signal-red/15 text-signal-red",
  tradeoff: "bg-signal-amber/15 text-signal-amber",
  simplification: "bg-white/10 text-ink-2",
};

export const LEDGER_REASON_LABEL: Record<string, string> = {
  llm: "otomatik sıkıştırma",
  window_degrade: "pencere (yedek)",
  finding: "eleştiri bulgusu",
  manual: "geri alma",
};

/** INTERRUPTED koşu için açıklama (yalnız iptal mümkün). */
export const INTERRUPTED_HINT =
  "Daemon yeniden başladı; bu koşu sürdürülemez, iptal edip temizleyebilirsiniz.";

export const SEVERITY_ORDER: Severity[] = ["blocker", "major", "minor", "nit"];

export const SEVERITY_CLASS: Record<Severity, string> = {
  // Renk yalnız sinyal: engelleyiciler kırmızı/kehribar, engellemeyenler nötr (plan 1.1/4).
  blocker: "bg-signal-red/15 text-signal-red",
  major: "bg-signal-amber/15 text-signal-amber",
  minor: "bg-white/10 text-ink-2",
  nit: "bg-white/5 text-ink-3",
};

/** Renk yalnız sinyal: yeşil = bitti/onaylı, kehribar = karar bekliyor, kırmızı = iptal/yarıda; çalışan nötr. */
export function stateTone(s: RunState | TaskState): string {
  switch (s) {
    case "COMPLETED":
    case "APPROVED":
      return "text-signal-green";
    case "ESCALATED":
    case "AWAITING_PLAN_APPROVAL":
    case "AWAITING_MERGE_APPROVAL":
      return "text-signal-amber";
    case "ABORTED":
    case "INTERRUPTED":
      return "text-signal-red";
    case "SKIPPED":
    case "BLOCKED_UPSTREAM":
      return "text-ink-3";
    default:
      return "text-ink-2";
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

// --- sağlayıcı sağlığı (ADR-006 D8/D9) --------------------------------------------------------

/** Havuzun `task.progress` köprüsünden geçen olay türleri (yük `type` alanı). */
export const POOL_EVENT_LABEL: Record<string, string> = {
  "pool.circuit_opened": "Sağlayıcı devresi açıldı",
  "pool.circuit_half_open": "Sağlayıcı devresi yarı açık (deneniyor)",
  "pool.circuit_closed": "Sağlayıcı devresi kapandı",
  "pool.health_persist_failed": "Sağlayıcı sağlık kaydı yazılamadı",
  "pool.fallback": "Yedek sağlayıcıya geçildi",
  "pool.skipped": "Sağlayıcı atlandı",
  "pool.shadow_no_fallback": "Gölge çağrısı yedek sağlayıcıya geçirilmedi",
};

/** Devreyi açan (ya da son açan) hata türü; ErrorKind değerleri. */
export const CIRCUIT_REASON_LABEL: Record<string, string> = {
  none: "—",
  quota_limit: "kota",
  auth_error: "giriş gerekli",
  unavailable: "ulaşılamıyor",
  timeout: "zaman aşımı",
  schema_error: "şema hatası",
  crash: "çöktü",
  workspace_refusal: "çalışma alanı yalıtımı",
};

/** Kota türü (QuotaScope): kısa vadeli oran sınırı ya da abonelik penceresi. */
export const QUOTA_SCOPE_LABEL: Record<string, string> = {
  rate: "oran sınırı",
  window: "kota penceresi",
};

export const PROVIDER_HEALTH_LABEL = {
  title: "Sağlayıcı sağlığı",
  healthy: "sağlıklı",
  open: "devre açık",
  halfOpen: "deneniyor",
  permanent: "giriş gerekli — elle sıfırla",
  notInstalled: "kurulu değil",
  reset: "Sıfırla",
  resetting: "Sıfırlanıyor…",
  loadError: "Sağlayıcı durumu alınamadı",
} as const;

/** Devre açılış nedeni: kota ise türüyle (oran/pencere), değilse hata türü etiketi. */
export function circuitReason(reason: string, scope: string | null | undefined): string {
  if (reason === "quota_limit" && scope) return QUOTA_SCOPE_LABEL[scope] ?? `kota (${scope})`;
  return CIRCUIT_REASON_LABEL[reason] ?? reason;
}

/** Saniye → "m:ss" (bir saatten uzunsa "s:mm:ss"). Negatif değer 0 sayılır. */
export function fmtCountdown(totalSec: number): string {
  const t = Math.max(0, Math.ceil(totalSec));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const sec = String(t % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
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
      // pool.* köprüsü (ör. pool.circuit_opened) summary taşımaz: type/reason'a düş (ADR-006 D8).
      const type = s("type");
      const reason = s("reason");
      const pool = [
        POOL_EVENT_LABEL[type] ?? type,
        s("provider"),
        type.startsWith("pool.") ? (CIRCUIT_REASON_LABEL[reason] ?? reason) : reason,
      ]
        .filter(Boolean)
        .join(" · ");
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

// --- Lab: istatistik, gölge, danışman (ADR-007) ------------------------------------------------

export const CATEGORY_LABEL: Record<string, string> = {
  feature: "yeni özellik",
  bugfix: "hata düzeltme",
  refactor: "yeniden düzenleme",
  test: "test",
  docs: "belge",
  chore: "bakım",
};

export const TIER_LABEL: Record<string, string> = {
  skip: "denetimsiz",
  light: "hafif denetim",
  full: "tam denetim",
};

export const ROLE_LABEL: Record<string, string> = {
  triage: "sınıflandırıcı",
  planner: "planlayıcı",
  worker: "işçi",
  compressor: "özetleyici",
  verifier: "denetçi",
};

export const FAILURE_TAG_LABEL: Record<string, string> = {
  none: "sorunsuz",
  quota_limit: "kota doldu",
  timeout: "zaman aşımı",
  schema_error: "yanıt biçimi hatalı",
  scope_violation: "izinli alan dışına çıkıldı",
  gate_fail: "kalite kapısı kırmızı",
  verifier_reject: "denetçi reddetti",
  no_progress: "ilerleme yok",
  infra_error: "altyapı hatası",
  worker_blocked: "işçi engellendi",
};

export const SHADOW_STATUS_LABEL: Record<string, string> = {
  completed: "tamamlandı",
  preempted: "asıl işe yol verdi",
  dropped: "kuyruktan düşürüldü",
  skipped_quota: "kota nedeniyle atlandı",
  error: "hata",
};

export const SHADOW_WINNER_LABEL: Record<string, string> = {
  candidate: "aday",
  primary: "birincil",
  tie: "berabere",
  none: "—",
};

/** Gölge deneyinin durum nedeni ve örnekleme kararı (SampleReason) nedenleri. */
export const SHADOW_REASON_LABEL: Record<string, string> = {
  primary_work: "asıl iş başladığı için durduruldu",
  queue_full: "kuyruk dolu",
  daily_cap: "günlük sınıra ulaşıldı",
  no_shadow_slot: "gölge için boş yuva yok",
  provider_unknown: "sağlayıcı tanınmıyor",
  pin_failed: "sabit sürüm hazırlanamadı",
  disabled: "gölge kapalı",
  circuit_pressure: "sağlayıcı devresi baskı altında",
  recent_quota: "yakın zamanda kota doldu",
  quota_today: "bugün kota doldu",
  verifier_circuit_open: "denetçi sağlayıcısı devre dışı",
  interrupted: "yarıda kesildi",
  invalid_job: "iş geçersiz",
  baseline: "referans sonucu alınamadı",
  gate_infra: "kalite kapısı altyapı hatası",
  // SampleReason
  sampled: "örneklendi",
  no_candidate: "uygun aday yok",
  cross_family: "aday, denetçiyle aynı model ailesinde",
  category: "görev türü kapsam dışı",
  too_large: "değişiklik çok büyük",
  precheck_failed: "ön kontrolden geçmedi",
  rate: "örnekleme oranı dışında kaldı",
};

/** `worker_*`, `verifier_*`, `exception:<Tür>` gibi değişken nedenleri de düz Türkçeye çevirir. */
export function shadowReasonLabel(reason: string | null | undefined): string {
  if (!reason) return "—";
  const known = SHADOW_REASON_LABEL[reason];
  if (known) return known;
  if (reason.startsWith("worker_")) return `aday işçi hatası (${reason.slice(7)})`;
  if (reason.startsWith("verifier_")) return `denetçi hatası (${reason.slice(9)})`;
  if (reason.startsWith("exception:")) return `beklenmeyen hata (${reason.slice(10)})`;
  return reason;
}

export const POLICY_SOURCE_LABEL: Record<string, string> = {
  advisor: "danışman önerisi",
  rollback: "geri alma",
  manual_toggle: "elle açma/kapama",
};

/** 0..1 oranını "%73" olarak yazar. */
export function fmtPct(v: number): string {
  return `%${(v * 100).toFixed(0)}`;
}

/** p-değeri: 3 basamak, ondalık virgül; çok küçükse "< 0,001". */
export function fmtP(p: number | null | undefined): string {
  return p == null ? "—" : p < 0.001 ? "< 0,001" : p.toFixed(3).replace(".", ",");
}

/** Oran: "1,25×". */
export function fmtRatio(r: number | null | undefined): string {
  return r == null ? "—" : `${r.toFixed(2).replace(".", ",")}×`;
}

/** Saniyeyi dakikaya yuvarlar; 60 sn altı "1 dk'dan az". */
export function fmtOpenDuration(seconds: number): string {
  return seconds < 60 ? "1 dk'dan az" : `${Math.round(seconds / 60)} dk`;
}
