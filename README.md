# Personal AI Engineering OS (`aios`)

[Türkçe](README.tr.md) | **English**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)
[![CI](https://github.com/mvelinamli/personal-ai-engineering-os/actions/workflows/ci.yml/badge.svg)](https://github.com/mvelinamli/personal-ai-engineering-os/actions)

**Zero-API-cost, multi-provider AI orchestration engine with isolated `git worktree` execution,
cross-family verification, and a self-optimizing local AI Lab.**

You talk to one main agent; it splits the work, runs sub-agents in isolated git worktrees, verifies
the result with a different model family, and hands you a merge card. Deterministic Python (0 tokens)
owns the queue, worktrees, budgets and circuit breakers; LLMs only read their own context slice and
produce decisions or code.

![System Health](docs/images/settings.png)
*System Health: environment diagnosis and driver status.*

![Command palette](docs/images/palette.png)
*Command palette (`Cmd+K` / `Ctrl+K`).*

![AI Lab](docs/images/lab.png)
*AI Lab: shadow A/B experiments and statistics.*

> The UI is in English by default; Turkish is selectable under Settings or with Cmd/Ctrl+K ("Dil: Türkçe").

## Why aios?

- **Ephemeral Orchestrator-Worker-Verifier**: sub-agents are short-lived, get only their own
  context slice, report and die; a fresh agent does every review, so context never snowballs.
- **Zero API cost**: drivers are the official subscription CLIs (`claude`, `codex`, `gemini`) and
  OpenAI-compatible local servers (Ollama, llama.cpp, LM Studio, ...). No API keys, no per-token billing.
- **Deterministic gate before any cloud review**: precheck, autofix, fail-fast lint/type/test gate,
  then deterministic log compression (a local model only for logs the parsers cannot read).
- **Cross-family verification**: a different model family reviews the result, in read-only mode.
- **Ask, Design, Build**: read-only code Q&A, a design workshop, and full worktree-isolated builds
  that end in a merge card you accept or reject.
- **Built-in AI Lab**: telemetry in a local SQLite file (`~/.aios/lab.db`), optional shadow A/B
  experiments, a deterministic statistics advisor, and `routing_policy.yaml` changes that are
  written only as diffs you approve.

## What it is not

- Not an IDE or editor clone: it runs next to your IDE and works on your git repositories.
- Not a SaaS: there are no API keys and no hosted service; everything runs locally on loopback.

## Architecture

```mermaid
flowchart TD
    UI["UI (React) / Desktop shell (Tauri)"] -->|REST + WebSocket, loopback| API["daemon api (FastAPI)"]
    API --> CORE["core (control loop, DAG, router)"]
    API --> SESSION["session (ASK / DESIGN)"]
    API --> SYSTEM["system (doctor, init, bootstrap)"]
    CORE --> DRV["drivers (ProviderAdapter, ProviderPool, circuit breaker)"]
    SESSION --> DRV
    CORE --> WS["workspace (git worktrees)"]
    CORE --> CTX["context (AST slicer)"]
    DRV --> CLI["Provider CLIs: claude, codex, gemini"]
    DRV --> LOCAL["Local OpenAI-compatible server"]
```

Dependencies point one way only: `osutil/` and `contracts/` are the lowest layers;
`contracts/ <- config, workspace, drivers, lab, context <- core <- api`, with `session/` and
`system/` as siblings of `core/`. `desktop/` is a thin shell with no orchestration logic.
Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Prerequisites

- git >= 2.30
- Python >= 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 20+ (the UI uses Vite 8; Node 20.19+ or 22 LTS recommended) and npm
- Rust (stable) - **only** for the desktop app
- At least one driver: the `claude`, `codex` or `gemini` CLI (logged in), or a local
  OpenAI-compatible server such as Ollama

## Quick start

```bash
# 0. Clone the repository
git clone https://github.com/mvelinamli/personal-ai-engineering-os.git
cd personal-ai-engineering-os

# 1. Install the daemon and generate ~/.aios config (existing files are never overwritten)
cd daemon && uv sync
uv run aios bootstrap

# 2. Check your environment (exit code 0 ok, 1 warnings, 2 blocking problems)
uv run aios doctor

# 3. Start the daemon (from daemon/)
uv run aios serve

# In a second terminal, from the repository root:
cd ui && npm ci && npm run dev        # open http://localhost:5173
```

Prefer the desktop app (Tauri, macOS)? It starts and stops the daemon for you:

```bash
# from the repository root
cd ui && npm ci && cd ../desktop && npm ci
npx tauri dev                          # or: npx tauri build --debug --bundles app
```

If `~/.aios/config.yaml` does not exist yet, the daemon starts in **setup mode** and the UI shows a
setup screen where one click runs the bootstrap. Starting from the templates by hand is also fine:
see [examples/config.example.yaml](examples/config.example.yaml) and
[examples/routing_policy.example.yaml](examples/routing_policy.example.yaml).

The desktop app is currently macOS arm64, unsigned, debug builds only; see
[ADR-003](docs/adr/003-tauri-ince-kabuk.md).

### Try it without an LLM (mock driver)

No CLI, subscription or token needed: [examples/config.mock.example.yaml](examples/config.mock.example.yaml)
defines the provider with the built-in `mock` driver (canned replies, no processes, no network). Use
a throwaway `HOME` so your real `~/.aios` is never touched:

```bash
cd daemon
export AIOS_TRY_HOME="$(mktemp -d)"
export UV_CACHE_DIR="$(uv cache dir)"              # keep uv's cache; HOME is about to change
HOME="$AIOS_TRY_HOME" uv run aios bootstrap        # writes routing_policy.yaml (and a real-driver config)
cp ../examples/config.mock.example.yaml "$AIOS_TRY_HOME/.aios/config.yaml"
HOME="$AIOS_TRY_HOME" uv run aios doctor           # mock provider shows as ready
HOME="$AIOS_TRY_HOME" uv run aios serve            # terminal 1 (stop with Ctrl+C)
curl http://127.0.0.1:7337/api/health              # terminal 2: {"status":"ok","mode":"normal"}
```

`aios serve` has no `--port` flag; if 7337 is busy, edit `daemon.port` in the copied config. Delete
`$AIOS_TRY_HOME` when done. The mock driver is for trying the daemon and UI only, not for real work.

Trigger a first run (terminal 2, same `AIOS_TRY_HOME`; the token is read from the isolated home and
never printed):

```bash
git init -q -b main "$AIOS_TRY_HOME/sample" && (cd "$AIOS_TRY_HOME/sample" && echo "# demo" > README.md \
  && git add -A && git -c user.name=t -c user.email=t@t commit -qm init)
A="Authorization: Bearer $(cat "$AIOS_TRY_HOME/.aios/daemon.token")"; B=http://127.0.0.1:7337
curl -s -X POST $B/api/projects/init -H "$A" -H 'Content-Type: application/json' \
  -d "{\"project_path\":\"$AIOS_TRY_HOME/sample\"}"          # writes .aios/ files and registers the project
PID=$(curl -s $B/api/projects -H "$A" | python3 -c 'import sys,json;print(json.load(sys.stdin)[0]["id"])')
RID=$(curl -s -X POST $B/api/runs -H "$A" -H 'Content-Type: application/json' \
  -d "{\"project_id\":\"$PID\",\"request\":\"add a line to README\"}" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["run_id"])')
curl -s $B/api/runs/$RID/snapshot -H "$A"                      # poll until a terminal state
```

The mock driver only returns empty canned replies, so it cannot plan or edit code: the run ends within
a second as `"state":"ESCALATED"` with `"escalation_reason":"infra"` and no tasks or diff. That proves
the whole pipeline (registration, run start, orchestrator, status) works without an LLM; a run that
actually changes code needs a real CLI driver. The same flow is covered by
`daemon/tests/e2e/test_e2e_onboarding.py`. In the UI, the same steps are "+ Project" and the run box.

### Add a project

```bash
cd daemon
uv run aios init /path/to/your/repo            # writes .aios/project.yaml and .aios/context.md
uv run aios init /path/to/your/repo --git      # also `git init` if it is not a repository yet
```

`aios init` never commits and never overwrites existing files unless you pass `--overwrite`. Add
`--json` for machine-readable output. You can also add a project from the UI.

## Configuration

Three files, all with commented templates in [examples/](examples/):

| File | Purpose | Template |
|------|---------|----------|
| `~/.aios/config.yaml` | providers, drivers, budgets, daemon port | [config.example.yaml](examples/config.example.yaml) |
| `~/.aios/routing_policy.yaml` | which provider/model handles which role | [routing_policy.example.yaml](examples/routing_policy.example.yaml) |
| `<repo>/.aios/project.yaml` | per-project settings (written by `aios init`) | generated by `aios init` |

`aios bootstrap` generates the first two and never overwrites existing files.

## Usage

- **Ask**: read-only questions about a registered project (code Q&A with AST context, no edits).
- **Design**: a repository-independent design workshop; a different model family critiques the
  design, and you can promote the result to a Build run.
- **Build**: describe a task; review and approve the plan; sub-agents work in isolated worktrees;
  a different model verifies; you get a **merge card** to accept or reject.
- Shortcuts: `Cmd+K` / `Ctrl+K` command palette, `Cmd+B` / `Ctrl+B` sidebar, `Cmd+I` / `Ctrl+I` inspector
  drawer (Cmd on macOS, Ctrl elsewhere); `Cmd+Enter` or `Ctrl+Enter` sends on every platform.
- **AI Lab**: optional shadow A/B experiments and a deterministic statistics advisor; policy
  changes are written only after your approval.

## Security notes

- The daemon binds to **loopback** (`127.0.0.1`) only; allowed browser origins are an explicit list.
- Every request needs a **bearer token** that is regenerated on each start and stored in
  `~/.aios/daemon.token` (mode 0600). The browser UI keeps it in `sessionStorage` (cleared when the tab closes).
- Secrets are never logged. Files under `~/.aios` are created with owner-only permissions.
- Sub-agents work in git worktrees outside your repository (`~/.aios/worktrees/`); Ask/Design
  sessions are read-only and never open worktrees.
- Gemini extensions and MCP servers are off unless you list them by name in the config.

## Documentation

- [Architecture](docs/ARCHITECTURE.md) and [v0.2 plan](docs/plan-v0.2.md)
- ADRs: [001 control loop](docs/adr/001-token-optimize-kontrol-dongusu.md),
  [002 worktrees](docs/adr/002-worktree-checkpoint-entegrasyon.md),
  [003 Tauri shell](docs/adr/003-tauri-ince-kabuk.md),
  [004 AST slicer](docs/adr/004-ast-baglam-dilimleyici.md),
  [005 DAG and staging](docs/adr/005-dag-staging.md),
  [006 Google driver and circuit breaker](docs/adr/006-google-surucu-kalici-devre-kesici.md),
  [007 AI Lab](docs/adr/007-golge-ab-istatistik-lab-danismani.md),
  [008 Ask/Design sessions](docs/adr/008-ask-design-oturumlari.md),
  [009 diagnostics, init and UI](docs/adr/009-sistem-teshis-init-arayuz.md)
- [Contributing](CONTRIBUTING.md)

The architecture documents and ADRs are written in Turkish.

## Disclaimer & Third-Party Tools

aios is an independent open-source orchestration layer. It does not bundle, resell, or bypass any
third-party AI service. Users invoke official CLI tools under their own accounts and terms of
service, alongside local open-weight models.

## License

[MIT](LICENSE)
