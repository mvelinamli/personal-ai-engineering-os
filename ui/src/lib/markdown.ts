// Küçük, bağımlılıksız Markdown ayrıştırıcı (ADR-012 D5, R5): sohbet yanıtları için başlık, paragraf,
// liste, alıntı, yatay çizgi ve çitli kod blokları; satır içi `kod`, **kalın**, *eğik*, [bağlantı](url).
// HTML üretmez (yalnız veri yapısı); çizim React öğeleriyle yapılır, ham HTML hiçbir zaman yorumlanmaz.
//
// ` ```aios-task ` (ya da 4+ backtick) çitli blok `task` bloğu olur (daemon `session/task_proposal.py` ile
// aynı kural): ilk boş olmayan satır başlık, kalanı tanım. 3 backtick'li dış çitte bilgi dizgeli iç
// açılış (` ```python `) izlenir. Kapanmamış blok `closed: false` döner (akış sürerken).

export type Inline =
  | { k: "text"; v: string }
  | { k: "code"; v: string }
  | { k: "strong"; c: Inline[] }
  | { k: "em"; c: Inline[] }
  | { k: "link"; c: Inline[]; href: string };

export type Block =
  | { kind: "heading"; level: number; text: string }
  /** `plain`: aşırı uzun satır; satır içi biçim uygulanmaz. */
  | { kind: "para"; text: string; plain?: true }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "quote"; text: string }
  | { kind: "hr" }
  | { kind: "code"; lang: string; code: string; closed: boolean }
  | { kind: "task"; title: string; body: string; closed: boolean };

/** Bu uzunluğu aşan satır blok/satır içi ayrıştırmaya girmez: düz metin paragrafı olur (M1). */
export const MAX_LINE_CHARS = 20_000;
/** Satır içi iç içe biçim derinliği üst sınırı (daha derini düz metin). */
const MAX_INLINE_DEPTH = 4;

// Tüm desenler doğrusal: çapalı, ardışık niceleyiciler örtüşmez ya da `[\s\S]*$` ile hiç geri izlemez
// (ReDoS yok; P2-F M1). Bilgi dizgesi, başlık sonu ve yatay çizgi kodla doğrulanır.
const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})([\s\S]*)$/;
const CLOSE = /^ {0,3}(`{3,}|~{3,})[ \t]*$/;
const HEADING = /^ {0,3}(#{1,6})[ \t]([\s\S]*)$/;
const UL = /^ {0,3}[-*+][ \t]+([\s\S]*)$/;
const OL = /^ {0,3}\d{1,9}[.)][ \t]+([\s\S]*)$/;
const QUOTE = /^ {0,3}>[ \t]?([\s\S]*)$/;
const TITLE_PREFIX = /^\s{0,3}(?:#{1,6}\s*|(?:ba\u015fl\u0131k|title)\s*:\s*)/i;

/** Baştaki boşluk/sekmeleri atar (yalnız ` ` ve `\t`; daemon `[ \t]*` ile aynı). */
function trimStartSpTab(s: string): string {
  let i = 0;
  while (i < s.length && (s[i] === " " || s[i] === "\t")) i += 1;
  return s.slice(i);
}

function trimSpTab(s: string): string {
  let e = s.length;
  while (e > 0 && (s[e - 1] === " " || s[e - 1] === "\t")) e -= 1;
  return trimStartSpTab(s.slice(0, e));
}

export interface FenceOpen {
  ch: "`" | "~";
  len: number;
  /** Baştaki/sondaki boşluk/sekme atılmış bilgi dizgesi. */
  info: string;
}

/** Çit açılışı (CommonMark): en çok 3 boşluk + 3+ backtick ya da tilde; backtick çitinin bilgi dizgesi
 *  backtick içeremez. Daemon `session/task_proposal.py` aynı kuralı uygular. */
export function fenceOpen(line: string): FenceOpen | null {
  if (line.length > MAX_LINE_CHARS) return null;
  const m = FENCE_OPEN.exec(line);
  if (!m) return null;
  const ch = m[1]![0] as "`" | "~";
  const info = trimSpTab(m[2]!);
  if (ch === "`" && info.includes("`")) return null;
  return { ch, len: m[1]!.length, info };
}

/** ` ```aios-task ` açılışı (bilgi dizgesi tam olarak `aios-task`, büyük/küçük harf duyarsız). */
function taskOpen(f: FenceOpen | null): boolean {
  return !!f && f.ch === "`" && f.info.toLowerCase() === "aios-task";
}

/** 3 backtick'li görev çiti içinde izlenen iç açılış: bilgi dizgeli backtick çiti. */
function innerOpen(f: FenceOpen | null): boolean {
  return !!f && f.ch === "`" && f.info !== "" && !/\s/.test(f.info[0]!);
}

function isClose(line: string, ch: string, len: number): boolean {
  if (line.length > MAX_LINE_CHARS) return false;
  const m = CLOSE.exec(line);
  return !!m && m[1]![0] === ch && m[1]!.length >= len;
}

