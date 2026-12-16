import "./style.css";
import { applyLang, initialLang, type Lang, en, tr } from "./i18n";
import type { SceneApi } from "./scene";

const $ = <T extends HTMLElement>(s: string): T | null => document.querySelector<T>(s);
const root = document.documentElement;
const reduceMq = matchMedia("(prefers-reduced-motion: reduce)");
const wideMq = matchMedia("(min-width: 900px)");

let lang: Lang = initialLang();
applyLang(lang);
let scene: SceneApi | null = null;

document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    applyLang(lang);
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    scene?.setLang(lang);
    requestAnimationFrame(measure);
  }));

document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", () => {
    const pre = document.getElementById(b.dataset.copy!);
    if (!pre) return;
    const d = lang === "tr" ? tr : en;
    void navigator.clipboard?.writeText(pre.textContent ?? "").then(() => {
      b.textContent = d["copied"]!;
      setTimeout(() => { b.textContent = d["copy"]!; }, 1400);
    }).catch(() => { /* clipboard blocked */ });
  }));

// nav border once scrolled
const nav = $("#nav");
// static crops of the real screenshots (mobile, reduced motion): CSS variables from data-crop
document.querySelectorAll<HTMLElement>(".shot[data-crop]").forEach((f) => {
  const [x0, y0, x1, y1] = f.dataset.crop!.split(",").map(Number) as [number, number, number, number];
  const w = (x1 - x0) / 1600, h = (y1 - y0) / 1000;
  f.style.setProperty("--x", String(x0 / 1600));
  f.style.setProperty("--y", String(y0 / 1000));
  f.style.setProperty("--w", String(w));
  f.style.setProperty("--h", String(h));
  f.style.setProperty("--ar", String((1600 * w) / (1000 * h)));
});

// ---- scroll -> chapter coordinate ----
const chEls = Array.from(document.querySelectorAll<HTMLElement>("[data-ch]"));
const stepEls = Array.from(document.querySelectorAll<HTMLElement>("#steps li"));
const story = $("#story")!;
let anchors: number[] = [];
let vh = innerHeight;
let lastCur = -1;

function measure(): void {
  vh = innerHeight;
  const y = scrollY;
  anchors = chEls.map((e, k) => {
    if (k === 0) return 0;
    const r = e.getBoundingClientRect();
    return r.top + y + r.height / 2 - vh / 2;
  });
  const cap = $(".ch .cap");
  const capPx = cap ? cap.getBoundingClientRect().right + 20 : 440;
  const hm = $(".hero-meta");
  scene?.resize(use3D() ? capPx : 0, hm ? hm.getBoundingClientRect().bottom + y : 0);
  update();
}

const smooth = (t: number): number => (t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t));

function update(): void {
  nav?.classList.toggle("on", scrollY > 8);
  if (!anchors.length) return;
  const y = scrollY;
  let i = 0;
  for (let k = 0; k < anchors.length; k++) if (anchors[k]! <= y) i = k;
  let p: number;
  if (i >= anchors.length - 1) p = anchors.length - 1;
  else {
    const f = (y - anchors[i]!) / Math.max(1, anchors[i + 1]! - anchors[i]!);
    p = i + smooth((f - 0.3) / 0.4);
  }
  scene?.setProgress(p);
  story.classList.toggle("rail", p > 0.7 && p < anchors.length - 1.3);
  const cur = Math.round(p) - 1; // steps 0..5 map to chapters 1..6
  if (cur !== lastCur) {
    lastCur = cur;
    stepEls.forEach((s, k) => { s.classList.toggle("cur", k === cur); s.classList.toggle("done", k < cur); });
  }
}

function use3D(): boolean { return wideMq.matches && !reduceMq.matches && glOk; }
let glOk = true;
function syncMode(): void {
  const st = !use3D();
  root.classList.toggle("static", st);
  if (st) { scene?.setActive(false); root.classList.remove("gl-ready"); }
  else if (!scene) void boot();
  else { scene.setActive(true); root.classList.add("gl-ready"); }
  requestAnimationFrame(measure);
}

async function boot(): Promise<void> {
  try {
    const probe = document.createElement("canvas");
    if (!(probe.getContext("webgl2"))) { glOk = false; syncMode(); return; }
    const mod = await import("./scene");
    const canvas = $<HTMLCanvasElement>("#gl")!;
    scene = mod.createScene(canvas, $("#tags")!, lang);
    measure();
    await scene.ready;
    if (use3D()) root.classList.add("gl-ready");
    story.classList.add("story-on");
  } catch {
    glOk = false;
    scene?.dispose(); scene = null;
    syncMode();
  }
}

// reveal captions once, as their chapter nears the viewport
const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("seen"); io.unobserve(e.target); } }), { rootMargin: "0px 0px -25% 0px" });
chEls.forEach((e) => io.observe(e));
// pause rendering when the story is off screen
new IntersectionObserver((es) => { const on = es[0]!.isIntersecting; if (use3D()) scene?.setActive(on && !document.hidden); }).observe(story);
document.addEventListener("visibilitychange", () => { if (use3D()) scene?.setActive(!document.hidden); });

addEventListener("scroll", update, { passive: true });
addEventListener("resize", () => { requestAnimationFrame(measure); });
wideMq.addEventListener("change", syncMode);
reduceMq.addEventListener("change", syncMode);
addEventListener("pagehide", () => { scene?.dispose(); scene = null; });

measure();
// three.js is loaded after the first paint so the hero text appears instantly
if (use3D()) {
  const go = (): void => { void boot(); };
  requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(go, 60)));
}
