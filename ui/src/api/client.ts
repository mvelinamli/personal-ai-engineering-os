// REST istemcisi: Bearer token, ApiError ayrıştırma. Orkestrasyon mantığı YOK; yalnız uç çağrıları.
import { t, type MsgRef } from "../i18n";
import type {
  ProviderCheck,
  ProviderDetection,
  ProviderList,
  ProviderMutation,
  ProviderUpsert,
  ApiError,
  ApplyFindingResponse,
  ChangeModelRequest,
  ModelCatalog,
  SessionTask,
  StartTaskRequest,
  StartTaskResponse,
  CreateSessionRequest,
  DecisionLedger,
  LedgerRevisionInfo,
  PromoteConfirmRequest,
  PromotePlan,
  PromotePrepareRequest,
  PromoteResponse,
  Session,
  SessionMode,
  SessionSnapshot,
  SessionStatus,
  SessionUsage,
  TurnAccepted,
  UpdateSessionRequest,
  ChatTurn,
  LabExecutionsResponse,
  LabModelRow,
  LabModelsResponse,
  AdvisorAnalyzeRequest,
  AdvisorReport,
  BenchmarkPage,
  BenchmarkRun,
  BenchmarkRequest,
  LabStatsSnapshot,
  PolicyApplyRequest,
  PolicyApplyResponse,
  PolicyDocument,
  PolicyRevisionList,
  PolicyRollbackRequest,
  ShadowExperimentPage,
  ShadowStatusResponse,
  ShadowToggleRequest,
  BootstrapResult,
  DoctorReport,
  PlanApproveBody,
  PlanReviseBody,
  ProjectCreate,
  ProjectInfo,
  ProjectFile,
  ProjectSearch,
  ProjectFileList,
  FsListing,
  ProjectTree,
  ProjectInitRequest,
  ProjectInitResult,
  ProviderHealthList,
  ProviderHealthView,
  SystemHealth,
  RunActionResponse,
  RunSnapshot,
  RunState,
  RunSummary,
  StartRunResponse,
  TaskDiffResponse,
  TaskResolveBody,
} from "./types";

export const DEFAULT_BASE_URL = "http://127.0.0.1:7337";
const TOKEN_KEY = "aios.token";

export function baseUrl(): string {
  return (import.meta.env.VITE_AIOS_BASE_URL || DEFAULT_BASE_URL).replace(/\/+$/, "");
}

// Token kaynağı sırası: (1) kullanıcının yapıştırdığı değer — sessionStorage'da (sekme kapanınca
// silinir; localStorage'a bilerek YAZILMAZ), (2) yalnız geliştirmede Vite env VITE_AIOS_TOKEN.
// Env token production build'e GÖMÜLMEZ: `import.meta.env.DEV` build'de `false` olur ve dal atılır.
// 401 sonrası env token bu oturum boyunca yok sayılır (yoksa token kapısı sonsuz döngüye girer).
// Tauri kabuğunda (Faz 5) token `TauriTokenProvider` ile `daemon_token` komutundan otomatik alınır.
const ENV_REJECTED_KEY = "aios.envTokenRejected";

function devEnvToken(): string | undefined {
  return import.meta.env.DEV ? import.meta.env.VITE_AIOS_TOKEN : undefined;
}

function storageGet(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function getToken(): string | null {
  const stored = storageGet(TOKEN_KEY);
  if (stored) return stored;
  const fromEnv = devEnvToken();
  if (fromEnv && storageGet(ENV_REJECTED_KEY) !== "1") return fromEnv;
  return null;
}

export function setToken(token: string): void {
  sessionStorage.setItem(TOKEN_KEY, token.trim());
}

/** 401 sonrası çağrılır: girilen token silinir, env token da oturum boyunca devre dışı kalır. */
export function clearToken(): void {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.setItem(ENV_REJECTED_KEY, "1");
  } catch {
    /* sessionStorage yoksa yapılacak bir şey yok */
  }
}

/** Tüm REST hataları bu sınıfla fırlatılır; `code` daemon'un ApiError.code'udur. */
export class ApiRequestError extends Error implements ApiError {
  readonly status: number;
  readonly code: string;
  /** İstemcinin ürettiği (yerelleştirilebilir) hata: `errText` çizimde etkin dile göre çevirir. */
  readonly i18n: MsgRef | undefined;

  constructor(status: number, code: string, message: string, i18n?: MsgRef) {
    super(message);
    this.i18n = i18n;
    this.name = "ApiRequestError";
    this.status = status;
    this.code = code;
  }

