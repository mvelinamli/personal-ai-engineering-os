# aios product site

Static product website for Personal AI Engineering OS: Vite + TypeScript + Three.js. No backend,
no analytics, no external fonts or CDNs; it works offline. English by default with a TR/EN toggle
(stored in `localStorage`). The hero scene respects `prefers-reduced-motion` (single static frame),
pauses when the tab is hidden or scrolled out of view, and caps the pixel ratio at 2.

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
- The Three.js scene is `src/scene.ts`.

## Deploying to GitHub Pages (manual, not automated here)

No workflow is included. One way: build, then publish the contents of `site/dist` to a `gh-pages`
branch (or use a Pages workflow that runs `npm ci && npm run build` in `site/` and uploads
`site/dist` as the Pages artifact). Because the base is relative, the project-pages URL
(`https://<user>.github.io/<repo>/`) needs no extra configuration.
