import { defineConfig } from "vite";

const root = new URL(".", import.meta.url).pathname;

export default defineConfig({
  root,
  base: "./",
  build: {
    outDir: "../../dist/variants/device",
    emptyOutDir: true,
    chunkSizeWarningLimit: 700,
  },
});
