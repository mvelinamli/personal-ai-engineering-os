import "./style.css";
import { applyLang, initialLang, tr, en, type Lang } from "./i18n";
import { createStoryScene, CHAPTERS, type StoryScene } from "./scene";

const reducedMq = window.matchMedia("(prefers-reduced-motion: reduce)");
const mobileMq = window.matchMedia("(max-width: 760px)");
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T | null;
const dict = () => (document.documentElement.lang === "tr" ? tr : en);

const story = $("story")!;
const stage = story.querySelector<HTMLElement>(".stage")!;
const canvas = $<HTMLCanvasElement>("stage-canvas")!;
const chapters = [...story.querySelectorAll<HTMLElement>(".chapter")];
const dots = [...document.querySelectorAll<HTMLAnchorElement>("a[data-dot]")];
const bar = $("progress")!;
const dotsNav = $("dots")!;
const hudCh = $("hud-ch")!;
const hudTxt = $("hud-txt")!;
const parEls = [...document.querySelectorAll<HTMLElement>("[data-par]")].map((el) => ({
  el,
  k: parseFloat(el.dataset.par ?? "0.07"),
  i: chapters.indexOf(el.parentElement as HTMLElement),
}));
let parReset = false;

let scene: StoryScene | null = null;
let centers: number[] = [];
let probe = 0, vh = 1, docMax = 1;
let storyVisible = true, dirty = true, raf = 0, active = -1;
let pointerX = 0, pointerY = 0;
let hud = { text: "", start: 0, shown: -1 };
let t = 0;

/* ---------- layout cache (never read layout inside the frame) ---------- */
function measure(): void {
  const sy = window.scrollY;
  vh = window.innerHeight;
  centers = chapters.map((c) => {
    const r = c.getBoundingClientRect();
    return r.top + sy + r.height / 2;
  });
  const hh = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--hh")) || 56;
  probe = mobileMq.matches ? (hh + stage.offsetHeight + vh) / 2 : vh / 2;
  docMax = Math.max(1, document.documentElement.scrollHeight - vh);
  if (scene) scene.resize(canvas.clientWidth || 1, canvas.clientHeight || 1);
  dirty = true;
}

function chapterT(y: number): number {
  const p = y + probe, n = centers.length;
  if (p <= centers[0]!) return 0;
  for (let i = 0; i < n - 1; i++) {
    if (p < centers[i + 1]!) return i + (p - centers[i]!) / (centers[i + 1]! - centers[i]!);
  }
  return n - 1;
}

/* ---------- per-frame work ---------- */
function setActive(i: number, instant: boolean): void {
  if (i === active) return;
  active = i;
  dots.forEach((d, k) => (k === i ? d.setAttribute("aria-current", "step") : d.removeAttribute("aria-current")));
  hudCh.textContent = `${String(i).padStart(2, "0")}/09`;
  hud = { text: dict()[`hud.${i}`] ?? "", start: performance.now(), shown: -1 };
  if (instant) {
    hudTxt.textContent = hud.text;
    hud.shown = hud.text.length;
  }
}

function tick(): void {
  raf = 0;
  const sy = window.scrollY; // single read per frame
  const reduced = reducedMq.matches;
  bar.style.transform = `scaleX(${Math.min(1, Math.max(0, sy / docMax)).toFixed(4)})`;
  t = chapterT(sy);
  const idx = Math.min(CHAPTERS - 1, Math.round(t));
  dotsNav.classList.toggle("off", !storyVisible);
  setActive(idx, reduced);

  if (!reduced) {
    parReset = false;
    for (const p of parEls) {
      const off = p.i >= 0 ? sy + probe - centers[p.i]! : 0;
      p.el.style.transform = `translate3d(0,${(-off * p.k).toFixed(1)}px,0)`;
    }
    if (hud.shown < hud.text.length) {
      const n = Math.min(hud.text.length, Math.floor((performance.now() - hud.start) / 22));
      if (n !== hud.shown) { hud.shown = n; hudTxt.textContent = hud.text.slice(0, n); }
    }
  }

  else if (!parReset) {
    parReset = true;
    for (const p of parEls) p.el.style.transform = "";
  }

  if (scene && storyVisible) {
    scene.setProgress(reduced ? Math.round(t) : t);
    scene.setPointer(pointerX, pointerY);
    scene.render(reduced ? 0 : performance.now() / 1000);
  }
  dirty = false;
  schedule();
}

function animating(): boolean {
  return !reducedMq.matches && storyVisible && !document.hidden && !!scene;
}

function schedule(): void {
  if (raf) return;
  if (animating() || dirty || (hud.shown < hud.text.length && !reducedMq.matches)) raf = requestAnimationFrame(tick);
}

