// The illustrative session. Output wording follows the real CLI (`aios doctor`,
// `aios init`) and the app's own event/card strings; ids, paths and counts are made up.
// Markup: {g|ok} green, {r|..} red, {a|..} amber, {d|..} dim, {b|..} bright.
import type { Lang } from "./i18n";

export type Kind = "c" | "o" | "x" | "h" | "d"; // command, output, click echo, heading, dim
export interface Line { k: Kind; t: string; p?: string }

const RUN = "r-0142";
const WT = `~/.aios/worktrees/shop-api/${RUN}`;

function build(lang: Lang): Line[][] {
  const request = lang === "tr"
    ? "POST /export için anahtar başına hız sınırı ekle ve testlerini yaz."
    : "Add per-key rate limiting to POST /export and cover it with tests.";
  return [
    // 0 doctor
    [
      { k: "c", t: "aios doctor", p: "~/code/shop-api $" },
      { k: "o", t: "{g|[PASS]} core.git              git version 2.45.1" },
      { k: "o", t: "{g|[PASS]} core.uv               uv 0.9.4" },
      { k: "o", t: "{g|[PASS]} core.python           Python 3.12.7" },
      { k: "o", t: "{g|[PASS]} config.app_config     config.yaml valid: ~/.aios/config.yaml" },
      { k: "o", t: "{g|[PASS]} config.routing_policy routing_policy.yaml schema valid" },
      { k: "o", t: "{g|[PASS]} provider.claude       claude 2.1.0" },
      { k: "o", t: "{g|[PASS]} provider.codex        codex 0.58.0" },
      { k: "o", t: "{a|[WARN]} local_llm.ollama      http://127.0.0.1:11434 returned HTTP 404" },
      { k: "d", t: "       fix: ollama serve" },
      { k: "o", t: "" },
      { k: "o", t: "Overall status: {a|degraded} (exit code 1)" },
    ],
    // 1 init
    [
      { k: "c", t: "aios init .", p: "~/code/shop-api $" },
      { k: "o", t: "Proje: shop-api (python)" },
      { k: "o", t: "Written:" },
      { k: "o", t: "  - .aios/project.yaml" },
      { k: "o", t: "  - .aios/context.md" },
      { k: "o", t: "Gates:" },
      { k: "o", t: "  - ruff check ." },
      { k: "o", t: "  - pytest -q" },
      { k: "d", t: "Nothing was committed; review the files and commit them yourself." },
    ],
    // 2 request
    [
      { k: "d", t: "agent panel / Build / project shop-api" },
      { k: "c", t: request, p: "build >" },
      { k: "o", t: "{a|PLANNING}  main agent reads a context slice (AST), edits nothing" },
      { k: "o", t: "{a|PLANNING}  planner: claude_code_cli" },
    ],
    // 3 plan
    [
      { k: "o", t: "Plan proposed" },
      { k: "h", t: "Plan approval  {a|Awaiting plan approval}" },
      { k: "o", t: "  t1  Rate limiter module             src/ratelimit.py" },
      { k: "o", t: "  t2  Wire limiter into POST /export  after t1 · src/routes/export.py" },
      { k: "o", t: "  t3  Tests for limiter and route     after t1 · tests/" },
      { k: "o", t: "  t4  Document the limit              README.md" },
      { k: "d", t: "  each task may only touch its allowed paths" },
      { k: "o", t: "[ Approve plan ]  [ Revise ]" },
      { k: "x", t: "Approve plan", p: ">" },
      { k: "o", t: "Plan approved · 4 tasks" },
    ],
    // 4 worktrees
    [
      { k: "d", t: "t1 and t4 have no dependencies; they start in parallel" },
      { k: "o", t: "t1  {g|WORKTREE_READY}  " + WT + "/t1" },
      { k: "o", t: "t4  {g|WORKTREE_READY}  " + WT + "/t4" },
      { k: "d", t: "t2, t3 wait for t1" },
      { k: "o", t: "t1  {a|WORKING}  claude_code_cli" },
      { k: "o", t: "t4  {a|WORKING}  claude_code_cli" },
    ],
    // 5 gates
    [
      { k: "d", t: "events" },
      { k: "o", t: "t1  precheck {g|ok}" },
      { k: "o", t: "t1  autofix  {g|ok}   ruff format: 1 file" },
      { k: "o", t: "t1  gate     {r|failed pytest}   1 failed, 11 passed" },
      { k: "o", t: "t1  digest   tests/test_ratelimit.py::test_window_reset" },
      { k: "d", t: "             412 log lines compressed to 3, 0 tokens" },
      { k: "o", t: "t1  {a|retry}    attempt 2/2, the worker gets the digest" },
      { k: "o", t: "t1  precheck {g|ok} · autofix {g|ok} · gate {g|passed}" },
      { k: "o", t: "t4  precheck {g|ok} · autofix {g|ok} · gate {g|passed}" },
      { k: "d", t: "t1 is done; t2 and t3 start in their worktrees" },
    ],
    // 6 review
    [
      { k: "o", t: "t2  gate {g|passed}    t3  gate {g|passed}" },
      { k: "d", t: "reviewer openai_codex_cli, read-only · worker claude_code_cli" },
      { k: "o", t: "Review t1: {g|approved}" },
      { k: "o", t: "Review t2: {g|approved}" },
      { k: "o", t: "Review t3: {g|approved}  (1 non-blocking finding)" },
      { k: "o", t: "Review t4: {g|approved}" },
      { k: "o", t: "Final gate (integration): {g|passed}" },
    ],
    // 7 merge
    [
      { k: "h", t: "Merge approval  {a|Awaiting merge approval}" },
      { k: "o", t: "Ready to merge" },
      { k: "o", t: "  Tests/gate:    {g|passed}" },
      { k: "o", t: "  Review:        4/4 tasks approved" },
      { k: "o", t: "  Applied tasks: t1, t2, t3, t4" },
      { k: "o", t: "  +128 -6 lines" },
      { k: "o", t: "  1 non-blocking finding, details in the Diff drawer" },
      { k: "o", t: "[ Review diff ]  [ Merge ]" },
    ],
    // 8 lab
    [
      { k: "x", t: "Merge", p: ">" },
      { k: "o", t: "{g|Merged} into main · 4 tasks" },
      { k: "h", t: "AI Lab / Statistics / this run" },
      { k: "o", t: "  First pass by task type:  3 of 4 tasks passed the gate on attempt 1" },
      { k: "o", t: "  Gate failures:            1 (t1, pytest, fixed on attempt 2)" },
      { k: "o", t: "  Tier miss rate:           not shown, too few samples" },
      { k: "d", t: "Advisor: no policy change proposed. A change would be written only as a diff you approve." },
    ],
  ];
}

