// Sezgisel koruma: i18n/ dışındaki üretim kodunda (yorumlar hariç) Türkçeye özgü harf içeren
// metin sabiti kalmamalı; kullanıcıya görünen her metin sözlüklerden gelir.
import { describe, expect, it } from "vitest";

const TR_CHARS = /[ğüşöçıİĞÜŞÖÇ]/;

/** Aramada her iki dilde eşleşsin diye bilerek Türkçe bırakılan Cmd+K anahtar sözcükleri ve dil adları. */
const ALLOWED_LINE = /keywords|replace\(\/ı\/g|LOCALE_NAME|\bDil: /;

// Üretim kaynakları (ham metin); i18n/, test/, testler ve üretilmiş dosyalar hariç.
const SOURCES = import.meta.glob<string>(
  ["../**/*.{ts,tsx}", "!../i18n/**", "!../test/**", "!../**/*.test.*", "!../**/*.gen.ts"],
  { query: "?raw", import: "default", eager: true },
);

/** Satır/blok/JSX yorumlarını boşaltır (dizge içindeki `//` gibi durumlar için kaba bir sezgi yeter). */
function stripComments(src: string): string {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .split("\n")
    .map((l) => l.replace(/(^|[^:"'`\\])\/\/.*$/, "$1"))
    .join("\n");
}

describe("Türkçe metin sabiti koruması", () => {
  it("i18n/ dışındaki kodda Türkçe harfli metin sabiti yok", () => {
    const offenders: string[] = [];
    expect(Object.keys(SOURCES).length).toBeGreaterThan(20);
    for (const [file, src] of Object.entries(SOURCES)) {
      stripComments(src)
        .split("\n")
        .forEach((line, i) => {
          if (TR_CHARS.test(line) && !ALLOWED_LINE.test(line)) offenders.push(`${file}:${i + 1}: ${line.trim()}`);
        });
    }
    expect(offenders).toEqual([]);
  });
});
