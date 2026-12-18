# ADR-013: Otomatik görev başlatma, her zaman proje bağı, sabit yazma alanı

- **Durum:** KABUL — uygulandı (2026-12-18). K1–K5 varsayılanlarla açıldı.
- **Kapsam:** `session/chat_prompt.py`, `session/service.py`, `contracts/session.py` (+ `SessionLimits`),
  `api/` (yalnız şema), `scripts/dump_event_schema.py`; `ui/src/screens/session/*`, `ui/src/layout/AppShell.tsx`
  (yalnız ajan paneli kabı), `ui/src/i18n/*`.
- **Değiştirdiği kararlar (ADR-012):**
  - K2 "otomatik başlatma yok" → **otomatik başlatma var** (D1).
  - D4 "Görev olarak gönder" ve D5'teki ikincil eylem/kısayol (Shift+Cmd/Ctrl+Enter) → **kalktı** (D5).
  - D4 "Onaysız koşu başlamaz" → model önerisi **kullanıcı onayı beklemeden** başlar; iptal sohbet kartından (D3).
    Elle "Görev olarak başlat" mesaj eylemi korunur (ek güvenlik ağı; model blok üretmediyse).
  - D5/R6 "Proje: ad · okuma açık/kapalı" çipi ve `ask_tools` anahtarı → UI'dan **kalktı** (D4).