  get isUnauthorized(): boolean {
    return this.status === 401 || this.code === "unauthorized";
  }
}

function isApiError(v: unknown): v is ApiError {
  return (
    typeof v === "object" &&
    v !== null &&
    typeof (v as ApiError).code === "string" &&
    typeof (v as ApiError).message === "string"
  );
}

/** Başarısız yanıttan ApiRequestError üretir (gövde ApiError değilse durum koduna düşer). */
export async function toApiError(res: Response): Promise<ApiRequestError> {
  let body: unknown = null;
  const text = await res.text().catch(() => "");
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (isApiError(body)) return new ApiRequestError(res.status, body.code, body.message);
  const msg = text && text.length < 300 ? text : res.statusText || `HTTP ${res.status}`;
  return new ApiRequestError(res.status, `http_${res.status}`, msg);
}

/** Lab süzgeçleri: proje adı, gün penceresi, politika revizyonu. */
export type LabFilter = {
  project?: string;
  days?: number;
  revision?: string;
};

export type FetchFn = typeof fetch;

/** Token kaynağı. `current()` bellekteki son değeri eşzamanlı verir (WS URL'leri için);
 *  `get()` gerekirse token'ı edinir; `refresh()` (varsa) 401 sonrası token'ı TAZE okur. */
export interface TokenProvider {
  current(): string | null;
  get(): Promise<string | null>;
  /** 401 sonrası taze token; null → yeniden denenmez. Yoksa (tarayıcı) 401 doğrudan bildirilir. */
  refresh?(): Promise<string | null>;
  /** Taze token ile tekrarlanan istek yine 401 aldı: sunucu doğrulanamadı say. */
  reject?(): void;
}

/** Tarayıcı sağlayıcısı: mevcut davranış (sessionStorage → DEV env token). */
export function syncTokenProvider(fn: () => string | null = getToken): TokenProvider {
  return { current: fn, get: async () => fn() };
}

export type TauriAuthState = "idle" | "ok" | "unverified";

export const unverifiedMessage = (): string => t("system.api.unverified");

/** İstemci tarafı yerelleştirilebilir hata (mesaj anında çevrilir; `i18n` çizimde yeniden çevrilir). */
function localError(status: number, code: string, ref: MsgRef): ApiRequestError {
  return new ApiRequestError(status, code, t(ref.key, ref.params), ref);
}

export interface TauriTokenOptions {
  baseUrl?: string;
  fetch?: FetchFn;
  /** Rust `daemon_token` (her çağrıda dosyadan taze okunur). */
  readToken: () => Promise<string>;
  /** Kabul edilen token ya da sıfırlama (null) sonrası çağrılır; değer yalnız bellekte tutulur. */
  onChange?: (token: string | null, state: TauriAuthState) => void;
}

/** Tauri sağlayıcısı (ADR-003 §9 Risk 7): token `daemon_token` ile okunur, önce yetkili uçla
 *  (`GET /api/projects`) doğrulanır; 401 alırsa sunucu "doğrulanamadı" sayılır ve `reset()`
 *  (daemon ready/restart olayı) çağrılana kadar token ona bir daha gönderilmez.
 *  Token yalnız bellekte tutulur: console/DOM/storage'a yazılmaz. */
export class TauriTokenProvider implements TokenProvider {
  private tok: string | null = null;
  private st: TauriAuthState = "idle";
  private inflight: Promise<string | null> | null = null;
  private epoch = 0;
  private readonly base: string;
  private readonly fetchFn: FetchFn;
  private readonly o: TauriTokenOptions;

  constructor(opts: TauriTokenOptions) {
    this.o = opts;
    this.base = (opts.baseUrl ?? baseUrl()).replace(/\/+$/, "");
    this.fetchFn = opts.fetch ?? ((...args) => fetch(...args));
  }

  get state(): TauriAuthState {
    return this.st;
  }

  current(): string | null {
    return this.st === "unverified" ? null : this.tok;
  }

  async get(): Promise<string | null> {
    if (this.st === "unverified") throw unverifiedError();
    if (this.tok) return this.tok;
    return this.acquire();
  }

  /**
   * Taze token ister. Önbellekteki token yalnız yeni token okunup doğrulanınca değişir: daemon
   * geçici kapalıyken (okuma/ağ hatası) eski token korunur ve `current()` onu döndürmeye devam
   * eder. 401 durumunda `reject()` token'ı zaten temizler.
   */
  async refresh(): Promise<string | null> {
    if (this.st === "unverified") return null;
    try {
      return await this.acquire();
    } catch {
      return null;
    }
  }

