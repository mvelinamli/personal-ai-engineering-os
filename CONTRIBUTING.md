# Contributing

[Türkçe](CONTRIBUTING.tr.md) | **English**

Thanks for your interest. This project is a monorepo with strict, test-enforced layering. Please
read this page and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before opening a pull request.
Architecture documents and ADRs are written in Turkish.

## Repository layout

| Directory | Contents |
|-----------|----------|
| `daemon/` | Python 3.12 daemon (FastAPI): orchestration, drivers, sessions, `aios` CLI. Managed with `uv`. |
| `ui/` | React + Vite + Tailwind web UI. Types are generated from the daemon's OpenAPI (`npm run gen:types`). |
| `desktop/` | Tauri v2 thin shell (window, tray, notifications, starts/stops the daemon). **No orchestration, git or agent logic.** |
| `docs/` | `ARCHITECTURE.md`, `plan-v0.2.md` and `adr/` (architecture decision records). |
| `examples/` | Commented starter config and routing policy (kept in sync with the packaged templates by a test). |

## Layering rules (one-way dependencies)

Enforced by `daemon/tests/unit/test_import_rules.py`; a violation fails the build.

- `osutil/` and `contracts/` are the lowest layers; everyone may import them, and they import no
  internal module. `contracts/` holds only Pydantic schemas: no I/O.
- `contracts/ <- config/, workspace/, drivers/, lab/, context/ <- core/ <- api/`.
  `session/` (ADR-008) and `system/` (ADR-009) are siblings of `core/` (`... <- session/, system/ <- api/`);
  `cli.py` is the topmost entry layer and nothing imports it.
- `core/` never imports `api/` or a concrete driver (`claude_cli.py`, ...); it talks only to
  `ProviderAdapter` / `ProviderPool`. `core/` and `session/` never import each other.
- `context/` (AST slicer) uses only `contracts/`, `osutil/` and tree-sitter: no LLM calls, no clock
  or randomness, read-only I/O plus a cache.
- `desktop/` (Rust/Tauri) never contains orchestration, git or agent logic.
- All `git worktree` directories are created outside the target repo (`~/.aios/worktrees/`).

### Pure modules

These must stay free of I/O, LLM calls, wall-clock reads and randomness (time comes in as a
parameter such as `now`):

- `core/control_loop.py`, `core/failure_digest.py`, `core/state_machine.py`, `core/router.py`,
  `core/dag.py` (no asyncio either; ADR-005)
- `drivers/circuit.py` (ADR-006 D5)
- `lab/stats.py`, `lab/advisor.py`, `lab/policy_patch.py`, `lab/shadow_policy.py` (stdlib allow-list;
  ADR-007 D12). Every module under `lab/` belongs to either `LAB_PURE_MODULES` or `LAB_IO_MODULES` in
  `test_import_rules.py`.
- `session/ledger.py`, `context_builder.py`, `ask_hints.py`, `families.py`, `ports.py` (ADR-008;
  `SESSION_PURE_MODULES` / `SESSION_IO_MODULES`).

If you add a module under `lab/` or `session/`, register it in the matching list in the test.

## Quality gates

Every change must leave all gates green:

```bash
(cd daemon && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q)
(cd ui && npm run typecheck && npm run test -- --run && npm run build && npm run gen:types:check)
(cd desktop/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test)
(cd desktop/src-tauri && cargo clean)   # after the Rust gate (disk space)
```

Run only the parts you touched while iterating, but run all of them before you ask for review.

## Adding a new ProviderAdapter

A driver is the single door to one provider. Read `daemon/src/aios_daemon/drivers/base.py` and a small
existing driver (`claude_cli.py`, `local_http.py`) first.

1. **Implement the interface** in `daemon/src/aios_daemon/drivers/<name>.py`: subclass
   `ProviderAdapter`, set `name` and `capabilities` (`AdapterCapabilities`: `can_edit_files`,
   `supports_readonly_sandbox`, `supports_json_schema`, `reports_exact_tokens`, `model_family`), and
   implement `async health_check() -> bool` (cheap, side-effect free; for CLIs `{binary} --version`)
   and `async invoke(req, on_event=None) -> InvokeResult`.
   `invoke` must **not raise** on provider failures; map them to `InvokeResult.error_kind`
   (`unavailable`, `quota_limit`, `auth_error`, `schema_error`, ...). Reuse `classify_error_text`,
   `extract_json` and `apply_schema_check` from `base.py`. Override `workspace_refusal(workdir)` if the
   provider must not run in some directories.
2. **Run subprocesses via `osutil/proc.py`** (separate stdout/stderr, new session, process-group kill);
   never merge the two streams. Send prompts through stdin, not argv.
3. **Declare the driver name** in `DriverName` (`contracts/config.py`) and, if it is a CLI driver, add it
   to `CLI_DRIVERS` in `drivers/registry.py`. Add driver-specific config fields to `ProviderConfig`
   with validators (see how `google_gemini_cli` options are gated by `TEMPLATED_DRIVERS`).
4. **Register it** in `drivers/registry.py`: write a `_<name>(name, cfg, env, now)` builder and add it to
   `BUILDERS`. Also add the driver to `_DRIVER_CAN_EDIT` in `config/loader.py` (whether it can edit
   files), which `validate_cross` uses to reject unusable routing.
5. **Config and docs**: add a commented example block to `daemon/config_templates/app.yaml` and the
   identical packaged copy `daemon/src/aios_daemon/system/templates/config.yaml`, then mirror it in
   `examples/config.example.yaml` (tests compare all three). If `aios doctor` should detect the
   binary, extend the detection in `system/`.
6. **Tests** (`daemon/tests/unit/test_<name>.py`): use fake binaries or a fake HTTP server, never the
   real provider. Cover success, quota, auth, missing binary (`unavailable`), schema errors, timeouts,
   `health_check`, and a registry test that `build_adapter` returns your class. Real-provider checks
   belong under `daemon/tests/live/` with the `live` marker (off by default; `AIOS_LIVE=1`).
7. Mark anything you could not verify against the real tool explicitly in the module docstring.

## Architecture Decision Records

Before changing the control-loop rules (token-saving order: precheck -> autofix -> fail-fast gate ->
deterministic compression; verification tiers; severities that restart the loop; `max_attempts`),
the DAG executor, the circuit breaker, the AI Lab or the session model, **write or update the
relevant ADR first** in `docs/adr/` (`NNN-short-title.md`: status, context, decisions, rejected
options, definition of done). Code that contradicts an ADR will not be merged.

## Commit messages

- One logical change per commit; imperative, concise subject line (about 72 characters).
- Prefix with the phase or area when it applies, e.g. `Faz 8 D1: ...` (existing history is in Turkish;
  English is accepted for new contributions).
- Explain the why in the body, and reference the ADR when one applies.

## Testing rules

- **No real LLM calls** in the default suite. Use `MockAdapter` / fake binaries. Real calls live
  under `@pytest.mark.live` and run only with `AIOS_LIVE=1` (they consume subscription quota).
- **Isolate HOME**: tests must never touch the real `~/.aios`; use `tmp_path` and
  `monkeypatch.setenv("HOME", ...)` / an explicit `aios_home`.
- **Subprocesses**: `stdout` and `stderr` are never merged, and every child is started with
  `start_new_session=True` (use `osutil/proc.py`). Leave no background processes behind.
- Temporary Docker containers must use `docker run --rm`.
- Pure modules are tested without clocks, files or network; pass `now` explicitly.
- Keep `pyright` strict-clean and `ruff` formatted (line length 100).