function invalidate(): void {
  dirty = true;
  schedule();
}

/* ---------- scene lifecycle ---------- */
function mountScene(): void {
  scene?.destroy();
  scene = null;
  try {
    scene = createStoryScene(canvas);
    document.documentElement.classList.remove("no-webgl");
  } catch {
    document.documentElement.classList.add("no-webgl");
  }
  measure();
  invalidate();
}

/* ---------- i18n ---------- */
function setLang(lang: Lang): void {
  applyLang(lang);
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang)),
  );
  document.querySelectorAll<HTMLAnchorElement>("a[data-shot-link]").forEach((a) => {
    a.href = `./img/${a.dataset.shotLink}${lang === "tr" ? "-tr" : ""}.png`;
  });
  const d = lang === "tr" ? tr : en;
  document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) => (b.textContent = d["start.copy"] ?? "Copy"));
  bar.parentElement?.setAttribute("aria-label", d["story.progress"] ?? "");
  const keep = active;
  active = -1;
  if (keep >= 0) setActive(keep, true);
  requestAnimationFrame(measure);
}

document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => setLang(b.dataset.lang as Lang)),
);
document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", async () => {
    const code = b.parentElement?.querySelector("code")?.textContent ?? "";
    try {
      await navigator.clipboard.writeText(code);
      b.textContent = dict()["start.copied"] ?? "Copied";
      window.setTimeout(() => (b.textContent = dict()["start.copy"] ?? "Copy"), 1500);
    } catch { /* clipboard unavailable: text stays selectable */ }
  }),
);

/* ---------- observers ---------- */
const revealIO = new IntersectionObserver(
  (es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); revealIO.unobserve(e.target); } }),
  { threshold: 0.25 },
);
document.querySelectorAll(".reveal, .chapter .panel").forEach((el) => revealIO.observe(el));

const countIO = new IntersectionObserver((es) => es.forEach((e) => {
  if (!e.isIntersecting) return;
  countIO.unobserve(e.target);
  const el = e.target as HTMLElement;
  const to = Number(el.dataset.count), from = Number(el.dataset.from ?? 0);
  if (reducedMq.matches || from === to) { el.textContent = String(to); return; }
  const t0 = performance.now() + 250;
  const step = (now: number) => {
    const u = Math.min(1, Math.max(0, (now - t0) / 1000));
    el.textContent = String(Math.round(from + (to - from) * (1 - Math.pow(1 - u, 3))));
    if (u < 1) requestAnimationFrame(step);
  };
  el.textContent = String(from);
  requestAnimationFrame(step);
}), { threshold: 0.6 });
document.querySelectorAll("[data-count]").forEach((el) => countIO.observe(el));

new IntersectionObserver((es) => { storyVisible = es[0]!.isIntersecting; invalidate(); }, { rootMargin: "100px" }).observe(story);

/* ---------- events ---------- */
window.addEventListener("scroll", invalidate, { passive: true });
window.addEventListener("resize", () => { measure(); invalidate(); }, { passive: true });
window.addEventListener("load", () => { measure(); invalidate(); });
window.addEventListener("pointermove", (e) => {
  pointerX = (e.clientX / window.innerWidth - 0.5) * 2;
  pointerY = (e.clientY / window.innerHeight - 0.5) * 2;
}, { passive: true });
document.addEventListener("visibilitychange", invalidate);
reducedMq.addEventListener("change", () => { measure(); invalidate(); });
mobileMq.addEventListener("change", () => { measure(); invalidate(); });
window.addEventListener("pagehide", () => { scene?.destroy(); scene = null; });
window.addEventListener("pageshow", (e) => { if (e.persisted && !scene) mountScene(); });
new ResizeObserver(() => { measure(); invalidate(); }).observe(story);
canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); document.documentElement.classList.add("no-webgl"); });

/* keyboard: PageUp/PageDown stay native; J/K style is not hijacked. Dots are real links. */

/* ---------- boot + deep link (?chapter=N or #chN) ---------- */
setLang(initialLang());
mountScene();
{
  const q = new URLSearchParams(location.search).get("chapter");
  const h = /^#ch(\d)$/.exec(location.hash);
  const n = q !== null && /^\d$/.test(q) ? Number(q) : h ? Number(h[1]) : -1;
  if (n > 0 && n < CHAPTERS) {
    const go = () => {
      measure();
      window.scrollTo({ top: Math.max(0, centers[n]! - probe), behavior: "instant" as ScrollBehavior });
      invalidate();
    };
    go();
    window.addEventListener("load", go, { once: true });
  }
}
