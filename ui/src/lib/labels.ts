// Görüntü etiketleri ve küçük biçimlendiriciler (iş mantığı yok). Metinler i18n sözlüğündedir
// (`build.*`); tablolar etkin dili okuyan tembel alıcılarla kurulur (erişimde çevrilir).
import type { EscalationReason, OSEvent, RunState, Severity, TaskState } from "../api/types";
import { formatDateTime, getLocale, t, type MessageKey } from "../i18n";
import { isFinalGate } from "./dag";

/** `build.<prefix>.<anahtar>` sözlük girdilerini okuyan tablo: erişim anında etkin dile çevrilir. */
export function labelTable<K extends string>(prefix: string, keys: readonly K[]): Record<K, string> {
  const out = {} as Record<K, string>;
  for (const k of keys) {
    Object.defineProperty(out, k, { enumerable: true, get: () => t(`build.${prefix}.${k}` as MessageKey) });
  }
  return out;
}

export const RUN_STATES: readonly RunState[] = [
  "INTAKE", "TRIAGING", "FAST_PATH", "PLANNING", "AWAITING_PLAN_APPROVAL", "EXECUTING_TASKS",
  "INTEGRATING", "AWAITING_MERGE_APPROVAL", "COMPLETED", "ESCALATED", "ABORTED", "INTERRUPTED",
];
export const TASK_STATES: readonly TaskState[] = [
  "PENDING", "WORKTREE_READY", "WORKING", "PRECHECK", "AUTOFIX", "GATE_CHECKING", "COMPRESSING_ERR",
  "VERIFYING", "RETRY_CHECK", "STAGING", "APPROVED", "ESCALATED", "SKIPPED", "INTERRUPTED", "BLOCKED_UPSTREAM",
];
export const ESCALATIONS: readonly EscalationReason[] = [
  "blocked", "no_progress", "infra", "repeated_fingerprint", "max_attempts", "base_moved", "worktree_dirty",
  "integration_conflict", "integration_gate_failed", "plan_invalid", "no_approved_tasks",
];

export const RUN_STATE_LABEL: Record<RunState, string> = labelTable("runState", RUN_STATES);

export const TASK_STATE_LABEL: Record<TaskState, string> = labelTable("taskState", TASK_STATES);

export const ESCALATION_LABEL: Record<EscalationReason, string> = labelTable("escalation", ESCALATIONS);

/** Daemon ApiError.code → anlamlı mesaj (yoksa daemon'un mesajı gösterilir). */
export const ERROR_CODE_LABEL: Record<string, string> = labelTable("errorCode", [
  "run_not_resumable", "worktree_missing", "project_unavailable", "turn_in_progress", "critique_in_progress", "session_deleting", "no_cross_family",
  "already_promoted", "message_too_large", "too_many_turns", "shutting_down", "empty_message",
  "session_not_found", "session_archived", "project_required", "project_not_found", "project_dir_missing",
  "model_required", "unknown_provider", "unknown_model", "no_turn_in_progress", "not_design_session",
  "no_ledger", "ledger_full", "revision_not_found", "critique_not_found", "finding_index_out_of_range",
  "critique_failed", "critique_schema_error", "forbidden_mode", "promote_unavailable", "empty_spec",
  "invalid_spec_filename", "invalid_path", "symlink_not_allowed", "forbidden_path", "project_not_registered",
  "plan_not_found", "not_git_repo", "dir_not_empty", "not_repo_root", "spec_exists", "backup_too_large",
  "symlink_rejected", "not_a_directory", "not_a_file", "spec_tracked", "target_changed", "promote_write_failed", "register_failed", "build_start_failed", "network",
]);

/** Oturum turu `error_kind` → kullanıcı mesajı (turn_failed ve başarısız tur). */
export const SESSION_ERROR_KIND_LABEL: Record<string, string> = labelTable("sessionErrorKind", [
  "quota_limit", "unavailable", "auth", "auth_error", "timeout", "schema_error", "crash", "workspace_refusal",
  "internal_error", "daemon_restart", "cancelled", "user_cancel", "user_cancelled", "shutdown",
]);

