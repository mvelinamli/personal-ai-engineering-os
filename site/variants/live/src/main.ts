import "./style.css";
import { applyLang, initialLang, saveLang, tx, type Lang } from "./i18n";
import { Card, MAX, REST } from "./cards";
import type { Stage } from "./stage";

const $ = <T extends HTMLElement>(id: string): T => document.getElementById(id) as T;
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
const N = 8;
/** Steps a card takes during its own chapter (card 2 continues later, see onCp). */
const OWN = [3, 3, 4, 7, 3, 2, 3, 3];
const AUTO = new Set([1, 5, 7]);

let lang: Lang = initialLang();
applyLang(lang);

const story = document.querySelector<HTMLElement>(".story")!;
const track = $("track");
const stageEl = $("stage");
const cardEls = Array.from(document.querySelectorAll<HTMLElement>("#chapters .card"));
const cards = cardEls.map((el, i) => new Card(el, i, lang));
const chapT = Array.from(document.querySelectorAll<HTMLElement>("#chapters .chap-t"));
const railBtns = Array.from(document.querySelectorAll<HTMLButtonElement>("#rail button"));

let stage: Stage | null = null;
let mode3d = false;
let loading = false;
let visible = false;
let pinTop = 56;

// ---------- hero: two real cards, frozen in their final state ----------
function buildHero(): void {
  const host = $("hero-v");
  host.textContent = "";
  const mk = (idx: number, step: number, cls: string): void => {
    const src = cards[idx]!.root;
    const el = src.cloneNode(true) as HTMLElement;
    el.removeAttribute("style");
    el.removeAttribute("role");
    el.removeAttribute("aria-label");
    el.removeAttribute("data-card");
    el.classList.add("hv-card", cls);
    el.querySelectorAll("[data-demo]").forEach((b) => b.removeAttribute("data-demo"));
    el.querySelectorAll("[id]").forEach((n) => n.removeAttribute("id"));
    el.inert = true;
    const c = new Card(el, idx, lang);
    host.appendChild(el);
    c.set(step);
  };
  mk(2, 6, "hv-back");
  mk(5, 1, "hv-front");
}

const hv = $("hero-v");
let tiltRaf = 0;
hv.parentElement!.addEventListener("pointermove", (e) => {
  if (reduce || tiltRaf || (e as PointerEvent).pointerType === "touch") return;
  const r = hv.getBoundingClientRect();
  const x = ((e as PointerEvent).clientX - r.left) / r.width - 0.5;
  const y = ((e as PointerEvent).clientY - r.top) / r.height - 0.5;
  tiltRaf = requestAnimationFrame(() => {
    tiltRaf = 0;
    hv.style.setProperty("--ry", `${(x * 6).toFixed(2)}deg`);
    hv.style.setProperty("--rx", `${(-y * 4).toFixed(2)}deg`);
  });
});

// ---------- flat mode (mobile, reduced motion, no WebGL): cards play when scrolled into view ----------
const timers = new Map<number, number>();
let flatIO: IntersectionObserver | null = null;

function stopFlat(): void {
  flatIO?.disconnect();
  flatIO = null;
  timers.forEach((t) => clearInterval(t));
  timers.clear();
}

function startFlat(): void {
  stopFlat();
  if (reduce) { cards.forEach((c, i) => c.set(REST[i]!)); return; }
  cards.forEach((c) => c.set(0));
  flatIO = new IntersectionObserver((es) => {
    for (const e of es) {
      if (!e.isIntersecting) continue;
      const i = cardEls.indexOf(e.target as HTMLElement);
      flatIO?.unobserve(e.target);
      let s = 0;
      timers.set(i, window.setInterval(() => {
        s += 1;
        cards[i]!.set(s);
        if (s >= REST[i]!) { clearInterval(timers.get(i)); timers.delete(i); }
      }, 480));
    }
  }, { threshold: 0.35 });
  cardEls.forEach((el) => flatIO!.observe(el));
}

// ---------- 3D mode ----------
let capCh = -1;
function caption(force = false): void {
  const ch = Math.max(0, capCh);
  if (!force && capCh < 0) return;
  const t = chapT[ch]!;
  $("cap-t").textContent = t.querySelector("h3")!.textContent;
  $("cap-d").textContent = t.querySelector("h3 + p")!.textContent;
  const h = t.querySelector(".try");
  $("cap-h").textContent = h ? h.textContent : "";
  $("cap-i").textContent = String(ch + 1).padStart(2, "0");
  railBtns.forEach((b, i) => {
    if (i === ch) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
    b.classList.toggle("done", i < ch);
  });
  const c = $("cap");
  c.classList.remove("swap");
  void c.offsetWidth;
  c.classList.add("swap");
}

function onCp(cp: number, camIdx: number): void {
  for (let i = 0; i < N; i++) {
    const c = cards[i]!;
    const own = Math.min(1, Math.max(0, i === 0 ? (cp + 0.25) / 0.7 : (cp - i - 0.04) / 0.58));
    let s = Math.floor(own * (OWN[i]! + 0.999));
    if (i === 2) { if (cp >= 5.05) s = 6; else if (cp >= 4.65) s = 5; }
    // The click-to-advance cards stay in their "waiting for you" state until late in their chapter.
    if (AUTO.has(i)) s = cp >= i + 0.76 ? MAX[i]! : Math.min(s, MAX[i]! - 1);
    c.set(Math.min(MAX[i]!, s));
    if (c.done && cp < i - 0.3) c.clear();
  }
  const ch = Math.min(N - 1, Math.floor(camIdx + 0.5));
  if (ch !== capCh) {
    capCh = ch;
    caption(true);
    cardEls.forEach((el, i) => { el.inert = i !== ch; });
  }
  $("bar").style.transform = `scaleX(${(cp / N).toFixed(4)})`;
}

