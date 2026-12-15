# Katkı Rehberi

**Türkçe** | [English](CONTRIBUTING.md)

İlginiz için teşekkürler. Bu proje, testlerle zorlanan katı katman kurallarına sahip bir monoreposudur.
Pull request açmadan önce bu sayfayı ve [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) dosyasını okuyun.

## Depo yapısı

| Dizin | İçerik |
|-------|--------|
| `daemon/` | Python 3.12 daemon (FastAPI): orkestrasyon, sürücüler, oturumlar, `aios` CLI. `uv` ile yönetilir. |
| `ui/` | React + Vite + Tailwind web arayüzü. Tipler daemon'un OpenAPI şemasından üretilir (`npm run gen:types`). |
| `desktop/` | Tauri v2 ince kabuk (pencere, tepsi, bildirim, daemon'u başlatma/durdurma). **Orkestrasyon, git veya ajan mantığı yazılmaz.** |
| `docs/` | `ARCHITECTURE.md`, `plan-v0.2.md` ve `adr/` (mimari karar kayıtları). |
| `examples/` | Yorumlu başlangıç yapılandırması ve yönlendirme politikası (paket şablonlarıyla testle eşit tutulur). |

## Katman kuralları (tek yönlü bağımlılık)

`daemon/tests/unit/test_import_rules.py` ile zorlanır; ihlal derlemeyi kırar.

- `osutil/` ve `contracts/` en alt katmandır; herkes import edebilir, ikisi de hiçbir iç modülü import
  etmez. `contracts/` yalnızca Pydantic şemalarıdır: I/O yok.
- `contracts/ ◄ config/, workspace/, drivers/, lab/, context/ ◄ core/ ◄ api/`.
  `session/` (ADR-008) ve `system/` (ADR-009) `core/` ile kardeştir (`... ◄ session/, system/ ◄ api/`);
  `cli.py` en üst giriş katmanıdır ve onu kimse import etmez.
- `core/` asla `api/` veya somut sürücü (`claude_cli.py` vb.) import etmez; yalnızca
  `ProviderAdapter` / `ProviderPool` ile konuşur. `core/` ile `session/` birbirini import etmez.
- `context/` (AST dilimleyici) yalnızca `contracts/`, `osutil/` ve tree-sitter kullanır: LLM çağrısı yok,
  saat/rastgelelik yok, I/O yalnız okuma + önbellek.
- `desktop/` (Rust/Tauri) içine orkestrasyon, git veya ajan mantığı yazılmaz.
- Tüm `git worktree` dizinleri hedef reponun dışına (`~/.aios/worktrees/`) açılır.

### Saf modüller

Bu modüller I/O, LLM çağrısı, duvar saati ve rastgelelikten arınmış kalmalıdır (zaman `now` gibi bir
parametreyle gelir):

- `core/control_loop.py`, `core/failure_digest.py`, `core/state_machine.py`, `core/router.py`,
  `core/dag.py` (asyncio da yok; ADR-005)
- `drivers/circuit.py` (ADR-006 D5)
- `lab/stats.py`, `lab/advisor.py`, `lab/policy_patch.py`, `lab/shadow_policy.py` (izinli stdlib listesi;
  ADR-007 D12). `lab/` altındaki her modül `test_import_rules.py` içindeki `LAB_PURE_MODULES` ya da
  `LAB_IO_MODULES` listesinde olmalıdır.
- `session/ledger.py`, `context_builder.py`, `ask_hints.py`, `families.py`, `ports.py` (ADR-008;
  `SESSION_PURE_MODULES` / `SESSION_IO_MODULES`).

`lab/` ya da `session/` altına yeni modül eklerseniz testteki ilgili listeye de ekleyin.

## Kalite kapıları

Her değişiklik tüm kapıları yeşil bırakmalıdır:

```bash
(cd daemon && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q)
(cd ui && npm run typecheck && npm run test -- --run && npm run build && npm run gen:types:check)
(cd desktop/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test)
(cd desktop/src-tauri && cargo clean)   # after the Rust gate (disk space)
```

Geliştirirken yalnız dokunduğunuz kısmı çalıştırabilirsiniz; inceleme istemeden önce hepsini çalıştırın.

## Yeni ProviderAdapter ekleme

Sürücü, tek bir sağlayıcıya açılan tek kapıdır. Önce `daemon/src/aios_daemon/drivers/base.py` ve küçük bir
mevcut sürücüyü (`claude_cli.py`, `local_http.py`) okuyun.

1. **Arayüzü uygulayın**: `daemon/src/aios_daemon/drivers/<ad>.py` içinde `ProviderAdapter`'dan türeyin,
   `name` ve `capabilities` (`AdapterCapabilities`: `can_edit_files`, `supports_readonly_sandbox`,
   `supports_json_schema`, `reports_exact_tokens`, `model_family`) tanımlayın; `async health_check() -> bool`
   (ucuz, yan etkisiz; CLI'larda `{binary} --version`) ve `async invoke(req, on_event=None) -> InvokeResult`
   yazın. `invoke` sağlayıcı hatalarında istisna **yükseltmez**; hatayı `InvokeResult.error_kind` değerine
   çevirir (`unavailable`, `quota_limit`, `auth_error`, `schema_error` ...). `base.py`'daki
   `classify_error_text`, `extract_json`, `apply_schema_check` yardımcılarını kullanın. Sağlayıcı bazı
   dizinlerde çalışmamalıysa `workspace_refusal(workdir)`'ı geçersiz kılın.
2. **Alt süreçleri `osutil/proc.py` ile çalıştırın** (stdout/stderr ayrı, yeni oturum, süreç grubu
   sonlandırma); iki akışı asla birleştirmeyin. İstemi argv ile değil stdin ile gönderin.
3. **Sürücü adını bildirin**: `DriverName`'e (`contracts/config.py`) ekleyin; CLI sürücüsüyse
   `drivers/registry.py` içindeki `CLI_DRIVERS`'a da ekleyin. Sürücüye özgü yapılandırma alanlarını
   doğrulayıcılarla `ProviderConfig`'e ekleyin (`google_gemini_cli` seçeneklerinin `TEMPLATED_DRIVERS` ile
   nasıl sınırlandığına bakın).
4. **Kaydedin**: `drivers/registry.py` içinde `_<ad>(name, cfg, env, now)` kurucusunu yazıp `BUILDERS`'a
   ekleyin. Ayrıca sürücüyü `config/loader.py` içindeki `_DRIVER_CAN_EDIT`'e (dosya düzenleyebilir mi)
   ekleyin; `validate_cross` kullanılamaz yönlendirmeyi bununla reddeder.
5. **Yapılandırma ve belgeler**: `daemon/config_templates/app.yaml` ve birebir aynı paket kopyası
   `daemon/src/aios_daemon/system/templates/config.yaml` dosyasına yorumlu örnek blok ekleyin, ardından
   `examples/config.example.yaml`'a yansıtın (testler üçünü karşılaştırır). `aios doctor` ikiliyi
   algılamalıysa `system/` içindeki tespiti genişletin.
6. **Testler** (`daemon/tests/unit/test_<ad>.py`): sahte ikili ya da sahte HTTP sunucusu kullanın, asla
   gerçek sağlayıcıyı değil. Başarı, kota, kimlik doğrulama, ikili yok (`unavailable`), şema hatası,
   zaman aşımı, `health_check` ve `build_adapter`'ın sınıfınızı döndürdüğünü sınayan bir kayıt testi
   yazın. Gerçek sağlayıcı denemeleri `daemon/tests/live/` altında `live` işaretiyle durur (varsayılan
   kapalı; `AIOS_LIVE=1`).
7. Gerçek araçla doğrulayamadığınız her şeyi modül docstring'inde açıkça işaretleyin.

## Mimari Karar Kayıtları (ADR)

Kontrol döngüsü kurallarını (token tasarruf sırası: precheck → autofix → fail-fast gate → deterministik
sıkıştırma; denetim kademeleri; döngüyü yeniden başlatan önem dereceleri; `max_attempts`), DAG yürütücüsünü,
devre kesiciyi, AI Lab'ı veya oturum modelini değiştirmeden önce `docs/adr/` altında ilgili ADR'yi **önce
yazın ya da güncelleyin** (`NNN-kisa-baslik.md`: durum, bağlam, kararlar, reddedilen seçenekler, bitti
tanımı). Bir ADR ile çelişen kod birleştirilmez.

## Commit mesajları

- Her commit tek bir mantıksal değişiklik; emir kipinde, kısa konu satırı (yaklaşık 72 karakter).
- Uygunsa faz ya da alan öneki: `Faz 8 D1: ...` (mevcut geçmiş Türkçedir; yeni katkılarda İngilizce de kabul edilir).
- Gövdede nedeni açıklayın; ilgili bir ADR varsa ona atıf yapın.

## Test kuralları

- Varsayılan takımda **gerçek LLM çağrısı yoktur**. `MockAdapter` / sahte ikililer kullanın. Gerçek
  çağrılar `@pytest.mark.live` altındadır ve yalnız `AIOS_LIVE=1` ile çalışır (abonelik kotası harcar).
- **HOME'u yalıtın**: testler gerçek `~/.aios` dizinine asla dokunmamalıdır; `tmp_path` ve
  `monkeypatch.setenv("HOME", ...)` ya da açık `aios_home` kullanın.
- **Alt süreçler**: `stdout` ve `stderr` asla birleştirilmez, her alt süreç `start_new_session=True` ile
  açılır (`osutil/proc.py`). Arkada süreç bırakmayın.
- Geçici Docker container'ları `docker run --rm` ile başlatılır.
- Saf modüller saat, dosya ve ağ olmadan sınanır; `now`'ı açıkça verin.
- `pyright` strict ve `ruff` biçimi temiz kalmalıdır (satır uzunluğu 100).