/** Başlık metni: baştaki boşluklar ve sondaki boşluk/`#` dizisi atılır (eski `(.*?)[ \t#]*$` ile aynı). */
function headingText(rest: string): string {
  let e = rest.length;
  while (e > 0 && (rest[e - 1] === " " || rest[e - 1] === "\t" || rest[e - 1] === "#")) e -= 1;
  return trimStartSpTab(rest.slice(0, e));
}

function isHr(line: string): boolean {
  let i = 0;
  while (i < 3 && line[i] === " ") i += 1;
  const ch = line[i];
  if (ch !== "-" && ch !== "*" && ch !== "_") return false;
  let n = 0;
  for (; i < line.length; i += 1) {
    const c = line[i];
    if (c === ch) n += 1;
    else if (c !== " " && c !== "\t") return false;
  }
  return n >= 3;
}

/** Bir satır blok yapısının başlangıcı mı (liste/alıntı devamını keser): çit ya da görev açılışı. */
function startsFence(line: string): boolean {
  return fenceOpen(line) !== null;
}

function taskFromLines(lines: string[], closed: boolean): Block {
  let i = 0;
  while (i < lines.length && !lines[i]!.trim()) i += 1;
  const title = i < lines.length ? lines[i]!.replace(TITLE_PREFIX, "").trim() : "";
  const body = lines.slice(i + 1).join("\n").trim();
  return { kind: "task", title, body, closed };
}

export function parseMarkdown(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  const out: Block[] = [];
  let para: string[] = [];
  const flush = () => {
    if (para.length) out.push({ kind: "para", text: para.join("\n") });
    para = [];
  };
  const long = (l: string) => l.length > MAX_LINE_CHARS;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i]!;
    if (long(line)) {
      // Aşırı uzun satır: yapı aranmaz, satır içi biçim de yok (düz metin).
      flush();
      out.push({ kind: "para", text: line, plain: true });
      i += 1;
      continue;
    }
    const fence = fenceOpen(line);
    if (fence && taskOpen(fence)) {
      flush();
      const len = fence.len;
      const body: string[] = [];
      let inner = 0;
      let closed = false;
      i += 1;
      while (i < lines.length) {
        const l = lines[i]!;
        if (inner > 0) {
          if (isClose(l, "`", inner)) inner = 0;
        } else if (isClose(l, "`", len)) {
          closed = true;
          i += 1;
          break;
        } else if (len === 3) {
          const f = fenceOpen(l);
          if (f && innerOpen(f)) inner = f.len;
        }
        body.push(l);
        i += 1;
      }
      out.push(taskFromLines(body, closed));
      continue;
    }
    if (fence) {
      flush();
      const body: string[] = [];
      let closed = false;
      i += 1;
      while (i < lines.length) {
        if (isClose(lines[i]!, fence.ch, fence.len)) {
          closed = true;
          i += 1;
          break;
        }
        body.push(lines[i]!);
        i += 1;
      }
      const sp = fence.info.search(/\s/);
      out.push({ kind: "code", lang: sp < 0 ? fence.info : fence.info.slice(0, sp), code: body.join("\n"), closed });
      continue;
    }
    if (!line.trim()) {
      flush();
      i += 1;
      continue;
    }
    const h = HEADING.exec(line);
    if (h) {
      flush();
      out.push({ kind: "heading", level: h[1]!.length, text: headingText(h[2]!) });
      i += 1;
      continue;
    }
    if (isHr(line)) {
      flush();
      out.push({ kind: "hr" });
      i += 1;
      continue;
    }
    const ul = UL.exec(line);
    const ol = ul ? null : OL.exec(line);
    if (ul || ol) {
      flush();
      const ordered = !!ol;
      const re = ordered ? OL : UL;
      const items: string[] = [];
      while (i < lines.length) {
        const l = lines[i]!;
        // Çit açılışı listeyi keser (daemon görev ayrıştırıcısıyla aynı: girintili çit de blok başlatır).
        if (long(l) || (items.length && startsFence(l))) break;
        const m = re.exec(l);
        if (m) {
          items.push(m[1]!);
        } else if (l.trim() && /^\s{2,}/.test(l) && items.length) {
          items[items.length - 1] += `\n${l.trim()}`;
        } else break;
        i += 1;
      }
      out.push({ kind: "list", ordered, items });
      continue;
    }
    if (QUOTE.test(line)) {
      flush();
      const q: string[] = [];
      while (i < lines.length) {
        const l = lines[i]!;
        if (long(l)) break;
        const m = QUOTE.exec(l);
        if (!m) break;
        q.push(m[1]!);
        i += 1;
      }
      out.push({ kind: "quote", text: q.join("\n") });
      continue;
    }
    para.push(line);
    i += 1;
  }
  flush();
  return out;
}

/** Görev önerisi (daemon `parse_task_block` ile aynı anlam; parite testleri): metindeki SON kapanmış
 *  `aios-task` bloğunun başlığı ve tanımı. Kapanmamış görev bloğu varsa, başlık ya da tanım boşsa yok. */
export function taskProposalFromBlocks(blocks: readonly Block[]): { title: string; request: string } | null {
  const tasks = blocks.filter((b): b is Extract<Block, { kind: "task" }> => b.kind === "task");
  if (!tasks.length || tasks.some((b) => !b.closed)) return null;
  const last = tasks[tasks.length - 1]!;
  return last.title && last.body ? { title: last.title, request: last.body } : null;
}

