# ADR-010: IDE düzeni — sol gezinme, sekmeli orta alan, sağda kalıcı ajan paneli

- **Durum:** TASLAK (2026-12-15). Kullanıcı onayıyla KABUL olur; açık sorular K-07…K-11 kapatılmadan Aşama 6 başlamaz.
- **Kapsam:** `ui/src/layout/*`, `ui/src/components/*`, `ui/src/screens/*`, `ui/src/commands/registry.ts`, `ui/src/styles/tokens.css`;
  Aşama 6 onaylanırsa `daemon/src/aios_daemon/api/projects.py` (salt okunur dosya ağacı / dosya / arama uçları) ve testleri.
- **Değiştirdiği kararlar:** ADR-009 D11'in şu maddeleri:
  - "3 derinlik katmanı (220px şerit + `max-width:780px` akış; isteğe bağlı sağ çekmece)" → beş bölgeli IDE ızgarası (D1).
  - "Sabit sağ panel … kaldırılır" → sağda **kalıcı ajan paneli** (D3). Gerekçe: ajanla konuşma uygulamanın ana etkileşimi; ekran değiştikçe kesilmemesi gerekiyor.
  - "`Cmd+I` sağ çekmeceyi (inspector) aç/kapa" → `Cmd+I` etkin koşunun Değişiklikler alt sekmesini açar (D5).
- **Değiştirmediği:** D11'in renk/token kuralları, CSP kısıtları (satır içi stil yok, `font-src 'self'`), kısayol modifikatör kuralları,
  korunan davranışlar listesi, test taşıma kuralı; ADR-001 token kuralları; ADR-008 oturum davranışları; `desktop/` kodu.
- **Kaynak:** Tasarım oturumu (2026-12-15); `docs/ide-duzeni/` paketi (13 ekran görüntüsü + uygulama planı).

## Bağlam

Faz 8 kabuğu tek sütunlu bir akış (780px) ve isteğe bağlı bir sağ çekmece üzerine kuruldu. Kullanıcı arayüzün alışık olduğu
IDE'lere (VS Code, Cursor, JetBrains) yakın olmasını istedi; dört varyasyon karşılaştırıldı (VS Code düzeni, ajan sağda,
araç pencereleri, odak modu) ve şu karar verildi: **ajanlarla sohbet sağ panelde; sol panel dosya yapısını görmek ve
ekranlar arasında geçiş yapmak için.**

## Kararlar

### D1 — Beş bölge (K-01)
Başlık çubuğu (36px), etkinlik çubuğu (48px), sol panel (260px, ⌘B), orta alan (sekmeler + ekran; altta 170px alt panel, ⌘J),
ajan paneli (420px, ⌘L), durum çubuğu (24px). < 1200px sol panel, < 900px orta alan gizlenir.

### D2 — Etkinlik çubuğu ekranları belirler
Gezgin, Ara, Değişiklikler, Koşular, AI Lab, Ayarlar. Her biri sol paneldeki listeyi değiştirir; seçilen öğe orta alanda sekme
olarak açılır. Oturumlar etkinlik çubuğunda yer almaz (D3).

### D3 — Ajan paneli kalıcı ve ekrandan bağımsız (K-05)
Oturum seçici, geçmiş ve yeni oturum düğmeleri panelin üstünde; mod seçici (Ask/Design/Build) yazma alanında (K-03).
Ekran veya proje değişince oturum, mesajlar ve yazılmakta olan metin korunur. Eleştiri, Build'e aktar ve Danışman onayı
gibi eylem kartları sohbetin içinde gösterilir.

### D4 — Bağlam önerisi (K-06)
Etkin sekmenin dosyası/koşusu yazma alanında kesikli bir çip olarak önerilir; kullanıcı tıklamadan bağlama eklenmez.
Gerekçe: ADR-001'in token tutumluluğu; her ek dosya maliyet.

### D5 — Müfettiş çekmecesi kalkar (K-02)
Diff, DAG, AST Dilimi ve Karar Defteri koşu ekranının alt sekmeleri olur (Değişiklikler, Görev grafiği, AST dilimi, Karar Defteri).
Design oturumunun Karar Defteri orta alanda ayrı sekme olarak da açılabilir. `Cmd+I` etkin koşunun Değişiklikler alt sekmesini açar.

### D6 — Kalıcılık ve erişilebilirlik (K-04)
Panel açık/kapalı durumları, boyutları ve açık sekmeler `localStorage`'da; okunamazsa varsayılanlar. F6 bölgeler arası odak.

### D7 — Salt okunur dosya erişimi (K-09, K-10; onay bekliyor)
Gezgin ve Ara için daemon'a salt okunur uçlar eklenir (`tree`, `file`, `search`); yalnız kayıtlı proje kökü altında,
`.gitignore`'a uyarak, boyut ve sonuç sınırlarıyla; `git` çağrıları `workspace/git` üzerinden, `start_new_session=True`,
stdout/stderr ayrı. UI'da dosya düzenleme yoktur.

### D8 — Kapsam dışı (K-11)
Gömülü terminal; dosya düzenleme; tema seçimi (yalnız koyu).

## Açık sorular
K-07 mod adlarının Türkçeleşmesi · K-08 panel boyutlandırma yöntemi · K-09 daemon uçları · K-10 salt okunur görüntüleyici · K-11 terminal.
Ayrıntı ve varsayılanlar: `docs/ide-duzeni/UYGULAMA-PLANI.md` §7.

## Sonuçlar
- (+) Tanıdık düzen; ajanla konuşma ekran geçişlerinde kesilmez; koşu ayrıntıları tek ekranda toplanır.
- (−) Orta alan 1440px pencerede ~712px'e iner; Lab tabloları kaydırma ister.
- (−) Gezgin/Ara daemon'a yeni yüzey ekler (salt okunur da olsa güvenlik incelemesi gerekir).

## Uygulama durumu
- Aşama 0: bekliyor (taban test sayısı: _ölçülecek_).
