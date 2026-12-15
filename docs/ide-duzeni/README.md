# IDE düzeni — uygulama paketi

Arayüzün IDE düzenine taşınması için Claude Code oturumuna verilecek paket.

> **Durum: uygulandı (2026-12-15).** Bu paket tarihsel girdidir; güncel karar ve uygulama durumu [`docs/adr/010-ide-duzeni.md`](../adr/010-ide-duzeni.md) içindedir.

| Dosya | Ne işe yarar |
|---|---|
| `CLAUDE-CODE-ISTEMI.md` | Claude Code oturumuna yapıştırılacak başlangıç mesajı |
| `UYGULAMA-PLANI.md` | Hedef düzen, ekran envanteri, durum modeli, kısayollar, kısıtlar, aşamalar, kabul ölçütleri |
| `ADR-010-taslak.md` | Mimari karar taslağı (ADR-009 D11'in değişen maddeleri) |
| `ekran-goruntuleri/*.png` | 13 hedef ekranın görüntüsü (her dosyada iki ekran yan yana) |
| `tasarim/*.dc.html` | Aynı ekranların kaynağı: ölçüler, metinler ve renkler buradan okunur |

## Tasarım dosyaları hakkında
`tasarim/*.dc.html` dosyaları bir tasarım aracının biçimindedir. Tarayıcıda doğrudan açılmaz, ama düz HTML'dir.
Ölçü, renk, metin ve hiyerarşi buradan okunabilir. İçlerindeki **satır içi stiller yalnız tasarım içindir**: uygulamada CSP
(`style-src 'self'`) nedeniyle Tailwind sınıflarına ve `ui/src/styles/tokens.css` token'larına çevrilir.
`{{ … }}` ve `<sc-for>` olan iki dosyada (1, 2) örnek veriler dosyanın sonundaki betikte durur.

Canlı tasarım: https://claude.ai/code/artifact/45ee4731-bb4f-4f63-9b07-80ee083c174a

## Ekranlar
1 Dosya görünümü · 2 Koşu ekranı · 3 Ara · 4 Değişiklikler · 5 Proje ve yeni oturum · 6 Lab İstatistik ·
7 Lab Gölge · 8 Lab Danışman · 9 Ayarlar / Sistem sağlığı · 10 Kurulum · 11 Yeni proje · 12 Komut paleti · 13 Design oturumu