  reject(): void {
    this.epoch += 1;
    this.inflight = null;
    this.tok = null;
    this.st = "unverified";
    this.o.onChange?.(null, this.st);
  }

  /** Daemon ready/yeniden başlatma: önbellek ve "doğrulanamadı" kararı sıfırlanır. */
  reset(): void {
    this.epoch += 1;
    this.inflight = null;
    this.tok = null;
    this.st = "idle";
  }

  private acquire(): Promise<string | null> {
    if (this.inflight) return this.inflight;
    const epoch = this.epoch;
    const p = this.readAndVerify(epoch).finally(() => {
      if (this.inflight === p) this.inflight = null;
    });
    this.inflight = p;
    return p;
  }

  private async readAndVerify(epoch: number): Promise<string | null> {
    let tok: string;
    try {
      tok = (await this.o.readToken()).trim();
    } catch (exc) {
      // Rust hatası (ör. health yanıt vermedi); token içermez.
      const detail = exc instanceof Error ? exc.message : String(exc);
      throw localError(0, "daemon_unavailable", { key: "system.api.tokenFailed", params: { detail } });
    }
    if (!tok) throw localError(0, "daemon_unavailable", { key: "system.api.tokenEmpty" });
    let res: Response;
    try {
      res = await this.fetchFn(`${this.base}/api/projects`, {
        method: "GET",
        headers: { Accept: "application/json", Authorization: `Bearer ${tok}` },
      });
    } catch (exc) {
      const detail = exc instanceof Error ? exc.message : String(exc);
      throw localError(0, "network", { key: "system.api.unreachable", params: { base: this.base, detail } });
    }
    if (epoch !== this.epoch) {
      // Doğrulama sürerken reset/reject oldu: bu sonuç bayat.
      return this.st === "unverified" ? null : this.acquire();
    }
    if (res.status === 401) {
      this.reject();
      return null;
    }
    if (!res.ok) throw await toApiError(res);
    this.tok = tok;
    this.st = "ok";
    this.o.onChange?.(tok, this.st);
    return tok;
  }
}

function unverifiedError(): ApiRequestError {
  return localError(401, "unverified", { key: "system.api.unverified" });
}

export interface ClientOptions {
  baseUrl?: string;
  /** Eşzamanlı token (tarayıcı/test). `tokenProvider` verilirse yok sayılır. */
  token?: () => string | null;
  tokenProvider?: TokenProvider;
  fetch?: FetchFn;
  onUnauthorized?: () => void;
}

export class ApiClient {
  private readonly base: string;
  private readonly tokens: TokenProvider;
  private readonly fetchFn: FetchFn;
  private readonly onUnauthorized: (() => void) | undefined;

  constructor(opts: ClientOptions = {}) {
    this.base = (opts.baseUrl ?? baseUrl()).replace(/\/+$/, "");
    this.tokens = opts.tokenProvider ?? syncTokenProvider(opts.token ?? getToken);
    this.fetchFn = opts.fetch ?? ((...args) => fetch(...args));
    this.onUnauthorized = opts.onUnauthorized;
  }

  get baseUrl(): string {
    return this.base;
  }

  /** WS 1008 (yetki/origin) gibi REST dışı yetki hatalarında token kapısını açar. */
  notifyUnauthorized(): void {
    this.onUnauthorized?.();
  }

  /** Sağlayıcının bellekteki son token'ı (WS bağlantıları bunu kullanır; 401 sonrası tazelenir). */
  currentToken(): string | null {
    return this.tokens.current();
  }

