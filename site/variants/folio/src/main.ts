import "./style.css";
import { applyLang, initialLang, type Lang } from "./i18n";
import type { Drawing } from "./scene";

const $ = <T extends HTMLElement>(s: string): T | null => document.querySelector<T>(s);
const reduce = matchMedia("(prefers-reduced-motion: reduce)");
const N_CH = 10;

let lang: Lang = initialLang();
applyLang(lang);

document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    applyLang(lang);
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    drawing?.setLang(lang);
    requestAnimationFrame(measure);
  }));

// copy buttons
document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", () => {
    const pre = document.getElementById(b.dataset.copy!);
    if (!pre) return;
    const done = (): void => {
      b.classList.add("ok");
      b.textContent = lang === "tr" ? "Kopyalandı" : "Copied";
      setTimeout(() => { b.classList.remove("ok"); b.textContent = lang === "tr" ? "Kopyala" : "Copy"; }, 1400);
    };
    void navigator.clipboard?.writeText(pre.textContent ?? "").then(done).catch(() => { /* clipboard blocked */ });
  }));

// ---- scroll -> story coordinates ----
const chapters = Array.from(document.querySelectorAll<HTMLElement>(".ch"));
const caps = Array.from(document.querySelectorAll<HTMLElement>(".cap"));
const capn = $("#capn");
const prog = $("#prog");
const nav = $("#nav");
const story = $("#read")!;
let tops: number[] = [];
let bottom = 0;
let scrollY = window.scrollY;
let vh = window.innerHeight;
let activeCh = -1;
let stickyBottom = 0;

function measure(): void {
  vh = window.innerHeight;
  const y = window.scrollY;
  tops = chapters.map((c) => c.getBoundingClientRect().top + y);
  bottom = story.getBoundingClientRect().bottom + y;
  // the reading line: just under the sticky stage on narrow screens, mid-screen on wide ones
  const st = $(".stage");
  const narrow = matchMedia("(max-width: 899px)").matches;
  stickyBottom = narrow && st ? 56 + st.offsetHeight + 60 : vh * 0.58;
  wake();
}

function target(): number {
  const y = scrollY + stickyBottom;
  let i = 0;
  for (let k = 0; k < tops.length; k++) if (tops[k]! <= y) i = k;
  if (!tops.length || y < tops[0]!) return 0;
  const end = i + 1 < tops.length ? tops[i + 1]! : bottom;
  const u = Math.min(1, Math.max(0, (y - tops[i]!) / Math.max(1, end - tops[i]!)));
  // static figures: each chapter shows its finished state
  if (reduce.matches) return i + 0.97;
  return Math.min(N_CH - 0.0001, i + u);
}

let drawing: Drawing | null = null;
let raf = 0;
let visible = true;
let cur = 0, tgt = 0;
let lastT = 0;

function setActive(i: number): void {
  if (i === activeCh) return;
  activeCh = i;
  caps.forEach((c, k) => c.classList.toggle("on", k === i));
  if (capn) capn.textContent = `${String(i + 1).padStart(2, "0")} / ${N_CH}`;
}

function frame(t: number): void {
  raf = 0;
  if (!drawing || !visible || document.hidden) return;
  const dt = Math.min(0.1, (t - lastT) / 1000 || 0.016);
  lastT = t;
  const k = reduce.matches ? 1 : 1 - Math.exp(-dt * 8);
  cur += (tgt - cur) * k;
  const done = Math.abs(tgt - cur) < 0.0008;
  if (done) cur = tgt;
  setActive(Math.min(N_CH - 1, Math.max(0, Math.floor(cur + 0.0001))));
  drawing.update(cur);
  drawing.render();
  if (!done) raf = requestAnimationFrame(frame);
}

function wake(): void {
  tgt = target();
  if (!raf && drawing && visible) raf = requestAnimationFrame(frame);
}

function chrome(): void {
  const max = Math.max(1, document.documentElement.scrollHeight - vh);
  if (prog) prog.style.transform = `scaleX(${Math.min(1, Math.max(0, scrollY / max))})`;
  nav?.classList.toggle("on", scrollY > 8);
}

window.addEventListener("scroll", () => { scrollY = window.scrollY; chrome(); wake(); }, { passive: true });
window.addEventListener("resize", () => { measure(); fit(); chrome(); });
void document.fonts?.ready.then(measure);
window.addEventListener("load", measure);
chrome();

const canvas = $<HTMLCanvasElement>("#gl")!;
const wrap = $("#cwrap")!;

function fit(): void {
  if (!drawing) return;
  const r = wrap.getBoundingClientRect();
  drawing.resize(r.width, r.height, Math.min(window.devicePixelRatio || 1, 2));
  wake();
  if (!raf) { drawing.update(cur); drawing.render(); }
}

async function boot(): Promise<void> {
  try {
    const probe = document.createElement("canvas");
    if (!(probe.getContext("webgl2") || probe.getContext("webgl"))) throw new Error("no webgl");
    const { Drawing } = await import("./scene");
    drawing = new Drawing(canvas, Array.from(document.querySelectorAll<HTMLElement>(".tag")), lang);
  } catch {
    document.documentElement.classList.add("no-gl");
    return;
  }
  drawing.onTexture = () => { if (!raf) wake(); if (!raf && drawing) { drawing.update(cur); drawing.render(); } };
  measure();
  cur = tgt;
  setActive(Math.min(N_CH - 1, Math.max(0, Math.floor(cur))));
  fit();
  if ("ResizeObserver" in window) new ResizeObserver(() => { measure(); fit(); }).observe(wrap);
  new IntersectionObserver((es) => {
    visible = es[0]!.isIntersecting;
    if (visible) wake();
  }, { rootMargin: "100px" }).observe(story);
  reduce.addEventListener("change", () => { measure(); cur = tgt; wake(); });
}
// three.js is a separate chunk, fetched after the page has painted
if ("requestIdleCallback" in window) (window as unknown as { requestIdleCallback: (f: () => void, o: object) => void }).requestIdleCallback(() => void boot(), { timeout: 1200 });
else setTimeout(() => void boot(), 200);

// ---- nav: mark the section in view ----
const secs = ["story", "features", "install"].map((id) => document.getElementById(id)).filter((e): e is HTMLElement => !!e);
const links = Array.from(document.querySelectorAll<HTMLAnchorElement>(".links a[href^='#']"));
const spy = new IntersectionObserver((es) => {
  es.forEach((e) => {
    if (!e.isIntersecting) return;
    links.forEach((a) => {
      if (a.getAttribute("href") === `#${e.target.id}`) a.setAttribute("aria-current", "true");
      else a.removeAttribute("aria-current");
    });
  });
}, { rootMargin: "-45% 0px -50% 0px" });
secs.forEach((s) => spy.observe(s));

document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });
window.addEventListener("pagehide", (e) => {
  if (raf) cancelAnimationFrame(raf);
  raf = 0;
  if (!e.persisted) { drawing?.dispose(); drawing = null; }
});
window.addEventListener("pageshow", (e) => { if (e.persisted) { measure(); fit(); } });
