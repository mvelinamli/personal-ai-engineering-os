# aios product site

Static product website for Personal AI Engineering OS: Vite + TypeScript + Three.js. No backend,
no analytics, no external fonts or CDNs; it works offline. English by default with a TR/EN toggle
(stored in `localStorage`). The page is a scroll-driven story: a pinned Three.js stage (one Points cloud morphing between 10
chapter formations) with HTML panels scrolling past it. Native scrolling only, no wheel hijack.
Deep links: `#ch0`..`#ch9` or `?chapter=N` (also `?lang=tr`). `prefers-reduced-motion` renders a
static frame per chapter; the render loop runs only while the story is visible and the tab is
visible, and the pixel ratio is capped at 2. On <760px the stage is a sticky band above the text.

## Develop

```bash
cd site
npm install
npm run dev        # http://localhost:5173
```

## Build and preview

```bash
npm run build      # tsc --noEmit, then vite build -> site/dist
npm run preview    # serves site/dist
```

`vite.config.ts` sets `base: './'`, so `dist/` works from any subpath.

## Content

- Copy lives in `src/i18n.ts` (EN and TR dictionaries, keyed by `data-i18n` attributes in `index.html`).
- Screenshots in `public/img/` are copies of `docs/images/`; refresh them when those change.
- Story copy: `src/story-i18n.ts` (EN/TR). Chapters are `section.chapter` in `index.html`.
- The Three.js scene (formations per chapter) is `src/scene.ts`; scroll logic is `src/main.ts`.

## Variants

[Orbit](variants/orbit/README.md) is a standalone 12-scene interactive demo in Turkish and English using Three.js, GSAP
ScrollTrigger and Lenis. It has its own lockfile and build. Run `cd variants/orbit && npm ci && npm run dev`
from `site/`. The shared variant scripts below do not include Orbit.

Five alternative story-driven sites live in `variants/`: showcase (the product in light space, real screenshots on 3D panels), console (scroll-driven terminal replay with a 3D run graph), live (the app UI recreated in CSS3D with WebGL connector lines and a clickable demo), device (a procedural 3D laptop that opens and unfolds the architecture) and matrix (monochrome dot-matrix hardware-brand look, a dot field that morphs between forms). Each is
self-contained (own `vite.config.ts`, `tsconfig.json`, `src/`, optional `public/`) and shares only the
`three` dependency.

```bash
npm run dev:showcase    # or dev:console / dev:live / dev:device / dev:matrix
npm run build:variants  # -> dist/variants/{showcase,console,live,device,matrix} + dist/variants/index.html (chooser)
npm run build:all       # main site first (it empties dist/), then the variants
npm run typecheck       # main + all five variants
```

Build order matters: the main build empties `dist/`, the variant builds only empty their own folder.

## Deploying to GitHub Pages (manual, not automated here)

No workflow is included. One way: build, then publish the contents of `site/dist` to a `gh-pages`
branch (or use a Pages workflow that runs `npm ci && npm run build` in `site/` and uploads
`site/dist` as the Pages artifact). Because the base is relative, the project-pages URL
(`https://<user>.github.io/<repo>/`) needs no extra configuration.