  async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const raw = await this.raw(method, path, body);
    if (raw.status === 204) return undefined as T;
    const text = await raw.text();
    if (!text) return undefined as T;
    const ctype = raw.headers.get("content-type") ?? "";
    if (ctype.includes("application/json")) return JSON.parse(text) as T;
    return text as T;
  }

  private async raw(method: string, path: string, body?: unknown): Promise<Response> {
    let tok: string | null;
    try {
      tok = await this.tokens.get();
    } catch (exc) {
      if (exc instanceof ApiRequestError && exc.isUnauthorized) this.onUnauthorized?.();
      throw exc;
    }
    let res = await this.send(method, path, body, tok);
    if (res.status === 401 && this.tokens.refresh) {
      // Daemon yeniden başladıysa token değişmiştir: bir kez taze oku, bir kez tekrarla.
      await res.body?.cancel().catch(() => undefined);
      const fresh = await this.tokens.refresh();
      if (fresh) {
        res = await this.send(method, path, body, fresh);
        if (res.status === 401) this.tokens.reject?.();
      }
    }
    if (!res.ok) {
      const err = await toApiError(res);
      if (err.isUnauthorized) this.onUnauthorized?.();
      throw err;
    }
    return res;
  }

  private async send(method: string, path: string, body: unknown, tok: string | null): Promise<Response> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (tok) headers.Authorization = `Bearer ${tok}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    try {
      return await this.fetchFn(`${this.base}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (exc) {
      const detail = exc instanceof Error ? exc.message : String(exc);
      throw localError(0, "network", { key: "system.api.unreachable", params: { base: this.base, detail } });
    }
  }

  // --- projeler ---
  listProjects = () => this.request<ProjectInfo[]>("GET", "/api/projects");
  getProject = (id: string) => this.request<ProjectInfo>("GET", `/api/projects/${enc(id)}`);
  addProject = (body: ProjectCreate) => this.request<ProjectInfo>("POST", "/api/projects", body);
  /** `POST /api/projects/init` (normal mod): `.aios/project.yaml` yazar ve projeyi kaydeder (ADR-009 D9). */
  initProject = (req: ProjectInitRequest) =>
    this.request<ProjectInitResult>("POST", "/api/projects/init", req);
  /** `GET /api/health` (kimliksiz): daemon `setup` (kurulum modu) ya da `normal` modda mı. */
  health = () => this.request<SystemHealth>("GET", "/api/health");
  /** `GET /api/system/doctor` (kurulum modunda da açık): 0 token teşhis raporu. */
  systemDoctor = () => this.request<DoctorReport>("GET", "/api/system/doctor");
  /** `POST /api/system/bootstrap`: eksik ~/.aios yapısını üretir; kurulum modunda süreç içi normal moda geçirir. */
  systemBootstrap = () => this.request<BootstrapResult>("POST", "/api/system/bootstrap");
  // --- sağlayıcı bağlama (ADR-011; kurulum modunda da açık) ---
  /** CLI + yerel sunucu tespiti (0 token). `scanUrls`: elle girilen yerel adresler. */
  systemProvidersDetect = (scanUrls: readonly string[] = []) => {
    const p = new URLSearchParams();
    for (const u of scanUrls) p.append("scan_url", u);
    const q = p.toString();
    return this.request<ProviderDetection>("GET", `/api/system/providers/detect${q ? `?${q}` : ""}`);
  };
  systemProviders = () => this.request<ProviderList>("GET", "/api/system/providers");
  systemProviderUpsert = (body: ProviderUpsert) =>
    this.request<ProviderMutation>("POST", "/api/system/providers", body);
  systemProviderRemove = (name: string) =>
    this.request<ProviderMutation>("DELETE", `/api/system/providers/${enc(name)}`);
  systemProviderCheck = (name: string) =>
    this.request<ProviderCheck>("POST", `/api/system/providers/${enc(name)}/check`);
  /** `GET /api/projects/{id}/tree?path=`: tek dizin seviyesi (salt okunur; ADR-010 D7). */
  projectTree = (id: string, path = "") =>
    this.request<ProjectTree>("GET", `/api/projects/${enc(id)}/tree${qs({ path })}`);
  /** `GET /api/projects/{id}/file?path=`: salt okunur dosya içeriği (ADR-010 D7). */
  projectFile = (id: string, path: string) =>
    this.request<ProjectFile>("GET", `/api/projects/${enc(id)}/file${qs({ path })}`);
  /** `GET /api/projects/{id}/search`: salt okunur içerik araması (ADR-010 D7). */
  projectSearch = (id: string, q: { q: string; path?: string; regex?: boolean; case?: boolean; limit?: number }) =>
    this.request<ProjectSearch>(
      "GET",
      `/api/projects/${enc(id)}/search${qs({ q: q.q, path: q.path, regex: q.regex ? true : undefined, case: q.case ? true : undefined, limit: q.limit })}`,
    );
  // --- klasör seçici / hızlı açma (files bloğu) ---
  /** `GET /api/fs/dirs`: yalnız ev dizini içinde salt okunur klasör listesi (klasör seçici). */
  listDirs = (q: { path?: string; show_hidden?: boolean } = {}) =>
    this.request<FsListing>("GET", `/api/fs/dirs${qs({ path: q.path, show_hidden: q.show_hidden ? true : undefined })}`);
  /** `GET /api/projects/{id}/files?query=`: hızlı açma için dosya yolları. */
  projectFileList = (id: string, q: { query?: string; limit?: number } = {}) =>
    this.request<ProjectFileList>("GET", `/api/projects/${enc(id)}/files${qs({ query: q.query || undefined, limit: q.limit })}`);
  deleteProject = (id: string) => this.request<void>("DELETE", `/api/projects/${enc(id)}`);

  // --- koşular ---
  startRun = (projectId: string, request: string) =>
    this.request<StartRunResponse>("POST", "/api/runs", { project_id: projectId, request });

  /** Gerçek yanıt çıplak `RunSummary[]`'dir (en yeni önce). */
  listRuns = (q: { project_id?: string; state?: RunState } = {}) =>
    this.request<RunSummary[]>("GET", `/api/runs${qs(q)}`);

  snapshot = (runId: string) =>
    this.request<RunSnapshot>("GET", `/api/runs/${enc(runId)}/snapshot`);

  // Karar uçları 202 + RunActionResponse döner; durum WS/snapshot'tan izlenir.
  approvePlan = (runId: string, body: PlanApproveBody = {}) =>
    this.request<RunActionResponse>("POST", `/api/runs/${enc(runId)}/plan/approve`, body);
  revisePlan = (runId: string, feedback: string) =>
    this.request<RunActionResponse>("POST", `/api/runs/${enc(runId)}/plan/revise`, {
      feedback,
    } satisfies PlanReviseBody);
  rejectPlan = (runId: string) =>
    this.request<RunActionResponse>("POST", `/api/runs/${enc(runId)}/plan/reject`);
  resolveTask = (runId: string, taskId: string, body: TaskResolveBody) =>
    this.request<RunActionResponse>(
      "POST",
      `/api/runs/${enc(runId)}/tasks/${enc(taskId)}/resolve`,
      stripNull(body),
    );
  merge = (runId: string) =>
    this.request<RunActionResponse>("POST", `/api/runs/${enc(runId)}/merge`);
  abort = (runId: string) =>
    this.request<RunActionResponse>("POST", `/api/runs/${enc(runId)}/abort`);

  taskDiff = (runId: string, taskId: string) =>
    this.request<TaskDiffResponse>(
      "GET",
      `/api/runs/${enc(runId)}/tasks/${enc(taskId)}/diff`,
    );

  // --- lab ---
  /** Yanıt `{models: LabModelRow[]}`; satır dizisini döndürür. */
  labModels = async (): Promise<LabModelRow[]> =>
    (await this.request<LabModelsResponse>("GET", "/api/lab/models")).models;

  /** Yanıt `{items, total, limit, offset}`. */
  labExecutions = (q: { limit: number; offset: number }) =>
    this.request<LabExecutionsResponse>("GET", `/api/lab/executions${qs(q)}`);

  // --- lab: istatistik / gölge / danışman / politika (ADR-007 D8-D11) ---
  labBenchmarks = () => this.request<BenchmarkPage>("GET", "/api/lab/benchmarks");
  labBenchmarkRun = (body: BenchmarkRequest) =>
    this.request<BenchmarkRun>("POST", "/api/lab/benchmarks", body);
  labStats = (q: LabFilter) => this.request<LabStatsSnapshot>("GET", `/api/lab/stats${qs(q)}`);
  labShadowStatus = () => this.request<ShadowStatusResponse>("GET", "/api/lab/shadow/status");
  labShadow = (q: LabFilter & { limit?: number; offset?: number }) =>
    this.request<ShadowExperimentPage>("GET", `/api/lab/shadow${qs(q)}`);
  labShadowToggle = (body: ShadowToggleRequest) =>
    this.request<PolicyApplyResponse>("POST", "/api/lab/shadow/toggle", body);
  labAdvisorAnalyze = (body: AdvisorAnalyzeRequest) =>
    this.request<AdvisorReport>("POST", "/api/lab/advisor/analyze", body);
  labPolicy = () => this.request<PolicyDocument>("GET", "/api/lab/policy");
  labPolicyRevisions = () => this.request<PolicyRevisionList>("GET", "/api/lab/policy/revisions");
  labPolicyApply = (body: PolicyApplyRequest) =>
    this.request<PolicyApplyResponse>("POST", "/api/lab/policy/apply", body);
  labPolicyRollback = (revision: string, body: PolicyRollbackRequest) =>
    this.request<PolicyApplyResponse>("POST", `/api/lab/policy/rollback/${enc(revision)}`, body);

  // --- ASK/DESIGN oturumları (ADR-008 D11) ---
  createSession = (body: CreateSessionRequest) =>
    this.request<Session>("POST", "/api/sessions", stripNull(body));
  listSessions = (
    q: { mode?: SessionMode; project_id?: string; status?: SessionStatus; drafts_only?: boolean; limit?: number } = {},
  ) => this.request<Session[]>("GET", `/api/sessions${qs(q)}`);
  sessionUsage = (days = 7) => this.request<SessionUsage>("GET", `/api/sessions/usage${qs({ days })}`);
  getSession = (id: string) => this.request<Session>("GET", `/api/sessions/${enc(id)}`);
  updateSession = (id: string, body: UpdateSessionRequest) =>
    this.request<Session>("PATCH", `/api/sessions/${enc(id)}`, body);
  deleteSession = (id: string) => this.request<void>("DELETE", `/api/sessions/${enc(id)}`);
  sessionSnapshot = (id: string, turnLimit = 50) =>
    this.request<SessionSnapshot>("GET", `/api/sessions/${enc(id)}/snapshot${qs({ turn_limit: turnLimit })}`);
  sessionTurns = (id: string, q: { before_idx?: number; limit?: number } = {}) =>
    this.request<ChatTurn[]>("GET", `/api/sessions/${enc(id)}/turns${qs(q)}`);
  sendTurn = (id: string, content: string) =>
    this.request<TurnAccepted>("POST", `/api/sessions/${enc(id)}/turns`, { content });
  cancelTurn = (id: string) => this.request<Session>("POST", `/api/sessions/${enc(id)}/turns/cancel`);
  changeModel = (id: string, body: ChangeModelRequest) =>
    this.request<Session>("PATCH", `/api/sessions/${enc(id)}/model`, body);
  /** `GET /api/models` (ADR-012 D1): sağlayıcı × model kataloğu; yerel modeller canlı keşfedilir. */
  models = () => this.request<ModelCatalog>("GET", "/api/models");
  sessionTasks = (id: string) => this.request<SessionTask[]>("GET", `/api/sessions/${enc(id)}/tasks`);
  /** `POST /api/sessions/{id}/tasks` (ADR-012 D4): `proposal_id`, `turn_id` ya da `request` (tam biri). */
  startSessionTask = (id: string, body: StartTaskRequest) =>
    this.request<StartTaskResponse>("POST", `/api/sessions/${enc(id)}/tasks`, body);
  /** Defter yoksa `null` döner. */
  sessionLedger = (id: string) =>
    this.request<DecisionLedger | null>("GET", `/api/sessions/${enc(id)}/ledger`);
  ledgerRevisions = (id: string) =>
    this.request<LedgerRevisionInfo[]>("GET", `/api/sessions/${enc(id)}/ledger/revisions`);
  revertLedger = (id: string, revision: number) =>
    this.request<DecisionLedger>("POST", `/api/sessions/${enc(id)}/ledger/revert`, { revision });
  /** 202: eleştiri kartı `session.critique_ready` olayıyla gelir. */
  startCritique = (id: string) => this.request<unknown>("POST", `/api/sessions/${enc(id)}/critique`);
  applyFinding = (id: string, critiqueId: string, findingIndex: number) =>
    this.request<ApplyFindingResponse>(
      "POST",
      `/api/sessions/${enc(id)}/critiques/${enc(critiqueId)}/apply`,
      { finding_index: findingIndex },
    );
  promotePrepare = (id: string, body: PromotePrepareRequest) =>
    this.request<PromotePlan>("POST", `/api/sessions/${enc(id)}/promote/prepare`, body);
  promoteConfirm = (id: string, body: PromoteConfirmRequest) =>
    this.request<PromoteResponse>("POST", `/api/sessions/${enc(id)}/promote/confirm`, body);

  // --- sağlayıcı sağlığı (ADR-006 D9) ---
  providersHealth = () => this.request<ProviderHealthList>("GET", "/api/providers/health");
  /** Devreyi elle `closed` yapar; güncel görünümü döner (404: bilinmeyen sağlayıcı). */
  resetProvider = (provider: string) =>
    this.request<ProviderHealthView>("POST", `/api/providers/${enc(provider)}/reset`);
}

function enc(s: string): string {
  return encodeURIComponent(s);
}

export function qs(q: Record<string, string | number | boolean | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

function stripNull<T extends object>(o: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== ""),
  ) as Partial<T>;
}