const WEIGHT: Record<Kind, number> = { c: 4, x: 2, o: 1, h: 1.5, d: 1 };
const SPAN = /\{([grabd])\|([^}]*)\}/g;

function fill(el: HTMLElement, text: string): void {
  el.textContent = "";
  let last = 0;
  for (const m of text.matchAll(SPAN)) {
    const i = m.index ?? 0;
    if (i > last) el.append(text.slice(last, i));
    const s = document.createElement("span");
    s.className = `m-${m[1]}`;
    s.textContent = m[2] ?? "";
    el.append(s);
    last = i + m[0].length;
  }
  if (last < text.length) el.append(text.slice(last));
}

interface Row { el: HTMLElement; tx: HTMLElement; line: Line; plain: string; w: number }

export class Replay {
  private rows: Row[][] = [];
  private cum: number[][] = [];
  private caret = document.createElement("i");
  private last = "";
  private cached = 0;

  constructor(private host: HTMLElement, lang: Lang) {
    this.caret.className = "caret";
    this.caret.setAttribute("aria-hidden", "true");
    this.build(lang);
  }

  get stepCount(): number { return this.rows.length; }
  lineCount(step: number): number { return this.rows[step]?.length ?? 0; }

  build(lang: Lang): void {
    this.host.textContent = "";
    this.rows = [];
    this.cum = [];
    this.last = "";
    build(lang).forEach((lines, si) => {
      const rs: Row[] = [];
      const cum: number[] = [];
      let acc = 0;
      lines.forEach((line) => {
        const el = document.createElement("div");
        el.className = `ln k-${line.k}`;
        el.hidden = true;
        el.dataset.step = String(si);
        if (line.p) {
          const p = document.createElement("span");
          p.className = "pr";
          p.textContent = line.p + " ";
          el.append(p);
        }
        const tx = document.createElement("span");
        tx.className = "tx";
        const plain = line.t.replace(SPAN, "$2");
        fill(tx, line.t);
        el.append(tx);
        this.host.append(el);
        const w = WEIGHT[line.k];
        cum.push(acc);
        acc += w;
        rs.push({ el, tx, line, plain, w });
      });
      cum.push(acc);
      this.rows.push(rs);
      this.cum.push(cum);
    });
  }

  /** Shows steps 0..step-1 fully and `step` up to fraction f (0..1). Returns visible lines in `step`. */
  show(step: number, f: number): number {
    const key = `${step}:${Math.round(f * 600)}`;
    if (key === this.last) return this.cached;
    this.last = key;
    const cum = this.cum[step]!;
    const total = cum[cum.length - 1]!;
    const pos = Math.min(1, f / 0.78) * total;
    let shown = 0;
    let lastEl: HTMLElement | null = null;
    this.rows.forEach((rs, si) => {
      rs.forEach((r, i) => {
        let on = false;
        let typed = r.plain.length;
        if (si < step) on = true;
        else if (si === step) {
          const start = cum[i]!;
          if (pos > start || (i === 0 && f > 0)) {
            on = true;
            shown = i + 1;
            if (r.line.k === "c" || r.line.k === "x") {
              typed = Math.min(r.plain.length, Math.ceil(((pos - start) / r.w) * r.plain.length));
            }
          }
        }
        if (r.el.hidden === on) r.el.hidden = !on;
        if (si === step && on && (r.line.k === "c" || r.line.k === "x")) {
          if (typed < r.plain.length) { r.tx.textContent = r.plain.slice(0, typed); r.tx.dataset.part = "1"; }
          else if (r.tx.dataset.part) { fill(r.tx, r.line.t); delete r.tx.dataset.part; }
        } else if (r.tx.dataset.part) { fill(r.tx, r.line.t); delete r.tx.dataset.part; }
        if (on) lastEl = r.el;
      });
    });
    if (lastEl) (lastEl as HTMLElement).append(this.caret);
    this.host.scrollTop = this.host.scrollHeight;
    this.cached = shown;
    return shown;
  }
}
