# ADR-001: Token-optimize kontrol döngüsü

- **Durum:** Kabul edildi (2026-12-13)
- **Kapsam:** İşçi raporundan `APPROVED`/`ESCALATED` kararına kadar olan döngü (TaskState).

## Bağlam
Orchestrator–Worker–Verifier deseni korunuyor: işçi raporunu verip ölür, denetimi her zaman yeni bir
alt ajan yapar, düzeltmeye yeni alt ajan gider. Başlangıç paketindeki döngüde her başarılı kapı
geçişi bulut denetleyicisine gidiyor, her ret tam diff'in yeniden denetlenmesine yol açıyor ve
hata sıkıştırma her zaman yerel LLM'e uğruyordu. Döngü, bir görevdeki bulut tokenlarının en büyük
değişken kalemidir.

## Karar
Döngüye LLM'siz yedi aşama ve üç kademeli denetim eklenir (ayrıntı: ARCHITECTURE.md §5.B–C):

1. **K0 Precheck** — blocked rapor, boş diff, aynı diff hash'i (no-progress), scope ihlali kapıdan önce.
2. **K1 Autofix** — `project.yaml → autofix` komutları kapıdan önce.
3. **K2 Fail-fast gate + baseline** — taban commit'te zaten kırık olan hatalar işçiye yüklenmez.
   **Baseline değişmezi:** baseline yalnızca `base_commit`'te, temiz (izlenen değişiklik ve
   izlenmeyen dosya olmayan) bir ağaçta hesaplanır. Entegrasyon/staging worktree'si baseline
   kaynağı olamaz. Olağan önbellek ıskasında baseline, işçiden önce yeni açılmış (temiz,
   `HEAD == base_commit`) görev worktree'sinde hesaplanır. Uygun ağaç yoksa (entegrasyon anında
   boş önbellek, bağımlı görev) `base_commit`'ten geçici temiz bir worktree açılır, baseline orada
   hesaplanır ve ağaç iş bitince (hata/iptal dahil) kaldırılır. Hesaplama yeri bu koşulu
   sağlamıyorsa baseline hesaplanmaz, açık hata (`BaselineTreeError` → koşu `infra` ile
   ESCALATED) döner; birleştirmenin bozduğu testler asla "zaten kırık" sayılarak maskelenmez.
   Önbellek anahtarı `(base_sha, gates_hash)`'tir ve eşzamanlı aynı anahtar için tek hesap
   yapılır (anahtar başına kilit). Ayrıntı: ADR-002 §10. Koşunun staging dalının güncel
   HEAD'inden başlayan görev (ADR-005) de baseline'ı yine koşunun `base_commit`'inde hesaplar;
   staging HEAD'i hiçbir zaman baseline kaynağı değildir. **İstisna (ADR-005 D4):** staging
   kapısındaki baseline hesabında `BaselineTreeError` koşuyu değil yalnız uygulanan görevi
   `ESCALATED(infra)` yapar; staging `staging_head`'e geri alınır, bağımsız dallar sürer.
4. **K3 Deterministik sıkıştırma** — regex ayrıştırıcı → (gerekirse) yerel LLM → son 40 satır; satır numarasız parmak izi.
5. **K4 Kademeli denetim** — `skip` / `light` (yerel veya ucuz, yine çapraz aile) / `full`; diff bütçesi; en fazla N blocker/major bulgu.
6. **K5 Delta yeniden denetim** — önceki bulgular kontrol listesi + artımlı diff; kademe düşmez.
7. **K6 Erken eskalasyon** — altyapı hatası, blocked işçi, no-progress, tekrarlanan parmak izi → insan.

`max_retries` alanı `max_attempts` (ilk deneme dahil toplam) olarak yeniden adlandırıldı; başlangıç
paketindeki "2 başarısız denemede ESCALATED" kuralı böylece belirsizlik olmadan ifade edilir.

## Sonuçlar
- (+) Doküman/chore/küçük test işleri bulut denetleyicisine hiç gitmez; ret döngüleri artımlı okunur.
- (+) Önceden kırık testler ve altyapı sorunları işçi tokenı yakmaz.
- (−) SKIP/LIGHT kademesi hata kaçırabilir. Azaltım: `critical_paths` her zaman FULL; entegrasyon
  dalında tüm kapı yeniden koşar; `verify_tier` telemetrisi ile v0.2 Lab Advisor eşikleri ölçüp
  insan onaylı diff olarak ayarlar.
- (−) Deterministik ayrıştırıcılar araç çıktı biçimine bağlıdır; ayrışmayan çıktı güvenli biçimde
  `tail` + yerel LLM yoluna düşer.

## Uygulama
`daemon/src/aios_daemon/core/control_loop.py`, `core/failure_digest.py`, `contracts/control.py`
— saf fonksiyonlar, `tests/unit/` altında birim testli.
