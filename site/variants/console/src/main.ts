import "./style.css";
import { applyLang, initialLang, saveLang, STEPS, t, type Lang } from "./i18n";
import { Replay } from "./terminal";
import type { GraphScene } from "./scene";

const $ = <T extends HTMLElement>(id: string): T => document.getElementById(id) as T;
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

let lang: Lang = initialLang();
applyLang(lang);

const track = $("track");
const stage = $("stage");
const term = $("term");
const bar = $("bar");
const capT = $("cap-t");
const capD = $("cap-d");
const graph = $("graph");
const buttons = Array.from(document.querySelectorAll<HTMLButtonElement>("#steps button"));
const replay = new Replay(term, lang);
const N = replay.stepCount;

let step = 0;
let f = 0;
let p = 0;
let shown = 0;
let capStep = -1;
let scene: GraphScene | null = null;
let visible = false;
let loading = false;

function caption(): void {
  if (capStep === step) return;
  capStep = step;
  const s = STEPS[lang][step]!;
  capT.textContent = s.t;
  capD.textContent = s.d;
  buttons.forEach((b, i) => {
    if (i === step) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
    b.classList.toggle("done", i < step);
  });
}

function render(): void {
  caption();
  shown = replay.show(step, f);
  bar.style.transform = `scaleX(${p.toFixed(4)})`;
  scene?.set(step, shown, p);
}

let pinTop = 0;
function measure(): void {
  pinTop = parseFloat(getComputedStyle(stage).top) || 0;
}

function fromScroll(): void {
  const range = track.offsetHeight - stage.offsetHeight;
  const raw = (pinTop - track.getBoundingClientRect().top) / Math.max(1, range);
  p = Math.min(1, Math.max(0, raw));
  const q = Math.min(N - 1e-6, p * N);
  step = Math.floor(q);
  f = q - step;
  render();
}

let ticking = false;
function onScroll(): void {
  if (reduce || ticking) return;
  ticking = true;
  requestAnimationFrame(() => { ticking = false; fromScroll(); });
}

buttons.forEach((b, i) => b.addEventListener("click", () => {
  if (reduce) {
    step = i; f = 1; p = (i + 1) / N;
    render();
    return;
  }
  const range = track.offsetHeight - stage.offsetHeight;
  const top = track.getBoundingClientRect().top + window.scrollY - pinTop + range * ((i + 0.9) / N);
  window.scrollTo({ top, behavior: "smooth" });
}));

// ---- language ----
document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    saveLang(lang);
    applyLang(lang);
    replay.build(lang);
    capStep = -1;
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    render();
  }));

// ---- copy ----
document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", () => {
    const src = document.getElementById(b.dataset.copy!);
    if (!src) return;
    const text = (src.textContent ?? "").replace(/^\$ /gm, "").replace(/\s+#.*$/gm, "").trim();
    void navigator.clipboard?.writeText(text).then(() => {
      b.textContent = t(lang, "copied", "Copied");
      b.classList.add("ok");
      setTimeout(() => { b.textContent = t(lang, "copy", "Copy"); b.classList.remove("ok"); }, 1500);
    }).catch(() => { /* clipboard blocked */ });
  }));

// ---- lazy three ----
function loadScene(): void {
  if (loading || scene) return;
  loading = true;
  void import("./scene").then((m) => {
    const s = m.createScene($("gl") as HTMLCanvasElement, $("labels"), graph, reduce);
    if (!s) { $("nogl").hidden = false; return; }
    scene = s;
    s.set(step, shown, p);
    s.setActive(visible);
    new ResizeObserver(() => scene?.resize()).observe(graph);
  });
}

new IntersectionObserver((es) => {
  const e = es[es.length - 1]!;
  visible = e.isIntersecting;
  if (visible) loadScene();
  scene?.setActive(visible);
}, { rootMargin: "300px 0px" }).observe(track);

new IntersectionObserver((es) => {
  if (es[es.length - 1]!.isIntersecting) loadScene();
}, { rootMargin: "1500px 0px" }).observe(track);

addEventListener("pagehide", () => scene?.dispose());

// ---- boot ----
if (reduce) {
  track.classList.add("static");
  step = N - 1; f = 1; p = 1;
  render();
} else {
  measure();
  addEventListener("scroll", onScroll, { passive: true });
  addEventListener("resize", () => { measure(); fromScroll(); });
  fromScroll();
}