- **Değiştirmediği:** ADR-008 D5 (`workspace_write` oturum çağrısında yok; görev BUILD hattında, worktree'de çalışır);
  ADR-001 kontrol döngüsü; birleştirme yine insan onaylı merge ekranından; `core/` ve `desktop/`.

## Kullanıcı isteği (2026-12-18)

> Sohbet penceresi sağ altta sabit kalsın. Chat'in projeye erişimi her zaman olsun, ayrıca seçiciye gerek yok.
> "Send as task" butonuna gerek yok; ben bir şey söylediğimde modelin bunu algılayıp ona göre task başlatabilmesi gerekiyor.

Netleştirilen kararlar: görev otomatik başlar; sohbet etkin projeye, yoksa kayıtlı ilk projeye bağlanır.

## Teknik isterler

| # | İster | Kabul ölçütü |
| - | ----- | ------------ |
| R1 | Yazma alanı altta sabit | Ajan panelinde yazma alanı panelin en altındadır; mesaj akışı onun üstünde kayar; boş sohbette de altta durur. |
| R2 | Proje bağı otomatik | Yeni sohbet etkin projeye (yoksa ilk kayıtlı projeye) bağlanır; proje yoksa düz sohbet. Yazma alanında proje seçici/çip yok. |
| R3 | Okuma her zaman açık | Proje bağlı sohbet, sürücü destekliyorsa salt okunur dosya araçlarıyla repoyu okur (ADR-008 D6 süzgeçleri aynen). Kapatma anahtarı yok. |
| R4 | Otomatik görev | Model geçerli `aios-task` bloğu ürettiğinde görev, tur biter bitmez BUILD hattında başlar; kart durumu canlı gösterir ve "Görevi iptal et" sunar. |
| R5 | Düğme/kısayol yok | "Görev olarak gönder" düğmesi ve Shift+Cmd/Ctrl+Enter kısayolu kalkar. |
| R6 | Kalite | Kapılar yeşil; i18n en+tr; satır içi stil yok; saf modül kuralları korunur. |

## Kararlar

### D1 — Otomatik başlatma daemon'da (UI'da değil)
`SessionService`, tur başarıyla kapandığında `session.task_proposed` olayını yaydıktan sonra aynı akışta
arka plan görevi olarak mevcut `start_task(session_id, proposal_id=...)`'ı çağırır (`RunStarter`, ADR-008 D12/ADR-012 D4).
Gerekçe: (a) UI kapalıyken/panel gizliyken de çalışır; (b) tek yerde, tek kez (birden çok UI sekmesi çift başlatmaz);
(c) idempotentlik zaten `start_task`'ta (`_starting` kümesi + `task_already_started` 409) ve öneri kaydındadır.
UI'da başlatmak sekme sayısı kadar yarış ve "UI açıkken başlar" belirsizliği getirirdi. `SessionLimits.auto_start_tasks`
(varsayılan `true`) bir kapatma anahtarıdır; `false` iken davranış ADR-012'dekidir (kart + elle başlat).
`core/`↔`session/` yasağı değişmez: bağ yine yalnız `api/`'de bağlanan `RunStarter` portu.

### D2 — Güvenlikler
- Tur başına en çok bir görev: ayrıştırıcı tek (son) bloğu okur; öneri tur başına bir kez yayılır.
- Aynı öneri iki kez başlamaz: mevcut 409 `task_already_started`; otomatik yoldaki bu hata sessiz yutulur (zaten başladı).
- Proje yoksa protokol sisteme eklenmez ve öneri ayrıştırılmaz (ADR-012 P1 notu) → hiç deneme olmaz.
- Başlatma hatası kalıcı **`session.task_start_failed`** olayıyla bildirilir: `{proposal_id, turn_id, code, detail?}`
  (`code` = `SessionError.code`; ayrıntı iletisi sızdırılmaz). Kart "başlatılamadı" + hata kodu metnini gösterir ve
  "Yeniden dene" (mevcut `POST /tasks` ile, elle) sunar. Otomatik yeniden deneme yok (çift koşu riski).
- Tur başarısız/iptal/yarım kaldıysa öneri yayılmaz (zaten yalnız başarılı turda ayrıştırılır).
- Daemon kapanırken (`_closing`) otomatik başlatma denenmez.
- **İstem sıkılaştırması:** `TASK_PROTOCOL` artık bloğun görevi *hemen* başlattığını söyler; bu yüzden yalnız kullanıcı
  açıkça kod/dosya değişikliği istediğinde (ekle, düzelt, sil, yeniden adlandır, uygula…) blok üretilir. Soru, açıklama,
  inceleme, öneri/tartışma, "nasıl yapılır" istekleri ve belirsiz istekler blok üretmez; belirsizse önce kısa bir soru
  sorulur. Blok içindeki örnek/alıntı üretilmez; tur başına en çok bir blok.

### D3 — Kart ve iptal
Kart, `task_started` ile "çalışıyor" durumuna geçer (mevcut `useRunStates`); koşu aktifken **"Görevi iptal et"** düğmesi
mevcut koşu iptal ucunu (`POST /api/runs/{id}/abort`; UI `api.abort`) çağırır. Birleştirme/merge insan
onaylı merge ekranında kalır. `task_start_failed` olan öneri kartta hata + "Yeniden dene" gösterir.

### D4 — Proje çözümleme ve `ask_tools`
- **Kural UI'dadır:** yeni sohbet oluşturulurken `project_id = etkin proje ?? kayıtlı ilk proje ?? null`. Daemon "etkin proje"
  kavramını bilmez (kabuk durumu); API sözleşmesi değişmez (`project_id` açık gönderilir). Projeler yüklenmeden gönderim beklenir.
- **Etkin proje değişince:** açık/eski sohbet kendi projesinde kalır (geçmiş ve görev önerileri o projeye ait; yarı yolda
  projeyi değiştirmek önceki turların bağlamıyla çelişir). Başlıkta bağlı proje adı görünür. Yeni sohbet yeni etkin projeye bağlanır.
- **`ask_tools`:** API alanı geriye uyumluluk (eski `ask` oturumları, `ask_tools_default` ayarı) için kalır; UI artık göndermez
  ve anahtarı göstermez, yeni sohbetler config varsayılanını (`true`) alır. Gerekçe: kullanıcı "her zaman erişim" istiyor;
  yarım yamalak bir kapatma yolu bırakmak sohbetin tutarsızlığına yol açar. Gizli dosya uyarısı (Claude dışı aile) kalır —
  güvenlik bilgisi anahtardan bağımsızdır.

### D5 — Arayüz
- Yazma alanı (`Composer`) panelin altına sabit: ajan paneli kabı sütun düzenidir; üstte oturum seçici + başlık, ortada
  kayan akış, altta yazma alanı. Boş sohbette yönerge metni akış alanında, yazma alanı yine altta.
- `ProjectChip`, `alt` ("Görev olarak gönder") ve kısayol kalkar; `session.asktools` komutu kalkar.

### D6 — Otomatik başlatma güvenlik sınırları (bağımsız denetim sonrası, 2026-12-18)
**Risk — prompt injection / onaysız başlatma yüzeyi.** Sohbet proje dosyalarını okuyabildiği (R3) ve başlatma onaysız
olduğu için depodaki bir dosya/yorum metni modeli `aios-task` üretmeye yönlendirebilir (dolaylı istem enjeksiyonu).
Tur başına tek blok sınırı (D2) tek başına yetmez: art arda turlarla çok sayıda koşu açılabilirdi.
**Azaltımlar** (`SessionService._auto_skip_reason`, hepsi otomatik yolda; elle "Görevi başlat" her zaman açık kalır):
1. **Eşzamanlılık:** aynı oturumdan başlatılmış ve hâlâ sürmekte olan (uç durumda olmayan: COMPLETED/ABORTED/INTERRUPTED
   dışı) bir koşu ya da başlatılmakta olan görev varsa otomatik başlatma yapılmaz (`task_running`). Koşu durumu
   `session/ports.py` `RunActivity` portundan sorulur (gerçeği `api/session_wiring.HubRunActivity`; `core/` import yok).
2. **Oturum tavanı:** `SessionLimits.max_auto_tasks_per_session` (varsayılan 3, `0` = hiç otomatik yok); modelin
   önerdiği ve başlamış görev sayısı (elle başlatılan model önerileri de sayılır — kasıtlı, basit sayım) tavana
   ulaşınca öneri kartta elle kalır (`auto_limit`).
3. **Arşivli/aktif olmayan oturum:** otomatik başlatma yok (`session_not_active`).
4. **Görünürlük:** atlama kalıcı `session.task_auto_skipped {proposal_id, turn_id, reason}` olayı ve `SessionTask.skip_reason`
   ile; başlatma hatası `SessionTask.start_error` ile (store göçü v5: `session_tasks.start_error/skip_reason`). UI kartı
   nedeni sayfa yenilense de snapshot'tan gösterir; sonraki başarılı elle başlatma ikisini de temizler.
5. **Kapatma:** kullanıcı `auto_start_tasks=false` ile otomatik başlatmayı tümden kapatabilir (ayar dosyası).
6. Merge her zaman insan onaylı; görevler ayrı worktree'de çalışır; `ask`/`design` oturumları hiç görev başlatmaz.

**Sürüm notu (yükseltme):** mevcut kurulumlarda `auto_start_tasks` ayar dosyasında yoksa varsayılan `true` olarak
devreye girer (yükseltmeyle birlikte sohbetten görev onaysız başlar); eski davranış için `routing.yaml`'da
`sessions.auto_start_tasks: false` yazın. `max_auto_tasks_per_session` yoksa 3.

**Bilinen sınır (iptal yarışı):** `start_task` içinde `RunStarter.start` döndükten sonra `mark_task_started`'a kadar
`await` yoktur (senkron kayıt), dolayısıyla asyncio iptali bu iki adım arasına giremez; `RunStarter.start` içinde
(hub'ın kendi `await`'lerinde) gelen iptal ise hub'ın sorumluluğundadır ve burada `asyncio.shield` ile örtülmedi
(yanlış korumayla kapanış takılabilir). Bu yüzden elle/otomatik yolda ayrıca koruma eklenmedi.

## Açık sorular (varsayılanla açıldı)
- **K1:** Otomatik başlatma `SessionLimits.auto_start_tasks=false` ile kapatılabilir (ayar dosyası; UI anahtarı yok).
- **K2:** Yanlış pozitif görev maliyeti: iptal düğmesi + merge onayı + istem sıkılığı ile sınırlı; ayrıca kullanıcı yinelenen
  istek atarsa yeni bir görev başlar (her tur bağımsız). Kullanıcı sorun görürse görev başına onay ayarı eklenebilir.
- **K3:** Sohbet projesi sonradan değiştirilemez (yeni sohbet açılır).
- **K4:** Başarısız otomatik başlatma elle yeniden denenir (otomatik değil).
- **K5:** `ask_tools` UI'dan kalktı; ileride "okumayı kapat" talebi olursa yeni ADR.

## Uygulama planı
- P1 — ADR (bu belge) + ADR-012 notu + CLAUDE.md satırı.
- P2 — daemon: `auto_start_tasks`, otomatik başlatma, `task_start_failed`, istem; testler; şema üretimi.
- P3 — UI: proje otomatik bağı, çip/düğme/kısayol kaldırma, kart (otomatik başlamış + iptal + hata), sabit yazma alanı; testler; `gen:types`.

## Uygulama durumu
- P1 (ADR, 2026-12-18): bu belge, ADR-012 notu, CLAUDE.md satırı.
- P2 (daemon, 2026-12-18): uygulandı. `SessionLimits.auto_start_tasks` (varsayılan `true`; `routing_policy.yaml`
  şablonunda belgeli); `SessionService._propose_task` öneriyi yaydıktan sonra `_auto_start_task`'ı oturuma bağlı arka plan
  görevi olarak başlatır (mevcut `start_task`; `task_already_started`/`session_not_found`/`shutting_down` sessiz, diğer
  hata `session.task_start_failed {proposal_id, turn_id, code}` kalıcı olayı). `TaskStartFailed` sözleşmesi + şema üretimi.
  `TASK_PROTOCOL` sıkılaştırıldı (yalnız açık değişiklik isteğinde, soru/inceleme/belirsizlikte blok yok, tur başına bir blok).
  Testler (`test_chat_sessions.py`): başarı, ikinci kez başlamama (409), hata olayı + elle yeniden deneme, projesiz/bloksuz
  durumda hiç denememe, kapalı ayar, istem metni. Mevcut ADR-012 testleri `auto_start_tasks=false` fixture'ında.
- P3 (UI, 2026-12-18): uygulandı. Proje bağı `resolveSessionProject` (etkin, yoksa ilk, yoksa null; projeler yüklenmeden
  gönderim yok); `ProjectChip`, "Görev olarak gönder" düğmesi, Shift+Cmd/Ctrl+Enter ve `session.asktools` komutu kaldırıldı
  (yalnız Claude dışı model için `SecretWarning` notu kaldı); başlıkta bağlı proje adı. `TaskCard`: başlatılmış görev
  ("Görev başlatıldı" + canlı koşu durumu + "Koşuyu aç" + koşu sürerken "Görevi iptal et" = `api.abort`), otomatik başlatma
  hatası (`taskFailures`, kod → i18n, "Yeniden dene"). Düzen: ajan paneli kabı sütun (`overflow-hidden`), `SessionScreen`
  ve `ChatPanel` `flex-1` sütun; mesaj akışı `chat-scroll` içinde kayar, `Composer` altta (boş sohbette de).
  Kapılar: bkz. rapor.
- D6 (denetim düzeltmeleri, 2026-12-18): uygulandı (bkz. D6). Eski sınır (1) kalktı: başlatma hatası/atlanma nedeni
  kalıcıdır.
- **Bilinen sınırlar:** (1) (kalktı, D6). (2) Elle "Görev olarak başlat" mesaj eylemi korundu (model blok üretmediyse).
  (3) Etkin proje değişse de açık sohbet eski projesinde kalır.
