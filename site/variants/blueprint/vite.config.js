import { defineConfig } from "vite";
const here = (rel) => decodeURIComponent(new URL(rel, import.meta.url).pathname);
export default defineConfig({
    root: here("."),
    base: "./",
    publicDir: false,
    build: {
        outDir: here("../../dist/variants/blueprint"),
        emptyOutDir: true,
        chunkSizeWarningLimit: 700,
    },
});
