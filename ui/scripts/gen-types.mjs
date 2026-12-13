// Daemon şemalarından TS tipleri üretir (openapi-typescript):
//   - FastAPI openapi.json            -> src/api/schema.gen.ts
//   - contracts/events.py (WS olayları: OSEvent, StreamHello, StreamPing; daemon/scripts/dump_event_schema.py)
//                                      -> src/api/events.gen.ts
// src/api/types.ts bu çıktılara takma ad verir / re-export eder (tek doğruluk kaynağı).
// Gereksinim: daemon/ altında `uv` ortamı.
// Kullanım: `npm run gen:types` (yaz) | `npm run gen:types -- --check` (güncel değilse 1 ile çıkar).
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const ui = resolve(here, "..");
const daemon = resolve(ui, "../daemon");
const tmp = resolve(ui, "node_modules/.tmp");
const check = process.argv.includes("--check");

const uv = (args) =>
  execFileSync("uv", ["run", "--project", daemon, "python", ...args], {
    cwd: daemon,
    encoding: "utf-8",
    stdio: ["ignore", "pipe", "inherit"],
  });

const openapiPy = [
  "import json",
  "from aios_daemon.api.app import create_app",
  "from aios_daemon.contracts.config import DaemonSettings",
  "print(json.dumps(create_app(DaemonSettings()).openapi()))",
].join("; ");

const targets = [
  { name: "openapi", json: () => uv(["-c", openapiPy]), out: resolve(ui, "src/api/schema.gen.ts") },
  { name: "events", json: () => uv([resolve(daemon, "scripts/dump_event_schema.py")]), out: resolve(ui, "src/api/events.gen.ts") },
];

mkdirSync(tmp, { recursive: true });
let stale = false;
for (const t of targets) {
  const input = resolve(tmp, `${t.name}.json`);
  writeFileSync(input, t.json());
  // --check: üretimi geçici dosyaya yap, mevcut dosyayla karşılaştır.
  const dest = check ? resolve(tmp, `${t.name}.check.ts`) : t.out;
  execFileSync("npx", ["openapi-typescript", input, "-o", dest], { cwd: ui, stdio: "inherit" });
  if (check && readFileSync(dest, "utf-8") !== readFileSync(t.out, "utf-8")) {
    console.error(`GÜNCEL DEĞİL: ${t.out} — \`npm run gen:types\` çalıştır.`);
    stale = true;
  }
}
if (stale) process.exit(1);
if (check) console.log("Üretilen tipler güncel.");
