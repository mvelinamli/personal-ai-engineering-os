import { tx, type Lang } from "./i18n";

/** Highest step per card (the state the scroll-driven story ends on). */
export const MAX = [3, 3, 6, 7, 3, 2, 3, 3] as const;
/** Resting step when the card is shown flat: interactive cards wait for the click. */
export const REST = [3, 2, 6, 7, 3, 1, 3, 2] as const;

type Tone = "idle" | "amber" | "green" | "red";

function chip(el: Element | null | undefined, tone: Tone, label: string): void {
  if (!el) return;
  el.className = `chip tone-${tone}${el.classList.contains("mono") ? " mono" : ""}`;
  let d = el.querySelector(":scope > .dot");
  let s = el.querySelector(":scope > span");
  if (!d || !s) {
    el.textContent = "";
    d = document.createElement("i");
    s = document.createElement("span");
    el.append(d, s);
  }
  d.className = `dot ${tone === "idle" ? "" : tone}`;
  s.textContent = label;
}

const ROW_STATE: Record<number, { t1: [string, Tone]; t3: [string, Tone] }> = {
  0: { t1: ["PENDING", "idle"], t3: ["BLOCKED_UPSTREAM", "idle"] },
  1: { t1: ["WORKTREE_READY", "idle"], t3: ["BLOCKED_UPSTREAM", "idle"] },
  2: { t1: ["WORKING", "amber"], t3: ["BLOCKED_UPSTREAM", "idle"] },
  3: { t1: ["GATE_CHECKING", "amber"], t3: ["BLOCKED_UPSTREAM", "idle"] },
  4: { t1: ["APPROVED", "green"], t3: ["WORKING", "amber"] },
  5: { t1: ["APPROVED", "green"], t3: ["APPROVED", "green"] },
  6: { t1: ["APPROVED", "green"], t3: ["APPROVED", "green"] },
};

export class Card {
  step = -1;
  done = false;
  private popped = false;

  constructor(readonly root: HTMLElement, readonly idx: number, public lang: Lang) {}

  private $(sel: string): HTMLElement | null { return this.root.querySelector<HTMLElement>(sel); }
  private $$(sel: string): HTMLElement[] { return Array.from(this.root.querySelectorAll<HTMLElement>(sel)); }

  setLang(l: Lang): void { this.lang = l; this.render(); }

  set(step: number): void {
    const s = Math.max(0, Math.min(MAX[this.idx]!, Math.round(step)));
    if (s === this.step) return;
    this.step = s;
    this.render();
  }

  press(): void {
    if (this.done) return;
    this.done = true;
    this.popped = false;
    this.render();
  }

  clear(): void {
    if (!this.done) return;
    this.done = false;
    this.render();
  }

  /** Re-apply the current state (after a language change). */
  render(): void {
    const s = Math.max(0, this.step);
    const L = (k: string): string => tx(this.lang, k);
    for (const el of this.$$("[data-at]")) el.classList.toggle("in", s >= Number(el.dataset.at));
    this.root.dataset.step = String(s);
    switch (this.idx) {
      case 1: this.plan(s, L); break;
      case 2: this.run(s, L); break;
      case 3: this.gate(s, L); break;
      case 4: this.review(s, L); break;
      case 5: this.merge(s, L); break;
      case 7: this.conn(s, L); break;
      default: break;
    }
  }

  private pop(btn: HTMLElement | null): void {
    if (!btn || this.popped) return;
    this.popped = true;
    btn.classList.remove("pop");
    void btn.offsetWidth;
    btn.classList.add("pop");
  }

  private plan(s: number, L: (k: string) => string): void {
    const ok = this.done || s >= 3;
    chip(this.$('[data-chip="plan"]'), ok ? "green" : "amber", L(ok ? "st.EXECUTING_TASKS" : "st.AWAITING_PLAN_APPROVAL"));
    const b = this.$('[data-demo="approve"]') as HTMLButtonElement | null;
    if (b) {
      b.textContent = L(ok ? "st.APPROVED" : "u.plan.approve");
      b.disabled = ok;
      b.classList.toggle("b-done", ok);
      b.classList.toggle("ping", !ok && s >= 2);
      if (ok) this.pop(b);
    }
    const n = this.$('[data-role="plan-ok"]');
    if (n) n.hidden = !ok;
    for (const x of this.$$(".node")) x.classList.toggle("ok", ok);
  }

  private run(s: number, L: (k: string) => string): void {
    const st = ROW_STATE[Math.min(6, s)]!;
    const rows = this.$$(".trow");
    const map: [HTMLElement | undefined, [string, Tone]][] = [[rows[0], st.t1], [rows[1], st.t1], [rows[2], st.t3]];
    for (const [r, [k, tone]] of map) {
      chip(r?.querySelector(".chip"), tone, L(`st.${k}`));
      r?.classList.toggle("is-on", tone === "amber");
    }
    chip(this.$('[data-chip="run"]'), s >= 6 ? "amber" : "idle", L(s >= 6 ? "st.AWAITING_MERGE_APPROVAL" : "st.EXECUTING_TASKS"));
    const p = this.$('[data-role="pulse"]');
    p?.classList.toggle("in", s === 2 || s === 3);
    const pt = this.$('[data-role="pulse-t"]');
    if (pt) pt.textContent = L("d.pulse");
  }

  private gate(s: number, L: (k: string) => string): void {
    for (const li of this.$$(".checks li")) {
      const k = Number(li.dataset.k);
      const fail = k === 2;
      const state = k < s ? (fail ? "fail" : "ok") : k === s ? "run" : "wait";
      li.className = `st-${state}`;
    }
    chip(this.$('[data-chip="attempt"]'), s >= 7 ? "green" : "idle", L(s >= 4 ? "d.att2" : "d.att1"));
  }

  private review(s: number, L: (k: string) => string): void {
    chip(this.$('[data-chip="rev"]'), s >= 3 ? "green" : "amber", L(s >= 3 ? "st.APPROVED" : "st.VERIFYING"));
  }

  private merge(s: number, L: (k: string) => string): void {
    const ok = this.done || s >= 2;
    chip(this.$('[data-chip="mrg"]'), ok ? "green" : "amber", L(ok ? "st.COMPLETED" : "st.AWAITING_MERGE_APPROVAL"));
    const b = this.$('[data-demo="merge"]') as HTMLButtonElement | null;
    if (b) {
      b.textContent = L(ok ? "d.merged" : "u.merge.merge");
      b.disabled = ok;
      b.classList.toggle("b-done", ok);
      b.classList.toggle("ping", !ok && s >= 1);
      if (ok) this.pop(b);
    }
    const n = this.$('[data-role="merged"]');
    if (n) n.hidden = !ok;
  }

  private conn(s: number, L: (k: string) => string): void {
    const ok = this.done || s >= 3;
    for (const li of this.$$("[data-c]")) {
      const c = li.dataset.c!;
      const c1 = li.querySelector(".chip");
      const connected = c !== "codex" || ok;
      chip(c1, connected ? "green" : "idle", L(connected ? "st.connected" : "st.signedIn"));
      if (c === "codex") {
        const b = li.querySelector<HTMLButtonElement>("button");
        if (b) {
          b.hidden = ok;
          b.classList.toggle("ping", !ok && s >= 2);
          b.textContent = L("d.connect");
        }
        if (ok) this.pop(c1 as HTMLElement | null);
      }
    }
  }
}
