// API tipleri. TEK DOĞRULUK KAYNAĞI: `schema.gen.ts` (daemon OpenAPI'sinden `npm run gen:types` ile
// üretilir). Bu dosya yalnız (a) üretilen şemaya takma ad verir, (b) WS olay zarflarını (events.gen.ts, contracts/events.py'den üretilir) ve elle yazılmış olay yüklerini taşır. REST gövde/yanıt tipleri
// elle yazılmaz. Tarihler JSON'da ISO-8601 metindir.
import type { components as EventComponents } from "./events.gen";
import type { components } from "./schema.gen";

type S = components["schemas"];
export type BenchmarkRequest = S["BenchmarkRequest"];
export type BenchmarkRun = S["BenchmarkRun"];
export type BenchmarkPage = S["BenchmarkPage"];
/** Pydantic varsayılanlı alanlar OpenAPI'de isteğe bağlı görünür; yanıtta her zaman bulunurlar. */
type Filled<T, K extends keyof T> = Omit<T, K> & Required<Pick<T, K>>;

// --- api.py -----------------------------------------------------------------------------------

export interface ApiError {
  code: string; // unauthorized, not_found, conflict, validation_error, plan_invalid, ...
  message: string;
}

export type ProjectCreate = S["ProjectCreate"];
export type ProjectInfo = S["ProjectInfo"];
export type GateSpec = S["GateSpec"];
export type ProjectTree = S["ProjectTree"];
export type TreeEntry = S["TreeEntry"];
export type ProjectFile = S["ProjectFile"];
export type ProjectSearch = S["ProjectSearch"];
export type ProjectFileList = S["ProjectFileList"];
export type FsListing = S["FsListing"];
export type FsEntry = S["FsEntry"];
export type FsBreadcrumb = S["FsBreadcrumb"];
export type SearchMatch = S["SearchMatch"];
// Sistem teşhisi / kurulum / proje başlatma (ADR-009).
export type DoctorReport = S["DoctorReport"];
export type DoctorCheckItem = S["DoctorCheckItem"];
export type BootstrapResult = S["BootstrapResult"];
// Sağlayıcı bağlama (ADR-011).
export type ProviderDetection = S["ProviderDetection"];
export type DetectedCli = S["DetectedCli"];
export type DetectedLocalServer = S["DetectedLocalServer"];
export type ConfiguredProvider = S["ConfiguredProvider"];
export type ProviderList = S["ProviderList"];
export type ProviderUpsert = S["ProviderUpsert"];
export type ProviderMutation = S["ProviderMutation"];
export type ProviderCheck = S["ProviderCheck"];
/** Varsayılanlı alanlar (git init / overwrite) isteğe bağlıdır; yalnız `project_path` zorunlu. */
export type ProjectInitRequest = Pick<S["ProjectInitRequest"], "project_path"> & Partial<S["ProjectInitRequest"]>;
export type ProjectInitResult = S["ProjectInitResult"];
export type SystemHealth = S["SystemHealth"];
export type StartRunRequest = S["StartRunRequest"];
export type StartRunResponse = S["StartRunResponse"];
export type PlanApproveBody = S["PlanApproveBody"];
export type PlanReviseBody = S["PlanReviseBody"];
export type TaskResolveBody = S["TaskResolveBody"];
export type TaskResolveAction = TaskResolveBody["action"];
export type ResolveAction = S["ResolveAction"];
export type RunActionResponse = S["RunActionResponse"];
export type RunSummary = S["RunSummary"];
export type TaskFileStat = S["TaskFileStat"];
export type TaskDiffResponse = S["TaskDiffResponse"];
export type LabModelRow = S["LabModelRow"];
export type LabModelsResponse = S["LabModelsResponse"];
export type LabExecutionsResponse = S["LabExecutionsResponse"];
/** Faz 7 (ADR-007): istatistik, gölge, danışman, politika. */
export type LabStatsSnapshot = S["LabStatsSnapshot"];
export type StatsSlice = S["StatsSlice"];
export type Rate = S["Rate"];
export type ShadowStatusResponse = S["ShadowStatusResponse"];
export type ShadowToggleRequest = S["ShadowToggleRequest"];
export type ShadowExperimentPage = S["ShadowExperimentPage"];
export type ShadowExperimentRecord = S["ShadowExperimentRecord"];
export type ShadowLeaderboardRow = S["ShadowLeaderboardRow"];
export type AdvisorAnalyzeRequest = S["AdvisorAnalyzeRequest"];
export type AdvisorReport = S["AdvisorReport"];
export type PolicyMutation = S["PolicyMutation"];
export type PolicyDocument = S["PolicyDocument"];
export type PolicyRevision = S["PolicyRevision"];
export type PolicyRevisionList = S["PolicyRevisionList"];
export type PolicyApplyRequest = S["PolicyApplyRequest"];
export type PolicyApplyResponse = S["PolicyApplyResponse"];
export type PolicyRollbackRequest = S["PolicyRollbackRequest"];
/** Sağlayıcı devre durumu (ADR-006 D9; contracts/health.py). */
export type ProviderHealthList = S["ProviderHealthList"];
export type ProviderHealthView = S["ProviderHealthView"];
export type CircuitState = ProviderHealthView["state"];

// --- blackboard.py / run.py -------------------------------------------------------------------

