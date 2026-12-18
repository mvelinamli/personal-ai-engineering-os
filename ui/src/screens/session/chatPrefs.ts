// Sohbet paneli tercihleri ve model kataloğu yardımcıları (ADR-012 D2, D5). Saf işlevler + localStorage
// (try/catch: depolama kapalıysa yalnız oturum boyunca/bellekte).
import type { ModelCatalog, ModelOption, ProviderModels } from "../../api/types";

export interface ModelChoice {
  provider: string;
  /** Oturuma gönderilen değer: `ModelOption.alias`. */
  model: string;
}

export const LAST_MODEL_KEY = "aios.chat.lastModel";
export const DISMISSED_TASKS_KEY = "aios.chat.dismissedTasks";
const DISMISSED_MAX = 200;

export function readLastModel(): ModelChoice | null {
  try {
    const raw = localStorage.getItem(LAST_MODEL_KEY);
    if (!raw) return null;
    const v: unknown = JSON.parse(raw);
    if (typeof v !== "object" || v === null) return null;
    const o = v as Record<string, unknown>;
    return typeof o.provider === "string" && o.provider && typeof o.model === "string" && o.model
      ? { provider: o.provider, model: o.model }
      : null;
  } catch {
    return null;
  }
}

export function writeLastModel(c: ModelChoice): void {
  try {
    localStorage.setItem(LAST_MODEL_KEY, JSON.stringify(c));
  } catch {
    /* depolama kapalı */
  }
}

/** Yoksayılan öneriler: yalnız UI durumu (sunucuya gitmez). Bellek içi kopya depolama kapalıyken de çalışır. */
let dismissedMem: string[] | null = null;

export function readDismissed(): string[] {
  if (dismissedMem) return dismissedMem;
  try {
    const v: unknown = JSON.parse(localStorage.getItem(DISMISSED_TASKS_KEY) ?? "[]");
    dismissedMem = Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    dismissedMem = [];
  }
  return dismissedMem;
}

export function setDismissed(proposalId: string, on: boolean): string[] {
  const cur = readDismissed().filter((x) => x !== proposalId);
  const next = on ? [...cur, proposalId].slice(-DISMISSED_MAX) : cur;
  dismissedMem = next;
  try {
    localStorage.setItem(DISMISSED_TASKS_KEY, JSON.stringify(next));
  } catch {
    /* depolama kapalı: bellek içi kalır */
  }
  return next;
}

/** Testler için bellek kopyasını sıfırlar. */
export function resetDismissedCache(): void {
  dismissedMem = null;
}

export interface PickerOption {
  /** DOM kimliği için kararlı anahtar. */
  key: string;
  provider: string;
  option: ModelOption;
  disabled: boolean;
}

export interface PickerGroup {
  provider: ProviderModels;
  options: PickerOption[];
}

export interface PickerSection {
  kind: ProviderModels["kind"];
  groups: PickerGroup[];
}

const norm = (s: string) => s.toLocaleLowerCase("en").normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/ı/g, "i");

/** Arama + gruplama: önce abonelikler, sonra yereller; sağlayıcı sırası katalogdaki gibi. Çevrimdışı
 *  sağlayıcının seçenekleri devre dışıdır ama grup (hatasıyla) görünür. */
export function buildSections(catalog: ModelCatalog | null, query: string): PickerSection[] {
  const q = norm(query.trim());
  const sections: PickerSection[] = [];
  for (const kind of ["subscription", "local"] as const) {
    const groups: PickerGroup[] = [];
    for (const p of catalog?.providers ?? []) {
      if (p.kind !== kind) continue;
      const models = p.models ?? [];
      const providerHit = !q || norm(p.provider).includes(q);
      const hits = providerHit
        ? models
        : models.filter((m) => [m.label, m.alias, m.model_id].some((x) => norm(x).includes(q)));
      if (!providerHit && hits.length === 0) continue;
      groups.push({
        provider: p,
        options: hits.map((m) => ({
          key: `${p.provider}::${m.alias}`,
          provider: p.provider,
          option: m,
          disabled: p.health === "offline",
        })),
      });
    }
    if (groups.length) sections.push({ kind, groups });
  }
  return sections;
}

export function enabledOptions(sections: readonly PickerSection[]): PickerOption[] {
  return sections.flatMap((s) => s.groups.flatMap((g) => g.options.filter((o) => !o.disabled)));
}

export function findProvider(catalog: ModelCatalog | null, provider: string): ProviderModels | null {
  return catalog?.providers?.find((p) => p.provider === provider) ?? null;
}

export function findOption(catalog: ModelCatalog | null, c: ModelChoice | null): ModelOption | null {
  if (!c) return null;
  const p = findProvider(catalog, c.provider);
  return p?.models?.find((m) => m.alias === c.model || m.model_id === c.model) ?? null;
}

/** Gönderimden önce kısa oturum başlığı: ilk boş olmayan satır, en çok 60 karakter. */
export function titleFromMessage(text: string): string {
  const line = text.split("\n").find((l) => l.trim())?.trim() ?? "";
  return line.length > 60 ? `${line.slice(0, 59)}…` : line;
}

/** Katalogdaki varsayılan seçenek (`ModelOption.default`; daemon `chat_default` profili): yeni sohbette
 *  seçim yokken seçicinin etiketi ve aile uyarısı buna göre çözülür. */
export function findDefault(catalog: ModelCatalog | null): ModelChoice | null {
  for (const p of catalog?.providers ?? []) {
    const m = (p.models ?? []).find((x) => x.default);
    if (m) return { provider: p.provider, model: m.alias };
  }
  return null;
}

/** Yeni sohbetin bağlanacağı proje (ADR-013 D4): etkin proje (kayıtlıysa), yoksa kayıtlı ilk proje, yoksa null. */
export function resolveSessionProject<P extends { id: string }>(
  activeProjectId: string | null | undefined,
  projects: readonly P[],
): P | null {
  return projects.find((p) => p.id === activeProjectId) ?? projects[0] ?? null;
}
