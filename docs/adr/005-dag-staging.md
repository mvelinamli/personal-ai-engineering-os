# ADR-005: Tam DAG yürütücüsü ve ephemeral staging dalı

- **Durum:** Kabul edildi (2026-12-13). D4, D7 (otomatik kenarlar) ve D11 kullanıcı onaylı.
- **Kapsam:** Faz 6B — `core/dag.py` (yeni, saf), `core/task_runner.py`, `core/orchestrator.py`,
  `core/reconciler.py`, `workspace/worktree.py`, `workspace/integrator.py`, `contracts/run.py`,
  `contracts/config.py`, `contracts/workspace.py`, UI durum etiketleri.
- **Değiştirdiği kararlar:** ADR-002 §1, §4, §6, §9, §10 (notlar o belgede); ADR-001 K2 (genişletildi);
  ARCHITECTURE.md §5.B, Invariant 4–5, §7, §8b.
- **Kaynak plan:** `docs/plan-v0.2.md` §6.2 (sapmalar aşağıda, "Plandan sapmalar").

## Bağlam

Faz 3–6A'da koşu bir DAG'ı kısmen destekliyor: bağımlı görev bağımlılığının **dalından** açılıyor,
elmas bağımlılıkta diğer atalar `extra_bases` ile cherry-pick ediliyor (`core/task_runner._prepare`),
entegrasyon ise koşu sonunda `_integration` worktree'sinde sıralı cherry-pick ile yapılıyor
(`workspace/integrator.integrate`, `rev-list ^dal` dışlaması). Bunun sonuçları:

- Bağımlı görevin dalı atasının commit'lerini de taşır; diff'i (bugün `api/routes_runs.task_diff`
  tabanı `snap.base_commit`) atanın değişikliğini içerir.
- İki görevin birlikte bozduğu kapı yalnız sonda görülür; hangi görevin bozduğu bilinmez.
- `ESCALATED` atanın alt görevleri açık bir durum olmadan `PENDING`'de bekler; UI nedenini
  gösteremez.
- `scope_guard.enforce_disjoint` kesişen paralel görevlere görünmez `depends_on` kenarı ekler.
- `task_id` LLM çıktısından gelir ve worktree yolu / dal adı olur; desen doğrulaması yok.
- Koşu düzeyinde paralellik sınırı yok (yalnız sağlayıcı semaforu).

## Kararlar

### D1 — Kalıcı staging worktree'si
Koşu `EXECUTING_TASKS` ya da `FAST_PATH`'e girerken `base_commit`'ten kalıcı bir staging
worktree'si açılır: dal `aios/<run_id>/_staging`, yol `~/.aios/worktrees/<proje>/<run_id>/_staging`,
`STAGING_TASK_ID = "_staging"`. `_integration` worktree'si kaldırılır. `RunSnapshot.staging_branch`
ve `RunSnapshot.staging_head` kalıcı tutulur (açılışta uzlaştırma ve UI için).

Staging worktree'si görev worktree'leri gibi **depo kancalarıyla** açılır; kancasız açılan tek
daemon ağacı geçici `_baseline`'dır (ADR-002 §10). Gerekçe: staging kapısı görev kapılarıyla aynı
ortamı görmelidir. Görev worktree'si kancalarla açıldığından kancanın ürettiği izlenmeyen bir
dosyaya (ör. `post-checkout` yapılandırması) bağımlı kapı, kancasız staging'de görev ağacından
farklı sonuç verir: yanlış kırmızı → görev haksız suçlanır; S'nin `ff` adımındaki "görev kapısının
sonucu staging'e taşınır" çıkarımı (D4) da ortam farkıyla bozulur. `_baseline`'ın kancasız
ödünleşimi (temiz-ağaç değişmezi için) staging'e taşınmaz, çünkü staging baseline kaynağı değildir
(D5). Kancalar yalnız açılışta (`worktree add` → `post-checkout`) devreye girer; staging'de commit
üreten işlemlerin (cherry-pick) commit kancalarını çalıştırıp çalıştırmadığı uygulamada sabitlenir
(bkz. "Uygulama durumu").

- *Alternatif:* plan belgesindeki `aios/run-{id}/staging`. Reddedildi: `list_managed`, sahipsiz GC
  ve `cleanup_run` iki seviyeli `aios/<run>/<task>` kuralına dayanır; farklı biçimli dal bu
  yolların hepsinde özel durum gerektirirdi. `_` öneki daemon'a ayrılmıştır (D7), çakışma olmaz.
- *Alternatif:* koşu başında (INTAKE) açmak. Reddedildi: planlamada iptal edilen koşular boşuna
  worktree açmış olurdu.

### D2 — Görevler doğrulanmış staging HEAD'inden dallanır
Görev, başladığı andaki **doğrulanmış** staging HEAD'inden açılır; bu SHA `TaskRecord.base_commit`'e
yazılır.

**Taban kuralı:** görev tabanının tek kaynağı `RunSnapshot.staging_head`'dir — staging dalının
git'teki anlık HEAD'i (`rev-parse aios/<run>/_staging`) hiçbir zaman taban olarak okunmaz.
`staging_head` yalnız başarılı bir uygulamadan sonra ve gerekiyorsa (`picked`, D4) staging kapısı
geçtikten **sonra** güncellenir; kapı sürerken dalın git HEAD'i doğrulanmamış pick commit'idir ve
kimseye verilmez. Kırmızı kapı ya da çakışmada `staging_head` hiç değişmez. Yeni görev başlatma
(`schedule().start`) ve D9 yeniden açılışı `staging_head`'i **staging kilidi altında** okur: kapı
sürerken görev açılışı kapının sonucunu bekler, böylece taban hem doğrulanmış hem de en güncel
olur (kırmızı kapı sonrası geri alınmış bozuk değişikliği içeren bir görev açılamaz, o görev
haksız suçlanamaz). Staging açıldığında `staging_head = base_commit`'tir.
Görev dalında yalnız görevin kendi tek commit'i bulunur. `extra_bases` cherry-pick'i ve
`integrate()`'teki `^dal` dışlaması kalkar (ADR-002 §4'ün yerini alır). Görev diff'i
(`task_diff`) tabanı `record.base_commit or snap.base_commit` olur; bağımlı görevin diff'i artık
atasının değişikliğini içermez.

