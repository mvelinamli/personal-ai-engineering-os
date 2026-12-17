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
  | { kind: "para"; text: string }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "quote"; text: string }
  | { kind: "hr" }
  | { kind: "code"; lang: string; code: string; closed: boolean }
  | { kind: "task"; title: string; body: string; closed: boolean };

const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})[ \t]*([^`\s]*)[^`]*$/;
const TASK_OPEN = /^ {0,3}(`{3,})[ \t]*aios-task[ \t]*$/i;
const INNER_OPEN = /^ {0,3}(`{3,})[ \t]*[^`\s][^`]*$/;
const HEADING = /^ {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$/;
const HR = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const UL = /^ {0,3}[-*+][ \t]+(.*)$/;
const OL = /^ {0,3}\d{1,9}[.)][ \t]+(.*)$/;
const QUOTE = /^ {0,3}>[ \t]?(.*)$/;
const TITLE_PREFIX = /^\s{0,3}(?:#{1,6}\s*|(?:ba\u015fl\u0131k|title)\s*:\s*)/i;

function isClose(line: string, ch: string, len: number): boolean {
  const m = /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(line);
  return !!m && m[1]![0] === ch && m[1]!.length >= len;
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
  let i = 0;
  while (i < lines.length) {
    const line = lines[i]!;
    const task = TASK_OPEN.exec(line);
    if (task) {
      flush();
      const len = task[1]!.length;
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
          const m = INNER_OPEN.exec(l);
          if (m) inner = m[1]!.length;
        }
        body.push(l);
        i += 1;
      }
      out.push(taskFromLines(body, closed));
      continue;
    }
    const fence = FENCE_OPEN.exec(line);
    if (fence) {
      flush();
      const ch = fence[1]![0]!;
      const len = fence[1]!.length;
      const body: string[] = [];
      let closed = false;
      i += 1;
      while (i < lines.length) {
        if (isClose(lines[i]!, ch, len)) {
          closed = true;
          i += 1;
          break;
        }
        body.push(lines[i]!);
        i += 1;
      }
      out.push({ kind: "code", lang: fence[2] ?? "", code: body.join("\n"), closed });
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
      out.push({ kind: "heading", level: h[1]!.length, text: h[2]! });
      i += 1;
      continue;
    }
    if (HR.test(line)) {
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
        const m = re.exec(lines[i]!);
        if (m) {
          items.push(m[1]!);
        } else if (lines[i]!.trim() && /^\s{2,}/.test(lines[i]!) && items.length) {
          items[items.length - 1] += `\n${lines[i]!.trim()}`;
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
        const m = QUOTE.exec(lines[i]!);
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

const INLINE = /(`+)([\s\S]*?[^`]|[^`])\1(?!`)|\*\*([\s\S]+?)\*\*|__([\s\S]+?)__|\*([^*\s][^*]*?)\*|\[([^\]\n]+)\]\(([^)\s]+)\)/g;

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  INLINE.lastIndex = 0;
  for (let m = INLINE.exec(text); m; m = INLINE.exec(text)) {
    if (m.index > last) out.push({ k: "text", v: text.slice(last, m.index) });
    if (m[1] !== undefined) out.push({ k: "code", v: m[2]!.replace(/^ (.+) $/, "$1") });
    else if (m[3] !== undefined || m[4] !== undefined) out.push({ k: "strong", c: parseInline(m[3] ?? m[4]!) });
    else if (m[5] !== undefined) out.push({ k: "em", c: parseInline(m[5]) });
    else out.push({ k: "link", c: parseInline(m[6]!), href: m[7]! });
    last = m.index + m[0].length;
    // Yeniden başlatılan iç çağrı genel düzenli ifadenin konumunu bozmasın.
    INLINE.lastIndex = last;
  }
  if (last < text.length) out.push({ k: "text", v: text.slice(last) });
  return out;
}
