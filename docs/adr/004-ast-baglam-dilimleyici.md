# ADR-004: tree-sitter tabanlı AST bağlam dilimleyici

- **Durum:** Kabul edildi (2026-12-13)
- **Kapsam:** `daemon/src/aios_daemon/context/`, `daemon/src/aios_daemon/contracts/context.py`
  (Faz 6A — [plan-v0.2.md](../plan-v0.2.md) §6.1)

## Bağlam
İşçi ajanlar şu an yalnız `context_files` yol listesini alıyor ve kodu kendileri okuyor; büyük
dosyalar ve gereksiz gövdeler token harcatıyor. Embedding/vektör RAG yerine sözdizimsel kesinlik
veren bir **AST repo haritası** seçildi: görevle ilgili dosyalar tam, komşular yalnız imza,
kalan proje tek satırlık harita olarak verilir.

## Kararlar

### 1. Katman ve 0 token kuralı
- `context/` yalnız `contracts/`, `osutil/` ve tree-sitter (`tree-sitter`,
  `tree-sitter-python`, `tree-sitter-typescript`, `tree-sitter-javascript`) kullanır. LLM çağrısı,
  ağ, saat, rastgelelik yoktur. Import yönü: `contracts/ ◄ … context/ ◄ core/`
  (`tests/unit/test_import_rules.py` ile korunur).
- I/O yalnız iki tür: proje dosyalarını **okuma** ve önbellek dizinine okuma/yazma.
- `compute_slice` saftır (girdi: yol→içerik ve yol→`FileIndex`); `slice_repo` diski okuyup onu
  çağıran ince sarmalayıcıdır.

### 2. Çıkarım (`ast_indexer.py`)
- Diller: `.py` (Python), `.ts` (TypeScript), `.tsx` (TSX), `.js/.jsx/.mjs` (JavaScript).
- İmza = düğümün gövde (`body`) başlangıcına kadarki metni, boşlukları tek satıra sıkıştırılmış,
  en çok 300 karakter. Interface/type/enum için tanımın tamamı (aynı sınırla) imzadır.
- Python: üst düzey `def`/`class`/`type X = …`, sınıf metotları; `_özel` adlar atlanır (dunder
  hariç). TS/JS: dosyada `export` varsa yalnız dışa açık bildirimler (`export { a }` listesi dahil),
  yoksa tüm üst düzey bildirimler; `private`/`#özel` metotlar atlanır; `const f = () =>` fonksiyon
  sayılır.
- Importlar ham belirteç olarak saklanır (Python `a.b`, `.mod`, `from x import y` için `x.y` adayı;
  TS/JS `import`/`export … from`/`require()`/`import()` dizgeleri). Çözümleme dilimleyicidedir.
- Tek satır modül özeti: Python modül docstring'inin, TS/JS'de dosya başı yorumunun ilk satırı;
  yoksa "N sembol: a, b, …".

### 3. Önbellek
- Anahtar `sha256(INDEX_VERSION \0 path \0 content_sha256)`; değer `FileIndex` JSON'u. Konum
  varsayılan `~/.aios/context_cache/<ilk 2 hex>/<anahtar>.json` (`default_cache_dir(aios_home)`),
  dizinler 0700. Yazma `tmp + os.replace` ile atomiktir; bozuk girdi ıskalama sayılır, yazma hatası
  yutulur (önbellek en iyi çabadır).
- İçeriği değişmeyen dosya yeniden ayrıştırılmaz. **Çıkarım mantığı değişirse `INDEX_VERSION`
  artırılır**; eski girdiler kendiliğinden ıskalanır.
- Budama (eski girdilerin silinmesi) bu fazda yoktur.

### 4. Halkalar (`slicer.py`)
- **0. halka (tam içerik):** `allowed_paths` (glob; anlamı `workspace/globs.py` ile aynı, ayrıca
  dizin öneki) ile eşleşen dosyalar, ardından `context_files` ile eşleşenler. Her grup yola göre
  sıralı.
- **1. halka (imzalar):** 0. halkanın import ettiği veya 0. halkayı import eden, desteklenen dildeki
  dosyalar. Sıra: 0. halkaya kenar sayısı (çok → az), sonra yol.