function progress(): number {
  const range = track.offsetHeight - stageEl.offsetHeight;
  return Math.min(1, Math.max(0, (pinTop - track.getBoundingClientRect().top) / Math.max(1, range)));
}

function scrollToCp(cp: number): void {
  const range = track.offsetHeight - stageEl.offsetHeight;
  const top = track.getBoundingClientRect().top + window.scrollY - pinTop + range * (cp / N);
  window.scrollTo({ top, behavior: "smooth" });
}

let ticking = false;
function onScroll(): void {
  if (!mode3d || ticking) return;
  ticking = true;
  requestAnimationFrame(() => { ticking = false; stage?.setProgress(progress()); });
}

function want3D(): boolean {
  return !reduce && innerWidth >= 1280 && innerHeight >= 560;
}

let deepLinked = false;
async function enter3D(): Promise<void> {
  if (mode3d || loading) return;
  loading = true;
  try {
    const m = await import("./stage");
    if (!want3D()) return;
    stopFlat();
    story.classList.add("story--3d");
    stageEl.hidden = false;
    pinTop = parseFloat(getComputedStyle(stageEl).top) || 56;
    const s = m.createStage({ host: $("css-wrap"), canvas: $("gl") as HTMLCanvasElement, stage: stageEl, cards: cardEls, onCp });
    if (!s) { leaveFlat(); return; }
    stage = s;
    mode3d = true;
    capCh = -1;
    s.setActive(visible);
    s.setProgress(progress());
    if (!deepLinked && location.hash.length > 1) {
      // The 3D layout changes page height after load; land on the deep-linked section again.
      deepLinked = true;
      let target: Element | null = null;
      try { target = document.querySelector(decodeURIComponent(location.hash)); } catch { target = null; }
      if (target) requestAnimationFrame(() => target.scrollIntoView({ behavior: "instant" as ScrollBehavior }));
    }
    new ResizeObserver(() => { if (stage) { stage.resize(); stage.relayout(); } }).observe(stageEl);
  } catch {
    leaveFlat();
  } finally {
    loading = false;
  }
}

function leaveFlat(): void {
  story.classList.remove("story--3d");
  stageEl.hidden = true;
  cardEls.forEach((el) => { el.inert = false; });
  startFlat();
}

function leave3D(): void {
  if (!mode3d) return;
  stage?.dispose();
  stage = null;
  mode3d = false;
  leaveFlat();
}

new IntersectionObserver((es) => {
  visible = es[es.length - 1]!.isIntersecting;
  stage?.setActive(visible);
  if (visible) stage?.setProgress(progress());
}, { rootMargin: "200px 0px" }).observe(track);

addEventListener("scroll", onScroll, { passive: true });
let rz = 0;
addEventListener("resize", () => {
  clearTimeout(rz);
  rz = window.setTimeout(() => {
    pinTop = parseFloat(getComputedStyle(stageEl).top) || 56;
    if (want3D() && !mode3d) void enter3D();
    else if (!want3D() && mode3d) leave3D();
    else if (mode3d) stage?.setProgress(progress());
  }, 120);
});
addEventListener("pagehide", () => stage?.dispose());

// ---------- demo buttons ----------
document.addEventListener("click", (e) => {
  const btn = (e.target as Element).closest<HTMLElement>("[data-demo]");
  if (!btn || btn.hasAttribute("disabled")) return;
  const cardEl = btn.closest<HTMLElement>(".card");
  const i = cardEl ? cardEls.indexOf(cardEl) : -1;
  if (i < 0) return;
  cards[i]!.press();
  if (mode3d && btn.dataset.demo !== "connect") scrollToCp(i + 1.02);
});

railBtns.forEach((b, i) => b.addEventListener("click", () => scrollToCp(i + 0.66)));

// ---------- language ----------
document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    saveLang(lang);
    applyLang(lang);
    cards.forEach((c) => c.setLang(lang));
    buildHero();
    caption(true);
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    if (stage) requestAnimationFrame(() => stage?.relayout());
  }));

// ---------- copy ----------
function copyText(text: string): Promise<void> {
  const fallback = (): void => {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } finally { ta.remove(); }
  };
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(fallback);
  }
  fallback();
  return Promise.resolve();
}

document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", () => {
    const src = document.getElementById(b.dataset.copy!);
    if (!src) return;
    const text = (src.textContent ?? "").replace(/^\$ /gm, "").replace(/\s+#.*$/gm, "").trim();
    void copyText(text).then(() => {
      b.textContent = tx(lang, "copied");
      b.classList.add("ok");
      setTimeout(() => { b.textContent = tx(lang, "copy"); b.classList.remove("ok"); }, 1600);
    });
  }));

// ---------- boot ----------
cards.forEach((c) => c.set(0));
buildHero();
startFlat();
const boot = (): void => { if (want3D()) void enter3D(); };
if (document.readyState === "complete") setTimeout(boot, 250);
else addEventListener("load", () => setTimeout(boot, 250), { once: true });
