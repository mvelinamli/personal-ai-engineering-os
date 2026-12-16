import "./style.css";
import { applyLang, initialLang, type Lang } from "./i18n";
import type { Drawing } from "./scene";

const $ = <T extends HTMLElement>(s: string): T | null => document.querySelector<T>(s);
const reduce = matchMedia("(prefers-reduced-motion: reduce)");

let lang: Lang = initialLang();
applyLang(lang);

document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    applyLang(lang);
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    requestAnimationFrame(measure);
  }));

// copy buttons
document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", () => {
    const pre = document.getElementById(b.dataset.copy!);
    if (!pre) return;
    const label = b.textContent;
    void navigator.clipboard?.writeText(pre.textContent ?? "").then(() => {
      b.textContent = lang === "tr" ? "Kopyalandı" : "Copied";
      setTimeout(() => { b.textContent = label; }, 1400);
    }).catch(() => { /* clipboard blocked */ });
  }));

// ---- scroll -> chapter coordinates ----
const chapters = Array.from(document.querySelectorAll<HTMLElement>(".ch"));
const caps = Array.from(document.querySelectorAll<HTMLElement>(".cap"));
const capn = $("#capn");
const prog = $("#prog");
const read = $("#read")!;
let tops: number[] = [];
let bottom = 0;
let scrollY = window.scrollY;
let vh = window.innerHeight;
let activeCh = -1;

function measure(): void {
  vh = window.innerHeight;
  const y = window.scrollY;
  tops = chapters.map((c) => c.getBoundingClientRect().top + y);
  bottom = read.getBoundingClientRect().bottom + y;
  wake();
}

function target(): { f: number; cam: number } {
  const y = scrollY + vh * 0.5;
  let i = 0;
  for (let k = 0; k < tops.length; k++) if (tops[k]! <= y) i = k;
  const end = i + 1 < tops.length ? tops[i + 1]! : bottom;
  const u = tops.length ? Math.min(1, Math.max(0, (y - tops[i]!) / Math.max(1, end - tops[i]!))) : 0;
  if (reduce.matches) return { f: i + 0.9999, cam: i };
  // the last chapter is scrubbed against the reader's actual arrival at its foot
  return { f: i + u, cam: i + u };
}

let drawing: Drawing | null = null;
let raf = 0;
let visible = true;
let curF = 0, curCam = 0, tgtF = 0, tgtCam = 0;
let lastT = 0;

function setActive(i: number): void {
  if (i === activeCh) return;
  activeCh = i;
  caps.forEach((c, k) => c.classList.toggle("on", k === i));
  if (capn) capn.textContent = `${String(i + 1).padStart(2, "0")} / 10`;
}

function frame(t: number): void {
  raf = 0;
  if (!drawing || !visible || document.hidden) return;
  const dt = Math.min(0.1, (t - lastT) / 1000 || 0.016);
  lastT = t;
  const k = reduce.matches ? 1 : 1 - Math.exp(-dt * 7);
  curF += (tgtF - curF) * k;
  curCam += (tgtCam - curCam) * k;
  const done = Math.abs(tgtF - curF) < 0.0008 && Math.abs(tgtCam - curCam) < 0.0008;
  if (done) { curF = tgtF; curCam = tgtCam; }
  setActive(Math.min(9, Math.max(0, Math.floor(curCam + 0.0001))));
  drawing.update(curF, curCam);
  drawing.render();
  if (!done) raf = requestAnimationFrame(frame);
}

function wake(): void {
  const t = target();
  tgtF = t.f; tgtCam = t.cam;
  if (prog) prog.style.transform = `scaleX(${Math.min(1, Math.max(0, scrollY / Math.max(1, document.documentElement.scrollHeight - vh)))})`;
  if (!raf && drawing && visible) raf = requestAnimationFrame(frame);
}

window.addEventListener("scroll", () => { scrollY = window.scrollY; wake(); }, { passive: true });
window.addEventListener("resize", () => { measure(); fit(); });
void document.fonts?.ready.then(measure);
window.addEventListener("load", measure);

const canvas = $<HTMLCanvasElement>("#gl")!;
const wrap = $("#cwrap")!;

function fit(): void {
  if (!drawing) return;
  const r = wrap.getBoundingClientRect();
  drawing.resize(r.width, r.height, Math.min(window.devicePixelRatio || 1, 2));
  wake();
  if (!raf) { drawing.update(curF, curCam); drawing.render(); }
}

async function boot(): Promise<void> {
  try {
    const probe = document.createElement("canvas");
    if (!(probe.getContext("webgl2") || probe.getContext("webgl"))) throw new Error("no webgl");
    const { Drawing } = await import("./scene");
    drawing = new Drawing(canvas, Array.from(document.querySelectorAll<HTMLElement>(".tag")));
  } catch {
    document.documentElement.classList.add("no-gl");
    return;
  }
  measure();
  curF = tgtF; curCam = tgtCam;
  setActive(0);
  fit();
  if ("ResizeObserver" in window) new ResizeObserver(() => fit()).observe(wrap);
  new IntersectionObserver((es) => {
    visible = es[0]!.isIntersecting;
    if (visible) wake();
  }, { rootMargin: "100px" }).observe(read);
  reduce.addEventListener("change", () => { measure(); curF = tgtF; curCam = tgtCam; wake(); });
}
void boot();

document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });
window.addEventListener("pagehide", (e) => {
  if (raf) cancelAnimationFrame(raf);
  raf = 0;
  if (!e.persisted) { drawing?.dispose(); drawing = null; }
});
window.addEventListener("pageshow", (e) => { if (e.persisted) { measure(); fit(); } });