/** Bir desenin `from`'dan sonraki ilk konumu; `from` artan çağrılarda önceki sonucu yeniden kullanır
 *  (amortize doğrusal: aynı aralık iki kez taranmaz). */
function finder(text: string, re: RegExp): (from: number) => number {
  let lastFrom = -1;
  let lastRes = -1;
  return (from) => {
    if (lastFrom !== -1 && from >= lastFrom && (lastRes === -1 || lastRes >= from)) return lastRes;
    re.lastIndex = from;
    const m = re.exec(text);
    lastFrom = from;
    lastRes = m ? m.index : -1;
    return lastRes;
  };
}

const LINE_TERM = /[\n\r\u2028\u2029]/;

/**
 * Satır içi ayrıştırma (doğrusal tarayıcı; düzenli ifade geri izlemesi yok, P2-F M1):
 * - `kod`: backtick koşusu tam uzunluğuyla açar; aynı uzunluktaki ilk koşu kapatır (CommonMark).
 *   Eşi olmayan koşu düz metindir.
 * - **kalın** / __kalın__, *eğik*, [metin](hedef): soldan sağa ilk eşleşen; içerik özyinelemeyle
 *   (derinlik sınırlı) ayrıştırılır.
 */
export function parseInline(text: string, depth = 0): Inline[] {
  if (!text) return [];
  if (depth >= MAX_INLINE_DEPTH) return [{ k: "text", v: text }];
  const n = text.length;
  // Backtick koşuları ve her koşu için aynı uzunluktaki sonraki koşu (tek geçiş + sondan eşleme).
  const runStart: number[] = [];
  const runLen: number[] = [];
  for (let i = 0; i < n; ) {
    if (text.charCodeAt(i) === 96) {
      let j = i;
      while (j < n && text.charCodeAt(j) === 96) j += 1;
      runStart.push(i);
      runLen.push(j - i);
      i = j;
    } else i += 1;
  }
  const nextSame = new Array<number>(runStart.length).fill(-1);
  const seen = new Map<number, number>();
  for (let r = runStart.length - 1; r >= 0; r -= 1) {
    nextSame[r] = seen.get(runLen[r]!) ?? -1;
    seen.set(runLen[r]!, r);
  }
  let run = 0; // `i`'den büyük ya da eşit ilk koşunun sırası
  const findDS = finder(text, /\*\*/g);
  const findDU = finder(text, /__/g);
  const findStar = finder(text, /\*/g);
  const findRB = finder(text, /\]/g);
  const findNL = finder(text, /\n/g);
  const findRP = finder(text, /\)/g);
  const findWS = finder(text, /\s/g);

  const out: Inline[] = [];
  let last = 0;
  let i = 0;
  const emit = (node: Inline, start: number, end: number) => {
    if (start > last) out.push({ k: "text", v: text.slice(last, start) });
    out.push(node);
    last = end;
    i = end;
  };
  while (i < n) {
    const c = text[i];
    if (c === "`") {
      while (run < runStart.length && runStart[run]! < i) run += 1;
      if (run < runStart.length && runStart[run] === i) {
        const len = runLen[run]!;
        const close = nextSame[run]!;
        if (close >= 0) {
          let v = text.slice(i + len, runStart[close]);
          if (v.length > 2 && v[0] === " " && v[v.length - 1] === " " && !LINE_TERM.test(v)) v = v.slice(1, -1);
          const end = runStart[close]! + len;
          run = close + 1;
          emit({ k: "code", v }, i, end);
          continue;
        }
        i += len; // eşsiz koşu: düz metin
        run += 1;
        continue;
      }
      i += 1;
      continue;
    }
    if (c === "*" || c === "_") {
      if (text[i + 1] === c) {
        const j = c === "*" ? findDS(i + 3) : findDU(i + 3);
        if (j >= 0) {
          emit({ k: "strong", c: parseInline(text.slice(i + 2, j), depth + 1) }, i, j + 2);
          continue;
        }
      } else if (c === "*" && i + 1 < n && !/\s/.test(text[i + 1]!)) {
        const j = findStar(i + 2);
        if (j >= 0) {
          emit({ k: "em", c: parseInline(text.slice(i + 1, j), depth + 1) }, i, j + 1);
          continue;
        }
      }
      i += 1;
      continue;
    }
    if (c === "[") {
      const close = findRB(i + 1);
      if (close > i + 1) {
        const nl = findNL(i + 1);
        if ((nl === -1 || nl > close) && text[close + 1] === "(") {
          const p = close + 2;
          const rp = findRP(p);
          const ws = findWS(p);
          if (rp > p && (ws === -1 || ws > rp)) {
            emit({ k: "link", c: parseInline(text.slice(i + 1, close), depth + 1), href: text.slice(p, rp) }, i, rp + 1);
            continue;
          }
        }
      }
      i += 1;
      continue;
    }
    i += 1;
  }
  if (last < n) out.push({ k: "text", v: text.slice(last) });
  return out;
}