export type TaskContract = Filled<S["TaskContract"], "depends_on">;
export type PlanProposal = Omit<S["PlanProposal"], "tasks"> & { tasks: TaskContract[] };
export type TaskCategory = TaskContract["task_category"];
export type RunState = S["RunState"];
export type TaskState = S["TaskState"];
export type EscalationReason = S["EscalationReason"];
export type TaskRecord = Filled<S["TaskRecord"], "fingerprints" | "telemetry_event_ids">;
/** Çekirdeğin eklediği otomatik sıralama kenarı (ADR-005 D7). */
export type DependencyEdge = Filled<S["DependencyEdge"], "patterns">;
export type RunSnapshot = Omit<S["RunSnapshot"], "tasks" | "plan"> & {
  tasks: TaskRecord[];
  plan?: PlanProposal | null;
};
export type ExecutionTelemetry = S["ExecutionTelemetry"];

export type Severity = "blocker" | "major" | "minor" | "nit";

/** Denetçi bulgusu (contracts/blackboard.py::ReviewFinding); yalnız olay yüklerinde gelir. */
export interface ReviewFinding {
  severity: Severity;
  file_path: string;
  line_hint?: number | null;
  issue: string;
  suggested_fix: string;
}

export const TERMINAL_RUN_STATES: readonly RunState[] = ["COMPLETED", "ABORTED"];

/** ESCALATED koşuda core'un kabul ettiği eylemler (core/orchestrator.py::_TASK_ACTIONS). */
export const ESCALATED_ACTIONS: readonly TaskResolveAction[] = [
  "retry_escalated",
  "switch_profile_retry",
  "skip_task",
];

// --- events.py --------------------------------------------------------------------------------

/** Üretilen WS zarfları (events.gen.ts; kaynak: contracts/events.py). */
type E = EventComponents["schemas"];

export type OSEventType = E["OSEvent"]["event_type"];
/** `task_id` Pydantic varsayılanı (null) nedeniyle üretimde zorunlu görünür; tüketiciler atlayabilir. */
export type OSEvent = Omit<E["OSEvent"], "task_id"> & { task_id?: string | null };
export type StreamHello = E["StreamHello"];
export type StreamPing = E["StreamPing"];

// Bilinen olay yükleri (core/task_runner.py, core/orchestrator.py); hepsi isteğe bağlı okunur.

export interface GateCheckSummary {
  name: string;
  passed: boolean;
  duration_ms: number;
}

export interface GateCompletedPayload {
  attempt?: number;
  /** Görev worktree'sindeki kapıda yok. `"staging"` (ADR-005 D4): `task_id`'li olay uygulama
   *  sonrası staging kapısı, `task_id`'siz olay koşu sonundaki son kapıdır. `"integration"`:
   *  Faz 6B öncesi koşuların son kapısı (eski olaylar için okunur). */
  scope?: "staging" | "integration";
  passed: boolean;
  failed_gate?: string | null;
  infra?: boolean;
  checks?: GateCheckSummary[];
  summary?: string;
}

/** `plan.proposed` yükü (yalnız UI'nin okuduğu alanlar; ADR-005 D7). */
export interface PlanProposedPayload {
  auto_edges?: DependencyEdge[];
}

export interface VerifierCompletedPayload {
  attempt?: number;
  tier?: "skip" | "light" | "full";
  delta?: boolean;
  approved?: boolean;
  blocking?: number;
  error?: string;
  findings?: ReviewFinding[];
}

// --- oturumlar (ADR-008; contracts/session.py) --------------------------------------------------

export type Session = S["Session"];
export type SessionMode = Session["mode"];
export type SessionStatus = Session["status"];
export type ChatTurn = S["ChatTurn"];
export type DecisionLedger = S["DecisionLedger"];
export type LedgerRevisionInfo = S["LedgerRevisionInfo"];
export type CritiqueCard = S["CritiqueCard"];
export type CritiqueFinding = S["CritiqueFinding"];
export type InFlightTurn = S["InFlightTurn"];
export type SessionSnapshot = S["SessionSnapshot"];
export type SessionUsage = S["SessionUsage"];
export type CreateSessionRequest = S["CreateSessionRequest"];
export type UpdateSessionRequest = S["UpdateSessionRequest"];
export type ChangeModelRequest = S["ChangeModelRequest"];
export type TurnAccepted = S["TurnAccepted"];
export type ApplyFindingResponse = S["ApplyFindingResponse"];
export type PromotePrepareRequest = S["PromotePrepareRequest"];
export type PromotePlan = Filled<S["PromotePlan"], "warnings" | "summary_markdown">;
export type PromoteConfirmRequest = S["PromoteConfirmRequest"];
export type PromoteResponse = S["PromoteResponse"];
// ADR-012: model kataloğu ve sohbetten görev.
export type ModelCatalog = S["ModelCatalog"];
export type ProviderModels = S["ProviderModels"];
export type ModelOption = S["ModelOption"];
export type ProviderModelHealth = ProviderModels["health"];
export type SessionTask = S["SessionTask"];
export type StartTaskRequest = S["StartTaskRequest"];
export type StartTaskResponse = S["StartTaskResponse"];
export type TaskProposal = E["TaskProposal"];
export type TaskStarted = E["TaskStarted"];

/** Oturum WS olay zarfı (events.gen.ts). `payload` türe göre `sessionWs.ts`'te okunur. */
export type SessionEvent = Omit<E["SessionEvent"], "payload" | "seq"> & {
  seq: number | null;
  payload: Record<string, unknown>;
};
export type SessionEventType = SessionEvent["type"];
export type SessionHello = E["SessionHello"];
export type SessionPing = E["SessionPing"];
