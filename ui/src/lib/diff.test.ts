import { describe, expect, it } from "vitest";
import { parseHeaderPath, parseUnifiedDiff, pathFromGitHeader, unquoteCPath } from "./diff";

const SAMPLE = `diff --git a/src/a.py b/src/a.py
index 111..222 100644
--- a/src/a.py
+++ b/src/a.py
@@ -1,3 +1,4 @@
 import os
-x = 1
+x = 2
+y = 3
 print(x)
\\ No newline at end of file
diff --git a/new.txt b/new.txt
new file mode 100644
--- /dev/null
+++ b/new.txt
@@ -0,0 +1 @@
+merhaba
`;

describe("parseUnifiedDiff", () => {
  it("dosyaları, sayaçları ve satır türlerini ayrıştırır", () => {
    const files = parseUnifiedDiff(SAMPLE);
    expect(files.map((f) => [f.path, f.added, f.deleted])).toEqual([
      ["src/a.py", 2, 1],
      ["new.txt", 1, 0],
    ]);
    const kinds = files[0]!.lines.map((l) => l.kind);
    expect(kinds).toEqual(["file", "meta", "meta", "meta", "hunk", "context", "del", "add", "add", "context", "note"]);
  });

  it("satır numaralarını hunk başlığından yürütür", () => {
    const lines = parseUnifiedDiff(SAMPLE)[0]!.lines;
    const ctx = lines.filter((l) => l.kind === "context");
    expect(ctx.map((l) => [l.oldNo, l.newNo])).toEqual([
      [1, 1],
      [3, 4],
    ]);
    expect(lines.find((l) => l.kind === "del")?.oldNo).toBe(2);
    expect(lines.filter((l) => l.kind === "add").map((l) => l.newNo)).toEqual([2, 3]);
  });

  it("hunk içindeki '--- ' ile başlayan silinen satırı meta sanmaz", () => {
    const d = "--- a/f\n+++ b/f\n@@ -1,1 +1,1 @@\n--- eski\n+++ yeni\n";
    const [f] = parseUnifiedDiff(d);
    expect(f!.path).toBe("f");
    expect([f!.added, f!.deleted]).toEqual([1, 1]);
  });

  it("boş girdi boş liste verir; CRLF'yi tolere eder", () => {
    expect(parseUnifiedDiff("")).toEqual([]);
    expect(parseUnifiedDiff("--- a/f\r\n+++ b/f\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n")[0]!.added).toBe(1);
  });
});

// Gerçek `git diff` çıktısı (git 2.x, core.quotepath=true varsayılanı); TAB'lar `\t` ile korunur.
const GIT_QUOTED = [
  'diff --git "a/q\\"uote.txt" "b/q\\"uote.txt"',
  "new file mode 100644",
  "index 0000000..bca70f3",
  "--- /dev/null",
  '+++ "b/q\\"uote.txt"',
  "@@ -0,0 +1 @@",
  "+q",
  'diff --git "a/tab\\\\there.txt" "b/tab\\\\there.txt"',
  "new file mode 100644",
  "index 0000000..975fbec",
  "--- /dev/null",
  '+++ "b/tab\\\\there.txt"',
  "@@ -0,0 +1 @@",
  "+y",
  'diff --git "a/real\\ttab.txt" "b/real\\ttab.txt"',
  "new file mode 100644",
  "index 0000000..e556b83",
  "--- /dev/null",
  '+++ "b/real\\ttab.txt"',
  "@@ -0,0 +1 @@",
  "+w",
  "diff --git a/with space.txt b/with space.txt",
  "index 7898192..58f424c 100644",
  "--- a/with space.txt\t",
  "+++ b/with space.txt\t",
  "@@ -1 +1,2 @@",
  " a",
  "+z",
  'diff --git "a/\\304\\237\\303\\274\\305\\237 dosya.txt" "b/\\304\\237\\303\\274\\305\\237 dosya.txt"',
  "new file mode 100644",
  "index 0000000..587be6b",
  "--- /dev/null",
  '+++ "b/\\304\\237\\303\\274\\305\\237 dosya.txt"\t',
  "@@ -0,0 +1 @@",
  "+x",
  'diff --git a/with space.txt "b/\\304\\237 yeni.txt"',
  "similarity index 100%",
  "rename from with space.txt",
  'rename to "\\304\\237 yeni.txt"',
  "",
].join("\n");

// Aynı dosya core.quotepath=false ile: ham UTF-8, boşluk yüzünden sonda TAB.
const GIT_UNQUOTED = [
  "diff --git a/ğüş dosya.txt b/ğüş dosya.txt",
  "new file mode 100644",
  "index 0000000..587be6b",
  "--- /dev/null",
  "+++ b/ğüş dosya.txt\t",
  "@@ -0,0 +1 @@",
  "+x",
  "",
].join("\n");

describe("diff yolları (gerçek git çıktısı)", () => {
  it("tırnaklı, kaçışlı, sekizlik UTF-8 ve TAB'lı yolları çözer", () => {
    const files = parseUnifiedDiff(GIT_QUOTED);
    expect(files.map((f) => f.path)).toEqual([
      'q"uote.txt',
      "tab\\there.txt",
      "real\ttab.txt",
      "with space.txt",
      "ğüş dosya.txt",
      "ğ yeni.txt",
    ]);
    expect(files.map((f) => f.added)).toEqual([1, 1, 1, 1, 1, 0]);
  });

  it("quotepath=false biçiminde de aynı yolu verir", () => {
    expect(parseUnifiedDiff(GIT_UNQUOTED).map((f) => f.path)).toEqual(["ğüş dosya.txt"]);
  });

  it("yardımcılar", () => {
    expect(unquoteCPath('"a\\nb\\\\c\\"d"')).toEqual({ value: 'a\nb\\c"d', end: 12 });
    expect(parseHeaderPath("/dev/null")).toBeNull();
    expect(parseHeaderPath("b/x y.txt\t", "b/")).toBe("x y.txt");
    expect(pathFromGitHeader("diff --git a/x b/y")).toBe("y");
    expect(pathFromGitHeader("diff --git a/a b/c b/a b/c")).toBe("a b/c");
    expect(pathFromGitHeader('diff --git "a/\\303\\274" b/plain')).toBe("plain");
  });
});