- **2. halka (harita):** kalan tüm aday metin dosyaları; `yol — özet`.
- Import çözümleme: Python mutlak importlar noktalı yolun son ekine göre eşlenir (kaynak kökü
  bilinmez; belirsizlikte en sığ yol); göreli importlar paket dizininden. TS/JS yalnız göreli
  belirteçler (`./`, `../`); `.js` → `.ts/.tsx` (TS ESM), uzantısız → uzantılar ve `index.*`.
  Paketler ve yol takma adları dış bağımlılıktır.

### 5. Sert bütçe kırpma
- `max_context_chars` (varsayılan 60 000) render edilen metnin **tam** uzunluğudur (bölüm başlıkları
  dahil); `estimated_chars == len(rendered) <= budget_chars` her zaman sağlanır.
- İçten dışa açgözlü paketleme: 0. halka → 1. halka → 2. halka. Sığmayan 0. halka dosyası önce
  imzalarına, sonra özet satırına düşürülür; 1. halka dosyası özet satırına düşer; hiçbiri sığmazsa
  `omitted_files`. Sığmayan bir girdi sonrakileri durdurmaz (küçük olanlar yine sığabilir).
  Aynı girdi → bayt bayt aynı çıktı.

### 6. Atlama ve hata davranışı
- Keşif (`discover_files`): kök ve alt dizinlerdeki `.gitignore` (yaygın alt küme: yorum, `!`,
  sondaki `/`, baştaki `/`, `**`, `[]`) uygulanır; hariç tutulan dizine inilmez. `.git`,
  `node_modules`, `.venv`, `__pycache__`, `.mypy_cache` her zaman atlanır. Symlink'ler izlenmez.
  Çağıran `files=` verirse (ör. `git ls-files` çıktısı) keşif atlanır.
- İkili (ilk 8 KB'ta NUL), UTF-8 olmayan, `max_file_bytes`'tan (varsayılan 256 KiB) büyük ya da
  okunamayan dosyalar aday kümesine hiç girmez.
- **Desteklenmeyen dil:** dosya ayrıştırılmaz; 0. halkada tam içerik, aksi halde 2. halkada yalnız
  yol olarak yer alır, 1. halkaya giremez.
- **Ayrıştırma hatası koşuyu düşürmez:** tree-sitter hata toleranslıdır; ağaçta `ERROR` varsa
  `FileIndex.parse_error=True` olur ve çıkarılabilen imzalar yine kullanılır. Beklenmedik bir
  istisna olursa dosya imzasız (`parse_error=True`) kalır.

### 7. Sözleşme ve geriye uyumluluk
- `contracts/context.py`: plandaki `SymbolSignature`, `RepoMapSlice` (+ `summaries`,
  `omitted_files`, `raw_chars`, `rendered` ekleri) ve önbellek biçimi `FileIndex`. Bu modeller
  API'ye çıkmaz; UI tipi üretilmez.
- `TaskContract`'a `max_context_chars` **eklenmedi**: `TaskContract`, planlayıcının yapılandırılmış
  JSON çıktısı (`PlanProposal`) ve OpenAPI/UI tiplerinin parçasıdır; alan eklemek planlayıcı
  şemasını ve `gen:types` çıktısını değiştirir. Bütçe, dilimleyicinin parametresidir; ileride
  `ProjectConfig`/yönlendirme profilinden okunacaktır. `allowed_paths` ve `context_files` zaten
  mevcuttur.

## Sonuçlar
- Test repolarında (Python, TypeScript) ham döküme göre ölçülen tasarruf %80,4 ve %65,3
  (`tests/unit/test_context_slicer.py`, eşik ≥ %40).
- Bu fazda orkestratöre bağlanmadı. Öneri: `core/task_runner.py` (I/O'ya izinli katman) işçiyi
  başlatmadan önce worktree kökünde `git ls-files` listesiyle `asyncio.to_thread(slice_for_task, …)`
  çağırır; `rendered` metni `core/agents.py` → `worker_prompt(task, fix, repo_map=…)` ile işçi
  istemine eklenir. Saf modüller (`control_loop`, `router`, `state_machine`, `failure_digest`)
  değişmez. Hızlı yolda `allowed_paths=["**"]` tüm repoyu 0. halkaya alır; bağlarken bu durum
  için 0. halka yalnız `context_files` ile sınırlanmalıdır.
