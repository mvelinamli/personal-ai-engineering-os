// Etkin koşunun "Sorunlar" listesi: yalnız mevcut snapshot + olay verisinden türetilir (saf; I/O yok).
import type { OSEvent, ReviewFinding, RunSnapshot, Severity } from "../api/types";
import { describeEvent } from "./labels";

export type ProblemKind = "gate" | "finding" | "escalation";
export type ProblemLevel = "error" | "warn";

export interface Problem {
  id: string;
  kind: ProblemKind;
  level: ProblemLevel;
  taskId: string | null;
  /** Bulgu için: kısa açıklama; kapı için: özet; yükseltme için: ayrıntı. */
  text: string;
  severity?: Severity;
  file?: string;
  line?: number;
  /** Kapı için: `describeEvent` satırı; yükseltme için: neden kodu. */
  reason?: string;
}

const SEVERITIES: readonly Severity[] = ["blocker", "major", "minor", "nit"];

/** Olay düzeyi (Olaylar sekmesi süzgeci): hata / uyarı / bilgi. */
export function eventLevel(ev: OSEvent): "error" | "warn" | "info" {
  const p = ev.payload;
  switch (ev.event_type) {
    case "gate.completed":
      return p.passed === false ? "error" : "info";
    case "verifier.completed":
      return p.error ? "error" : p.approved === false ? "warn" : "info";
    case "run.escalation_needed":
      return "error";
    case "run.interrupted":
    case "quota.circuit_opened":
      return "warn";
    case "task.state_changed":
      return p.to === "ESCALATED" ? "error" : "info";
    default:
      return "info";
  }
}

const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** Her görev için son kapı sonucu başarısızsa sorun; sonraki başarılı kapı onu siler. */
export function deriveProblems(snap: RunSnapshot | null, events: readonly OSEvent[]): Problem[] {
  const out: Problem[] = [];
  const gates = new Map<string, OSEvent>();
  const verifiers = new Map<string, OSEvent>();
  let escalationDetail = "";
  for (const ev of events) {
    if (ev.event_type === "gate.completed") gates.set(`${ev.task_id ?? ""}|${str(ev.payload.scope)}`, ev);
    else if (ev.event_type === "verifier.completed") verifiers.set(ev.task_id ?? "", ev);
    else if (ev.event_type === "run.escalation_needed") escalationDetail = str(ev.payload.detail);
  }
  for (const [key, ev] of gates) {
    if (ev.payload.passed !== false) continue;
    out.push({
      id: `gate:${key}:${ev.seq_id}`,
      kind: "gate",
      level: "error",
      taskId: ev.task_id ?? null,
      text: str(ev.payload.summary),
      reason: describeEvent(ev),
    });
  }
  for (const [task, ev] of verifiers) {
    const list = Array.isArray(ev.payload.findings) ? (ev.payload.findings as ReviewFinding[]) : [];
    list.forEach((f, i) => {
      const severity = SEVERITIES.includes(f.severity) ? f.severity : "nit";
      out.push({
        id: `finding:${task}:${ev.seq_id}:${i}`,
        kind: "finding",
        level: severity === "blocker" || severity === "major" ? "error" : "warn",
        taskId: task || null,
        text: str(f.issue),
        severity,
        ...(f.file_path ? { file: f.file_path } : {}),
        ...(typeof f.line_hint === "number" && f.line_hint > 0 ? { line: f.line_hint } : {}),
      });
    });
  }
  // Birleştirme ekranına giden minor/nit bulgular `run.ready_to_merge` yükünde de gelir; yinelenenler atılır.
  const seen = new Set(out.filter((p) => p.kind === "finding").map((p) => `${p.file ?? ""}|${p.line ?? 0}|${p.text}`));
  for (const ev of events) {
    if (ev.event_type !== "run.ready_to_merge" || !Array.isArray(ev.payload.minor_findings)) continue;
    (ev.payload.minor_findings as (ReviewFinding & { task_id?: string })[]).forEach((f, i) => {
      const key = `${f.file_path ?? ""}|${f.line_hint ?? 0}|${f.issue}`;
      if (seen.has(key)) return;
      seen.add(key);
      const severity = f.severity === "nit" ? "nit" : "minor";
      out.push({
        id: `minor:${ev.seq_id}:${i}`,
        kind: "finding",
        level: "warn",
        taskId: f.task_id ?? null,
        text: str(f.issue),
        severity,
        ...(f.file_path ? { file: f.file_path } : {}),
        ...(typeof f.line_hint === "number" && f.line_hint > 0 ? { line: f.line_hint } : {}),
      });
    });
  }
  if (snap?.state === "ESCALATED" && snap.escalation_reason) {
    out.push({
      id: "escalation:run",
      kind: "escalation",
      level: "error",
      taskId: null,
      text: escalationDetail,
      reason: snap.escalation_reason,
    });
  }
  for (const task of snap?.tasks ?? []) {
    if (task.state === "ESCALATED" && task.escalation_reason) {
      out.push({
        id: `escalation:${task.task_id}`,
        kind: "escalation",
        level: "error",
        taskId: task.task_id,
        text: "",
        reason: task.escalation_reason,
      });
    }
  }
  return out;
}
