// Küçük, bağımlılıksız i18n çekirdeği: etkin dil modül düzeyinde tutulur (React dışı kodun da
// çevirebilmesi için); `I18nProvider` değişimde bileşenleri yeniden çizdirir.
import { en, type MessageKey } from "./en";
import { tr } from "./tr";

export type Locale = "en" | "tr";
export const LOCALES: readonly Locale[] = ["en", "tr"];
export const LOCALE_STORAGE_KEY = "aios.locale";
/** Her dilin kendi dilindeki adı (dil seçici ve komutlar için). */
export const LOCALE_NAME: Record<Locale, string> = { en: "English", tr: "Türkçe" };

const DICTS: Record<Locale, Record<string, string>> = { en, tr };
const BCP47: Record<Locale, string> = { en: "en-US", tr: "tr-TR" };

export type Params = Readonly<Record<string, string | number>>;
/** Saklanan çeviri başvurusu: durumda anahtar + parametre tutulur, metin çizimde (dile göre) üretilir. */
export interface MsgRef {
  readonly key: MessageKey;
  readonly params?: Params;
}
/** `.one` / `.other` çoğul çiftlerinin taban anahtarları (`tn` için). */
export type PluralKey = MessageKey extends infer K ? (K extends `${infer B}.other` ? B : never) : never;

let fallback: Locale = "en";
let current: Locale | null = null;

/** Kayıtlı dil yoksa kullanılacak varsayılan (üretimde `en`; testler `tr` seçer). */
export function setFallbackLocale(l: Locale): void {
  fallback = l;
  current = null;
}

export function isLocale(v: unknown): v is Locale {
  return v === "en" || v === "tr";
}

export function readStoredLocale(): Locale {
  try {
    const v = localStorage.getItem(LOCALE_STORAGE_KEY);
    if (isLocale(v)) return v;
  } catch {
    /* depolama yok: varsayılan */
  }
  return fallback;
}

export function getLocale(): Locale {
  if (current === null) current = readStoredLocale();
  return current;
}

/** Etkin dili değiştirir (kalıcılaştırma ve `lang` özniteliği dahil). */
export function applyLocale(l: Locale, persist = true): void {
  current = l;
  if (typeof document !== "undefined") document.documentElement.lang = l;
  if (!persist) return;
  try {
    localStorage.setItem(LOCALE_STORAGE_KEY, l);
  } catch {
    /* depolama yok: yalnız bellekte */
  }
}

export function interpolate(msg: string, params?: Params): string {
  if (!params) return msg;
  return msg.replace(/\{(\w+)\}/g, (m, k: string) => (k in params ? String(params[k]) : m));
}

export function translate(key: MessageKey, params?: Params): string {
  return interpolate(DICTS[getLocale()][key] ?? en[key], params);
}

/** Çoğul: `${base}.one` (n = 1) ya da `${base}.other`; `{n}` otomatik doldurulur. */
export function translatePlural(base: PluralKey, n: number, params?: Params): string {
  const form = new Intl.PluralRules(BCP47[getLocale()]).select(n) === "one" ? "one" : "other";
  return translate(`${base}.${form}` as MessageKey, { n, ...params });
}

export function msgText(r: MsgRef): string {
  return translate(r.key, r.params);
}

export type TFn = typeof translate;
export type TnFn = typeof translatePlural;

export function intlLocale(): string {
  return BCP47[getLocale()];
}

export function formatNumber(n: number, opts?: Intl.NumberFormatOptions): string {
  return n.toLocaleString(intlLocale(), opts);
}

export function formatDateTime(d: Date | string | number): string {
  const date = d instanceof Date ? d : new Date(d);
  return Number.isNaN(date.getTime()) ? String(d) : date.toLocaleString(intlLocale());
}
