# Personal AI Engineering OS

Farklı sağlayıcıların modellerini (Anthropic, OpenAI, Google, yerel) abonelik CLI'ları ve yerel
sunucularla, sıfır API maliyetiyle tek bir Orchestrator–Worker–Verifier hattında birleştiren
açık kaynaklı yerel mühendislik işletim sistemi.

- Mimari: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Kontrol döngüsü kararı: [docs/adr/001-token-optimize-kontrol-dongusu.md](docs/adr/001-token-optimize-kontrol-dongusu.md)
- Worktree ve entegrasyon kararı: [docs/adr/002-worktree-checkpoint-entegrasyon.md](docs/adr/002-worktree-checkpoint-entegrasyon.md)

Durum: **Faz 5 tamam** — daemon (FastAPI + WS), tarayıcı UI ve Tauri masaüstü kabuğu. Faz durumları ve bilinen sınırlamalar: [docs/ARCHITECTURE.md §11](docs/ARCHITECTURE.md).

```bash
cd daemon && uv sync && uv run pytest -q
```

## Masaüstü uygulaması (Faz 5, Tauri v2)

İnce kabuk: pencere, sistem tepsisi, OS bildirimleri ve daemon'un başlatılması/durdurulması.
Kararlar: [docs/adr/003-tauri-ince-kabuk.md](docs/adr/003-tauri-ince-kabuk.md). Yalnız macOS arm64,
imzasız, yalnız `--debug` derleme; daemon paketlenmez, repodan `uv` ile çalışır (`.app` bu repo
yoluna bağlıdır, yalnız bu makinede çalışır).

Gereksinimler: Rust (stable), Node/npm, `uv`. Bir kez: `cd ui && npm ci` ve `cd desktop && npm ci`.

```bash
# Geliştirme (Vite dev sunucusu + Tauri penceresi, hot reload)
cd desktop && npx tauri dev

# .app derleme → desktop/src-tauri/target/debug/bundle/macos/AI Engineering OS.app
cd desktop && npx tauri build --debug --bundles app
```

Açılışta `127.0.0.1:7337/api/health` yanıt veriyorsa uygulama o daemon'a bağlanır ve ona dokunmaz
(`external`); vermiyorsa `uv run --project <repo>/daemon python -m aios_daemon.api` ile kendisi
başlatır ve çıkışta temiz durdurur. Günlükler: `~/.aios/logs/daemon.{out,err}.log`.

Ortam değişkenleri (geliştirme/test):
- `AIOS_DAEMON_CMD` — başlatma komutunu tümüyle değiştirir (`$SHELL -lc '<cmd>'`).
- `AIOS_TOKEN_PATH` — token dosyası (varsayılan `~/.aios/daemon.token`); daemon ile aynı olmalı.
- `AIOS_DAEMON_DIR` — daemon dizini (varsayılan derleme anında gömülen `<repo>/daemon`).

**Ücretsiz deneme (sıfır LLM maliyeti):** `daemon/scripts/demo_daemon.py` mock sağlayıcılarla gerçek
API daemon'unu ayrı bir `AIOS_HOME`'da çalıştırır (gerçek `~/.aios` kullanılmaz):

```bash
export AIOS_TOKEN_PATH=/tmp/aios-demo/daemon.token
export AIOS_DAEMON_CMD='cd <repo>/daemon && uv run python scripts/demo_daemon.py \
  --aios-home /tmp/aios-demo --demo-repo --scenario auto --delay 0.5'
open -n "desktop/src-tauri/target/debug/bundle/macos/AI Engineering OS.app"   # ya da: npx tauri dev
```

(`open` ortam değişkenlerini uygulamaya geçirmeyebilir; gerekirse paket içindeki ikiliyi doğrudan
çalıştırın: `".../AI Engineering OS.app/Contents/MacOS/aios-desktop"`.)

Çıkış: tepsi "Çık" ya da Cmd+Q onay ister (etkin koşu varsa uyarır). Pencereyi kapatmak yalnız gizler.

**Disk:** Rust `target/` birkaç GB tutar; derleme/test sonrası `cd desktop/src-tauri && cargo clean`.
