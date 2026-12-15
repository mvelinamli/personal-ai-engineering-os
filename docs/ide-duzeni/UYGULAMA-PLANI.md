# IDE düzeni — uygulama planı

Bu belge, `ui/` kabuğunun IDE düzenine taşınması için Claude Code oturumuna verilen tek kaynaktır.
Görsel hedef: `ekran-goruntuleri/` (13 ekran) ve `tasarim/*.dc.html` (aynı ekranların kaynağı).
Mimari karar taslağı: `ADR-010-taslak.md`.

> **Önce oku:** `CLAUDE.md`, `docs/adr/009-sistem-teshis-init-arayuz.md` (özellikle D11), `docs/adr/003-tauri-ince-kabuk.md` (CSP).
> Bu plan ADR-009 D11'deki bazı maddeleri **değiştirir**; değişiklik ADR-010 ile kayda geçmeden kod yazılmaz (bkz. Aşama 0).

---

## 1. Hedef düzen

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Başlık çubuğu 36px: logo · proje adı · ⌘K arama kutusu · ⌘B ⌘J ⌘L düğmeleri  │
├────┬───────────┬──────────────────────────────────────────┬──────────────────┤
│Etk.│ Sol panel │ Orta alan                                │ Ajan paneli      │
│çub.│ 260px     │  sekmeler 36px                           │ 420px            │
│48px│ (görünüme │  ekran içeriği (dosya, koşu, Lab, ayar)  │ oturum seçici    │
│    │  göre     ├──────────────────────────────────────────┤ mesajlar         │
│    │  değişir) │  alt panel 170px: Olaylar·Sorunlar·Term. │ yazma alanı+mod  │
├────┴───────────┴──────────────────────────────────────────┴──────────────────┤
│ Durum çubuğu 24px: daemon · dal · etkin koşu ……… sağlayıcı sağlığı            │
└──────────────────────────────────────────────────────────────────────────────┘
```

**İlke:** sol taraf *nerede olduğumu* (gezinme ve dosyalar), orta *neye baktığımı* (sekmeli ekranlar), sağ *kiminle konuştuğumu* (ajan) belirler.
Ajan paneli ekran değişince **kesilmez**: oturum, mesajlar ve yazılmakta olan metin korunur.

| Bölge | Ölçü | Kapanır mı | Kısayol |
|---|---|---|---|
| Başlık çubuğu | 36px | hayır | — |
| Etkinlik çubuğu | 48px | hayır | — |
| Sol panel | 260px (min 200, maks 420) | evet | ⌘B |
| Orta alan | kalan | hayır | — |
| Alt panel | 170px (min 100, maks %50) | evet | ⌘J |
| Ajan paneli | 420px (min 320, maks 640) | evet | ⌘L |
| Durum çubuğu | 24px | hayır | — |

**Dar pencere:** < 1200px sol panel gizlenir (etkinlik çubuğu kalır); < 900px orta alan gizlenir, yalnız ajan paneli kalır.

### Etkinlik çubuğu → sol panel içeriği

| Simge | Sol panel | Orta alanda açtığı | Mevcut kaynak |
|---|---|---|---|
| Gezgin | Proje seçici + dosya ağacı | Dosya görüntüleyici, Proje sekmesi | `AppShell` proje listesi; dosya ağacı **yeni API** |
| Ara | Arama/değiştir + sonuçlar | Eşleşme vurgulu dosya | **yeni API** |
| Değişiklikler | Birleştirme bekleyen koşuların dosyaları, bulgular | Yan yana fark, birleştir/reddet | `GET /runs/{id}/tasks/{tid}/diff`, `POST /runs/{id}/merge` |
| Koşular | Koşu listesi (süzgeçli) | Koşu ekranı (alt sekmeler: Görev grafiği · Değişiklikler · AST dilimi · Karar Defteri) | `BuildView`, `useRunList`, `inspector/*` |
| AI Lab | Bölümler (Genel·İstatistik·Gölge·Danışman) + süzgeç | Seçili bölüm | `screens/Lab.tsx`, `screens/lab/*` |
| Ayarlar (altta) | Bölümler (Sistem sağlığı·Sağlayıcılar·Kurulum·Kısayollar·Görünüm) | Seçili bölüm | `screens/system/*` |

Oturumlar sol panelde **yer almaz**; ajan panelinin üstündeki seçici + geçmiş düğmesiyle açılır.

---

## 2. Ekran envanteri (tasarım → kod)

| # | Ekran (görüntü) | Hedef bileşen(ler) | Taşınan mevcut kod |
|---|---|---|---|
| 1 | Dosya görünümü | `FileView` (salt okunur) | yok (yeni) |
| 2 | Koşu ekranı | `RunScreen` + alt sekmeler | `BuildView` koşu kısmı, `DiffInspector`, `DagInspector`, `LedgerPanel` |
| 3 | Ara | `SearchPanel` (sol) | yok (yeni) |
| 4 | Değişiklikler | `ChangesPanel` (sol) + `MergeView` (orta) | `BuildView` merge/reject akışı, `ConfirmDialog` |
| 5 | Proje + yeni oturum | `ProjectOverview` (orta), `NewSessionForm` (sağ panel boş hâli) | `BuildView` proje/istek kısmı, `NewSessionForm` |
| 6 | Lab · İstatistik | `StatsTab` | taşınır, görünüm yenilenir |
| 7 | Lab · Gölge | `ShadowTab` | taşınır |
| 8 | Lab · Danışman | `AdvisorTab` (onay sohbet kartına da bağlanabilir) | taşınır |
| 9 | Ayarlar / Sistem sağlığı | `SettingsScreen`, `DoctorPanel` | taşınır |
| 10 | Kurulum | `SetupScreen` (kabuksuz) | davranış aynı, yalnız görünüm |
| 11 | Yeni proje | `NewProjectDialog` | davranış aynı + "Ön izleme" bölümü |
| 12 | Komut paleti | `CommandPalette` | gruplar (Ekran/Koşu/Komut/Dosya) eklenir |
| 13 | Design oturumu | Sağ: `ChatPanel`, `CritiqueCard`, `PromoteCard`; orta: spec ön izlemesi + Karar Defteri | `SessionScreen` parçalanır |

Tasarımdaki sayılar, sürüm numaraları, koşu kayıtları ve ikinci/üçüncü proje adları **örnek veridir**; gerçek veri daemon'dan gelir.

---

## 3. Durum modeli (`layout/shellState.ts`)

Kaldırılan: `inspectorOpen`, `inspectorTab`, `inspectorTarget` ve ilgili eylemler (`toggleInspector`, `setInspector`, `openInspector`, `setInspectorTab`).
`view: "session"` kalkar (oturum artık sağ panelde).

Eklenen (öneri; adlar serbest, davranış bağlayıcı):

```ts
type ActivityView = "explorer" | "search" | "changes" | "runs" | "lab" | "settings";

interface EditorTab {
  id: string;                         // örn. "run:r-0142", "file:<proje>:<yol>", "lab:stats"
  kind: "file" | "run" | "merge" | "project" | "lab" | "settings" | "spec";
  title: string;
  ref: Record<string, string>;        // runId, path, section…
  preview?: boolean;                  // IDE'deki italik "ön izleme" sekmesi
}

interface ShellState {
  activity: ActivityView;
  sidebarOpen: boolean;
  tabs: EditorTab[];
  activeTabId: string | null;
  runSubTab: "graph" | "changes" | "ast" | "ledger";   // eski inspectorTab'ın yeri
  panelOpen: boolean;
  panelTab: "events" | "problems" | "terminal";
  agentOpen: boolean;
  sizes: { sidebar: number; agent: number; panel: number };
  // korunanlar: activeProjectId, mode, paletteOpen, selectedSession, activeRunId,
  // deleteProjectRequest, refreshSeq, advisorPending, newProjectOpen, doctorSeq
}
```

Kurallar:
- `sidebarOpen`, `panelOpen`, `agentOpen`, `sizes`, açık sekmeler (yalnız `id/kind/ref`) `localStorage`'da tutulur; okuma/yazma `try/catch` (mevcut `readSidebarPref` deseni).
- Aynı `id`'li sekme ikinci kez açılmaz, öne gelir. Ön izleme sekmesi bir sonraki ön izlemeyle değiştirilir.
- `setProject` etkin koşuyu ve projeye bağlı sekmeleri kapatır (bugünkü `activeRunId: null` davranışının genişlemesi).
- Mevcut `leaveBuildGuard` mantığı korunur: proje silme isteği proje sekmesinden çıkınca düşer.

---

## 4. Kısayollar

D11'deki kurallar aynen geçerli: modifikatör macOS'ta yalnız `Cmd`, diğerlerinde `Ctrl`; tuş `e.code` ile; `Alt`/`Shift`/IME/`repeat` yok sayılır (aşağıda Shift'li olanlar hariç); B/I/J/L yazı alanında ve palet açıkken tetiklenmez.

| Kısayol | Eylem | Not |
|---|---|---|
| ⌘K | Komut paleti aç/kapa | yazı alanında da çalışır (bugünkü gibi) |
| ⌘B | Sol paneli aç/kapa | bugünkü gibi |
| ⌘J | Alt paneli aç/kapa | **yeni** |
| ⌘L | Ajan panelini aç/kapa | **yeni** |
| ⌘I | Etkin koşunun Değişiklikler alt sekmesini açar | **anlamı değişti** (eskiden çekmece) |
| ⌘N | Yeni oturum (ajan paneli) | yeni |
| ⌘W | Etkin sekmeyi kapat | yeni; Tauri'de pencere kapatma ile çakışmayı doğrula |
| ⇧⌘E / ⇧⌘F / ⌃⇧G | Gezgin / Ara / Değişiklikler | Shift'li istisnalar |
| F6 | Bölgeler arası odak (sol → orta → alt → sağ) | erişilebilirlik (K-04) |
| ⌘↵ | Ajan mesajını gönder | yazma alanında |

---

## 5. Kısıtlar (bozulursa iş reddedilir)

1. **CSP `style-src 'self'`** (ADR-003): JSX'te `style=` yok (bugün depoda 0 kullanım var, öyle kalmalı). Tasarım dosyalarındaki satır içi stiller yalnız tasarım içindir; Tailwind sınıflarına ve `styles/tokens.css`'e çevrilir.
   Panel genişlikleri gibi dinamik değerler: CSS değişkeni + `ref.current.style.setProperty('--sidebar-w', …)` (CSSOM, CSP'ye takılmaz). Bunu Tauri derlemesinde bir testle ya da elle doğrula; olmazsa sabit adımlı sınıflara düş.
2. **Font:** `font-src 'self'`; web fontu yok, sistem sans/mono yığını (`tokens.css` zaten öyle).
3. **Renk:** yalnız mevcut token'lar (`canvas/surface/elevated/line/ink/ink-2/ink-3`, sinyal amber/kırmızı/yeşil). Renk yalnız sinyal taşır; yeni renk eklenmez. Fark arka planları sinyal renklerinin %10 saydamlığıdır.
4. **Davranış korunur:** plan onayı, merge onayı, ESCALATED müdahalesi, token akışı (`TokenGate`/`TauriTokenProvider`), WS yeniden bağlanma, `QuitGuard`, `SetupGate`, `Notifier`, Danışman'ın "politika yalnız insan onayıyla yazılır" kuralı.
5. **Testler taşınır, düşmez:** Aşama 0'da `npm run test -- --run` test sayısı kaydedilir; her aşama sonunda sayı ≥ kayıt. Kaldırılan bileşenin testi (`InspectorDrawer.test.tsx`) yeni yerine (`RunScreen` alt sekmeleri) taşınır.
6. **Yeni bağımlılık yok** (sürükle-boyutlandır, sanal liste, sözdizimi renklendirme dahil). Gerekirse önce sor.
7. `desktop/` (Rust/Tauri) koduna dokunulmaz.
8. Erişilebilirlik: gerçek `<button>`/`<a>`/`<input>`+`<label>`; sekmeler `role="tablist"/"tab"`; ağaç `role="tree"/"treeitem"`; simge düğmelerinde `aria-label`; kontrast ≥ 4.5:1 (`ink-3` zaten hesaplı).

---

## 6. Aşamalar

Her aşama ayrı bir dalda/worktree'de, ayrı commit dizisiyle; her aşama sonunda UI kalite kapısı yeşil:
`(cd ui && npm run typecheck && npm run test -- --run && npm run build && npm run gen:types:check)`.
Daemon'a dokunan aşamada daemon kapısı da: `(cd daemon && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q)`.

### Aşama 0 — Karar ve ölçüm
- `ADR-010-taslak.md`'yi `docs/adr/010-ide-duzeni.md` olarak ekle; ADR-009 D11'e "ADR-010 ile değişti" notu düş; `CLAUDE.md` ADR listesine ekle.
- Test sayısını ve dosya listesini ADR-010 "Uygulama durumu"na yaz.
- **Bitti:** ADR kullanıcı tarafından KABUL; taban ölçüm kayıtlı.

### Aşama 1 — Durum modeli
- `shellState.ts` yeni alanlar/eylemler; kalıcılık; `shellState.test.ts` genişletilir (sekme aç/öne getir/kapat, ön izleme değişimi, proje değişince temizlik, kalıcılık okuma hatası).
- `commands/registry.ts`: `inspector.*` komutları `run.subtab.*` olur; `sidebar.toggle` yanına `panel.toggle`, `agent.toggle`.
- **Bitti:** reducer testleri yeşil; UI henüz eski görünümde çalışıyor olabilir.

### Aşama 2 — Kabuk iskeleti
- `layout/` altında: `TitleBar`, `ActivityBar`, `SidePanel` (görünüme göre içerik yuvası), `EditorGroup` (sekmeler), `BottomPanel`, `AgentPanel` (yuva), `StatusBar`, `Resizer`.
- `AppShell.tsx` ızgara olur; 780px tuval kalkar. `InspectorDrawer` silinir.
- Kısayollar (§4) ve dar pencere kırılımları.
- **Bitti:** `AppShell.test.tsx` yeni düzene göre güncel (⌘I testi yeni anlamıyla); boş ekranlar yuvalarda görünüyor.

### Aşama 3 — Ajan paneli
- `SessionScreen`'i parçala: `ChatPanel`, `Composer`, `ModeSelector`, `CritiqueCard`, `PromoteCard`, `NewSessionForm` sağ panele. `LedgerPanel` ve spec ön izlemesi orta alanda "Karar Defteri"/"spec" sekmesi.
- Oturum seçici (açılır liste) + geçmiş + yeni oturum. Mod seçici yazma alanında (K-03).
- **Bağlam önerisi** (K-06): etkin sekmenin dosyası/koşusu kesikli çip olarak önerilir, tıklanınca eklenir; **otomatik eklenmez**.
- Build modunda gönderilen mesaj yeni koşu başlatır ve koşu sekmesini açar.
- **Bitti:** `session.test.tsx` taşındı; ekran değişiminde sohbet ve yazılan metin korunuyor (test).

### Aşama 4 — Orta alan ekranları (mevcut API ile)
- `RunScreen`: Görev grafiği / Değişiklikler / AST dilimi / Karar Defteri alt sekmeleri (`DagInspector`, `DiffInspector` taşınır); görev ayrıntısında hata özeti ve FixPacket.
- `MergeView` + `ChangesPanel`: yan yana/tek sütun fark (görev diff uçlarından birleştirilir), minor/nit bulgular, birleştir/reddet (mevcut onay akışı).
- `ProjectOverview`: yeni Build isteği, son koşular tablosu, algılanan kalite kapıları, "Kaydı sil".
- Lab (4 bölüm, süzgeç sol panelde) ve Ayarlar (bölümler sol panelde) taşınır.
- `CommandPalette` gruplu sonuçlar; `NewProjectDialog` ön izleme; `SetupScreen` yeni görünüm.
- **Bitti:** 2, 4–13 numaralı ekranlar çalışır; `BuildView.test`, `LabTabs.test`, `system.test`, `CommandPalette.test`, `DagInspector.test`, `DiffInspector.test` taşındı ve yeşil.

### Aşama 5 — Alt panel
- Olaylar: etkin koşunun `/ws/runs/{id}` olayları (bugün `BuildView` içinde listeleniyor) ve `/ws/events`.
- Sorunlar: etkin koşunun bulguları (minor/nit dahil) + başarısız testler; tıklanınca ilgili sekme.
- Terminal: **kapsam dışı** (K-11) — sekme görünür ama "yakında" boş durumu gösterir, ya da hiç gösterilmez; kullanıcıya sor.

### Aşama 6 — Dosya ağacı, dosya görüntüleyici, arama (**daemon değişikliği; kullanıcı onayı şart**)
Bugün daemon'da dosya ağacı, dosya okuma ve arama uçları **yok**. Önerilen (salt okunur) uçlar:
- `GET /api/projects/{id}/tree?path=` — bir dizin düzeyi; `.gitignore` uyulur (`git ls-files` + `--others --exclude-standard`), boyut/değişiklik işareti (`git status --porcelain`).
- `GET /api/projects/{id}/file?path=` — metin dosyası, boyut sınırı (örn. 1 MiB), ikili dosya reddi.
- `GET /api/projects/{id}/search?q=&regex=&case=&include=` — `git grep` ile (alt süreç `start_new_session=True`, stdout/stderr ayrı; CLAUDE.md), sonuç sayısı sınırı.
Güvenlik: yalnız kayıtlı proje kökü altında; `..`, mutlak yol ve sembolik bağ ile kök dışına çıkış reddi (`workspace/scope_guard` mantığıyla); sır dosyaları (`.env*`) varsayılan olarak gizli.
Katman: uçlar `api/`'de; git çağrıları `workspace/git` üzerinden; import kuralları testleri (`test_import_rules.py`) yeşil kalmalı.
**Bitti:** daemon kapısı + UI kapısı yeşil; `FileView` salt okunur (düzenleme yok — K-10), satır numarası, değişiklik çubuğu (git durumuna göre).

### Aşama 7 — Temizlik ve belge
- Ölü kod (`VIEW_TITLE`, `inspector-slide-in` animasyonu, kullanılmayan bileşenler).
- README/README.tr ekran görüntüleri ve kısayol tablosu güncellenir.
- ADR-010 "Uygulama durumu" kapatılır.

---

## 7. Kararlar ve açık sorular

Kabul edilenler (tasarım oturumunda; ADR-010'a girer):
- **K-01** Beş bölgeli IDE ızgarası; 780px tuval kalkar.
- **K-02** Müfettiş çekmecesi kalkar; dört sekmesi koşu ekranının alt sekmeleri olur.
- **K-03** Mod seçici (Ask/Design/Build) ajan panelinin yazma alanında.
- **K-04** F6 ile bölgeler arası odak; panel boyutları kalıcı.
- **K-05** Ajan sohbeti sağda, ekrandan bağımsız ve kalıcı; oturum listesi solda değil sağ panelde.
- **K-06** Açık sekme bağlam olarak *önerilir*, otomatik eklenmez (token maliyeti).

Açık (uygulamaya başlamadan kullanıcıya sor):
- **K-07** Mod adları Türkçe mi olsun (Sor / Tasarla / İnşa)? Varsayılan: hayır, kodda ve ADR'lerde geçen adlar kalır.
- **K-08** Panel genişliği sürükle-boyutlandır mı, sabit adımlar mı? Varsayılan: sürükle, bağımlılıksız.
- **K-09** Aşama 6'nın daemon uçları onaylanıyor mu? Onaylanmazsa Gezgin yalnız proje listesi ve koşunun değiştirdiği dosyaları gösterir, Ara ekranı ertelenir.
- **K-10** Dosya görüntüleyici salt okunur mu? Varsayılan: evet (ajanlar dosya yazar, insan inceler).
- **K-11** Terminal sekmesi: kapsam dışı mı? Varsayılan: evet (daemon üzerinden kabuk çalıştırmak ayrı bir güvenlik kararı ister).

---

## 8. Kabul ölçütleri (bütün iş için)

1. 13 ekranın her biri görüntüdeki düzenle eşleşir (piksel değil, bölge/ölçü/hiyerarşi).
2. ⌘B/⌘J/⌘L/⌘I/⌘K/F6 testlerle kanıtlı; yazı alanında B/I/J/L tetiklenmez.
3. Ekran ve proje değişince ajan paneli oturumu, mesajları ve yazılmakta olan metni korur.
4. Kapatılan paneller ve boyutları yeniden açılışta aynı gelir; `localStorage` kapalıyken uygulama çalışır.
5. 1200px ve 900px altı davranışları testli (jsdom'da `matchMedia` sahtesiyle ya da sınıf mantığı birim testiyle).
6. JSX'te `style=` yok; yeni renk yok; yeni bağımlılık yok.
7. Test sayısı ≥ Aşama 0 kaydı; tüm kalite kapıları yeşil.
8. Plan onayı, merge onayı, ESCALATED, Danışman onayı ve token akışı uçtan uca elle denenmiş (duman listesi ADR-010'da).
