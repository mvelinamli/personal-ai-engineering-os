/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

const DAEMON_ORIGINS = ["http://127.0.0.1:7337", "http://localhost:7337"];

/** İzin verilen daemon origin'leri (http + ws). VITE_AIOS_BASE_URL farklıysa o da eklenir. */
function daemonSources(baseUrl: string | undefined): string[] {
  const origins = new Set(DAEMON_ORIGINS);
  if (baseUrl) {
    try {
      origins.add(new URL(baseUrl).origin);
    } catch {
      /* geçersiz URL: varsayılanlar yeter */
    }
  }
  return [...origins].flatMap((o) => [o, o.replace(/^http/, "ws")]);
}

export function buildCsp(baseUrl?: string): string {
  return [
    "default-src 'self'",
    "script-src 'self'",
    // Tailwind/Vite build'i harici .css üretir; satır içi stil yok.
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    // `ipc:` + `http://ipc.localhost`: Tauri v2 invoke kanalı (macOS'ta `ipc:` özel şeması, başarısızsa
    // `http://ipc.localhost` yedeği). Tarayıcıda zararsızdır. Tauri kendi CSP'sini de ekler
    // (desktop/src-tauri/tauri.conf.json); meta CSP ile kesişim uygulanır, ikisi uyumlu tutulmalı.
    `connect-src 'self' ipc: http://ipc.localhost ${daemonSources(baseUrl).join(" ")}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'none'",
  ].join("; ");
}

/** CSP'yi yalnız build çıktısına enjekte eder: dev sunucusundaki HMR/React preamble satır içi
 *  script ve ws://localhost:5173 kullandığı için dev'de CSP uygulanmaz. */
function cspPlugin(baseUrl: string | undefined): Plugin {
  return {
    name: "aios-csp",
    apply: "build",
    transformIndexHtml: () => [
      {
        tag: "meta",
        attrs: { "http-equiv": "Content-Security-Policy", content: buildCsp(baseUrl) },
        injectTo: "head-prepend",
      },
    ],
  };
}

// Daemon varsayılan allowed_origins (contracts/config.py::DEFAULT_ALLOWED_ORIGINS) hem
// `http://localhost:5173` hem `http://127.0.0.1:5173` içerir; yine de host/port sabitlenir ki
// origin tahmin edilebilir kalsın (başka porta kayarsa daemon 403 verir, strictPort bunu engeller).
// `vite preview` de aynı origin'de (5173) açılır: varsayılan 4173 daemon'un izin listesinde yoktur
// ve oraya EKLENMEZ. Aynı anda dev sunucusu çalışıyorsa preview strictPort nedeniyle açılmaz.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  return {
    plugins: [react(), tailwindcss(), cspPlugin(env.VITE_AIOS_BASE_URL)],
    server: { host: "localhost", port: 5173, strictPort: true },
    preview: { host: "localhost", port: 5173, strictPort: true },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test/setup.ts"],
      css: false,
    },
  };
});
