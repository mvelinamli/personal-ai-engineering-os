import { defineConfig } from "vite";
const root = new URL(".", import.meta.url).pathname;
export default defineConfig({
    root,
    base: "./",
    publicDir: "public",
    build: {
        outDir: "../../dist/variants/workshop",
        emptyOutDir: true,
        chunkSizeWarningLimit: 800,
    },
});
