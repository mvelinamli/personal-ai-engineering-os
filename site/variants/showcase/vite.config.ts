import { defineConfig } from "vite";

const root = new URL(".", import.meta.url).pathname;

export default defineConfig({
  root,
  base: "./",
  build: {
    outDir: "../../dist/variants/showcase",
    emptyOutDir: true,
    chunkSizeWarningLimit: 700,
  },
});
