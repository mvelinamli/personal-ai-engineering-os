// Basit unified diff ayrıştırıcısı: her satırı türüne göre sınıflar ve satır numarası verir.

export type DiffLineKind = "file" | "meta" | "hunk" | "add" | "del" | "context" | "note";

export interface DiffLine {
  kind: DiffLineKind;
  text: string;
  oldNo?: number;
  newNo?: number;
}

export interface DiffFile {
  path: string;
  added: number;
  deleted: number;
  lines: DiffLine[];
}

const HUNK_RE = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

const C_ESCAPES: Record<string, number> = {
  a: 7, b: 8, f: 12, n: 10, r: 13, t: 9, v: 11, '"': 34, "\\": 92,
};

/** Git'in C-tarzı tırnaklı yolunu (`"b/\304\237 x"`) çözer; sekizlik baytlar UTF-8'dir.
 *  `s[start]` açılış tırnağı olmalı. Dönüş: çözülmüş metin ve kapanış tırnağından sonraki indeks. */
export function unquoteCPath(s: string, start = 0): { value: string; end: number } | null {
  if (s[start] !== '"') return null;
  const bytes: number[] = [];
  const enc = new TextEncoder();
  let i = start + 1;
  while (i < s.length) {
    const ch = s[i]!;
    if (ch === '"') return { value: new TextDecoder().decode(new Uint8Array(bytes)), end: i + 1 };
    if (ch === "\\") {
      const nx = s[i + 1];
      if (nx === undefined) return null;
      const oct = /^[0-7]{3}/.exec(s.slice(i + 1, i + 4));
      if (oct) {
        bytes.push(parseInt(oct[0], 8) & 0xff);
        i += 4;
        continue;
      }
      const code = C_ESCAPES[nx];
      bytes.push(code ?? nx.charCodeAt(0));
      i += 2;
      continue;
    }
    // tırnaklı metinde ham ASCII dışı karakter (quotepath=false + özel karakter) olabilir
    const cp = s.codePointAt(i)!;
    const chStr = String.fromCodePoint(cp);
    bytes.push(...enc.encode(chStr));
    i += chStr.length;
  }
  return null;
}

/** `--- a/x` / `+++ b/x` / `rename to x` satırındaki yolu çözer: tırnaklıysa çöz, değilse git'in
 *  boşluklu yollara eklediği sondaki TAB'ı kırp; `a/`/`b/` önekini at. /dev/null için null. */
export function parseHeaderPath(raw: string, prefix: "a/" | "b/" | "" = ""): string | null {
  let p: string;
  if (raw.startsWith('"')) {
    const q = unquoteCPath(raw);
    if (!q) return null;
    p = q.value;
  } else {
    p = raw.replace(/\t$/, "");
  }
  if (p === "/dev/null") return null;
  if (prefix && p.startsWith(prefix)) p = p.slice(prefix.length);
  return p;
}

/** "diff --git a/x b/x" → b tarafındaki yol (tırnaklı, boşluklu ve karışık biçimler). */
export function pathFromGitHeader(line: string): string {
  const rest = line.replace(/^diff --git /, "");
  // a tarafı tırnaklıysa: çöz, kalan " b/..." b tarafıdır.
  if (rest.startsWith('"')) {
    const a = unquoteCPath(rest);
    if (a && rest[a.end] === " ") {
      const b = parseHeaderPath(rest.slice(a.end + 1), "b/");
      if (b) return b;
    }
  }
  // b tarafı tırnaklı (a düz): son ` "` noktasından sona kadar çözülebilen tırnaklı metin.
  if (rest.endsWith('"')) {
    for (let i = rest.indexOf(' "'); i !== -1; i = rest.indexOf(' "', i + 1)) {
      const b = unquoteCPath(rest, i + 1);
      if (b && b.end === rest.length) return b.value.replace(/^b\//, "");
    }
  }
  // İkisi de düz: yeniden adlandırma yoksa "a/P b/P" simetriktir (P boşluk içerebilir).
  if (rest.startsWith("a/") && rest.length % 2 === 1) {
    const half = (rest.length - 1) / 2;
    const a = rest.slice(2, half);
    if (rest.slice(half) === ` b/${a}`) return a;
  }
  const k = rest.lastIndexOf(" b/");
  return k >= 0 ? rest.slice(k + 3) : rest;
}

export function parseUnifiedDiff(text: string): DiffFile[] {
  const files: DiffFile[] = [];
  let cur: DiffFile | null = null;
  let oldNo = 0;
  let newNo = 0;
  let inHunk = false;

  const ensure = (path: string): DiffFile => {
    if (!cur) {
      cur = { path, added: 0, deleted: 0, lines: [] };
      files.push(cur);
    }
    return cur;
  };

  const raw = text.replace(/\r\n/g, "\n").split("\n");
  if (raw.length > 0 && raw[raw.length - 1] === "") raw.pop();

  for (const line of raw) {
    if (line.startsWith("diff --git ")) {
      cur = { path: pathFromGitHeader(line), added: 0, deleted: 0, lines: [] };
      files.push(cur);
      cur.lines.push({ kind: "file", text: line });
      inHunk = false;
      continue;
    }
    if (!inHunk && (line.startsWith("--- ") || line.startsWith("+++ "))) {
      const isNew = line.startsWith("+++ ");
      const p = parseHeaderPath(line.slice(4), isNew ? "b/" : "a/");
      const f = ensure(p ?? "(dosya)");
      if (isNew && p) f.path = p;
      f.lines.push({ kind: "meta", text: line });
      continue;
    }
    if (!inHunk && cur && line.startsWith("rename to ")) {
      const p = parseHeaderPath(line.slice("rename to ".length));
      if (p) (cur as DiffFile).path = p;
    }
    const h = HUNK_RE.exec(line);
    if (h) {
      const f = ensure("(dosya)");
      oldNo = Number(h[1]);
      newNo = Number(h[2]);
      inHunk = true;
      f.lines.push({ kind: "hunk", text: line });
      continue;
    }
    const f = ensure("(dosya)");
    if (!inHunk) {
      f.lines.push({ kind: "meta", text: line });
    } else if (line.startsWith("+")) {
      f.added += 1;
      f.lines.push({ kind: "add", text: line, newNo: newNo++ });
    } else if (line.startsWith("-")) {
      f.deleted += 1;
      f.lines.push({ kind: "del", text: line, oldNo: oldNo++ });
    } else if (line.startsWith("\\")) {
      f.lines.push({ kind: "note", text: line });
    } else {
      f.lines.push({ kind: "context", text: line, oldNo: oldNo++, newNo: newNo++ });
    }
  }
  return files;
}

export const DIFF_LINE_CLASS: Record<DiffLineKind, string> = {
  file: "bg-zinc-800 text-zinc-100 font-semibold",
  meta: "text-zinc-500",
  hunk: "bg-sky-950/60 text-sky-300",
  add: "bg-emerald-950/60 text-emerald-300",
  del: "bg-rose-950/60 text-rose-300",
  context: "text-zinc-300",
  note: "text-zinc-500 italic",
};
