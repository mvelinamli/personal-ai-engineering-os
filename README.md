# aios — personal AI engineering OS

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

![Main IDE view](docs/images/ide.png)
*Main IDE view: activity bar, file tree, an open file tab, agent panel and status bar.*

![Run tab](docs/images/run.png)
*Merge approval for a finished run: the staged diff, gate result and Merge / Reject actions (screenshots use a scripted stand-in for the provider CLI, no real LLM).*

![Command palette](docs/images/palette.png)
*Command palette (`Cmd+K` / `Ctrl+K`).*

![AI Lab](docs/images/lab.png)
*AI Lab: per-model statistics and run history of three completed runs; shadow A/B and advisor tabs.*

![System Health](docs/images/settings.png)
*Settings / System health: environment diagnosis and driver status.*

> The UI is in English by default; Turkish is selectable under Settings or with Cmd/Ctrl+K ("Dil: Türkçe").

## Why aios?

- **Ephemeral Orchestrator-Worker-Verifier**: sub-agents are short-lived, get only their own
  context slice, report and die; a fresh agent does every review, so context never snowballs.
- **Zero API cost**: drivers are the official subscription CLIs (`claude`, `codex`, `agy`) and
  OpenAI-compatible local servers (Ollama, llama.cpp, LM Studio, ...). No API keys, no per-token billing.
- **Deterministic gate before any cloud review**: precheck, autofix, fail-fast lint/type/test gate,
  then deterministic log compression (a local model only for logs the parsers cannot read).
- **Cross-family verification**: a different model family reviews the result, in read-only mode.
- **One chat, then Build**: a single chat panel with a model picker (subscriptions and local models),
  optional read-only project access, and tasks you start from the chat as full worktree-isolated
  Build runs that end in a merge card you accept or reject.
- **Built-in AI Lab**: telemetry in a local SQLite file (`~/.aios/lab.db`), optional shadow A/B
  experiments, a deterministic statistics advisor, and `routing_policy.yaml` changes that are
  written only as diffs you approve.

## What it is not

- Not an IDE or editor clone: the UI uses an IDE-style layout, but files are read-only; it runs next to your IDE and works on your git repositories.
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
    DRV --> CLI["Provider CLIs: claude, codex, agy"]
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
- At least one driver: the `claude`, `codex` or `agy` (Antigravity) CLI (logged in), or a local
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

The desktop app is currently macOS arm64 and Linux x86_64, unsigned; local builds are debug-only,
release packages come from CI; see [ADR-003](docs/adr/003-tauri-ince-kabuk.md).

### Downloaded packages (GitHub Releases)

Tagged releases (`vX.Y.Z`) attach macOS arm64 (`.app.zip`, `.dmg`) and Linux x86_64 (`.AppImage`,
`.deb`) packages. They are **unsigned** and do **not bundle the daemon**: the app starts the daemon
from a repository checkout, so you need:

