Arayüzü IDE düzenine taşıyacağız. Tüm girdi `docs/ide-duzeni/` klasöründe:

- `UYGULAMA-PLANI.md`: tek kaynak. Hedef düzen, ekran envanteri, durum modeli, kısayollar, kısıtlar, aşamalar, kabul ölçütleri.
- `ADR-010-taslak.md`: ADR-009 D11'in değişen maddeleri.
- `ekran-goruntuleri/`: 13 hedef ekran. Her birine bakarak çalış.
- `tasarim/*.dc.html`: aynı ekranların HTML kaynağı (ölçü, metin, renk için). Satır içi stiller yalnız tasarım içindir.

Nasıl ilerleyelim:

1. Önce `CLAUDE.md`'yi, `docs/adr/009-sistem-teshis-init-arayuz.md` (D11) ve `docs/adr/003-tauri-ince-kabuk.md` (CSP) belgelerini, ardından paketin tamamını oku.
   `ui/src/layout`, `ui/src/components`, `ui/src/screens` ve `ui/src/commands` dizinlerini incele.
2. Kod yazmadan önce bana kısa bir rapor ver:
   - Planla kod arasında gördüğün uyumsuzluklar.
   - `UYGULAMA-PLANI.md` §7'deki açık sorular (K-07…K-11) için önerin.
   - Aşama 0'ın taban ölçümü: UI test sayısı ve test dosyaları.
   Ben onaylayınca ADR-010'u `docs/adr/` altına KABUL olarak ekle.
3. Aşamaları sırayla uygula (1 → 7). Her aşamayı ayrı bir alt ajana/worktree'ye ver. Denetimi her zaman yeni bir alt ajan yapsın (CLAUDE.md çalışma deseni).
   Her aşama sonunda UI kalite kapısı yeşil olsun; daemon'a dokunulduysa daemon kapısı da yeşil olsun.
4. Aşama 6 daemon'a yeni uç ekler. K-09 için onayımı almadan başlama.
5. Her aşama bitince: ne değişti, test sayısı, kapı sonuçları ve sıradaki aşama. Kısa tut.

Kesin kurallar: JSX'te `style=` yok, yeni renk yok, yeni bağımlılık yok, `desktop/` koduna dokunma.
Testler taşınır, düşmez. Plan onayı, merge onayı, ESCALATED ve Danışman onayı davranışları korunur.
Benimle Türkçe konuş.