- *Alternatif:* bugünkü "bağımlılığın dalından aç + diğerlerini cherry-pick". Reddedildi: elmas
  bağımlılıkta kopya commit'ler, patch-id riskleri (ADR-002 §4) ve kirli diff.

### D3 — `TaskState.STAGING` ara durumu
Onay (SKIP kademesi ya da denetçi onayı) → `commit_work` → `STAGING` → koşu başına **tek**
`asyncio.Lock` altında staging'e uygulama:

- `staging_head` == görevin `base_commit`'i → fast-forward (`ff`);
- değilse görevin tek commit'i cherry-pick edilir (`picked`);
- başarı → `APPROVED` ("staging'e indi"); `TaskRecord.staged_commit` staging'deki SHA'dır;
- boş pick ya da `commit_work` `None` → `integration.skipped_empty` uyarı olayı, `APPROVED`
  (`empty`);
- çakışma → `cherry-pick --abort`, staging değişmez, görev `ESCALATED(integration_conflict)`
  (`conflict`, `conflict_files` ile).

Kapı yan ürünüyle kirlenmiş staging ağacı uygulamadan önce `reset --hard <staging_head>` +
`clean -fd` ile temizlenir (daemon'a ait ağaç; işçi işi içermez).

**İçerik çakışması dışı uygulama hatası → `infra`.** Ebeveyn uyuşmazlığı (görev commit'i
`base_commit` üzerine tek commit değil; merge commit dahil), beklenmeyen cherry-pick hatası ya da
ön adımın (staging temizliği, ref çözümleme) git/OS hatası `StagingError` olarak yükselir; çekirdek
bunu (ve kaçabilecek ham `GitError`/`OSError`'ı) içerik hatası saymaz: staging `staging_head`'e geri
alınır, `staging_head` değişmez, görev `ESCALATED(infra)` olur, yeniden deneme yapılmaz (ADR-001 K6).
`commit_work` görev commit'ini yazamazsa (`WorkCommitError`: HEAD görev dalında değil ya da
`base_commit` soyundan gelmiyor — işçi dalı/tabanı değiştirdi; ya da commit sırasında ham
`GitError`/`OSError`, ör. `index.lock`, disk dolu) görev `STAGING`'e hiç girmeden
`ESCALATED(infra)` olur; işçinin ağacı ve dalı olduğu gibi bırakılır (sessiz ezme yok). Görev
coroutine'i bu hatalarla çökmez (çökme tüm koşuyu `INTERRUPTED`/`infra` yapardı).

*Notlar:* (i) staging commit'lerinin committer tarihi deterministik değildir; aynı görevin `picked`
SHA'sı yeniden üretilemez (yalnız `staging_head` kaydı bağlayıcıdır). (ii) `reset --hard` ve
`update-ref` depo kancalarından yalnız `reference-transaction`'ı tetikler; yükümlülük 5'teki kanca
kapatma yalnız cherry-pick'in commit kancalarını kapsar, `reference-transaction` kancası olan
depolarda kanca staging ref güncellemelerinde de çalışır (yan etkisi olan kanca proje sorumluluğu).

- **Temizlik bayrağı `-fd` (gitignore'lu dosyalar korunur), `-fdx` değil.** Uzun ömürlü staging
  ağacında `-fdx` her uygulamada bağımlılıkları (`node_modules/`, `.venv/`) silerdi: her staging
  kapısı yeniden kurulum maliyeti öder ya da kurulum adımı olmayan kapı `exit 127` ile `infra`'ya
  düşerdi. `-fd`, ADR-002 §2'deki checkpoint geri dönüşü ve görev worktree'lerinin denemeler arası
  davranışıyla aynıdır (gitignore'lu dosyalar tüm yollarda korunur). *Bedel:* gitignore'lu kapı
  çıktıları (build/codegen çıktısı, önbellekler) uygulamalar arasında kalır ve bir hatayı
  maskeleyebilir; bu, kapıların hermetik olduğu varsayımının (D4, Riskler) bir örneğidir ve aynı
  azaltımlara tabidir.

Uygulama `TaskDeps.stage` geri çağrısıyla yapılır; git işleri `workspace/integrator.py`'dedir.
Sonuç sözleşmesi
`contracts/workspace.StagingApplyResult{status: ff|picked|empty|conflict, head, conflict_files}`.

Durum tablosu: `GATE_CHECKING`/`VERIFYING`'in `APPROVED` hedefi `STAGING` ile değişir;
`STAGING → {APPROVED, ESCALATED, INTERRUPTED}`; `APPROVED`'a **yalnız** `STAGING`'den girilir.
Terminal küme (`APPROVED`, `SKIPPED`) değişmez.

- *Alternatif:* `APPROVED` içinde uygulama (plan belgesi). Reddedildi: `APPROVED` terminaldir;
  uygulama başarısız olursa terminalden `ESCALATED`'a dönmek gerekirdi. Ara durum, kesilmede
  (`INTERRUPTED`) ve UI'da "onaylandı ama henüz inmedi" anını görünür kılar.

### D4 — Staging kapısı ve Değişmez S (kullanıcı onaylı)
`ff` olmayan her uygulamadan sonra staging dalının yeni HEAD'inde (henüz `staging_head` değil, D2)
**TAM** kapı koşar (baseline = `base_commit`, D5). Yeşilse `staging_head` yeni SHA'ya ilerler ve
görev `APPROVED` olur. Kırmızıysa staging `reset --hard <staging_head>` ile önceki doğrulanmış
HEAD'e döner, `staging_head` değişmez, görev `ESCALATED(integration_gate_failed)` olur ve kapı
digest'i kaydedilir. `ff`'de kapı atlanır: staging HEAD, görevin kendi kapısını geçtiği commit'le
aynıdır (hermetiklik varsayımı altında, aşağıda). Koşu sonunda bir kez daha TAM kapı koşar (D6).

**Değişmez S:** her an `RunSnapshot.staging_head`'in **zorunlu** (`required`) kapı hata kümesi ⊆
`baseline(base_commit)` hata kümesi. Zorunlu olmayan kapılar S'nin dışındadır (bugünkü `passed`
semantiğiyle aynı). İşlemsel tanım: `run_gates(staging_head, baseline=B(base_commit)).passed`,
`staging_head`'in aldığı her değer için doğrudur — staging açılışında, her başarılı uygulamadan
sonra ve son kapıda. Kapı sürerken dalın geçici git HEAD'i `staging_head` değildir; S onun için
iddia edilmez ve D2 gereği kimse ondan dallanmaz. S, (i) `base_commit`'te (staging açılışı, B'nin
tanımından), (ii) `ff` adımında (yeni `staging_head` = görevin kapıdan geçen commit'i; görev kapısı
da B(base_commit) ile değerlendirilir, D5), (iii) `picked` adımında (staging kapısı açıkça
doğrular; kırmızıysa `staging_head` ilerlemez) korunur. Kapı başarısızlığı yalnız onu ilk bozan
görevi suçlar.

**Hermetiklik varsayımı (`ff` adımı):** (ii) kapı sonucunun yalnız **izlenen içeriğe** (commit
ağacı) bağlı olduğunu varsayar. Görev worktree'sinde kapı, gitignore'lu işçi çıktılarıyla (işçinin
kurduğu `node_modules/`, ürettiği codegen çıktısı, önbellekler) birlikte koşar; bunlar commit'e ve
staging'e girmez. Kapı sonucu bunlara bağlıysa `ff` ile inen commit staging'de aynı sonucu
vermeyebilir ve S sessizce çiğnenebilir. Kullanıcı kararı (`ff`'de kapıyı atla) korunur; azaltım:
bu commit'ten dallanan bağımlı görevin kendi kapısı ile sonraki `picked` uygulamasının staging
kapısı ve son TAM kapı (D6) bozulmayı yakalar — ancak suçlama yanlış göreve (bağımlıya ya da
sonraki pick'e) düşebilir (Riskler).

**Kapının izlenen dosyaları değiştirmesi (karar: geri al + uyar).** Bugün `commit_work`
(`workspace/worktree.py`, `add -A`) kapı koşusunun değiştirdiği izlenen dosyaları da commit'e
katar; commit'lenen hâl kapıdan geçen hâl olmaz ve S'nin (ii) adımı bu yoldan da bozulur. Kural:

- K1 autofix değişiklikleri (kapıdan **önce**) meşrudur ve commit'e girer; kapı onların üstünde
  koşar.
- Görev kapısından hemen önce izlenen + izlenmeyen içeriğin anlık görüntüsü alınır (ADR-002 §2'deki
  `add -A → write-tree` mekanizması; HEAD değişmez). Kapı bittikten sonra (geçse de kalsa da)
  aynı yolla ikinci bir ağaç yazılır ve karşılaştırma **ağaç nesneleri** arasında yapılır:
  görüntü ağacı ≠ kapı sonrası `add -A → write-tree` ağacı ise ağaç görüntüye döndürülür
  (`read-tree -u --reset` + `clean -fd`, gitignore'lu dosyalar korunur) ve `task.progress`
  uyarısı yayınlanır; yük `{gate_modified_tracked: [yol…]}` (ilk 5 yol; `kept_worktrees` gibi
  liste alanı). **Kapsam:** görüntü `add -A` ile alındığından geri alınan küme izlenen dosyalar
  **ve gitignore'lanmamış izlenmeyen** yan ürünlerdir (alan adı `gate_modified_tracked` kalır;
  UI metni "kapı dosyaları değiştirdi/üretti, geri alındı"). Gitignore'lu dosyalar ne
  karşılaştırılır ne geri alınır (hermetiklik varsayımı). **Görüntü alınamazsa** (önce ya da
  sonra `write-tree` başarısız) ya da geri alma (`read-tree`/`clean`) başarısız olursa kapı
  sonucu kullanılmaz ve hata `infra` sayılır: geri alma doğrulanamadan devam etmek S'yi sessizce
  bozabilirdi. **Yarış:** kapı komutu bittikten sonra da çalışan (arka plana atılmış torun)
  süreç ağaca yazabilir — `osutil/proc.run` ana süreci ve çıktı borularını bekler, süreç
  grubunu yalnız zaman aşımı/iptalde öldürür. Bu yüzden `commit_work`'ten hemen önce ağaç
  görüntüyle bir kez daha karşılaştırılır ve gerekirse yine geri alınır (uyarı ile). Böylece
  `commit_work`'ün yazdığı içerik bire bir kapının girdisi olur. Aynı geri alma, görev worktree'sinde hesaplanan baseline
  (ADR-002 §10, olağan ıska) için de uygulanır; staging kapısında ise bir sonraki uygulamadan
  önceki `reset --hard` (D3) aynı işi görür ve staging commit'leri kapıdan önce üretildiğinden
  kapı çıktısı hiçbir zaman staging commit'ine girmez.
- *Alternatif:* kapı izlenen dosya değiştirdiyse bunu kapı hatası saymak. Reddedildi: biçimleyiciyi
  `--check`'siz çalıştıran ya da izlenen dosya üreten kapı bir **proje yapılandırması** sorunudur;
  işçiyi suçlayıp yeniden deneme tokenı yakar ve `repeated_fingerprint` ile kalıcı eskalasyona
  sürükler. Geri alma, kapının değerlendirdiği girdiyi commit'lenen içerikle eşitler (S için
  gereken tam olarak budur); uyarı yapılandırma sorununu görünür kılar.
- Uygulama D adımına bırakılır (bkz. "Uygulama durumu").

**Staging kapısında altyapı hatası.** Kapı `infra` olarak sınıflanırsa (`is_infra_failure`:
zaman aşımı, exit 126/127, "command not found" …; ya da baseline hesabında `BaselineTreeError` —
ADR-001 K2'deki "koşu `infra` ile ESCALATED" kuralının istisnası, orada not edildi) ADR-001 K6'ya
uygun olarak model/görev hatası sayılmaz ve yeniden deneme yapılmaz: staging yine
`reset --hard <staging_head>` ile geri alınır (doğrulanmamış commit `staging_head` olamaz), görev
`ESCALATED(infra)` olur (`integration_gate_failed` değil — görev içerikten suçlanmaz; UI nedeni
altyapı olarak gösterir), alt görevleri D8 ile `BLOCKED_UPSTREAM`'e geçer, bağımsız dallar sürer.
Altyapı düzeldikten sonra kullanıcı `RETRY_ESCALATED` / `SWITCH_PROFILE_RETRY` ile D9 yolunu
kullanır (eski commit güncel `staging_head` üzerine temiz uygulanıyorsa korunur). Koşu düzeyinde
`infra` eskalasyonu yalnız koşu düzeyinde bir hata (ör. staging worktree'si açılamıyor) için
kullanılır.

**Olay:** staging kapısı `gate.completed` olayını görevin `task_id`'siyle ve yükte
`scope: "staging"` ile yayınlar (görev worktree'sindeki kapının yükü değişmez).

- *Alternatif:* yalnız sonda kapı (bugünkü). Reddedildi: birlikte-kırmızı görevler sonda
  ayrıştırılamaz ve bağımlı görevler bozuk bir staging'den dallanırdı.
- *Bedel:* kapı kilit altında koşar → seri darboğaz; flaky test yanlış görevi suçlayabilir
  (Riskler).

### D5 — Baseline her zaman `base_commit`
Staging HEAD'inden başlayan görevler de baseline'ı koşunun `base_commit`'inde hesaplar; staging
asla baseline kaynağı değildir (ADR-001 K2 ve ADR-002 §10 aynen geçerli, açıkça genişletilir).
Görevin `base_commit`'i koşu tabanından farklıysa görev ağacı `HEAD == base_commit` koşulunu
sağlamaz → önbellek ıskasında `_baseline` geçici temiz ağaç yolu kullanılır. Önbellek anahtarı
`(base_sha, gates_hash)` olduğundan koşu başına en çok bir baseline hesabı yapılır.

**Analiz:** görev T, `staging_head` H'den açılsın (D2); H, S gereği B(base) dışında hata içermez.
- *Yanlış suçlama yok:* T'nin kapısı yalnız B(base) dışındaki hatalarda kırmızıdır; H bu tür
  hata içermediğinden kırmızı, T'nin kendi değişikliğindendir (flaky hariç).
- *Maskeleme yok (yeni hata için):* B(base)'de olmayan her hata görev kapısında ve staging
  kapısında yakalanır; birleştirmenin bozduğu test "zaten kırık" sayılmaz. Sınır: karşılaştırma
  satır numarasız hata anahtarlarıyla (ADR-001 K3 parmak izi) yapılır; B(base)'deki bir hatayla
  **aynı anahtarı** taşıyan yeni bir hata (ör. zaten kırık testin başka nedenle kırılması)
  maskelenir. Bugünkü davranışla aynıdır.
- *Bilinen ödünleşim (gerileme):* B(base)'deki bir hatayı ata W düzeltip T yeniden bozarsa T
  geçer (hata B(base) içindedir). Bugünkü davranışla aynıdır; ana dala göre gerileme yoktur.
- *Alternatif:* `baseline(H)` (staging HEAD'inde). Reddedildi: staging daemon'un birleştirdiği
  işi taşır (K2 değişmezini bozar), her yeni HEAD için TAM kapı maliyeti ve önbellek çalkantısı
  getirir; S ile B(H) ⊆ B(base) olduğundan kazanç yalnız yukarıdaki gerileme durumudur.

### D6 — Son entegrasyon
`_integrate` cherry-pick yapmaz: `staging_head`'de son TAM kapı koşar (Invariant 5),
`merge_head = staging_head` ve `merge_into_base` değişmeden çalışır (yalnız ff / CAS, ADR-002 §5).
Son kapı `gate.completed` olayını `scope: "staging"` ile, `task_id`'siz yayınlar (bugünkü
`"integration"` değerinin yerini alır).

**Son kapı kırmızıysa** suçlanacak görev yoktur: S gereği bu ancak flaky test, hermetiklik
ihlali (D4) ya da altyapı hatasıyla olur. Koşu `ESCALATED` olur — neden `infra` (kapı `infra`
sınıflandıysa) ya da `integration_gate_failed` —, staging ve görev dalları olduğu gibi kalır.
`RETRY_ESCALATED` / `SWITCH_PROFILE_RETRY` / `SKIP_TASK` görev düzeyindeki eylemlerdir ve yalnız
`ESCALATED` **görevlere** uygulanır; son kapı hatasında `ESCALATED` görev yoktur, bu yüzden kabul
edilmez. Akış bitmiş olduğundan koşu yalnız `ABORT` kabul eder (bugünkü `RunNotResumable`
semantiği; ARCHITECTURE §7 karar kuralları). "Son kapıyı yeniden koş" eylemi bu fazda yoktur
(Riskler ve açık işler).

**`ABORT` yıkıcıdır:** koşunun worktree'lerini ve `aios/<run_id>/*` dallarını (staging dahil)
kaldırır; son kapıdan geçemeyen ama tüm görevleri inmiş staging içeriği kaybolur. Elle kurtarma
yolu: `ABORT`'tan **önce** staging dalı başka bir ada kopyalanır
(`git branch kurtarma/<run_id> aios/<run_id>/_staging`; `aios/` dışındaki dallar daemon
temizliğine girmez), sorun (flaky test / ortam) giderildikten sonra kapı elle koşulup dal
olağan yolla birleştirilir. UI, son kapı kırmızısında `ABORT` onay metninde bu uyarıyı ve komutu
gösterir.

### D7 — Saf `core/dag.py` ve görünür otomatik kenarlar (kullanıcı onaylı)
Yeni saf modül: I/O, saat, rastgelelik, asyncio yok; yalnız `contracts/` ve saf
`workspace/scope_guard` / `workspace/globs` import edilir (CLAUDE.md saf modül listesi; import
ve saflık testiyle zorlanır). İçerik:

- `PlanError` buraya taşınır (`core/orchestrator` yeniden export eder; `api/errors.py` import'u
  güncellenir).
- `task_id` deseni `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`; `_` öneki daemon'a ayrılmıştır
  (`_baseline`, `_staging`). Desene uyup git dal adı olamayan kimlikler (`..` içeren, `.` ya da
  `.lock` ile biten; `git check-ref-format` ile tutarlı) de reddedilir; yineleme büyük/küçük harf
  duyarsız denetlenir (`W1`/`w1` duyarsız dosya sisteminde aynı worktree dizinidir). Planlayıcı
  istemi kuralı bildirir (`core/prompts.planner_prompt`).
- Kahn topolojik sırası; döngü varsa döngüdeki düğümleri listeleyen `PlanError`.
- `with_auto_edges(contracts)`: `enforce_disjoint`'i sarar ve eklenen kenarları
  `DependencyEdge{from_task, to_task, patterns}` olarak döner.
- `downstream(graph, task_id)`: doğrudan ve dolaylı alt görevler.
- `schedule(graph, states, max_parallel) -> Step{start, block, unblock, skip}`: durumlardan bir
  sonraki adımı türeten saf zamanlayıcı (D8, D11).

Otomatik kenarlar gizli kalmaz: `RunSnapshot.auto_edges` ve `plan.proposed` olay yükünde
(`auto_edges`) kullanıcıya plan onayından önce gösterilir. Planlayıcının strict JSON şeması
`PlanProposal` **değişmez** (kenarlar çekirdeğin eklediği türetilmiş veridir).

- *Alternatif:* kesişen paralel görevli planı reddetmek (plan belgesindeki seçeneklerden biri).
  Reddedildi: planlayıcı turu ve token harcar; sıralama güvenli ve deterministiktir.

### D8 — Hata yayılımı: `TaskState.BLOCKED_UPSTREAM`
**Tanım:** bir ata *engelleyicidir* ⇔ `ESCALATED`'dır **ya da** `ESCALATED`'dan yeniden deneniyor
(`RETRY_ESCALATED` / `SWITCH_PROFILE_RETRY` sonrası aktif) ve henüz `APPROVED` değildir.
`PENDING` görevin herhangi bir (doğrudan ya da dolaylı) atası engelleyiciyse görev
`BLOCKED_UPSTREAM` olur. Engelleyici ata yeniden denenirken alt görev `BLOCKED_UPSTREAM`'de
**kalır**; `PENDING`'e yalnız engelleyicilerinin **tümü** `APPROVED` olunca döner. Herhangi bir
ata `SKIPPED` → alt görev `SKIPPED` (bugünkü zincirleme atlama). Durum tablosu:
`PENDING → BLOCKED_UPSTREAM`; `BLOCKED_UPSTREAM → {PENDING, SKIPPED, INTERRUPTED}`. Bağımsız
dallar sürer; koşu yalnız çalışan görev kalmayınca `ESCALATED` olur (mevcut semantik).

**`blocked_by`:** engelleyici **kök** ataların sıralı `task_id` listesidir (aradaki
`BLOCKED_UPSTREAM` görevler değil): W1 `ESCALATED`, W2 ← W1, W3 ← W2 ise W2 ve W3 için
`blocked_by = ["W1"]`. Çoklu atada liste `dag.schedule` tarafından her adımda yeniden hesaplanır:
engelleyicilerden biri `APPROVED` olunca listeden düşer (diğerleri kaldıkça görev
`BLOCKED_UPSTREAM`'de kalır), yeni bir ata eskale olursa eklenir. `PENDING`'e dönüş için
engelleyici kalmaması yetmez: kayıtlı `blocked_by` öğelerinin tümü `APPROVED` olmalıdır (kayıtlı
ata `INTERRUPTED` ise ya da çağıran yeniden denenen atayı `retrying`'e eklemeyi unuttuysa sahte
açılma olmaz).

**UI bildirimi:** ayrı olay türü eklenmez (`OSEvent.event_type` listesi değişmez). Her
`task.state_changed` yükü, hedef durum `BLOCKED_UPSTREAM` iken `blocked_by` listesini taşır.
Durum değişmeden yalnız `blocked_by` değiştiğinde aynı olay `from == to == "BLOCKED_UPSTREAM"` ile
yeniden yayınlanır (durum makinesinde öz-geçiş yoktur; yalnız olay yayınlanır, kayıt
`TaskRecord.blocked_by` ile güncellenir). `PENDING`'e dönüşte yükte `blocked_by: []` bulunur. UI
yükü idempotent uygular (ARCHITECTURE §7).

### D9 — Staging hatasından sonra RETRY / SWITCH_PROFILE
`STAGING` durumundan `integration_conflict`, `integration_gate_failed` ya da `infra` (D4) ile
`ESCALATED` olan görev yeniden denenirken: eski worktree kaldırılır, eski commit checkpoint
ref'inde saklanır, **güncel `staging_head`'den** (D2: staging kilidi altında okunur; git dal
HEAD'inden değil) yeni worktree açılır ve `TaskRecord.base_commit` güncellenir. Eski commit
`cherry-pick --no-commit` ile temiz uygulanıyorsa korunur (FixPacket'e staging kapı digest'i
eklenir); çakışırsa iş boş başlar ve FixPacket'e çakışan dosyalar eklenir.

*Uygulama:* eski commit `refs/aios/ckpt/<run>/<task>/staged-a<deneme>` ref'inde saklanır
(`WorktreeManager.keep_commit`; `cleanup_run` koşu sonunda siler), eski worktree `--force`'suz
kaldırılır, yeniden açılış `task.state_changed` (`ESCALATED → WORKTREE_READY`, yükte
`reopened: true`, `base_commit`) ile görünür; taşıma `workspace/integrator.carry_over` (kancasız,
rerere kapalı). Kaldırma/açma git hatası verirse görev `ESCALATED(infra)` kalır (durum geçişi yok,
`task.progress` uyarısı) ve koşu yeniden insan kararına döner. **Bekleyen taşıma:** yeni ağaç
açılınca yeniden açılış tamamlanmış sayılır, ama eski commit `carry_over` **başarıyla** bitene dek
"taşınacak" olarak tutulur (`TaskRunner._pending_carry`, o anki staging digest'iyle birlikte).
Yeniden açılıştan sonra baseline (anlık görüntü) ya da `carry_over` (git/OS hatası; ağaç HEAD'e
döner) düşerse görev `ESCALATED(infra)` olur ve sonraki `RETRY_ESCALATED`/`SWITCH_PROFILE_RETRY`
ağacı yeniden açmadan (zaten güncel tabanda) önce gerekiyorsa baseline'ı, sonra taşımayı yeniden
dener; eski iş yalnız checkpoint ref'inde kalıp (`cleanup_run` siler) kaybolmaz. `_pending_carry` yalnız
bellektedir ve kalıcılaştırılmaz: daemon yeniden başlatılınca koşu yalnız ABORT kabul ettiği için
taşıma yeniden denenmez; eski commit ABORT'a dek checkpoint ref'inde durur. Yeniden açılış
eski ağaçla aynı yol ve dalı kullandığından kaldırma ile yeni ağacın kaydı arasındaki iptal de
`_cleanup`'ta sızıntı bırakmaz. FixPacket kaynağı: staging kapı
digest'i (`gate`), çakışmada `gate` kaynaklı çakışma özeti (`focus_files` = çakışan yollar),
altyapıda `infra`.

### D10 — Temizlik
`_staging` daemon'a aittir (işçi işi değil; onaylı commit'lerin kopyası — asıl iş görev
dallarında ve checkpoint ref'lerindedir). `_cleanup`, `abort_detached` ve sahipsiz worktree
GC'si onu `--force` ile kaldırabilir (ADR-002 §6'nın `_baseline` gibi ikinci istisnası). Görev
worktree'leri için `--force` yasağı aynen sürer. Staging açılışı yarıda kalırsa (ağaç/dal oluştu,
sonra hata) yarım ağaç hemen `remove_daemon_owned` ile kaldırılır; açılış sırasında iptalde de
`_cleanup` beklenen staging yolunu/dalını bilir. Kesilmede koşu `INTERRUPTED` olur ve yalnız
`ABORT` mümkündür (mevcut kural); `STAGING`'de kesilen görev `INTERRUPTED` olur.

### D11 — Koşu düzeyinde paralellik sınırı (kullanıcı onaylı)
`ProjectConfig.max_parallel_tasks: int = 3` (`ge=1`): aynı anda **aktif** (worktree açıldı →
`APPROVED`) görev sayısı. Sağlayıcı semaforu (`drivers/pool.py`) aynen kalır; iki sınır
bağımsızdır.

**Slot tanımı (M1):** slot, görev `schedule().start` ile döndürüldüğü anda ayrılır (çağıran onu
`started` kümesine ekler); görev staging kilidini beklerken (durumu henüz `PENDING`) ve
`STAGING`'de de slot tutar. Aktif = başlatılmış **ve** `APPROVED`, `SKIPPED`, `ESCALATED`,
`BLOCKED_UPSTREAM`, `INTERRUPTED` dışında bir durumda. `ESCALATED`'dan yeniden denenen görev
yeniden aktif sayılır. Hesap `dag.active_count`'tadır.

**Yeniden deneme ve sınır (M-a):** `RETRY_ESCALATED` / `SWITCH_PROFILE_RETRY` kararı slot
beklemeden hemen uygulanır (durum `ESCALATED → WORKTREE_READY/WORKING`; `PENDING`'e dönüş yok,
`started`'a eklenir); bu yüzden aktif sayı sınırı **geçici olarak aşabilir**, o sırada yeni
başlatma olmaz (`schedule` boş slot görmez) ve sınır, aktifler düşünce kendiliğinden geri gelir.
Bugünkü orkestratörde kararlar yalnız koşu sakinleşince (aktif görev yokken) işlendiğinden aşım
fiilen oluşmaz; kural, kararların sakinleşmeden alınabileceği ileriki bir sürüm için bağlayıcıdır.
*Alternatif:* sınır doluyken yeniden denemeyi bekletmek/reddetmek (`can_admit_retry`).
Reddedildi: kullanıcının açık kararı görünmez bir kuyrukta bekler (UX bozulur).

### D12 — UI asgarisi
Yeni durum etiketleri (`STAGING`: "Staging'e uygulanıyor", `BLOCKED_UPSTREAM`: "Üst görev
bekleniyor"), `depends_on` gösterimi, `BLOCKED_UPSTREAM` rozeti + "engelleyen: W1", plan
panelinde otomatik kenar işareti, atlama onay metninde etkilenen alt görevler. Tam DAG okları
sonraki UI fazına bırakılır.

## Plandan sapmalar (`docs/plan-v0.2.md` §6.2)
1. **Dal adı:** `aios/run-{run_id}/staging` yerine `aios/<run_id>/_staging` (D1 gerekçesi).
2. **Ara durum:** plan "görev `APPROVED` olduğunda commit'i staging'e uygulanır" diyor; burada
   uygulama `APPROVED`'dan **önce** `STAGING` durumunda yapılır, `APPROVED` = "staging'e indi" (D3).
3. **Açılış anı:** staging "koşu başlarken" değil, `EXECUTING_TASKS`/`FAST_PATH`'e girerken açılır.
4. **Kesişen paralel görevler:** reddetme seçeneği kullanılmaz; otomatik kenar eklenir ve
   görünür kılınır (D7).
5. **Ek:** her `ff` olmayan uygulamadan sonra staging kapısı (D4) planda yoktur; kullanıcı onaylı.

### Ekler (planda olmayan, bu ADR'nin eklediği kararlar)
- **D8 geri açma:** plan yalnız aşağı yönde engellemeyi tanımlar; ata yeniden `APPROVED` olunca
  alt görevin `PENDING`'e dönmesi, yeniden deneme süresince engelin sürmesi ve çoklu atada
  `blocked_by` güncellemesi bu ADR'nin eklemesidir.
- **D10 temizlik istisnası:** `_staging`'in `--force` ile kaldırılabilmesi (ADR-002 §6'ya ikinci
  istisna).
- **D11 koşu düzeyinde paralellik sınırı:** `max_parallel_tasks = 3` (kullanıcı onaylı).

## Sonuçlar
- (+) Bağımlı görevler atalarının doğrulanmış kodunu görür; diff'leri yalnız kendi işidir.
- (+) Birlikte-kırmızı durum onu ilk yaratan görevde yakalanır; `staging_head` her an S'yi
  sağlar (hermetiklik varsayımı altında, D4).
- (+) `ESCALATED` atanın etkisi açık bir durum ve `blocked_by` ile görünür; bağımsız dallar sürer.
- (+) Otomatik sıralama kullanıcıya görünür; `task_id` yol/dal güvenliği desenle zorlanır.
- (−) Staging kapısı kilit altında seri koşar; ff olmayan her uygulama bir TAM kapı maliyetidir.
- (−) Flaky testler staging kapısında yanlış görevi suçlayabilir.
- (−) D9 çakışmasında iş sıfırdan başlar.
- (−) Sürüm düşürme (eski daemon): sözleşmelerde `extra="forbid"` yoktur, eski daemon yeni
  alanları yok sayar; yalnız görevlerinden biri `STAGING` ya da `BLOCKED_UPSTREAM` durumunda olan
  koşular (bilinmeyen enum değeri) okunamaz. Yeni alanlar opsiyonel olduğundan eski kayıtlar yeni
  daemon'da okunur.

## Riskler ve açık işler
- **Hermetik olmayan kapılar (D4):** kapı sonucu gitignore'lu işçi çıktılarına (`node_modules/`,
  codegen, önbellekler) bağlıysa `ff` adımında S sessizce çiğnenebilir; staging'deki `clean -fd`
  (D3) gitignore'lu kapı çıktılarını koruduğundan aynı sınıf maskeleme staging'de de olabilir.
  Azaltım: bağımlı görevin kapısı, sonraki staging kapısı ve son TAM kapı bozulmayı yakalar;
  suçlama yanlış göreve düşebilir. Kapıların hermetik yazılması proje sorumluluğudur.
- **Son kapı kırmızısı (D6):** suçlanacak görev yoktur; bu fazda yalnız `ABORT`. "Son kapıyı
  yeniden koş" eylemi açık iştir.
- Autofix'in kapsam dışı dosya değiştirmesi (ayrı iş).
- Worktree'siz kalan `aios/<run>/*` dalları GC'de toplanmıyor (bugün de).
- ADR-004: `IndexCache` budaması örnek başına ilk `put`'ta; 6B bağlamasında örnek koşu başına
  açılmalı.

## Uygulama durumu
- **B0:** sözleşmeler (`TaskState.STAGING`, `TaskState.BLOCKED_UPSTREAM`,
  `TaskRecord.base_commit/staged_commit/blocked_by`, `RunSnapshot.staging_branch/staging_head/
  auto_edges`, `DependencyEdge`, `ProjectConfig.max_parallel_tasks`, `StagingApplyResult`),
  durum tablosu, planlayıcı istemi, UI etiketleri. B0'daki geçici köprü (`_approve`'da staging
  uygulamasız ardışık `STAGING → APPROVED`, `_integration` üzerinden entegrasyon) D adımında
  **kaldırıldı**.
- **A (`core/dag.py`):** `PlanError` (orkestratör yeniden export eder, `api/errors.py` buradan
  import eder), `validate_task_ids`, `validate_plan`, `topo_order` (döngü üyelerini listeler),
  `with_auto_edges`, `TaskGraph` (salt okunur eşlemeler), `downstream`, `is_blocker`,
  `active_count`, `schedule(graph, states, max_parallel, *, started, retrying, blocked_by) ->
  Step`; saflık `tests/unit/test_import_rules.py` ile zorlanır (kara liste + `dag` için standart
  kitaplık izin listesi).
- **C (`workspace/`):** `open_staging`, `apply_to_staging` (`StagingError`), `reset_staging`,
  `remove_daemon_owned`, `snapshot_tree` / `restore_tree_if_changed` (`TreeSnapshotError`),
  `commit_work` tek commit değişmezi (`WorkCommitError`); `tests/integration/test_staging.py`.
- **E (UI):** durum etiketleri, `blocked_by` rozeti, otomatik kenar işareti, son kapı ayrımı
  (`scope: "staging"` + `task_id` yok; eski `"integration"` de kabul), `gate_modified_tracked`.
- **D (çekirdek bağlaması):** `core/orchestrator` (staging açılışı, `dag.schedule` döngüsü,
  `_stage` geri çağrısı + staging kapısı, son kapı, `_staging` temizliği, D9 için
  `staging_base`), `core/task_runner` (anlık görüntü/geri alma, `_approve` → `STAGING` →
  `deps.stage`, D9 yeniden açılış), `core/reconciler` (sahipsiz `_staging`/`_baseline` GC),
  `api/routes_runs.task_diff` tabanı `record.base_commit or snap.base_commit`. Eski yollar
  kaldırıldı: `workspace/integrator.integrate`, `IntegrationOutcome`,
  `contracts/workspace.IntegrationResult`, `worktree.INTEGRATION_TASK_ID`, orkestratörün
  `_topo_order` / `_skip_orphaned` / `_start` / `_deps_done`'ı, `extra_bases`. Yeni yardımcılar:
  `integrator.carry_over` (D9 `cherry-pick --no-commit`), `WorktreeManager.keep_commit`.
  Bağlama testleri `tests/e2e/test_e2e_staging_wiring.py`.
- **G (uçtan uca DoD):** `tests/e2e/test_e2e_dag.py` — plan onayından birleştirmeye elmas
  (W2/W3 W1'in, W4 W2+W3'ün staging commit'ini görür), kök hata → yalnız soy `BLOCKED_UPSTREAM` +
  bağımsız dal `APPROVED` + `SKIP` devamı, `RETRY` boyunca engelin sürmesi, elmas ortası hata,
  birlikte-kırmızı staging kapısı (`staging_head` değişmez) + D9 ile `staging_head`'den yeniden
  açılış, çoklu engelleyici (`from == to` olayları), görünür otomatik kenar + sıralı yürütme,
  koşu ortası `ABORT`, yeniden başlatma (`STAGING` → `INTERRUPTED`, sahipsiz `_staging` GC,
  `abort_detached`), `max_parallel_tasks` 1/2, `SWITCH_PROFILE_RETRY` + D9; her senaryo olay +
  runs.db + git sonucunu doğrular. D denetimi bulguları: bekleyen D9 taşıması (D9 "Bekleyen
  taşıma"), `commit_work`'ün ham `GitError`/`OSError`'ı → `ESCALATED(infra)` (D3), yarım staging
  açılışı temizliği (D10), `abort_detached` belgesi; testleri `test_e2e_staging_wiring.py`'de.
  UI: plan yokken genel atlama uyarısı, `BLOCKED_UPSTREAM` etiketi satırda bir kez, son kapı
  kırmızısında `ABORT` yıkıcılık uyarısı + kurtarma komutu (`lib/dag.finalGateRed`,
  `stagingRecoveryCommand`; D6). Faz 6B tamamlandı.
- **C/D adımlarına aktarılan uygulama yükümlülükleri** (durum: ✔ yapıldı):
  1. ✔ Görev tabanı ve D9 yeniden açılışı yalnız `RunSnapshot.staging_head`'den, staging kilidi
     altında okunur; `staging_head` yalnız başarılı uygulama (+ `picked`'de yeşil kapı) sonrası
     güncellenir ve runs.db'ye yazılır; `ff` kararı `staging_head == record.base_commit` ile
     verilir (D2, D3, D4).
  2. ✔ Kırmızı / `infra` staging kapısında `reset --hard <staging_head>`; `infra` → görev
     `ESCALATED(infra)`, içerik kırmızısı → `ESCALATED(integration_gate_failed)` (D4).
  3. ✔ Uygulama öncesi temizlik `reset --hard <staging_head>` + `clean -fd` (D3); son kapıdan
     önce de aynı temizlik yapılır.
  4. ✔ Görev kapısından önce anlık görüntü; kapının izlenen (ve gitignore'lanmamış izlenmeyen)
     dosyalarda yaptığı değişiklik geri alınır + `task.progress` uyarısı `gate_modified_tracked`;
     görev worktree'sinde hesaplanan baseline için de aynısı; commit'ten hemen önce ikinci
     karşılaştırma (yarış) (D4). Test: izlenen dosyayı değiştiren kapı → commit kapı girdisine
     eşit.
  5. ✔ `_staging` kancalarla açılır; cherry-pick'in commit kancaları yalnız o çağrıda kapatılır
     (C adımında testle sabitlendi) (D1).
  6. ✔ Staging kapısının `gate.completed` olayı `task_id` + `scope: "staging"`; son kapı
     `task_id`'siz `scope: "staging"` (D4, D6).
  7. ✔ Son kapı kırmızısı → koşu `ESCALATED` (`infra` / `integration_gate_failed`), yalnız `ABORT`
     (D6).
  8. ✔ `dag.schedule` engelleyici tanımını (yeniden denenen ata dahil) ve kök-ata `blocked_by`
     hesabını uygular; `blocked_by` değişiminde `task.state_changed` (`from == to`) yeniden
     yayınlanır; `PENDING`'e dönüş kayıtlı `blocked_by`'nin tümü `APPROVED` iken (D8).
  9. ✔ **M1 (D11):** slot `schedule().start` anında ayrılır; çağıran başlattığı görevi `started`'a,
     `RETRY_ESCALATED` / `SWITCH_PROFILE_RETRY` ile yeniden denenen görevi `retrying`'e (ve
     `started`'a) ekler (D8 engelleyici tanımı) ve `APPROVED` (ya da `SKIPPED`) olunca düşürür.
     Yeniden deneme slot beklemez; sınırı geçici aşabilir, o sırada yeni başlatma olmaz (D11,
     M-a).
  10. ✔ **M2 (D4):** geri alma karşılaştırması görüntü ağacı ≠ kapı sonrası `add -A → write-tree`
      ağacı; görüntü alınamazsa ya da geri alma başarısızsa `infra`. Test: izlenen dosyayı
      değiştiren kapı → commit kapı girdisine eşit; görüntü hatası → `infra`.
  11. ✔ **M4 (D, E):** `gate.completed` yükünde `scope: "integration"` → `"staging"`; UI son
      kapı = `scope: "staging"` ve `task_id` yok; eski koşu olayları için `"integration"`.
  12. ✔ **M6 (D, E):** `gate_modified_tracked` uyarı yükü `{gate_modified_tracked: [yol…]}`
      (`kept_worktrees` gibi); UI `describeEvent` bunu gösterir.

## Değişiklik 2026-12-16: yeniden başlatma sonrası ESCALATED koşunun devralınması

Önceki davranış: daemon yeniden başlayınca ESCALATED koşu olduğu gibi kalırdı (`reconciler`
`_KEEP_RUN`), UI Retry/Skip gösterirdi ama `Hub.resolve` yalnız ABORT kabul eder, gerisi 409
`run_not_resumable` verirdi. Yeni davranış:

- En az bir görevi `ESCALATED` olan koşuda `retry_escalated` / `switch_profile_retry` /
  `skip_task` geldiğinde `Hub.resolve`, koşu başına kilit altında `Orchestrator.adopt_run` çağırır:
  koşu `runs.db`'den (anlık görüntü + `tasks` tablosu + plan sözleşmeleri) yeniden kurulur —
  `_Run` (güncel politikanın derin kopyası), `_staging` bağlaması (`<root>/<run>/_staging`),
  görev başına `TaskRunner.adopt(kayıt, WorktreeInfo)`; `started` = başlamış görevler. Triage/plan/
  staging açılışı atlanır; `_resume_flow` → `_run_tasks(adopted=True)` doğrudan karar bekler
  (eskalasyon olayı yeniden yayınlanmaz), karar canlı koşudaki gibi uygulanır, akış entegrasyon ve
  birleştirmeye aynı yoldan sürer. Karar sonrası dönülen aşama plandan türetilir (Fast Path planı →
  `FAST_PATH`, değilse `EXECUTING_TASKS`). `APPROVED`/`SKIPPED` görevler olduğu gibi kalır.
  Devralınan koşu GÜNCEL yönlendirme politikasını kullanır (politika kalıcı değildir) — bu, D10.7'nin
  anlık görüntü niyetinden sapmadır. Worktree yolu/dalı runs.db'ye güvenilmeden kanonik
  `<root>/<run>/<task>` + `aios/<run>/<task>` ile doğrulanır; karar devralmadan önce doğrulanır;
  devralma ve ayrık iptal koşu başına aynı kilitle serileşir.
- Görev `integration_conflict` / `integration_gate_failed` ile düşmüşse D9 yeniden açılışı için
  worktree HEAD'i eski iş commit'i sayılır. Diğer bellek içi ince durum (son hata özeti,
  checkpoint, deneme izi) kalıcı değildir: yeniden denenen görev FixPacket'siz, taze işçiyle
  mevcut worktree içeriğinden başlar.
- Devralınamayan durumlar (yalnız ABORT): görev eskalasyonu olmayan koşu düzeyi eskalasyon
  (`base_moved`, son kapı kırmızı, `no_approved_tasks`, birleştirme `infra`) → 409
  `run_not_resumable`; staging ya da ESCALATED görev worktree'si diskte yok → 409
  `worktree_missing` (hiçbir şey kaydedilmez); proje kaydı yok/repo yolu yok → 409
  `project_unavailable`. Çift tıklama: ikinci istek kilidi alınca koşu bellekte bulunur
  (yeniden kurulmaz), kararı canlı koşu kuralları reddeder (409 `conflict`).
- INTERRUPTED koşular hâlâ yalnız ABORT kabul eder.
- UI: karar eyleminin hatası ESCALATED kartında butonların yanında da gösterilir.