1. A clone of this repository and [`uv`](https://docs.astral.sh/uv/).
2. `AIOS_DAEMON_DIR` pointing at `<clone>/daemon` (the built-in default path is the CI runner's and
   does not exist on your machine):
   - macOS: `launchctl setenv AIOS_DAEMON_DIR "$HOME/src/aios/daemon"`, then restart the app (repeat
     after a reboot, or use a LaunchAgent).
   - Linux: `export AIOS_DAEMON_DIR=$HOME/src/aios/daemon` in `~/.profile` (log out and in), or set
     `Exec=env AIOS_DAEMON_DIR=... aios` in the `.desktop` file.
3. macOS only: remove the quarantine flag of the unsigned app,
   `xattr -dr com.apple.quarantine /Applications/aios.app`.

Future work: bundle the daemon so no clone is needed (see
[ADR-003](docs/adr/003-tauri-ince-kabuk.md), 2026-12-18 addendum).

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
`--json` for machine-readable output. You can also add a project from the UI: click "+ Project" and
use **Browse…** to pick the folder in a file-browser dialog (no need to type a path; the same dialog is
used when promoting a design draft). The picker only lists folders inside your home directory, marks git
repositories and projects that are already added, and keeps a "Type a path instead" fallback.

To remove a project from the workspace, hover its row in the left menu and click **x** (or right-click it
and choose "Remove from workspace"). This only deletes the entry from the list: your files, git history and
run history are untouched, and you can add the folder again later. A project with active runs cannot be
removed until those runs are finished or aborted.

## Configuration

Three files, all with commented templates in [examples/](examples/):

| File | Purpose | Template |
|------|---------|----------|
| `~/.aios/config.yaml` | providers, drivers, budgets, daemon port | [config.example.yaml](examples/config.example.yaml) |
| `~/.aios/routing_policy.yaml` | which provider/model handles which role | [routing_policy.example.yaml](examples/routing_policy.example.yaml) |
| `<repo>/.aios/project.yaml` | per-project settings (written by `aios init`) | generated by `aios init` |

`aios bootstrap` generates the first two and never overwrites existing files.

### Connecting your models and subscriptions

You do not have to hand-edit `config.yaml`. In the app, open **Settings > Providers > Connections**
(the first-run setup also offers it as an optional last step). It looks for installed CLIs
(Claude Code, Codex, Antigravity, Gemini API key) and local servers (Ollama on `:11434`, LM Studio on
`:1234`, llama.cpp on `:8080`), shows install and sign-in commands you can copy, and **Connect** writes
the choice to `~/.aios/providers.local.yaml`. Your own `config.yaml` is never rewritten (its entries
win on name conflicts), so comments and hand edits stay. Connections load when the daemon starts, so
the panel shows a **restart needed** banner (a Restart button in the desktop app). A new connection is
used by a role only once it is listed in `routing_policy.yaml`; the panel shows a paste-ready example.
Detection and "Check" never call a model.

**Google accounts: use Antigravity CLI.** Gemini CLI stopped serving personal Google accounts (free,
AI Pro, Ultra) on 2026-06-18; it now works only with a paid API key or Code Assist Standard/Enterprise.
For a personal account install Antigravity CLI and sign in:

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
agy login            # or: agy login --no-browser
```

The `google_antigravity_cli` driver is limited to read-only roles (planner, verifier, architect,
triage, ASK/DESIGN), because `agy` has no documented strict read-only mode: text-only calls run in an
empty temporary directory, read-only calls run in the worktree and are rejected as a policy violation
if the worktree changed, and no always-approve flag is ever passed. `agy` ignores stdin, so the prompt
is passed as the `-p` argument, so it is visible to other local users in the process list (`ps`); do not
send secrets through `agy`. The limit is 100 000 bytes: a larger prompt is not sent and routing falls back to
the next candidate (the circuit stays closed).
Probed on agy 1.5.32; see [ADR-011](docs/adr/011-saglayici-baglama-antigravity.md).

**Default verifiers.** `aios bootstrap` (and first-run setup) detects `codex` and `agy` and generates the
verifier / architect chains: `verifier_full` = codex, antigravity (`pro`), claude (opus); `verifier_light` =
codex, antigravity (`flash`), claude (haiku); `architect_wide_context` = claude (opus) primary, antigravity (`pro`) fallback (architect prompts are large).
A single provider failing (auth, quota, open circuit) therefore never leaves zero verifiers. Gemini CLI
(`google_cli`) is no longer a default anywhere. With `require_cross_family: true` and claude workers,
the claude entries are filtered out (`core/agents.py` `verifier_exclusions`), so the effective chain is
codex then antigravity; the shipped default is `false` (claude is a last resort).

## Usage

- **Chat** (agent panel): pick any model from the picker under the message box; with a project
  attached and reading on, the model reads the repository read-only (AST context, no edits). When the
  model proposes a task, a card offers "Start task"; any of your messages can also be started as a task.
  The "⋯" menu holds Critique, Promote to Build and the Decision Ledger. Older Ask/Design sessions are
  still listed (marked "legacy") and keep working.
- **Build**: describe a task; review and approve the plan; sub-agents work in isolated worktrees;
  a different model verifies; you get a **merge card** to accept or reject.
- Shortcuts: see [Keyboard shortcuts](#keyboard-shortcuts); `Cmd+Enter` or `Ctrl+Enter` sends on every platform.
- **AI Lab**: optional shadow A/B experiments and a deterministic statistics advisor; policy
  changes are written only after your approval.

## IDE-style layout

The UI is a five-region IDE layout (ADR-010):

- **Activity bar** (left edge): Explorer, Search, Changes, Runs, AI Lab and Settings. Each one switches
  the list in the side panel.
- **Side panel**: projects and the lazy file tree, search, per-run changes, runs, and the Lab/Settings
  sections. It opens as an overlay on narrow windows (900-1200px).
- **Editor tabs** (center): the selected item opens as a tab: a run (with Changes, Task graph, AST slice
  and Decision Ledger sub-tabs), a merge view, a project overview, a read-only file, or a design spec.
- **Bottom panel** (`Events` and `Problems`): the live event stream of the active run, and gate failures,
  findings and escalation reasons. There is intentionally no embedded terminal.
- **Agent panel** (right, persistent): one chat with a model picker, a project chip, session picker and
  history (no mode switch; Build runs open from the Runs view or a task card). It keeps its
  session, messages and draft text when you switch screens or projects. The active tab is only *suggested*
  as context (a dashed chip) and is never attached automatically, to save tokens.
- **Status bar**: daemon, branch/clean state and gate status of the active project.

**Read-only file viewer and search.** The Explorer shows a project's file tree and opens files in a
read-only viewer (single click = preview tab, double click = permanent tab); Search runs a project-wide
text search (`git grep`, with a pure-Python fallback outside git repositories) and opens the match at its
line. There is no file editing in the UI. The daemon exposes three read-only endpoints for this, scoped to
registered project roots, honoring `.gitignore`, rejecting symlinks and hidden paths:
`GET /api/projects/{id}/tree`, `/file` and `/search` (see ADR-010 D7).

![Project search](docs/images/search.png)
*Search panel: project-wide results, each opening at its line.*

### Keyboard shortcuts

`Cmd` on macOS, `Ctrl` on Windows and Linux. Letter shortcuts other than the palette are ignored while
typing in a text field.

| Shortcut | Action |
|----------|--------|
| `Cmd/Ctrl+K` | Command palette |
| `Cmd/Ctrl+P` | Go to file (fuzzy search over the active project's files) |
| `Cmd/Ctrl+B` | Toggle side panel |
| `Cmd/Ctrl+J` | Toggle bottom panel |
| `Cmd/Ctrl+L` | Toggle agent panel |
| `Cmd/Ctrl+N` | New chat |
| `Cmd/Ctrl+I` | Open the active run's Changes sub-tab |
| `Shift+Cmd/Ctrl+E` | Explorer |
| `Shift+Cmd/Ctrl+F` | Search (focuses the search box) |
| `Shift+Cmd/Ctrl+G` | Changes |
| `F6` / `Shift+F6` | Move focus between regions (forward / backward) |
| `Cmd/Ctrl+Enter` | Send the message in the agent panel |
| `Shift+Cmd/Ctrl+Enter` | Send the text in the agent panel as a task (starts a Build run; no model turn) |

`Cmd/Ctrl+W` is intentionally not bound (in the desktop app it would hide the window); close a tab with
its x button or the palette command "Close tab". `Cmd/Ctrl+L` and `Cmd/Ctrl+N` work in the desktop app;
in a browser they may clash with the browser's own shortcuts, so the same actions are also in the palette.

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
  [009 diagnostics, init and UI](docs/adr/009-sistem-teshis-init-arayuz.md),
  [010 IDE layout](docs/adr/010-ide-duzeni.md)
- [Contributing](CONTRIBUTING.md)

The architecture documents and ADRs are written in Turkish.

## Disclaimer & Third-Party Tools

aios is an independent open-source orchestration layer. It does not bundle, resell, or bypass any
third-party AI service. Users invoke official CLI tools under their own accounts and terms of
service, alongside local open-weight models.

## License

[MIT](LICENSE)
