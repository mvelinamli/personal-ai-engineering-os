// Dil bağlamı: `useT()` çeviri işlevini, `useLocale()` etkin dili ve değiştiriciyi verir.
// Sağlayıcı kabuğun DIŞINDA (token kapısı / kurulum ekranı dahil) tüm ağacı sarar.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  applyLocale,
  getLocale,
  readStoredLocale,
  translate,
  translatePlural,
  type Locale,
  type TFn,
  type TnFn,
} from "./core";

interface Ctx {
  locale: Locale;
  setLocale: (l: Locale) => void;
}

const I18nContext = createContext<Ctx | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(() => {
    const l = readStoredLocale();
    applyLocale(l, false); // modül düzeyi dil ilk çizimden önce hazır olsun
    return l;
  });
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);
  const setLocale = useCallback((l: Locale) => {
    applyLocale(l); // modül düzeyi dil, yeniden çizimden ÖNCE güncellenir
    setLocaleState(l);
  }, []);
  const value = useMemo(() => ({ locale, setLocale }), [locale, setLocale]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

/** Etkin dil + değiştirici (sağlayıcısız kullanımda yalnız okunur). */
export function useLocale(): Ctx {
  const ctx = useContext(I18nContext);
  return ctx ?? { locale: getLocale(), setLocale: (l) => applyLocale(l) };
}

/** Çeviri işlevi; dil değişince bileşeni yeniden çizdirir. */
export function useT(): TFn {
  useLocale();
  return translate;
}

/** Çoğul çeviri işlevi (`tn("run.count", n)`). */
export function useTn(): TnFn {
  useLocale();
  return translatePlural;
}
