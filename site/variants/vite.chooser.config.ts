import { defineConfig } from "vite";

const root = new URL(".", import.meta.url).pathname;

// Chooser page only. Must not empty dist/variants (the variant builds live there).
export default defineConfig({
  root,
  base: "./",
  publicDir: false,
  build: { outDir: "../dist/variants", emptyOutDir: false },
});
