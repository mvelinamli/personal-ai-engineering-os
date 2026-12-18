import "./style.css";
import { applyLang, initialLang, type Lang, en, tr } from "./i18n";
import type { SceneApi } from "./scene";

const $ = <T extends HTMLElement>(s: string): T | null => document.querySelector<T>(s);
const root = document.documentElement;
const isStatic = root.classList.contains("static");
const dict = (l: Lang) => (l === "tr" ? tr : en);

let lang: Lang = initialLang();
applyLang(lang);
let scene: SceneApi | null = null;

// ---- language ----
document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => {
    lang = b.dataset.lang as Lang;
    applyLang(lang);
    setFallback();
    const u = new URL(location.href);
    u.searchParams.set("lang", lang);
    history.replaceState(null, "", u);
    if (scene) { scene.setLang(lang); if (isStatic) void renderStatics(); }
    requestAnimationFrame(measure);
  }));

// ---- copy buttons (clipboard API with execCommand fallback) ----
function legacyCopy(text: string): boolean {
  const ta = document.createElement("textarea");
  ta.value = text; ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}
document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", async () => {
    const pre = document.getElementById(b.dataset.copy!);
    if (!pre) return;
    const text = pre.textContent ?? "";
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch { ok = legacyCopy(text); }
    if (ok) {
      b.textContent = dict(lang)["copied"]!;
      setTimeout(() => { b.textContent = dict(lang)["copy"]!; }, 1400);
    }
  }));

// ---- fallback screenshots in the static figures ----
const figs = Array.from(document.querySelectorAll<HTMLImageElement>(".fig img[data-fb]"));
const rendered = new WeakSet<HTMLImageElement>();
function setFallback(): void {
  figs.forEach((img) => {
    if (rendered.has(img)) return;
    img.src = `./img/${img.dataset.fb}${lang === "tr" ? "-tr" : ""}.webp`;
  });
}
setFallback();

// ---- nav theme + rail ----
const nav = $("#nav")!;
const rail = $("#rail")!;
const themed = Array.from(document.querySelectorAll<HTMLElement>("#story, #features, #install, #faq, #foot"));
const story = $("#story")!;
const chEls = Array.from(document.querySelectorAll<HTMLElement>("[data-ch]"));
const railLinks = Array.from(rail.querySelectorAll<HTMLAnchorElement>("a"));
let anchors: number[] = [];
const caps = chEls.map((e) => e.querySelector<HTMLElement>(".cap")!);
const capO: number[] = caps.map(() => -1);
let vh = innerHeight;
let lastDark = true, lastRail = -2, lastScrolled = false;

function measure(): void {
  vh = innerHeight;
  const y = scrollY;
  anchors = chEls.map((e, k) => (k === 0 ? 0 : e.getBoundingClientRect().top + y + e.offsetHeight / 2 - vh / 2));
  if (scene && !isStatic) { const st = $(".stage")!.getBoundingClientRect(); scene.resize(st.width, st.height); }
  update();
}

function update(): void {
  const y = scrollY;
  const scrolled = y > 8;
  if (scrolled !== lastScrolled) { nav.classList.toggle("on", scrolled); lastScrolled = scrolled; }
  let dark = true;
  for (const s of themed) {
    const r = s.getBoundingClientRect();
    if (r.top <= 28 && r.bottom > 28) { dark = s.id === "story" || s.id === "foot"; break; }
  }
  if (dark !== lastDark) { nav.classList.toggle("dark", dark); nav.classList.toggle("light", !dark); lastDark = dark; }

  if (!anchors.length) return;
  let i = 0;
  for (let k = 0; k < anchors.length; k++) if (anchors[k]! <= y) i = k;
  const nx = anchors[i + 1];
  const p = nx === undefined ? i : i + Math.min(1, (y - anchors[i]!) / (nx - anchors[i]!));
  const cur = Math.round(p) - 1; // chapter index for rail (-1 = hero)
  const sr = story.getBoundingClientRect();
  const inStory = sr.top < vh * 0.4 && sr.bottom > vh * 0.6;
  const idx = inStory ? cur : -2;
  if (idx !== lastRail) {
    rail.classList.toggle("show", inStory && !isStatic && cur >= 0);
    railLinks.forEach((a, k) => { if (k === cur) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); });
    lastRail = idx;
  }
  if (!isStatic) {
    caps.forEach((c, k) => {
      const d = Math.abs(y - anchors[k]!) / vh;
      const o = k === 0 ? Math.min(1, Math.max(0, 1 - (d - 0.15) / 0.3)) : Math.min(1, Math.max(0, 1 - (d - 0.2) / 0.25));
      const q = Math.round(o * 50) / 50;
      if (q !== capO[k]) { c.style.opacity = String(q); c.style.pointerEvents = q < 0.2 ? "none" : ""; capO[k] = q; }
    });
  }
  if (scene && !isStatic) scene.setTarget(p);
}

let ticking = false;
addEventListener("scroll", () => {
  if (ticking) return;
  ticking = true;
  requestAnimationFrame(() => { ticking = false; update(); });
}, { passive: true });
addEventListener("resize", () => requestAnimationFrame(measure));
measure();

// ---- three.js: loaded after first paint ----
async function renderStatics(): Promise<void> {
  if (!scene) return;
  for (let k = 0; k < figs.length; k++) {
    const img = figs[k]!;
    const ch = chEls.indexOf(img.closest<HTMLElement>("[data-ch]")!);
    const url = await scene.renderStatic(ch, 1200, 900);
    img.src = url; img.classList.add("rendered"); rendered.add(img);
  }
}

async function boot(): Promise<void> {
  const mod = await import("./scene");
  const canvas = $<HTMLCanvasElement>("#gl")!;
  const names = (l: Lang): string[] => [dict(l)["tag.repo"]!, dict(l)["wt.1"]!, dict(l)["wt.2"]!, dict(l)["wt.3"]!];
  try {
    scene = await mod.createScene(canvas, "./", lang, names);
  } catch { return; /* WebGL unavailable: posters and screenshots stay */ }
  if (isStatic) {
    await renderStatics();
    return;
  }
  const st = $(".stage")!.getBoundingClientRect();
  scene.resize(st.width, st.height);
  measure();
  scene.setTarget(anchorP(), true);
  await scene.firstFrame;
  root.classList.add("gl-on");
  const io = new IntersectionObserver((es) => { scene?.setActive(es.some((e) => e.isIntersecting) && !document.hidden); }, { rootMargin: "100px" });
  io.observe(story);
  document.addEventListener("visibilitychange", () => { scene?.setActive(!document.hidden); });
  addEventListener("pagehide", () => { scene?.dispose(); scene = null; io.disconnect(); });
}
function anchorP(): number {
  const y = scrollY; let i = 0;
  for (let k = 0; k < anchors.length; k++) if (anchors[k]! <= y) i = k;
  const nx = anchors[i + 1];
  return nx === undefined ? i : i + Math.min(1, (y - anchors[i]!) / (nx - anchors[i]!));
}

const start = (): void => { void boot(); };
if (document.readyState === "complete") setTimeout(start, 0); else addEventListener("load", () => setTimeout(start, 0), { once: true });
