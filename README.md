# Personal AI Engineering OS

Farklı sağlayıcıların modellerini (Anthropic, OpenAI, Google, yerel) abonelik CLI'ları ve yerel
sunucularla, sıfır API maliyetiyle tek bir Orchestrator–Worker–Verifier hattında birleştiren
açık kaynaklı yerel mühendislik işletim sistemi.

- Mimari: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Kontrol döngüsü kararı: [docs/adr/001-token-optimize-kontrol-dongusu.md](docs/adr/001-token-optimize-kontrol-dongusu.md)
- Worktree ve entegrasyon kararı: [docs/adr/002-worktree-checkpoint-entegrasyon.md](docs/adr/002-worktree-checkpoint-entegrasyon.md)

Durum: **Faz 1 tamam** — iskelet, sözleşmeler, kontrol döngüsü karar çekirdeği, worktree izolasyonu, sıralı entegrasyon ve AI Lab deposu.

```bash
cd daemon && uv sync && uv run pytest -q
```