export function sessionErrorKindLabel(kind: string | null | undefined): string {
  if (!kind) return t("build.sessionErrorKind.default");
  return SESSION_ERROR_KIND_LABEL[kind] ?? t("build.sessionErrorKind.defaultWithKind", { kind });
}

export const SESSION_HINT_LABEL: Record<string, string> = labelTable("sessionHint", ["change_model", "disable_ask_tools"]);

export const SESSION_WARNING_LABEL: Record<string, string> = labelTable("sessionWarning", [
  "ledger_degraded", "ledger_update_rejected", "prompt_over_budget", "critique_failed", "session_est_tokens", "daily_calls",
]);

export const SESSION_MODE_LABEL: Record<string, string> = { ask: "Ask", design: "Design", chat: "Chat" };

export const CRITIQUE_SEVERITY_LABEL: Record<string, string> = labelTable("critiqueSeverity", [
  "critical", "tradeoff", "simplification",
]);

export const CRITIQUE_SEVERITY_CLASS: Record<string, string> = {
  critical: "bg-signal-red/15 text-signal-red",
  tradeoff: "bg-signal-amber/15 text-signal-amber",
  simplification: "bg-white/10 text-ink-2",
};

export const LEDGER_REASON_LABEL: Record<string, string> = labelTable("ledgerReason", [
  "llm", "window_degrade", "finding", "manual",
]);

/** INTERRUPTED koşu için açıklama (yalnız iptal mümkün). */
export function interruptedHint(): string {
  return t("build.interruptedHint");
}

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
  return Number.isNaN(d.getTime()) ? iso : formatDateTime(d);
}

export function fmtMs(ms: number): string {
  if (ms < 1000) return t("build.fmt.ms", { n: Math.round(ms) });
  return t("build.fmt.sec", { n: (ms / 1000).toFixed(1) });
}

const COMPLEXITY_LABEL: Record<string, string> = labelTable("complexity", ["trivial", "simple", "moderate", "complex"]);

/** Triage ajanının ham JSON özetini (sürücü 200 karakterde kırpabilir, ```json çiti olabilir)
 *  okunur satıra çevirir. Kategori bulunamazsa null (ham özet gösterilir). */
