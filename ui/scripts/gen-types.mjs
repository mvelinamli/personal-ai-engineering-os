// Daemon'un FastAPI şemasından openapi.json üretir ve openapi-typescript ile
// src/api/schema.gen.ts dosyasını yazar. src/api/types.ts bu çıktıya takma ad verir (tek doğruluk kaynağı); yalnız WS olay tipleri elle yazılıdır.
// Gereksinim: daemon/ altında `uv` ortamı. Kullanım: `npm run gen:types`.
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const ui = resolve(here, "..");
const daemon = resolve(ui, "../daemon");
const out = resolve(ui, "node_modules/.tmp/openapi.json");

const py = [
  "import json",
  "from aios_daemon.api.app import create_app",
  "from aios_daemon.contracts.config import DaemonSettings",
  "print(json.dumps(create_app(DaemonSettings()).openapi()))",
].join("; ");

const json = execFileSync("uv", ["run", "--project", daemon, "python", "-c", py], {
  cwd: daemon,
  encoding: "utf-8",
  stdio: ["ignore", "pipe", "inherit"],
});
mkdirSync(dirname(out), { recursive: true });
writeFileSync(out, json);
execFileSync(
  "npx",
  ["openapi-typescript", out, "-o", resolve(ui, "src/api/schema.gen.ts")],
  { cwd: ui, stdio: "inherit" },
);
