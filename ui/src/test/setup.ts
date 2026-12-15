import "@testing-library/jest-dom/vitest";
import { beforeEach } from "vitest";
import { applyLocale, setFallbackLocale } from "../i18n";

// Mevcut testler Türkçe metin doğrular: test varsayılanı `tr`. Üretim varsayılanı `en`
// (i18n testleri `setFallbackLocale("en")` ya da `aios.locale` ile kendi dilini seçer).
beforeEach(() => {
  setFallbackLocale("tr");
  applyLocale("tr", false);
});