export function describeTriage(summary: string): string | null {
  const str = (k: string) => new RegExp(`"${k}"\\s*:\\s*"([^"]*)"`).exec(summary)?.[1];
  const category = str("category");
  if (!category) return null;
  const complexity = str("complexity");
  const fast = /"fast_path_eligible"\s*:\s*(true|false)/.exec(summary)?.[1];
  const parts = [t("build.triage.category", { v: category })];
  if (complexity) parts.push(t("build.triage.complexity", { v: COMPLEXITY_LABEL[complexity] ?? complexity }));
  if (fast) parts.push(t("build.triage.fast", { v: t(fast === "true" ? "build.triage.yes" : "build.triage.no") }));
  return t("build.triage.prefix", { parts: parts.join(" · ") });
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
export const POOL_EVENT_LABEL: Record<string, string> = labelTable("poolEvent", [
  "pool.circuit_opened", "pool.circuit_half_open", "pool.circuit_closed", "pool.health_persist_failed",
  "pool.fallback", "pool.skipped", "pool.shadow_no_fallback",
]);

/** Devreyi açan (ya da son açan) hata türü; ErrorKind değerleri. */
export const CIRCUIT_REASON_LABEL: Record<string, string> = labelTable("circuitReason", [
  "none", "quota_limit", "auth_error", "unavailable", "timeout", "schema_error", "crash", "workspace_refusal",
]);

/** Kota türü (QuotaScope): kısa vadeli oran sınırı ya da abonelik penceresi. */
export const QUOTA_SCOPE_LABEL: Record<string, string> = labelTable("quotaScope", ["rate", "window"]);

export const PROVIDER_HEALTH_LABEL = labelTable("providerHealth", [
  "title", "healthy", "open", "halfOpen", "permanent", "notInstalled", "reset", "resetting", "loadError",
] as const);

/** Devre açılış nedeni: kota ise türüyle (oran/pencere), değilse hata türü etiketi. */
export function circuitReason(reason: string, scope: string | null | undefined): string {
  if (reason === "quota_limit" && scope) return QUOTA_SCOPE_LABEL[scope] ?? t("build.quotaScope.unknown", { scope });
  return CIRCUIT_REASON_LABEL[reason] ?? reason;
}

/** Saniye → "m:ss" (bir saatten uzunsa "s:mm:ss"). Negatif değer 0 sayılır. */
export function fmtCountdown(totalSec: number): string {
  const total = Math.max(0, Math.ceil(totalSec));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = String(total % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

/** Zaman çizelgesi için tek satırlık olay açıklaması. */
export function describeEvent(ev: OSEvent): string {
  const p = ev.payload;
  const s = (k: string) => (typeof p[k] === "string" || typeof p[k] === "number" ? String(p[k]) : "");
  const list = (k: string) => (Array.isArray(p[k]) ? (p[k] as unknown[]).map(String) : null);
  const task = ev.task_id ?? "";
  switch (ev.event_type) {
    case "run.state_changed":
      return t("build.event.run.stateChanged", { from: s("from"), to: s("to") });
    case "task.state_changed": {
      const by = list("blocked_by");
      const byText = by && by.length > 0 ? by.join(", ") : "—";
      // ADR-005 D8: durum aynı kalıp yalnız engelleyen listesi değişti (öz-geçiş değil).
      if (s("from") === "BLOCKED_UPSTREAM" && s("to") === "BLOCKED_UPSTREAM") {
        return t("build.event.task.blockerUpdated", { task, by: byText });
      }
      const blocked = s("to") === "BLOCKED_UPSTREAM" ? t("build.event.task.blockedBy", { by: byText }) : "";
      const attempt = s("attempt") ? t("build.event.task.attempt", { n: s("attempt") }) : "";
      return `${t("build.event.task.stateChanged", { task, from: s("from"), to: s("to") })}${attempt}${blocked}`;
    }
    case "plan.proposed":
      return t("build.event.plan.proposed");
    case "task.progress": {
      const kept = list("kept_worktrees");
      if (kept && kept.length > 0) return t("build.event.progress.keptWorktrees", { list: kept.join(", ") });
      const modified = list("gate_modified_tracked");
      if (modified && modified.length > 0) {
        const msg = t("build.event.progress.gateModified", { list: modified.join(", ") });
        return ev.task_id ? t("build.event.withTask", { task: ev.task_id, what: msg }) : msg;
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
      return ev.task_id ? t("build.event.withTask", { task: ev.task_id, what }) : what;
    }
    case "gate.completed": {
      // Son kapı: scope "staging" + task_id yok (eski koşularda "integration"); ADR-005 D4/D6.
      const where = isFinalGate(ev)
        ? t("build.event.gate.final", {
            scope: t(p.scope === "integration" ? "build.event.gate.scopeIntegration" : "build.event.gate.scopeStaging"),
          })
        : p.scope === "staging"
          ? t("build.event.gate.staging", { task })
          : t("build.event.gate.task", { task });
      return `${where}: ${p.passed ? t("build.event.gate.passed") : t("build.event.gate.failed", { gate: s("failed_gate") }).trim()}`;
    }
    case "verifier.completed": {
      const result = p.error
        ? t("build.event.verifier.error", { e: s("error") })
        : p.approved
          ? t("build.event.verifier.approved")
          : t("build.event.verifier.changes");
      return t("build.event.verifier.line", { task, result, tier: s("tier") ? ` [${s("tier")}]` : "" });
    }
    case "quota.circuit_opened":
      return t("build.event.quota.circuitOpened", { provider: s("provider") });
    case "run.ready_to_merge":
      return t("build.event.run.readyToMerge");
    case "run.escalation_needed":
      return t("build.event.run.escalation", { reason: s("reason"), detail: s("detail") });
    case "run.completed":
      return t("build.event.run.completed");
    case "run.interrupted":
      return t("build.event.run.interrupted");
    case "integration.skipped_empty":
      return t("build.event.integration.skippedEmpty");
    default:
      return ev.event_type;
  }
}

// --- Lab: istatistik, gölge, danışman (ADR-007) ------------------------------------------------

export const CATEGORY_LABEL: Record<string, string> = labelTable("category", [
  "feature", "bugfix", "refactor", "test", "docs", "chore",
]);

export const TIER_LABEL: Record<string, string> = labelTable("tier", ["skip", "light", "full"]);

export const ROLE_LABEL: Record<string, string> = labelTable("role", [
  "triage", "planner", "worker", "compressor", "verifier",
]);

export const FAILURE_TAG_LABEL: Record<string, string> = labelTable("failureTag", [
  "none", "quota_limit", "timeout", "schema_error", "scope_violation", "gate_fail", "verifier_reject",
  "no_progress", "infra_error", "worker_blocked",
]);

export const SHADOW_STATUS_LABEL: Record<string, string> = labelTable("shadowStatus", [
  "completed", "preempted", "dropped", "skipped_quota", "error",
]);

export const SHADOW_WINNER_LABEL: Record<string, string> = labelTable("shadowWinner", [
  "candidate", "primary", "tie", "none",
]);

/** Gölge deneyinin durum nedeni ve örnekleme kararı (SampleReason) nedenleri. */
export const SHADOW_REASON_LABEL: Record<string, string> = labelTable("shadowReason", [
  "primary_work", "queue_full", "daily_cap", "no_shadow_slot", "provider_unknown", "pin_failed", "disabled",
  "circuit_pressure", "recent_quota", "quota_today", "verifier_circuit_open", "interrupted", "invalid_job",
  "baseline", "gate_infra", "sampled", "no_candidate", "cross_family", "category", "too_large",
  "precheck_failed", "rate",
]);

/** `worker_*`, `verifier_*`, `exception:<Tür>` gibi değişken nedenleri de düz dile çevirir. */
export function shadowReasonLabel(reason: string | null | undefined): string {
  if (!reason) return "—";
  const known = SHADOW_REASON_LABEL[reason];
  if (known) return known;
  if (reason.startsWith("worker_")) return t("build.shadowReason.workerErr", { detail: reason.slice(7) });
  if (reason.startsWith("verifier_")) return t("build.shadowReason.verifierErr", { detail: reason.slice(9) });
  if (reason.startsWith("exception:")) return t("build.shadowReason.exceptionErr", { detail: reason.slice(10) });
  return reason;
}

export const POLICY_SOURCE_LABEL: Record<string, string> = labelTable("policySource", [
  "advisor", "rollback", "manual_toggle",
]);

/** 0..1 oranını "%73" (tr) / "73%" (en) olarak yazar. */
export function fmtPct(v: number): string {
  return t("build.fmt.pct", { n: (v * 100).toFixed(0) });
}

/** Ondalık ayracı etkin dile göre: tr "0,5", en "0.5". */
function localDecimal(x: string): string {
  return getLocale() === "tr" ? x.replace(".", ",") : x;
}

/** p-değeri: 3 basamak; çok küçükse "< 0,001". */
export function fmtP(p: number | null | undefined): string {
  return p == null ? "—" : p < 0.001 ? `< ${localDecimal("0.001")}` : localDecimal(p.toFixed(3));
}

/** Oran: "1,25×" (tr) / "1.25×" (en). */
export function fmtRatio(r: number | null | undefined): string {
  return r == null ? "—" : t("build.fmt.ratio", { n: localDecimal(r.toFixed(2)) });
}

/** Saniyeyi dakikaya yuvarlar; 60 sn altı "1 dk'dan az". */
export function fmtOpenDuration(seconds: number): string {
  return seconds < 60 ? t("build.fmt.lessThanMin") : t("build.fmt.minutes", { n: Math.round(seconds / 60) });
}
