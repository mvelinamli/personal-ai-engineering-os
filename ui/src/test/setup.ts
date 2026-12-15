import "@testing-library/jest-dom/vitest";
import { beforeEach } from "vitest";
import { applyLocale, setFallbackLocale } from "../i18n";

// Mevcut testler Türkçe metin doğrular: test varsayılanı `tr`. Üretim varsayılanı `en`
// (i18n testleri `setFallbackLocale("en")` ya da `aios.locale` ile kendi dilini seçer).
beforeEach(() => {
  // Kabuk düzeni (sekmeler, boyutlar) localStorage'da kalıcıdır: testler birbirini etkilemesin.
  localStorage.clear();
  // jsdom varsayılanı 1024px: kabuk kırılımlarının (< 1200 sol panel gizli) altında kalır; testler geniş pencereyle başlar.
  Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 1440 });
  Object.defineProperty(window, "innerHeight", { configurable: true, writable: true, value: 900 });
  setFallbackLocale("tr");
  applyLocale("tr", false);
});
