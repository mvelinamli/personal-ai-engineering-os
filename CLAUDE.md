# aios — Ajan Kuralları

Tek kaynak: `docs/ARCHITECTURE.md` (v0.2 planı: `docs/plan-v0.2.md`). Kontrol döngüsü kararı: `docs/adr/001-token-optimize-kontrol-dongusu.md`. DAG yürütücüsü ve staging: `docs/adr/005-dag-staging.md`. Google sürücüsü, kalıcı devre kesici ve mimar profili: `docs/adr/006-google-surucu-kalici-devre-kesici.md`. AI Lab (gölge A/B, istatistik, danışman): `docs/adr/007-golge-ab-istatistik-lab-danismani.md`. ASK/DESIGN oturumları: `docs/adr/008-ask-design-oturumlari.md`. Sistem teşhisi, `aios init`, kurulum modu, arayüz yeniden tasarımı ve açık kaynak paketi (Faz 8): `docs/adr/009-sistem-teshis-init-arayuz.md`. IDE düzeni (sol gezinme, sekmeli orta alan, sağda kalıcı ajan paneli): `docs/adr/010-ide-duzeni.md`. Sağlayıcı bağlama (`providers.local.yaml` katmanı, Antigravity CLI `agy`, tespit uçları): `docs/adr/011-saglayici-baglama-antigravity.md`. Birleşik sohbet paneli (model seçici, tek `chat` modu, sohbetten görev): `docs/adr/012-birlesik-sohbet-paneli.md`. Otomatik görev başlatma, her zaman proje bağı, sabit yazma alanı (ADR-012 K2/D4/D5'i değiştirir): `docs/adr/013-otomatik-gorev-proje-bagi.md`. Windows desteği (`platform/` modülü, Job Object, `filelock`, CI): `docs/adr/014-windows-destegi.md`.

## Çalışma deseni (şema ile aynı)
- Kullanıcı yalnızca Ana Ajan ile konuşur. Ana Ajan böler, yollar, raporu okur; kirli işe girmez.
- Alt ajanlar paralel çalışır, raporunu verir ve ölür. Denetimi her zaman **yeni** bir alt ajan yapar.
- Düzeltme gerekirse eski ajan uyandırılmaz; `FixPacket` ile **taze** alt ajan gider.

## Mimari kurallar
- `contracts/` yalnızca Pydantic şemalarıdır; `contracts/` dışından hiçbir iç modülü import edemez, I/O yapmaz.
- İmport yönü: `osutil/` ve `contracts/` en alt katman (herkes import edebilir; ikisi de hiçbir iç modülü import etmez); `contracts/ ◄ config/, workspace/, drivers/, lab/, context/ ◄ core/ ◄ api/`; `session/` (ADR-008) `core/` ile kardeştir: `... ◄ session/ ◄ api/`.
- `context/` (AST bağlam dilimleyici, ADR-004) yalnızca `contracts/`, `osutil/` ve tree-sitter kullanır; LLM çağrısı yok (0 token), saat/rastgelelik yok, I/O yalnız okuma + önbellek.
- `core/` asla `api/` veya somut sürücü (`claude_cli.py` vb.) import edemez; yalnızca `ProviderAdapter` / `ProviderPool` ile konuşur.
- `core/control_loop.py`, `core/failure_digest.py`, `core/state_machine.py`, `core/router.py` ve `core/dag.py` saf kalır: I/O yok, LLM yok, saat/rastgelelik yok (`core/dag.py`: asyncio da yok; yalnız `contracts/` + saf `workspace/scope_guard`/`globs` — ADR-005).
- `drivers/circuit.py` (devre kesici durum geçişleri) saf kalır: I/O yok, LLM yok, saat okumaz (`now` parametre alır), rastgelelik/asyncio yok; yalnız `contracts/` (ADR-006 D5). Duvar saati yalnız `ProviderPool`'a enjekte edilen `now` ile okunur.
- `lab/stats.py`, `lab/advisor.py`, `lab/policy_patch.py` ve `lab/shadow_policy.py` saf kalır: I/O yok, LLM yok (0 token), saat/rastgelelik yok, asyncio yok; yalnız `contracts/`, birbirleri ve stdlib `__future__`/`math`/`statistics`/`hashlib`/`json`/`typing`/`collections`/`dataclasses`/`itertools`/`functools`/`re`/`enum`/`bisect`/`fractions` (`datetime` yok; ADR-007 D12, `test_import_rules.LAB_PURE_MODULES`/`LAB_PURE_STDLIB`). `lab/` altındaki her modül ya `LAB_PURE_MODULES`'ta ya da `LAB_IO_MODULES`'ta (`__init__`, `store`, `run_store`, `policy_manager`) olmalıdır. `lab/` asla `core/` import etmez; `core/` `lab/policy_manager.py`'yi import etmez (politika yalnız REST'ten, insan onayıyla yazılır).
- `session/` (ASK/DESIGN oturumları, ADR-008) yalnız `contracts/`, `osutil/`, `context/`, `drivers/base`+`drivers/pool`, `workspace/git` ve saf `workspace/globs` import eder; `core/`, `lab/`, `config/`, `api/`, somut sürücüler (`claude_cli`, `codex_cli`, `google_cli`, `local_http`, `mock`, `registry`) ve `workspace/worktree`+`workspace/integrator` yasaktır. `core/`, `lab/`, `drivers/`, `context/` hiçbir zaman `session/` import etmez; `core/` ile `session/` birbirini import etmez (BUILD'e bağ yalnız `api/`'de bağlanan `RunStarter`/`ProjectRegistrar` portlarıyla). `session/ledger.py`, `context_builder.py`, `ask_hints.py`, `families.py`, `ports.py`, `chat_prompt.py`, `task_proposal.py` (ADR-012) saf kalır: I/O yok, LLM yok, saat/rastgelelik/asyncio yok, `datetime` yok; yalnız `contracts/`, saf kardeşler ve stdlib `__future__`/`typing`/`collections`/`dataclasses`/`itertools`/`functools`/`re`/`enum`/`json`/`hashlib`/`math` (`test_import_rules.SESSION_PURE_MODULES`/`SESSION_PURE_STDLIB`). `session/` altındaki her modül ya `SESSION_PURE_MODULES`'ta ya da `SESSION_IO_MODULES`'ta olmalıdır. Oturumlar worktree açmaz, `Run` değildir; yalnız `text_only`/`read_only` kipinde çağrı yapar (`workspace_write` yasak).
- `system/` (doctor/init/bootstrap, ADR-009) `core/` ile kardeştir: `... ◄ system/ ◄ api/`. Yalnız `contracts/`, `osutil/`, `config/`, `workspace/git`, `workspace/globs` import eder; `core/`, `session/`, `lab/`, `api/`, `context/`, `drivers/` ve `cli` yasaktır. `core/`, `session/`, `lab/`, `drivers/`, `context/`, `config/` hiçbir zaman `system/` import etmez. `system/report.py`, `system/detect.py` ve `system/routing_defaults.py` saf kalır: I/O yok, LLM yok, saat/rastgelelik/asyncio yok; yalnız `contracts/`, saf kardeşler ve stdlib `__future__`/`typing`/`collections`/`dataclasses`/`itertools`/`functools`/`re`/`enum`/`json`/`hashlib`/`math` (`test_import_rules.SYSTEM_PURE_MODULES`/`SYSTEM_PURE_STDLIB`). `system/` altındaki her modül ya `SYSTEM_PURE_MODULES`'ta ya da `SYSTEM_IO_MODULES`'ta (`__init__`, `ports`, `doctor`, `initializer`, `bootstrap`) olmalıdır. Doctor/init LLM çağırmaz (0 token); alt süreç/HTTP/`which`/env enjekte edilen portlarla yapılır. `aios init` `overwrite=False` iken mevcut dosyaya yazmaz ve hiçbir şeyi commit etmez.
- `config/overlay.py` (ADR-011): `providers.local.yaml` katmanı; `config.yaml` asla yeniden yazılmaz, `load_app_config` katmanı birleştirir (config.yaml kazanır). `system/providers.py` (ADR-011, IO modülü): tespit/denetim yalnız enjekte portlarla, LLM yok. `api/runtime.py` (`AppRuntime`, ADR-009 D8): config.yaml yokken kısıtlı kurulum uygulaması; bootstrap sonrası tam uygulamayı (`create_app`) aynı süreçte kurup lifespan'ını tek bir arka plan görevinde yönetir; `api/routes_system.py` `/api/system/*` + `/api/projects/init`.
- `aios_daemon/cli.py` en üst giriş katmanıdır: `system/`, `config/`, `contracts/`, `osutil/` import eder; `api/`, `core/`, `session/` import etmez; hiçbir modül `cli`'yi import etmez.
- `desktop/` (Rust/Tauri) içine orkestrasyon, Git veya ajan mantığı yazılmaz.
- Tüm `git worktree` dizinleri hedef reponun dışına (`~/.aios/worktrees/`) açılır.
- Alt süreçlerde `stdout` ve `stderr` asla birleştirilmez; her alt süreç `start_new_session=True` ile açılır.

## Kontrol döngüsü token kuralları (değiştirmeden önce ADR güncelle)
- Pahalı LLM denetleyicisinden önce sırayla: precheck → autofix → fail-fast gate (baseline düşülür) → deterministik sıkıştırma.
- Denetim kademesi `choose_verification()` ile seçilir (skip / light / full); yeniden denemede kademe düşmez, `delta_mode` kullanılır.
- Yalnızca `blocker`/`major` bulgular döngüyü yeniden başlatır; `minor`/`nit` merge ekranına gider.
- `blocked`, `no_progress`, `infra` hataları ve tekrarlanan parmak izi → doğrudan `ESCALATED`.
- Deneme tavanı `max_attempts = 2` (ilk deneme dahil).

## Kalite kapıları (her faz geçişinde yeşil olmalı)
```bash
(cd daemon && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q)
(cd ui && npm run typecheck && npm run test -- --run && npm run build && npm run gen:types:check)
(cd desktop/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test)
(cd desktop/src-tauri && cargo clean)   # Rust kapısından sonra (disk)
```
