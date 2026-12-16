// İngilizce render yardımcıları: test varsayılanı `tr`; `useEnglish()` çağıran describe bloğu `en` kullanır.
import { beforeEach, expect } from "vitest";
import { applyLocale, setFallbackLocale } from "../i18n";

/** Ham çeviri anahtarı sızıntısı (ör. `session.promote.initGit`). */
export const RAW_KEY =
  /(shell|build|session|lab|system|connections|folderPicker|quickOpen|projects)\.[a-zA-Z]+\./;
const TR_CHARS = /[ğüşöçıİĞÜŞÖÇ]/;

/** Çağrıldığı describe bloğundaki her test için etkin dili `en` yapar (setup.ts'in `tr`'sinden sonra). */
export function useEnglish(): void {
  beforeEach(() => {
    setFallbackLocale("en");
    applyLocale("en", false);
  });
}

/** Görünen metin + erişilebilir adlar/yer tutucular: ham anahtar ve Türkçe harf yok. */
export function expectEnglishUi(root: HTMLElement = document.body, allow: readonly string[] = []): void {
  const attrs = [...root.querySelectorAll("[aria-label],[title],[placeholder]")]
    .flatMap((e) => [e.getAttribute("aria-label"), e.getAttribute("title"), e.getAttribute("placeholder")])
    .join(" | ");
  let all = `${root.textContent ?? ""} | ${attrs}`;
  for (const a of allow) all = all.split(a).join("");
  expect(all).not.toMatch(RAW_KEY);
  expect(all).not.toMatch(TR_CHARS);
}
