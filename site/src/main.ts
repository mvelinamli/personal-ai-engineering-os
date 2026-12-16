import "./style.css";
import { applyLang, initialLang, tr, en, type Lang } from "./i18n";
import { createHeroScene, type HeroScene } from "./scene";

const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
let scene: HeroScene | null = null;

function mountScene(): void {
  scene?.destroy();
  const canvas = document.getElementById("hero-canvas") as HTMLCanvasElement | null;
  scene = canvas ? createHeroScene(canvas, reduced.matches) : null;
}

function setLang(lang: Lang): void {
  applyLang(lang);
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang)),
  );
  document.querySelectorAll<HTMLAnchorElement>("a[data-shot-link]").forEach((a) => {
    a.href = `./img/${a.dataset.shotLink}${lang === "tr" ? "-tr" : ""}.png`;
  });
  const dict = lang === "tr" ? tr : en;
  document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) => (b.textContent = dict["start.copy"] ?? "Copy"));
}

document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
  b.addEventListener("click", () => setLang(b.dataset.lang as Lang)),
);

document.querySelectorAll<HTMLButtonElement>("button.copy").forEach((b) =>
  b.addEventListener("click", async () => {
    const code = b.parentElement?.querySelector("code")?.textContent ?? "";
    const lang = document.documentElement.lang === "tr" ? tr : en;
    try {
      await navigator.clipboard.writeText(code);
      b.textContent = lang["start.copied"] ?? "Copied";
      window.setTimeout(() => (b.textContent = lang["start.copy"] ?? "Copy"), 1500);
    } catch { /* clipboard unavailable: text stays selectable */ }
  }),
);

setLang(initialLang());
mountScene();
reduced.addEventListener("change", mountScene);
window.addEventListener("pagehide", () => scene?.destroy());
