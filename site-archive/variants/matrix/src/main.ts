import "./style.css";
import { applyLang, initialLang, saveLang, t, type Lang } from "./i18n";
import { hydrateDots } from "./dot";
import type { DotScene } from "./scene";

const $ = <T extends HTMLElement>(id: string): T => document.getElementById(id) as T;
const root = document.documentElement;
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
const CH = 8;

let lang: Lang = initialLang();
applyLang(lang);
hydrateDots();

const track = $("track");
const stage = $("stage");
const canvas = $<HTMLCanvasElement>("gl");
const slotHero = $("slot-hero");
const slotStory = $("slot-story");
const ill = $("ill");
const mainLab = $("mainlab");
const articles = Array.from(document.querySelectorAll<HTMLElement>(".ch"));
const ticks = Array.from(document.querySelectorAll<HTMLButtonElement>("#ticks button"));

let scene: DotScene | null = null;
let loading = false;
let slot: HTMLElement = slotHero;
let step = 0;
let f = 0;
let started = false;
let pinTop = 0;
let heroVis = true;
let storyVis = false;
let tabVis = !document.hidden;
let raf = 0;
let last = 0;
let yaw = 0.3;
let shownStep = -1;

const smooth = (a: number, b: number, x: number): number => {
  const k = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return k * k * (3 - 2 * k);
};

function chapters(): void {
  if (reduce || shownStep === step) return;
  shownStep = step;
  articles.forEach((a, i) => {
    const on = i === step;
    a.classList.toggle("on", on);
    a.toggleAttribute("inert", !on);
    a.setAttribute("aria-hidden", String(!on));
  });
  ticks.forEach((b, i) => {
    if (i === step) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
    b.classList.toggle("done", i < step);
  });
  ill.hidden = step !== 7;
  mainLab.hidden = step !== 6;
}

function pushScene(): void {
  if (!scene) return;
  if (!started) {
    scene.set(0, 0, 0, yaw);
  } else if (reduce) {
    scene.set(step + 1, step + 1, 0, 0.3);
  } else {
    scene.set(step, step + 1, smooth(0, 0.42, f), yaw);
  }
  scene.render();
}

function fromScroll(): void {
  const range = Math.max(1, track.offsetHeight - stage.offsetHeight);
  const top = track.getBoundingClientRect().top;
  const p = Math.min(1, Math.max(0, (pinTop - top) / range));
  started = top <= pinTop + 1 || p > 0;
  const q = Math.min(CH - 1e-6, p * CH);
  step = Math.floor(q);
  f = q - step;
  if (started) chapters();
  const inStory = !reduce && top < innerHeight * 0.45;
  place(inStory ? slotStory : slotHero);
  pushScene();
}

function cellFor(w: number): number {
  return Math.max(5, Math.round(w / 84));
}

function size(): void {
  if (!scene) return;
  const w = slot.clientWidth, h = slot.clientHeight;
  if (w < 10 || h < 10) return;
  scene.resize(w, h, cellFor(w));
  slot.style.setProperty("--cell", `${cellFor(w)}px`);
  pushScene();
}

function place(to: HTMLElement): void {
  if (slot === to) return;
  slot = to;
  to.prepend(canvas);
  size();
}

let ticking = false;
function onScroll(): void {
  if (ticking) return;
  ticking = true;
  requestAnimationFrame(() => { ticking = false; fromScroll(); });
}

function measure(): void {
  pinTop = parseFloat(getComputedStyle(stage).top) || 0;
}

ticks.forEach((b, i) => b.addEventListener("click", () => {
  const range = track.offsetHeight - stage.offsetHeight;
  const top = track.getBoundingClientRect().top + scrollY - pinTop + range * ((i + 0.62) / CH);
  scrollTo({ top, behavior: reduce ? "instant" : "smooth" });
}));

// ---- idle yaw loop (only while a slot is visible) ----
function loop(now: number): void {
  raf = 0;
  if (!scene || !tabVis || !(heroVis || storyVis) || reduce) return;
  if (now - last > 30) {
    last = now;
    yaw = 0.25 + Math.sin(now * 0.00045) * 0.3;
    pushScene();
  }
  raf = requestAnimationFrame(loop);
}
function kick(): void {
  if (!raf && !reduce) raf = requestAnimationFrame(loop);
}

// ---- reduced motion: a plain stacked list, each chapter with one static form ----
if (reduce) {
  root.classList.add("stack");
  articles.forEach((a) => {
    a.classList.add("on");
    a.removeAttribute("inert");
    a.removeAttribute("aria-hidden");
  });
  ill.hidden = true;
  mainLab.hidden = true;
}
function staticForms(s: DotScene): void {
  articles.forEach((a, i) => {
    s.resize(560, 420, 6);
    s.set(i + 1, i + 1, 0, 0.3);
    s.render();
    const img = document.createElement("img");
    img.className = "form-img";
    img.width = 560;
    img.height = 420;
    img.alt = a.querySelector(".lg span")?.textContent ?? "";
    img.src = canvas.toDataURL("image/png");
    a.appendChild(img);
  });
  size();
  pushScene();
}

// ---- lazy three after first paint ----
function loadScene(): void {
  if (loading || scene) return;
  loading = true;
  void import("./scene").then((m) => {
    const s = m.createScene(canvas);
    if (!s) { canvas.hidden = true; return; }
    scene = s;
    size();
    fromScroll();
    if (reduce) staticForms(s);
    kick();
  });
}
const idle = (cb: () => void): void => {
  const ric = (window as unknown as { requestIdleCallback?: (f: () => void, o?: object) => void }).requestIdleCallback;
  if (ric) ric(cb, { timeout: 1200 }); else setTimeout(cb, 300);
};
if (document.readyState === "complete") idle(loadScene); else addEventListener("load", () => idle(loadScene), { once: true });

const io = new IntersectionObserver((es) => {
  for (const e of es) {
    if (e.target === slotHero) heroVis = e.isIntersecting;
    else storyVis = e.isIntersecting;
  }
  kick();
}, { rootMargin: "80px 0px" });
io.observe(slotHero);
io.observe(track);
document.addEventListener("visibilitychange", () => { tabVis = !document.hidden; kick(); });

new ResizeObserver(() => size()).observe(slotHero);
new ResizeObserver(() => size()).observe(slotStory);
addEventListener("resize", () => { measure(); fromScroll(); });
addEventListener("scroll", onScroll, { passive: true });
addEventListener("pagehide", () => { if (raf) cancelAnimationFrame(raf); scene?.dispose(); scene = null; });

measure();
chapters();
fromScroll();

// ---- language ----
document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    saveLang(lang);
    applyLang(lang);
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
  }));

// ---- copy ----
function legacyCopy(text: string): boolean {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}
document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", () => {
    const src = document.getElementById(b.dataset.copy!);
    if (!src) return;
    const text = (src.textContent ?? "").trim();
    const done = (): void => {
      b.textContent = t(lang, "copied", "Copied");
      b.classList.add("ok");
      setTimeout(() => { b.textContent = t(lang, "copy", "Copy"); b.classList.remove("ok"); }, 1500);
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(done, () => { if (legacyCopy(text)) done(); });
    } else if (legacyCopy(text)) done();
  }));
