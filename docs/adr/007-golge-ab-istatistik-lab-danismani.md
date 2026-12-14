# ADR-007: Gölge (Shadow) A/B deneyleri, deterministik istatistik motoru ve Lab Danışmanı

- **Durum:** KABUL EDİLDİ (2026-12-14). K1–K8 kullanıcı tarafından karara bağlandı ("Kararlar
  (kullanıcı onayı)" bölümü). K4'te taslağın önerisinden (a) **farklı** olarak (b) seçildi: gölge
  değerlendirmesi işçi + denetçidir (D1, D4, D6, D7, DoD buna göre güncellendi).
- **Kapsam:** Faz 7 (v0.2) — `contracts/lab.py` (yeni), `contracts/telemetry.py`,
  `contracts/config.py` (`LabExperiments`), `config/loader.py`, `lab/store.py` (göç 3),
  `lab/run_store.py` (göç 4), `lab/stats.py` (yeni, saf), `lab/shadow_policy.py` (yeni, saf),
  `lab/advisor.py` (yeni, saf), `lab/policy_patch.py` (yeni, saf), `lab/policy_manager.py` (yeni),
  `drivers/priority.py` (yeni) + `drivers/pool.py`, `core/shadow_runner.py` (yeni),
  `core/agents.py`, `core/task_runner.py`, `core/orchestrator.py`, `core/reconciler.py`,
  `workspace/worktree.py`, `api/routes_lab.py`, `api/app.py`, `api/hub.py`, UI Lab ekranı,
  yapılandırma şablonları.
- **Değiştirdiği kararlar:** ARCHITECTURE.md §4 (AI Lab satırı), §6 (`ExecutionTelemetry`), §8b
  (lab.db göçleri), §9.B (`lab_experiments`), §10 (saf modül listesi); CLAUDE.md saflık listesi.
  ADR-001 token kurallarını **değiştirmez**; Lab yalnız ADR-001 "Sonuçlar"da öngörülen eşik
  ayarını insan onaylı diff olarak önerir.
- **Kaynak plan:** `docs/plan-v0.2.md` §7.1–7.3, "Veritabanı, API ve Arayüz Genişlemeleri",
  Faz 7A/7B DoD satırları (sapmalar aşağıda).

## Bağlam ve hedef

Plan Faz 7 üç şey ister: (1) üretim işini yavaşlatmayan, staging'e asla inmeyen **gölge A/B**
deneyleri; (2) LLM'siz, deterministik **istatistik motoru** (`stats.py`, 6 metrik, `sample_count <
10` → `insufficient_data`); (3) yalnız istatistik özetini okuyup **insan onaylı**
`routing_policy.yaml` diff'i öneren **Lab Danışmanı** + yedekli uygulama/geri alma. DoD: "Birincil
işçiyle eşzamanlı gölge işçi izole worktree'de çalışır, birleştirilmeden silinir,
`shadow_experiments`'a yazılır; birincil görev öncelik kaybı yaşamaz" (7A) ve "Sentetik 50
koşuluk lab.db ile doğru FPY/Parity, `min_samples` koruması, geçerli `PolicyMutation`, UI'dan tek
tıkla uygula/geri al" (7B).

### Mevcut durum (HEAD 2190b12)

**Telemetri üretimi.**
- `core/agents.py:215-262` `AgentRunner._telemetry` her ajan çağrısı için bir
  `ExecutionTelemetry` üretir: rol, `profile_name` (ADR-006 D10), sağlayıcı/aile/model, süre,
  `prompt_chars` (istem **içeriği değil**, yalnız uzunluk), `tokens_in/out` (sürücü bildirirse;
  Gemini `text` kipinde ve bazı sürücülerde `None`), `schema_valid`, `verify_tier`,
  `failure_tag` (yalnız sürücü hatasından: none/quota_limit/timeout/schema_error/infra_error).
- `core/task_runner.py:483-537` işçi satırını zenginleştirir: `lines_added/deleted`,
  `gate_passed`, `compressor`, kontrol döngüsü kaynağına göre `failure_tag` (`_SOURCE_TAG`,
  `:97-104`). Denetçi satırı `:650` (çağrı hatası) ve `:668-675` (`verifier_approved`,
  `verifier_reject`). Kayıt `TaskRunner._telemetry` (`:215-218`) → `LabStore.record`.
- `core/orchestrator.py:402-418` (triage), `:542` (planlayıcı/mimar) → `_record` (`:1076-1078`).

**lab.db şeması** (`lab/store.py:15-52`): tek tablo `telemetry` (göç 1: 25 sütun, iki indeks;
göç 2: `profile_name TEXT`). `UNPERSISTED_FIELDS` boş (`:56`). Okuma: `fetch`, `query_executions`
(filtreli/sayfalı, `:164-184`), `aggregate_models` (sağlayıcı/model/rol başına çağrı, başarı =
`failure_tag='none'`, ort./medyan süre, token toplamları, kademe sayıları, `:186-219`).
`model_stats` (`:130-143`) yalnız bir birim testten çağrılır.

**REST** (`api/routes_lab.py`): `GET /api/lab/models` (`:50-77`) ve `GET /api/lab/executions`
(`:80-97`); ikisi de salt okunur, `project`/`since`/`role` süzgeçli.

**Lab ekranı** (`ui/src/screens/Lab.tsx`): "Model istatistikleri" tablosu (rol, sağlayıcı, model,
çağrı, başarı %, ort./medyan süre, token, kademe dağılımı; `:27-68`) ve sayfalı "Çalıştırmalar"
listesi (`:70-146`; `profile_name` rozetli). Zaman penceresi, proje süzgeci, güven aralığı,
gölge deneyleri, öneriler yok.

**Yapılandırma.** `contracts/config.py:340-352` `LabExperiments{shadow_enabled, shadow_sample_rate,
candidates}` ve `RoutingPolicy.policy_revision` var; `config/loader.py:98-101` adayların sağlayıcı/
model referansını denetler. Şablon `config_templates/routing.yaml:62-65` kapalı. Politika açılışta
bir kez okunur (`api/app.py:211-212`) ve `OrchestratorHub`'a verilir (`api/hub.py:51-60,109`);
yeniden yükleme yolu yok.

**Havuz.** `drivers/pool.py:72-74` sağlayıcı başına düz `asyncio.Semaphore` (FIFO, öncelik yok);
`:407` `async with self._sems[...]`. Devre durumu `ProviderHealth` (ADR-006).

**Eksikler (Faz 7'nin kapatması gerekenler).**
1. `policy_revision` telemetride yok → politika değişikliğinin öncesi/sonrası ölçülemez.
2. Görev düzeyi sonuç yok: nihai durum (APPROVED/ESCALATED/SKIPPED), toplam deneme,
   `escalation_reason` yalnız runs.db `TaskRecord` JSON'unda (`contracts/run.py:111-125`).
   "Retry Amplification" ve eskalasyon dağılımı lab.db'den hesaplanamaz.
3. Denetçi bulgu sayıları (blocker/major/minor) ve denetlenen işçinin ailesi telemetride yok →
   "Cross-Family Catch Rate" ve "verimsiz denetim" kuralı hesaplanamaz.
4. Onaydan **sonra** staging kapısında düşen görev (ADR-005 D4/D9) işçi satırında `none` kalır;
   SKIP/LIGHT kademesinin "kaçırdığı" hatalar (ADR-001 Sonuçlar) görünmez.
5. Sıkıştırıcı LLM çağrısı (`core/compressor.py:41`) telemetri üretmez (`role="compressor"` hiç
   yazılmıyor).
6. Devre kesici geçmişi yok: `provider_health` (runs.db) yalnız **güncel** durumu tutar.
7. `LabStore.model_stats` FPY hatası: işçi satırında `verifier_approved` hiç doldurulmaz, sorgu
   `COALESCE(verifier_approved, 1)` kullandığı için denetçinin reddettiği ilk denemeler "geçti"
   sayılır (`store.py:134-135`). Uç kullanmıyor ama 7B'de silinmeli/düzeltilmelidir.
8. Gölge deney altyapısı (öncelikli semafor, izole worktree, deney tablosu) hiç yok.

## Kararlar

### D1 — Gölge deneyin karşılaştırdığı şey: işçi profili/modeli (K4 b)
- **Birim:** bir gölge deney = (birincil görevin `TaskContract`'ı, görevin açıldığı commit) için
  **aday bir `ModelRef`** ile tek işçi denemesi + (kademe `skip` değilse) birincilinkiyle aynı
  denetçiyle tek salt-okur denetim. Karşılaştırılan: birincil görevin **1. deneme** sonucu ↔
  adayın tek denemesi; iki taraf da **aynı "ilk denemede geçti" tanımıyla** (D6) ölçülür (FPY
  eşleştirmesi; plan metriği zaten `attempt == 1`'dir).
- **Değişen yalnız işçi:** aday yalnız `worker` rolündedir; denetçi sabit tutulur (birincil 1.
  denemenin denetçi profili/modeli ve kademesi; birincil 1. deneme kapıda düştüyse kademe ve
  denetçi D6'daki `tier_source="candidate"` kuralıyla politikadan), böylece fark yalnız işçiden
  gelir. İşçinin
  dosya düzenlemesi gerektiği için aday sağlayıcının sürücüsü `_DRIVER_CAN_EDIT` olmalıdır
  (bugün yalnız `claude_code_cli`); bu yüzden
  pratikte deney **Claude modelleri arasında** (ör. Sonnet ↔ Opus ↔ Haiku) yapılır. Gemini (K1,
  yalnız okuma) ve Codex (`can_edit_files=False`) bu fazda gölge **işçi** adayı olamaz;
  `validate_cross` bunu (ve yinelenen adayı) yapılandırma hatası olarak reddeder (B0).
  Planlayıcı/denetçi **adayı** gölgeleri (karşılaştırılacak deterministik ölçüt yok ya da "doğru
  cevap" bilinmiyor) Faz 7 dışıdır; gölgedeki denetçi aday değil, sabit ölçüm aracıdır.
- **İstem varyantları:** bu fazda yok. İstem metni `core/prompts.py`'de sabittir; varyant kaydı ve
  sürümlemesi ayrı tasarım ister (ör. ADR-004 dilimleyicisinin işçiye bağlanması "dilimli ↔
  dilimsiz" varyantı olarak ileride ölçülebilir). Sözleşmede `variant: str = "default"` alanı
  ileriye dönük ayrılır.
- **Aday seçimi (tek tanım):** `uygunlar` = `lab_experiments.candidates` listesinden, yapılandırma
  sırası korunarak, (i) birincil işçinin (sağlayıcı, model kimliği) ile **aynı olmayan** ve (ii)
  koşunun politika anlık görüntüsünde `require_cross_family: true` ise ailesi gölge denetçisinin
  ailesiyle **aynı olmayan** (D5 "cross_family") adaylar. Seçilen aday
  `uygunlar[int(sha256(f"{salt}:{run_id}:{task_id}:candidate")[:8], 16) mod len(uygunlar)]`'dır
  (deterministik, adaylar arasında dönüşümlü; rastgelelik yok). "İlk uygun aday" kuralı yoktur.

### D2 — Yan etkisizlik (değişmez L)
Gölge deney ana koşunun **hiçbir** sonucunu, durumunu ya da dalını değiştiremez:
1. **Ayrı worktree, ayrı ad alanı:** `~/.aios/worktrees/<proje>/_lab/<experiment_id>`, dal
   `aios/_lab/<experiment_id>`. `WorktreeManager.list_managed` bu yolu `run_id="_lab"` olarak
   görür; aktif koşu kimliği olmadığından açılış GC'si (`find_orphans`) yarım kalmış gölge
   ağaçlarını kendiliğinden temizler (`workspace/worktree.py:621-654`). İş bitince ağaç ve dal
   `remove_daemon_owned` ile (daemon'a ait olduğundan `--force` serbest; ADR-002 §6) **hemen**
   kaldırılır — hata/iptal dahil (`try/finally`). Gölge ağacı depo kancaları olmadan açılır
   (`run_hooks=False`). `remove_lab` yalnız `root/_lab/<id>` yolu + `aios/_lab/<id>` dalı + git
   kaydında birebir eşleşen ağaçta çalışır; git reddederse `--force` (yalnız daemon'un kendi
   gölge ağaçları).
2. **Taban sabitleme:** deney kuyruğa girerken görevin `TaskRecord.base_commit`'i
   `refs/aios/lab/<experiment_id>` ref'iyle sabitlenir (koşu bitip staging dalı silinse de commit
   erişilebilir kalır); deney bitince ref silinir.
3. **Asla staging/base'e inmez:** `core/shadow_runner.py` `workspace/integrator`'ı, `commit_work`'ü
   ve `Orchestrator._stage`'i import/çağıramaz (import kuralı testi + çalışma zamanı testi:
   deneyden sonra staging HEAD'i ve `base_branch` değişmez). Gölge ağacında commit yapılmaz.
4. **Ana sonucu okumaz/yazmaz:** deney birincil görevin `TaskRecord`'una, olay akışının durum
   olaylarına ve kararlarına dokunmaz; yalnız lab.db'ye yazar. Deney hatası (çökme dahil)
   yutulur, `status="error"` ile kaydedilir; birincil akışa istisna sızmaz.
5. **Telemetri ayrımı:** gölge çağrılarının `ExecutionTelemetry` satırları `lane="shadow"` ve
   `experiment_id` taşır; mevcut `/api/lab/models` ve `/executions` varsayılan olarak yalnız
   `lane="primary"` satırlarını toplar (geriye uyum: bugünkü sayılar gölge ile kirlenmez).
6. **Olaylar:** deney başlangıç/bitişi ilgili koşunun akışına bilgi amaçlı `task.progress`
   (`kind: "shadow_started" | "shadow_finished"`, yalnız `experiment_id`, aday, sonuç) olarak
   yazılır; koşu bitmişse yazılmaz. Yeni `OSEvent` türü yok (D11).

### D3 — Zamanlama ve öncelik: "yalnız boşta, üretim gelince çekil" (K1 b)
Planın "birincil işçiyle eşzamanlı + `PrioritySemaphore`" modeli sağlayıcı semaforunda öncelik
verir ama **dolu yuvayı geri alamaz**: gölge çağrısı yuvayı tutarken gelen birincil çağrı,
gölge bitene kadar (dakikalarca) bekler; ayrıca kapı komutları CPU'yu paylaşır. "AI Lab asla
üretimi yavaşlatmaz" sözünü ancak şu kurallar tutar:
1. **Kuyruk:** görev terminal bir duruma (APPROVED/ESCALATED) ulaştığında orkestratör örnekleme
   kararını (D5) verir; seçilirse bir `ShadowJob` (koşu/görev kimliği, sözleşme, sabitlenmiş taban,
   baseline anahtarı, aday + ailesi, birincil 1. deneme özeti) daemon düzeyindeki `ShadowRunner`
   kuyruğuna girer. **Politika anlık görüntüsü kuyruğa girişte dondurulur:** `ShadowJob`
   koşunun `verification` bölümünü (`VerificationPolicy`), projenin `critical_paths`'ini ve kademe
   başına **çözülmüş** gölge denetçilerini (`tier_verifiers: {light|full → ResolvedVerifier(profile,
   model: ModelRef, model_family)}`) taşır. Birincil kademesi yoksa (kapıda düştü) iki kademe
   denetçisi de zorunludur, varsa en az o kademeninki (birincilin 1. deneme denetçisiyle aynı);
   `skip` kademede denetçi gerekmez. `require_cross_family` dondurulmuş görüntüde açıksa gerekli
   her denetçinin ailesi adayın ve birincil işçinin ailesinden farklıdır (sözleşme doğrulayıcısı).
   Gölge sonradan koşar ve politika bu arada değişebilir (K6); **değerlendirmede çalışma anındaki
   politika kullanılmaz** (kademe seçimi, denetçi, çapraz aile garantisi hep dondurulmuş
   görüntüden). Yalnız bütçe denetimi (aşağıda: `shadow_enabled`, `shadow_max_per_day`) güncel
   politikadan okunur — kullanıcının kapatma/tavan düşürme kararı bekleyen işlere de uygulanır.
   Kuyruk bellekte, en fazla 20 iş; dolarsa en eski düşer (`status="dropped"`). Daemon yeniden
   başlarsa kuyruk kaybolur (deney opsiyoneldir).
   - **Başlangıçta tavan yeniden denetimi:** `ShadowRunner` işi kuyruktan alırken
     `shadow_usage(bugün).experiments` (çalışan iş yer tutucusuyla zaten dahildir; aynı anda en
     çok bir iş) ≥ güncel `shadow_max_per_day` ise ya da gölge kapatılmışsa iş **başlatılmaz**:
     `status="dropped"`, `status_reason="daily_cap"` (ya da `"disabled"`), `llm_calls=0`,
     `created_at` = düşürülme anı; tavana sayılmaz. Ertesi güne taşıma yoktur.
   - **Çökme dayanıklı yer tutucu:** iş başlarken (LLM çağrısından önce) `LabStore.
     begin_shadow_experiment` ile `status="error"`, `status_reason="interrupted"`,
     `created_at` = başlama anı, `finished_at=None`, `llm_calls=0` satırı upsert edilir
     (`contracts/lab.shadow_stub_record`). Her gölge LLM çağrısından **önce** yer tutucu
     `llm_calls` bir artırılarak yeniden upsert edilir (denetçi çağrısından önceki güncelleme
     kademe alanlarını da taşır). Bitişte `record_shadow_experiment` aynı satırın üzerine yazar.
     Daemon deney sırasında çökerse satır `error`/`interrupted` olarak kalır ve deney günlük
     tavana sayılır.
   `ShadowJob.baseline_key = "<run_base>:<gates_hash>"`; baseline koşunun base'inde, gerekirse
   geçici `_lab/<exp>-bl` ağacında hesaplanır; reconciler bu ağacı da toplar
   (`ReconcileReport.pruned_lab_refs`, `collect_orphan_worktrees(keep_experiments=)`).
2. **Boşta koşul:** `ShadowRunner` yalnız **hiçbir koşu** `INTAKE`, `TRIAGING`, `PLANNING`,
   `FAST_PATH`, `EXECUTING_TASKS` ya da `INTEGRATING` durumunda değilken ve hiçbir koşuda
   birleştirme sürmüyorken (`_Run.merging`) bir iş başlatır (kullanıcı
   onayı bekleyen koşular — plan onayı, merge onayı, ESCALATED — boşta sayılır). Aynı anda en fazla
   **bir** gölge iş. Uygulanan tanım: yaşayan koşu task'ı ve (INTAKE/TRIAGING/PLANNING/FAST_PATH/
   EXECUTING_TASKS/INTEGRATING ∨ `merging` ∨ işlenmemiş karar) meşgul sayılır. `preempt()` tek
   seferliktir; her LLM çağrısından hemen önce boşta koşulu yeniden denetlenir (`llm_calls=0`
   önalım mümkündür). Değerlendirme bittikten sonra gelen önalım sonucu kaybettirmez: kayıt
   temizlikten önce yazılır ve temizlik iptalde de tamamlanır.
3. **Önalım (preemption):** yeni üretim işi (koşu başlatma, karar sonrası devam) boşta koşulunu
   bozduğu anda çalışan gölge iş iptal edilir: sürücü alt süreç grubu `os.killpg` ile öldürülür
   (mevcut iptal yolu), kapı süreçleri de; ağaç kaldırılır, deney `status="preempted"` ile
   kaydedilir ve istatistiğe girmez. İş kuyruğa **geri konmaz** (boşa yanan token tekrarlanmasın).
4. **Havuz önceliği (ikinci savunma hattı):** `drivers/priority.py` `PrioritySemaphore` —
   `acquire(priority)`; bekleyen birincil (`priority=0`) varken gölge (`priority=1`) yuva alamaz,
   ve gölge her sağlayıcıda en fazla `max_concurrency - 1` yuva kullanabilir (`max_concurrency=1`
   ise gölge o sağlayıcıyı hiç kullanmaz: gölge yuvası yoktur → `dropped`/`no_shadow_slot`). `ProviderPool.invoke(..., lane="shadow")` bunu seçer.
   Önalım kuralı yeni koşuyu zaten korur; bu katman yarış pencerelerini (iptal ile yuva bırakma
   arası) kapatır. Gölge kanalı yalnız profil zincirinin **ilk** adayını kullanır, yedeğe
   **düşmez** (D6) ve devre `closed` değilse çağrı yapılmadan atlanır (`half_open` deneme hakkını
   tüketmez); başarısız sonuç ya da ön-uç yalıtım reddi `pool.fallback` yerine
   **`pool.shadow_no_fallback`** olayını (aynı `provider`/`model`/`reason` alanlarıyla) yayınlar.
5. **Devre baskısı:** aday, birincil ya da (kademe biliniyor ve `skip` değilse) gölge
   denetçisinin sağlayıcısının devresi `open`/`half_open` ise veya son 6 saatte `quota_limit`
   görülmüşse (circuit_events, D7) iş **başlatılmaz** (`status="skipped_quota"`, `llm_calls=0`
   — sözleşme doğrulayıcısı; tavana sayılmaz). İşçi çağrısı yapıldıktan **sonra** denetçinin devresi
   açık bulunursa deney `status="error"` (`status_reason="verifier_circuit_open"`) olur ve
   yapılan çağrı nedeniyle tavana sayılır (yedek zinciri kullanılmaz, D6). Birincil işçi devresi
   `pool.health` ile denetlenir; 6 saatlik `quota_limit` kuralı aday, kademesi bilinen denetçi ve
   birincil işçi sağlayıcılarını kapsar. "Bugün kotada durdu" bayrağı bellektedir; yeniden
   başlatmadan sonra 6 saat kuralı devralır.
   Gölge çağrısı kota hatası alırsa devre normal şekilde açılır (kota gerçekten paylaşılan
   aboneliktir; bu bilgi doğrudur) ve **o gün** başka gölge iş başlatılmaz. Gölgenin
   `auth_error`/`unavailable` sonuçları da sağlayıcı devresini birincildeki gibi işler (bilgi
   sağlayıcı düzeyindedir: kimlik doğrulama ya da erişilemezlik kanaldan bağımsızdır).

### D4 — Maliyet/token bütçesi ve tavanlar (K2 a, K4 b; ADR-001 ile uyum)
Sıfır API maliyeti modelinde "maliyet" = abonelik kota payıdır; gölge deney **saf ek yük**tür ve
ADR-001'in "token minimizasyonu" ilkesiyle ancak sıkı tavanla bağdaşır.
- `lab_experiments` alanları (hepsi varsayılan kapalı/temkinli):
  `shadow_enabled: false`, `shadow_sample_rate: 0.0` (0..1), `shadow_max_per_day: 3` (ge=0,
  le=50), `shadow_categories: ["test", "refactor", "docs", "chore"]` (yüksek riskli `feature`/
  `bugfix` varsayılan dışı), `shadow_max_changed_lines: 200` (birincil diff'i bundan büyük
  görevler örneklenmez), `min_samples_display: 10`, `min_samples_advise: 20` (K8 b; advise ≥
  display doğrulanır), `candidates: []`. Kuyruk boyu (20) ve deney başına çağrı tavanı (2)
  yapılandırılamaz sabitlerdir (`contracts/config.py`).
- Gün sınırı yerel takvim günü değil **UTC günü**dür (saf hesap için `now` enjekte edilir).
- Gölge işçi istemi birincil işçinin 1. deneme istemiyle **aynıdır** (`worker_prompt(task,
  None)`); FixPacket yok, yeniden deneme yok (tek deneme → en çok 1 işçi çağrısı).
- K0–K2 (precheck, autofix, fail-fast kapı + baseline) 0 tokendır ve aynen uygulanır; K3 yerel LLM
  sıkıştırması gölgede **kapalıdır** (kapı kırmızıysa deney zaten "geçmedi"dir; özet gerekmez).
  K4 denetçi çağrısı (K4 b) yalnız adayın kapısı geçtiyse ve değerlendirme kademesi (D6:
  birincilin 1. deneme kademesi ya da o yoksa adayın kendi kademesi) `skip` değilse yapılır. Böylece deney başına üst sınır: **2 LLM çağrısı** (işçi + denetçi;
  `SHADOW_MAX_LLM_CALLS_PER_EXPERIMENT = 2`, sözleşmede `llm_calls ≤ 2`).
- **İkisi de bütçeye sayılır:** günlük tavan deney sayısıdır (`shadow_max_per_day = 3` → günde en
  çok 6 gölge LLM çağrısı); deneyin işçi ve denetçi çağrılarının `tokens_in/out`'u (biliniyorsa)
  ve `prompt_chars`'ı telemetriye `lane="shadow"` ile yazılır ve deney kaydında toplanır.
  Tavana sayılan durumlar `completed`, `preempted`, `error` (çağrı yapılmış olabilir; çalışan ya
  da çökmüş deneyin D3.1 yer tutucusu da `error`'dur ve sayılır). İstisna: `llm_calls == 0` olan
  `preempted` deney (LLM çağrısından önce önalındı, hiç token harcanmadı) sayılmaz — kullanıcının
  "günde 3" hakkını yakmaz (`LabStore.shadow_usage`); `llm_calls ≥ 1` olan `preempted` sayılır;
  `skipped_quota`/`dropped` sayılmaz — `skipped_quota` tanım gereği hiç LLM çağrısı yapmamıştır
  (`llm_calls == 0`, sözleşmede doğrulanır); çağrıdan sonra ortaya çıkan devre engeli `error`'dur
  (D3.5). Böylece `shadow_usage` (deney, çağrı, bilinen token toplamı, tokenı bilinmeyen deney)
  ile gerçek harcama tutarlı kalır. İşçi ya da denetçi çağrısı kota hatası alırsa o gün başka
  gölge iş başlatılmaz (D3.5). Lab ekranı "bugün: deney / gölge çağrısı / token" sayacını gösterir.
  Sıfır çağrılı önalım tavana sayılmaz ama **bedelsiz değildir**: worktree açma ve baseline
  maliyeti (0 token) vardır; bu yük kuyruk boyu (≤ 20) ve birincil görev sayısıyla sınırlıdır.

### D5 — Örnekleme (saf, deterministik)
`lab/shadow_policy.should_sample(policy, task, primary, today_count, salt, provider_families)
-> SampleDecision` (saf; I/O, saat, rastgelelik yok; `policy` koşunun politika anlık görüntüsü,
`provider_families` sağlayıcı → aile eşlemesi). **`today_count`** = bugün (UTC) başlamış ve
tavana sayılan deneyler (`shadow_usage(bugün).experiments`; çalışan iş D3.1 yer tutucusuyla buna
dahildir) + kuyrukta bekleyen iş sayısı — böylece kuyruk tavandan fazla iş biriktirmez; başlangıç
denetimi (D3.1) yarışları kapatır. Örnekleme anındaki politika görüntüsü aynı anda `ShadowJob`'a
dondurulur (D3.1); çalışma anında yeniden okunmaz. Sırayla: `shadow_enabled`; aday listesinde
birincilden farklı aday var (`no_candidate`); **çapraz aile** — yalnız politika anlık görüntüsünde
`require_cross_family: true` ise: gölge denetçisi (birincil kademesi `light`/`full` ise
`primary.verifier`; birincil kademesi yoksa olası her iki denetçi — `verifier_light` ve
`verifier_full` profillerinin, birincil işçi ailesi dışlanarak çözülen modeli) ile aynı ailedeki
adaylar elenir, aday kalmazsa `cross_family` (LLM çağrısından **önce**; bütçe harcanmaz, deney
kaydı yazılmaz, `error` sayılmaz). Birincil kademesi **`skip`** ise gölge denetçisi yoktur
(aday da `skip` ile değerlendirilir, D6) ve çapraz aile adımı **uygulanmaz**; kategori `shadow_categories`'te; birincil diff ≤ `shadow_max_changed_lines`; birincil 1. deneme
**precheck'i geçti** (boş diff/blocked/scope ihlali olan görevde karşılaştırma anlamsız);
`today_count < shadow_max_per_day`; son olarak `int(sha256(f"{salt}:{run_id}:{task_id}")[:8], 16)
/ 2**32 < shadow_sample_rate`. `salt` daemon kurulumunda bir kez üretilip `~/.aios/lab_salt`'ta
saklanır (aynı görev her zaman aynı kararı alır, testte sabit verilir). Ret nedeni
`SampleDecision.reason` olarak döner (gözlemlenebilirlik); örneklenmeyen görev kaydedilmez. Aday
D1'deki tek tanımla seçilir. Varsayılan tek aileli kurulumda (`require_cross_family: false`)
çapraz aile adımı uygulanmaz; deneyler (Claude modelleri arasında) normal çalışır.
Uygulama: `should_sample` `run_id`'yi keyword olarak alır; denetçi çözülemezse `no_candidate`
döner (yeni `SampleReason` yok). Değerlendirme sırası: disabled → no_candidate → cross_family →
category → too_large → precheck_failed → daily_cap → rate.

### D6 — Değerlendirme ölçütleri ve deterministik karşılaştırma (K4 b)
- **"İlk denemede geçti" tanımı** (`contracts/lab.is_first_pass`; birincil 1. deneme ve aday için
  **aynı**): precheck geçti ∧ kapı geçti (baseline düşülmüş) ∧ (kademe `skip` ∨ denetçi
  `block_on_severities` kümesinde — varsayılan blocker/major — bulgu vermedi). Birincilde 1.
  deneme kademesi `skip` ise yalnız kapı. Kademe `skip` değilken denetçi sonucu yoksa (çağrı
  hatası) taraf "geçmedi" sayılır; gölgede bu durumda deney `status="error"` olur ve istatistiğe
  girmez. Staging sonucu bu tanıma girmez (gölge staging'e inmez; eşleştirme simetrik kalsın) —
  staging düşmesi `task_outcomes.staging_failed` ile ayrıca izlenir (D8 "kademe kaçırma").
- **Gölge çalıştırma hattı** (`core/shadow_runner.py`): ağaç aç (sabit taban) → işçi (aday
  `Profile(primary=aday)`, `require_edit`, `lane="shadow"`) → K0 precheck (`scope_guard` +
  `precheck`, birincil ile aynı `allowed_paths`/`protected_paths`) → K1 autofix → K2 kapı
  (`run_gates`, baseline birincil koşunun `base_commit`'inde; önbellek anahtarı `(base_sha,
  gates_hash)` — ADR-001 K2 baseline değişmezi aynen) → **K4 gölge denetimi** → kaydet → ağacı
  kaldır.
  İşçi hata sınıflandırması: `quota_limit`/`auth_error`/`unavailable`/`crash` → `error`
  (`worker_<tür>`), istatistiğe girmez; `timeout`/`schema_error` → `completed` +
  `candidate_precheck_passed=False`; kapı altyapı hatası → `error`/`gate_infra`.
  `status_reason` etiketleri: `preempted`/`primary_work`; `dropped`: `queue_full`, `pin_failed`,
  `no_shadow_slot`, `provider_unknown`, `disabled`, `daily_cap`; `skipped_quota`:
  `circuit_pressure`, `recent_quota`, `quota_today`; `error`: `verifier_circuit_open`,
  `worker_*`, `verifier_*`, `baseline`, `exception:<Tür>`. Kayıtta `verifier_provider`/
  `verifier_model` yalnız denetçi çağrıldıysa dolar (takma ad); gölge işçi telemetrisinde
  `profile_name="shadow_candidate"`. Kayıtta takma ad, telemetride somut model kimliği.
- **Gölge denetimi (K4 b):** yalnız adayın kapısı geçtiyse. **Kademe kaynağı**
  (`ShadowExperimentRecord.tier_source`):
  - `"primary"` — birincilin 1. deneme kademesi varsa (`ShadowJob.primary.verify_tier`) aday için
    **yeniden seçilmez**, aynen kullanılır; denetçi birincilin 1. denemesini denetleyen **aynı
    profil ve model** (`ShadowJob.primary.verifier`, `verifier_profile`; kuyruğa girişte
    `ShadowJob.tier_verifiers[kademe]` olarak dondurulur, sözleşme eşitliği denetler).
  - `"candidate"` — birincil 1. deneme kapıda düştüyse kademe hiç seçilmemiştir
    (`verify_tier=None`). Bu durumda kademe `choose_verification(contract, diff,
    ShadowJob.verification, ShadowJob.critical_paths)` ile **adayın diff'inden** seçilir ve denetçi
    `ShadowJob.tier_verifiers[kademe]`'dir — kuyruğa girişte koşunun politika anlık görüntüsünde
    o kademenin profilinden (`verifier_light` / `verifier_full`; çapraz aile açıksa birincil işçi
    ailesi dışlanarak — birincilin bu kademede kullanacağı aynı eşleme) çözülüp **dondurulmuştur**
    (D3.1); çalışma anındaki politika kullanılmaz. Böylece "birincil kapıda düştü, aday geçti" çiftleri
    (McNemar `b`) yapısal olarak sıfırlanmaz; birincil zaten "geçmedi"dir, adayın ölçütü birincilin
    alacağı ölçütle aynıdır.
  Her iki durumda `skip` → denetçi çağrılmaz (deney 1 çağrı). Yedek zinciri kullanılmaz; denetçi
  sağlayıcısının devresi iş başlamadan açıksa `skipped_quota` (0 çağrı), işçi çağrısından sonra
  açıksa `error` (D3.5). Çağrı `lane="shadow"`,
  `experiment_id` ile, `delta_mode=False` (ilk deneme), aynı `max_findings`/`diff_char_budget` ve
  gölge ağacının sabit tabana göre tam diff'iyle çağrılır. Denetçi **salt okur**: çalışma dizini
  gölge ağacıdır, hiçbir staging/commit/dal/olay yan etkisi yoktur (D2); bulgu metni
  saklanmaz, yalnız `blocking_findings`/`minor_findings` sayıları (D8 gizlilik). Denetçi çağrısı
  da `role="verifier"`, `lane="shadow"` telemetri satırı üretir (`subject_family` = aday ailesi).
- **ADR-001 K3–K6 dışı:** gölge kanalı kontrol döngüsünün K3 (sıkıştırma), yeniden deneme /
  `FixPacket` / `delta_mode` (K5–K6) ve K4 kademe seçimi kurallarının **dışındadır**: tek deneme,
  sıkıştırma yok, kademe yukarıdaki kaynak kuralıyla belirlenir (yeniden denemede "kademe düşmez"
  kuralı uygulanacak bir yeniden deneme yoktur). Adayın kendi diff'i için `choose_verification`
  sonucu yalnız kayıt amaçlı `candidate_tier_would_be` alanına yazılır (kapı geçtiyse); bu,
  değerlendirme kademesinden (`verify_tier`) farklıysa deney **kademe uyuşmazlığı**
  (`ShadowExperimentRecord.tier_mismatch`) taşır ve istatistikte işaretlenir (D8, A adımı).
- **Ölçütler** (`ShadowExperimentRecord`, D7): her iki taraf için `first_pass` (yukarıdaki tanım),
  `gate_passed`, `blocking_findings`, `tokens_in/out` (bilinmiyorsa `None`, uydurulmaz; aday için
  işçi + denetçi toplamı, biri bilinmiyorsa `None`), `prompt_chars`, `duration_ms`,
  `lines_changed`; aday için `precheck_passed`, `minor_findings`, `failure_tag`; deney için
  `verify_tier`, denetçi sağlayıcı/model, `llm_calls` (0–2). Birincil için ek olarak görevin nihai
  sonucu ve toplam deneme sayısı (aday tek denemeli olduğundan yalnız bilgi amaçlı).
- **Kazanan (saf `lab/shadow_policy.compare`)** yalnız **kaliteye** göre: `first_pass`
  karşılaştırması (aday > birincil → `candidate`, < → `primary`, eşit → `tie`). Token ve süre
  kazanan belirlemez (gürültülü; aynı görevde tek ölçüm), yalnız oran olarak raporlanır
  (`token_ratio = aday/birincil`, ikisi de biliniyorsa). Böylece karşılaştırma aynı girdiyle her
  zaman aynı sonucu verir.
- **Parity** (plan metriği): `candidate_first_pass >= primary_first_pass` olan deneylerin oranı;
  "ikisi de başarısız" ayrıca sayılır (parity'yi şişirmesin diye raporda ayrı sütun).
- **Kör hakem** (plandaki 3. aile `A/B` puanlaması): **yok** (K4 b; c seçilmedi). Varsayılan
  yapılandırma tek ailelidir (`require_cross_family: false`), 3. aile hakem çoğu kurulumda
  bulunamaz ve hakem gerekçesi kod içeriği taşır (gizlilik, D8). Sözleşme alanı
  (`blind_winner="not_judged"`) ileriye uyum için korunur; sözleşme başka değeri reddeder.

### D7 — İstatistikler: telemetri zenginleştirme ve lab.db göç 3
**`ExecutionTelemetry` yeni alanları** (hepsi geriye uyumlu varsayılanlı):
`policy_revision: str | None = None` (AgentRunner `policy.policy_revision`'dan doldurur),
`lane: Literal["primary", "shadow"] = "primary"`, `experiment_id: str | None = None`,
`blocking_findings: int | None = None`, `minor_findings: int | None = None` (yalnız denetçi
satırı), `subject_family: str | None = None` (denetçi satırında denetlenen işçinin ailesi).
Sıkıştırıcı LLM çağrısı da `role="compressor"` satırı üretir (eksik 5).

**lab.db göç 3** (tek adım, yalnız sona ekleme; `user_version` 2 → 3; B0'da uygulandı, tam metin
`lab/store.py`):
```sql
ALTER TABLE telemetry ADD COLUMN policy_revision TEXT;          -- eski satırlar NULL
ALTER TABLE telemetry ADD COLUMN lane TEXT NOT NULL DEFAULT 'primary'
    CHECK (lane IN ('primary','shadow'));
ALTER TABLE telemetry ADD COLUMN experiment_id TEXT;
ALTER TABLE telemetry ADD COLUMN blocking_findings INTEGER;
ALTER TABLE telemetry ADD COLUMN minor_findings INTEGER;
ALTER TABLE telemetry ADD COLUMN subject_family TEXT;
CREATE INDEX ix_telemetry_lane_time ON telemetry(lane, started_at);
CREATE TABLE task_outcomes (            -- görev terminal olunca bir satır (upsert)
    run_id TEXT NOT NULL, task_id TEXT NOT NULL,
    project_name TEXT NOT NULL, project_lang TEXT NOT NULL,
    task_category TEXT NOT NULL, assigned_profile TEXT NOT NULL,
    policy_revision TEXT, final_state TEXT NOT NULL,   -- yalnız terminal: APPROVED|ESCALATED|SKIPPED
    attempts INTEGER NOT NULL, escalation_reason TEXT,
    first_verify_tier TEXT, staging_failed INTEGER NOT NULL DEFAULT 0,  -- eksik 4
    first_pass INTEGER,                 -- 1. deneme is_first_pass (D6); C adımı doldurur
    finished_at TEXT NOT NULL, PRIMARY KEY (run_id, task_id));
CREATE TABLE shadow_experiments (       -- ShadowExperimentRecord alanlarıyla birebir (D6)
    experiment_id TEXT PRIMARY KEY, run_id, task_id, project_name, project_lang, task_category,
    policy_revision, variant, status CHECK (completed|preempted|skipped_quota|error|dropped),
    status_reason, verify_tier CHECK (skip|light|full),
    tier_source CHECK (primary|candidate), candidate_tier_would_be CHECK (skip|light|full),
    verifier_provider, verifier_model,
    primary_{provider, model, family, first_pass, gate_passed, blocking_findings, tokens_in,
             tokens_out, prompt_chars, duration_ms, lines_changed, final_state, attempts},
    candidate_{provider, model, family, first_pass, precheck_passed, gate_passed,
               blocking_findings, minor_findings, failure_tag, tokens_in, tokens_out,
               prompt_chars, duration_ms, lines_changed},
    llm_calls INTEGER NOT NULL CHECK (llm_calls BETWEEN 0 AND 2),
    winner TEXT NOT NULL CHECK (candidate|primary|tie|none),
    blind_winner TEXT NOT NULL DEFAULT 'not_judged' CHECK (= 'not_judged'),
    created_at TEXT NOT NULL,   -- deneyin BAŞLAMA anı (kuyruğa girme değil); dropped: düşürülme
    finished_at TEXT);
CREATE TABLE circuit_events (           -- eksik 6; havuz olay aboneliğinden, salt ekleme
    id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL,
    from_state TEXT NOT NULL, to_state TEXT NOT NULL, reason TEXT NOT NULL,
    quota_scope TEXT, cooldown_until TEXT, at TEXT NOT NULL);
CREATE TABLE advisor_reports (
    report_id TEXT PRIMARY KEY, generated_at TEXT NOT NULL,
    based_on_policy_revision TEXT NOT NULL, snapshot_hash TEXT NOT NULL,
    report_json TEXT NOT NULL);
```
Ek indeksler: `ix_task_outcomes_time(finished_at)`, `ix_shadow_time(created_at)`,
`ix_circuit_events_at(at)`. `shadow_experiments.created_at` deneyin **başlama** anıdır
(ShadowRunner işi kuyruktan aldığı an); günlük tavan (`shadow_usage`, UTC günü) bu ana göre
sayar. Hiç başlamayan `dropped` deneyde düşürülme anıdır; D3.1 yer tutucusu ve bitiş kaydı aynı
`created_at`'i taşır. Okumada sözleşme doğrulayıcısını geçmeyen bozuk satır listeyi düşürmez:
satır atlanır ve günlüğe yazılır (`provider_health` ile aynı desen) — telemetri okumaları
(`fetch`, `query_executions`, `fetch_stats_input`) dahil (bozuk satır 500 üretmez). Atlanan sayı
gizlenmez: `StatsInput.skipped_rows` / `LabStatsSnapshot.skipped_rows` (tüm tablolar) ve
`query_shadow_experiments` → `ShadowPage(items, total, skipped)` (`total` süzgece uyan satır,
bozuklar dahil; `limit=None` iken `len(items) + skipped == total`), REST'te
`ShadowExperimentPage.skipped_rows`. CHECK kısıtları ↔ sözleşme `Literal`'leri birim testinde
`get_args` ile göç DDL'iyle karşılaştırılır (sapma yakalanır). `task_outcomes.final_state` yalnız terminal durumdur (APPROVED/ESCALATED/SKIPPED). Depo okumaları açık sütun listesi kullanır (`SELECT *` yok; listeler
sözleşme alanlarından türetilir, tablo ↔ sözleşme sapması birim testinde yakalanır).
`policy_revision` planın istediği gibi `NOT NULL` olamaz (SQLite `ADD COLUMN NOT NULL` varsayılan
ister, eski satırların revizyonu bilinmez): `NULL` → istatistikte `"bilinmiyor"` dilimi;
`fetch_stats_input(policy_revision=POLICY_REVISION_UNKNOWN)` (`"__unknown__"` işareti,
`contracts/config`) yalnız bu dilimi seçer; işaret ayrılmıştır — `RoutingPolicy.policy_revision`
ve `PolicyRevision.revision`/`parent_revision` doğrulayıcıları onu reddeder.
`circuit_events` `ProviderPool(on_event=…)` küresel aboneliğinden (`pool.circuit_*`,
`quota.circuit_opened`) beslenir; yazma hatası havuzu etkilemez (yutulur, günlük). Saklama:
`telemetry`/`task_outcomes`/`shadow_experiments` süresiz (kişisel, küçük), `circuit_events` 180
gün (açılışta budanır).

**Neden lab.db:** tümü analitiktir; lab.db silinirse yalnız geçmiş istatistik kaybolur. Politika
geçmişi (D10) ise operasyoneldir → runs.db (ADR-006 K2 ile aynı gerekçe).

### D8 — İstatistik hesaplama: SQL yalnız süzer, saf modül hesaplar
- **Ayrım:** `LabStore` (I/O) pencere/proje/kanal süzgeciyle **ham satırları** okur
  (`fetch_stats_input(project, since, until, policy_revision) -> StatsInput`); tüm metrikler saf
  `lab/stats.compute(inp: StatsInput, params: StatsParams) -> LabStatsSnapshot`'ta hesaplanır.
  SQL görünümü (VIEW) kullanılmaz: metrik tanımı tek yerde (Python) olur, birim testi SQLite'sız
  yapılır, Wilson aralığı/medyan gibi hesaplar SQL'de taşınabilir değildir.
- **Saflık:** `lab/stats.py` I/O, saat, rastgelelik, `datetime` importu yok (pencere sınırlarını
  depo uygular, saf modül yalnız `window_days: int` etiketini taşır); yalnız `contracts/` +
  `math` + `statistics` + `hashlib` (snapshot özeti). Aynı girdi → bayt bayt aynı snapshot.
- **Kırılım:** plan `(project_lang, task_category, role, provider, model_name)`; buna
  `profile_name` eklenir (ADR-006 D10 ile planlayıcı ↔ mimar ayrımı artık lab.db'de). UI
  kırılımı daraltabilir (ör. yalnız `(role, provider, model)`).
- **Metrikler** (plan 6 + kullanıcı istekleri):
  | Metrik | Tanım (kaynak) |
  | --- | --- |
  | FPY | `task_outcomes`: 1. denemede kapı geçti ∧ onaylandı ∧ `staging_failed=0` / görev |
  | Başarı oranı | `task_outcomes.final_state = APPROVED` / terminal görev |
  | Retry Amplification | APPROVED görevlerde ort. `attempts` |
  | Scope Discipline | `1 − scope_violation / işçi çağrısı` (`telemetry`) |
  | Schema Reliability | `schema_valid` oranı (rol başına) |
  | Cross-Family Catch Rate | `(işçi ailesi → denetçi ailesi)` çiftinde `blocking_findings > 0` olan denetim / denetim |
  | Shadow Parity | D6 |
  | Ort./medyan token, `prompt_chars` | `telemetry` (bilinmeyen token `None` → ayrı "bilinmiyor" sayacı; tahmin uydurulmaz) |
  | Ort./medyan/p90 süre | `telemetry.duration_ms` |
  | Eskalasyon nedenleri | `task_outcomes.escalation_reason` dağılımı (yalnız en az bir deneme yapılmış görevler; ön-deneme altyapı eskalasyonları dahil değil) |
  | Kademe kaçırma | `first_verify_tier ∈ {skip, light}` ∧ `staging_failed=1` oranı (ADR-001 "Sonuçlar") |
  | Devre olayları | `circuit_events`: sağlayıcı başına açılma sayısı, tür, kapanmış açık aralıkların toplam süresi; hâlâ açıksa `open_since` |
- **Danışman toplamları (tek metrik tanımı; düzeltme turu):** D9 kurallarının ihtiyaç duyduğu
  bütün toplamlar snapshot'ta hesaplanır, danışman ham satır okumaz:
  `tier_miss_by_category` (kategori × `skip`/`light` kaçırma; payda yukarıdaki gibi staging'e
  ulaşan görev), `full_verify` (kategori başına `role="verifier"`, `verify_tier="full"`,
  `blocking_findings` bilinen satırlar `(UTC started_at, event_id)` sırasıyla: toplam, son
  `StatsParams.recent_full_window` (=20) denetimde blocking toplamı, en yeniden geriye sıfır
  serisi `zero_streak`), `provider_calls` ((profil, sağlayıcı) başına çağrı + `none` dışı
  `failure_tag` sayıları), `escalation_by_category` (kategori × neden; payda denenmiş görev —
  `escalation_reasons` da yalnız `attempts > 0` görevleri sayar), `architect_timeout`
  (`architect_wide_context` çağrılarında `timeout` oranı). Liderlik satırı `tier_mismatch`
  (uyuşmazlıklı deney sayısı) ve `token_ratio_n` (medyan token oranının dayandığı deney sayısı)
  taşır. Boş `provider`/`model_name` satırları (sıkıştırıcı istisnası, havuzda "uygun aday
  yok") `"bilinmiyor"` dilimine konur. Naive `started_at` UTC kabul edilir (sıralama UTC
  ISO metniyle; yerel saat okunmaz). Wilson `z` tek kaynaktan: `StatsParams.z`.
- **Duvar saati yok (belirlenimcilik):** snapshot yalnız `StatsInput` + `StatsParams`'a bağlıdır.
  Açık kalan devre aralığı `open_seconds`'a **katılmaz**; `CircuitSummary.open_since` (son
  kapanmamış açılışın `at`'i) verilir, canlı süreyi gösterimde istemci hesaplar. Böylece
  `snapshot_hash` (ve dolayısıyla `report_id`) aynı veri için analiz anından bağımsızdır
  (alternatif `as_of` alanı reddedildi: her analizde yeni hash → idempotent rapor bozulurdu).
- **Zaman pencereleri:** `days ∈ {7, 30, 90}` (varsayılan 30) ya da `policy_revision=<r>`
  (revizyon öncesi/sonrası karşılaştırması). `since` mevcut uçlarda olduğu gibi kabul edilir.
- **İstatistiksel anlamlılık (K8 b):** her oran `Rate{k, n, value, ci_low, ci_high}` taşır
  (Wilson skor aralığı, %95, z=1.96). `n < min_samples_display` (10) → dilim
  `insufficient_data=True` (UI soluk + uyarı, değer yine görünür). Danışman (D9) yalnız
  `n ≥ min_samples_advise` (20) dilimlerde mutasyon üretebilir — **kod düzeyinde** (kural motoru
  girişte süzer; birim testi). Gölge eşleştirmesinde iki oran farkı yerine **eşleştirilmiş kesin
  işaret testi** (McNemar kesin, binom dağılımı `math.comb` ile) kullanılır; p değeri raporda.
  Eşleştirme D6'daki "ilk denemede geçti" tanımıyla yapılır (birincil 1. deneme ↔ aday, ikisi de
  kapı ∧ aynı denetçide blocker/major yok; `skip` kademesinde yalnız kapı): `b` = yalnız aday
  geçti, `c` = yalnız birincil geçti, p = `min(1, 2·P(X ≤ min(b,c)))`, `X ~ Bin(b+c, 0.5)`.
  Birincil kapıda düştüğünde aday kademesi adayın diff'inden seçildiği için (D6
  `tier_source="candidate"`) `b` yapısal olarak sıfırlanmaz. **Kademe uyuşmazlığı**
  (`tier_mismatch`: adayın kendi kademesi ≠ değerlendirme kademesi) olan deneyler liderlik
  tablosunda ayrıca sayılır/işaretlenir (A adımı); eşleştirmeden çıkarılmaz.
- **Gizlilik:** lab.db'ye istem/yanıt/diff **içeriği yazılmaz** (bugünkü kural sürer: yalnız
  uzunluk, sayı, etiket). `error_detail`, bulgu metni, hakem gerekçesi saklanmaz. Danışman
  raporu yalnız toplam istatistik ve yapılandırma yolu içerir; dosya adı yalnız `task_id` ve
  sayılar düzeyinde. Lab REST yanıtları da aynı veriyi döner (yerel, token korumalı).

### D9 — Lab Danışmanı: kural tabanlı öneri motoru (K3 a)
- **Motor:** saf `lab/advisor.advise(snapshot: LabStatsSnapshot, policy: RoutingPolicy, params)
  -> AdvisorReport` — 0 token, deterministik; aynı snapshot + politika + `AdvisorParams` → aynı
  rapor (`report_id` = `sha256(snapshot_hash + policy_revision + sha256(AdvisorParams JSON))`'ın
  ilk 16 hanesi). Tek girdi snapshot'tır (ham `StatsInput` parametresi yok); R2–R4'ün
  toplamları D8'de tanımlıdır. LLM yok; `executive_summary` şablonlu Türkçe cümlelerden üretilir.
- **Kurallar** (her biri `rule_id`, eşikler `AdvisorParams`'ta sabit, birim testli):
  - **R1 model/profil değiştir:** bir kategoride gölge deneylerinde (D6 tanımı, işçi + denetçi)
    aday `n ≥ 20`, McNemar
    p < 0.10 ve aday FPY ≥ birincil FPY + 0.15 → `routing_rules.by_category.<cat>` için adayı
    birincil yapan profil önerisi. Aday zaten bir profilin birincilise o profile yönlendirme;
    değilse **yeni profil ekleme** (`profiles.lab_<cat>_<model>`, yedek zinciri mevcut profilden
    kopyalanır) + yönlendirme — iki değişiklik tek atomik `PolicyMutation` grubudur. Kategori
    başına tek öneri: uygun adaylardan R1, R1b'den önce; sonra en düşük p, eşitlikte en yüksek
    FPY farkı, sonra sağlayıcı/model adı.
  - **R1b eşit kalite, daha ucuz:** parity ≥ %90 (n ≥ 20) ve medyan `token_ratio ≤ 0.7` (iki
    taraf da token bildiriyorsa; medyan `token_ratio_n ≥ 20` deneye dayanmalı) → aynı mutasyon,
    `expected_impact` "kota tasarrufu".
  - **R2 denetim eşikleri:** bir kategoride `full` denetimlerin `blocking_findings` toplamı son 20
    denetimde 0 ve kategori `light_categories`'te değilse → ekleme önerisi; `skip`/`light`
    kademesinde kaçırma oranı (D8) > %10 (n ≥ 20) → ilgili `*_max_changed_lines` eşiğini yarıya
    indirme ya da kategoriyi listeden çıkarma önerisi. Kaçırma 0 ve n ≥ 40 ise eşiği en çok ×1.5
    (tavan: `skip` 120, `light` 400) artırma önerisi; yeni değer güncelden büyük değilse (eşik
    tavanda/üstünde) öneri yok. "Son 20" snapshot'ın `full_verify.zero_streak`'inden okunur.
  - **R3 yedek sırası:** bir profilin birincil sağlayıcısında `quota_limit`/`timeout` oranı
    > %30 (n ≥ 20) ve yedekte < %10 → `primary`/`fallback[0]` yer değiştirme önerisi.
  - **R4 uyarılar (mutasyon yok):** schema reliability < %80; tekrarlayan aynı eskalasyon
    nedeni (ör. `scope`) bir kategoride > %30; mimar (`architect_wide_context`) çağrılarında
    `timeout` > %20 (ADR-006 D10 "izlenecek" notu); `tokens` bilinmeyen çağrı oranı > %50
    (ölçümün güvenilmezliği). Eskalasyon payının paydası denenmiş görevdir.
  - **Yetersiz veri sayacı:** `insufficient_data_slices` = `0 < calls < min` telemetri dilimleri
    + `n < min` gölge satırları (`calls = 0` görev düzeyi dilimler sayılmaz).
  - **ContextSuggestion:** bu fazda yalnız deterministik: aynı `allowed_paths` deseninde iki
    farklı aile art arda başarısızsa "`.aios/context.md`'ye bu modül için açıklama ekleyin" +
    yol listesi. Markdown **üretilmez**, dosyaya **yazılmaz** (insan yazar).
- **Yasak alanlar (izin listesi dışı):** Danışman yalnız şu yolları değiştirebilir:
  `routing_rules.by_category.*`, `profiles.<ad>.{primary,fallback}` (var olan sağlayıcı/takma
  ad), yeni `profiles.lab_*`, `verification.{skip_max_changed_lines, light_max_changed_lines,
  skip_categories, light_categories, max_findings, diff_char_budget}`. **Asla:**
  `verification.max_attempts` (ADR-001 / Invariant 3 sert tavanı — yalnız R4 uyarısı),
  `require_cross_family`, `block_on_severities`, `lab_experiments.*` (danışman kendi deneyini
  açamaz), `config.yaml` (makine katmanı, ARCHITECTURE §9.A). İzin listesi `lab/policy_patch.py`'de
  sabit; dışındaki mutasyon `PolicyPatchError`.
- **Açıklanabilirlik:** her `PolicyMutation` şunları taşır: `rule_id`, `yaml_path`,
  `old_value`/`new_value` (YAML metni), `supporting_metric` (ör. "sonnet→opus gölge: aday FPY
  14/18 (%78, %95 GA 55–91) vs 7/18; McNemar p=0.02"), `window`, `based_on_policy_revision`,
  `expected_impact`, `risk` (ör. "denetim seyrekleşir") ve `rollback_hint`.

Uygulama notu (D9 öneri kaydı): öneri görev başına bir kez, ilk APPROVED ya da ESCALATED
anında verilir; `primary_final_state` o anki durumdur (sonradan değişirse güncellenmez, bilgi
alanıdır).

### D10 — Politika yöneticisi: insan onaylı, yedekli, atomik yazma (K5 a, K6 a, K7 a)
Uygulanan B0 şeması (runs.db **göç 4**, `user_version` 3 → 4): `policy_revisions(revision TEXT PK,
parent_revision TEXT, applied_at TEXT NOT NULL, source TEXT NOT NULL CHECK (...), report_id TEXT,
diff_json TEXT NOT NULL, file_sha256 TEXT NOT NULL, backup_path TEXT, summary TEXT NOT NULL
DEFAULT '')` + `ix_policy_revisions_applied(applied_at)`. Satırlar silinmez/değiştirilmez
(aynı revizyon ikinci kez → `IntegrityError`). `report_id` yalnız ve her zaman
`source='advisor'`'da (sözleşme doğrulayıcısı). Yeni numara: `max_lab_revision_number() + 1`.
1. **Yalnız açık onay, tek tek (K5 a):** `POST /api/lab/policy/apply` gövdesi `{report_id,
   mutation_ids[], group_id?, base_revision, base_sha256}`. Bir istek tam olarak **bir**
   mutasyon (`group_id` yok → `len(mutation_ids) == 1`) ya da **bir** atomik grup (`group_id`
   verilir) uygular; yinelenen kimlik yok. Sözleşme (`PolicyApplyRequest`) yalnız bu biçimi
   denetler; kimliklerin rapordaki o grubun üyeleriyle **birebir** eşleştiğini (eksik/fazla/başka
   grup → 422) `lab/policy_manager` (V) raporu yükleyerek denetler. Toplu "hepsini uygula" yok.
   Otomatik uygulama yok; danışman çıktısı hiçbir yolla diske
   kendiliğinden gitmez (plan değişmez kuralı).
2. **İyimser kilit:** sunucu diskteki `routing_policy.yaml`'ın `sha256`'sı ve `policy_revision`'ı
   istekle eşleşmiyorsa 409 `conflict` (dosya elle düzenlenmiş ya da başka uygulama yapılmış);
   her mutasyonun `old_value`'su güncel değerle eşleşmeli.
3. **Bellekte uygula + doğrula:** saf `lab/policy_patch.apply(doc, mutations) -> doc` (izin listesi,
   D9) → `RoutingPolicy.model_validate` → `validate_cross(app_cfg, policy)` (gölge/işçi zinciri
   düzenleyebilen sağlayıcı kuralı dahil). Hata → 422 `config_invalid`, diske dokunulmaz.
4. **Yedek:** mevcut dosya `~/.aios/policy_history/routing_policy.<eski_revizyon>.<sha8>.yaml`
   olarak kopyalanır; izinler doğrudan `os.chmod` ile dosya `0600`, dizin `0700`
   (`osutil/fsperm`'de genel bir yardımcı yok).
5. **Yazma:** yeni `policy_revision` = `lab-v<n>` (n = runs.db'deki en büyük + 1); geçici dosyaya
   yaz → `fsync` → `os.replace` (atomik) → dizin `fsync`. Yorumlar ve anahtar sırası
   `ruamel.yaml` gidiş-dönüş ile korunur (K7 a; yeni bağımlılık `ruamel.yaml`, yalnız
   `lab/policy_manager.py` kullanır, okuma yolu PyYAML `safe_load` olarak kalır). Politika
   dosyası bir symlink ise yazma `Path.resolve()` ile **gerçek** yola yapılır (symlink korunur;
   F2 düzeltme turu). Yedek dizini (`history_dir`) bir symlink ise istek 422 ile **reddedilir**
   (dizin oluşturulmaz, yedek ya da politika dosyası yazılmaz — diske dokunulmaz).
   **Kapsam denetimi (anchor/alias/merge-key):** yazmadan önce eski dosya ile üretilen metin
   PyYAML `safe_load` ile okunur ve yaprak düzeyinde karşılaştırılır; `policy_revision` dışındaki
   değişen yaprak yolları onaylanan yollar (ve alt yolları) kümesinin alt kümesi değilse —
   örneğin bir anchor/alias ya da `<<` merge-key paylaşımı mutasyonu başka profillere de
   taşıyorsa — 422 döner ve diske dokunulmaz. Yaprak karşılaştırması tür-duyarlıdır (`1` ile
   `1.0`, `true` ile `1` farklı); geri almanın izinli yollarını üreten `policy_patch.diff_docs`
   da aynı kuralı (`policy_patch.same_value`) kullanır, böylece yalnız tür farkı içeren bir
   geri alma yanlışlıkla 422 almaz.
6. **Kayıt:** runs.db **göç 4** `policy_revisions(revision PK, parent_revision, applied_at,
   source TEXT CHECK (source IN ('advisor','rollback','manual_toggle')), report_id, diff_json,
   file_sha256, backup_path, summary)`.
7. **Etkinleşme (K6 a):** `OrchestratorHub.set_policy(new)` politikayı değiştirir; **yeni**
   koşular yeni politikayı alır, süren koşular başladıkları politika anlık görüntüsüyle biter
   (Orchestrator koşu başına `policy` referansını `_Run`'a kopyalar). Telemetrideki
   `policy_revision` hangi politikanın kullanıldığını gösterir.
8. **Geri alma:** `POST /api/lab/policy/rollback/{revision}` seçilen revizyonun yedeğini aynı
   3–7 adımlarından geçirerek **yeni** bir revizyon olarak yazar (`source="rollback"`, ileri
   yönlü geçmiş; geçmiş silinmez). Yedek dosyası yoksa 404.
   İstek gövdesinde `base_revision` + `base_sha256` zorunludur (2. adımdaki iyimser kilit).
9. **Gölgeyi açma/kapama:** UI'daki "Gölge deneyleri" anahtarı da aynı yoldan
   (`source="manual_toggle"`, yalnız `lab_experiments.*` alanları; kullanıcının kendi eylemi
   olduğu için danışman yasağı burada geçerli değildir) yazar.
10. **Bilinen sınır — dosya ile kayıt arası çökme:** 5. adım (dosya `os.replace`) ile 6. adım
   (runs.db satırı) arasında daemon çökerse yeni dosya diskte kalır ama o revizyonun
   `policy_revisions` satırı olmaz; yedek dosyası diskte kalır. Bu revizyona geri alma isteği
   404 döner (satır yok); bir sonraki uygulama dosyanın `policy_revision`'ını ve sha256'sını
   yeniden okuyarak devam eder. İki fazlı kayıt bu fazda eklenmez.

### D11 — REST, UI ve olaylar
**Yeni uçlar** (`api/routes_lab.py`, hepsi token korumalı, hata `ApiError`):
- `GET /api/lab/stats?project=&days=30&revision=&group_by=` → `LabStatsSnapshot`.
- `GET /api/lab/shadow?project=&days=&limit=&offset=` → `ShadowExperimentPage` (deney listesi,
  `total`, atlanan bozuk satır `skipped_rows` + aday başına özet: liderlik tablosu: n, parity,
  aday/birincil FPY + GA, medyan token oranı, p).
- `GET /api/lab/shadow/status` → `ShadowStatusResponse{enabled, today_count, max_per_day,
  today_llm_calls, today_tokens_in, today_tokens_out, today_tokens_unknown, queue_len, running,
  last_skip_reason}` (bugün = UTC günü; `LabStore.shadow_usage`). Buradaki `today_count` yalnız
  bugün **başlamış** ve tavana sayılan deneylerdir (`shadow_usage(bugün).experiments`); D5'teki
  örnekleme `today_count`'undan (buna ek olarak kuyrukta bekleyen işler) farklıdır.
- `POST /api/lab/advisor/analyze` → `AdvisorReport` (0 token; sonuç `advisor_reports`'a yazılır,
  aynı `report_id` idempotent: aynı snapshot + politika revizyonu + `AdvisorParams` → aynı rapor;
  snapshot duvar saatine bağlı olmadığı için tekrar analiz aynı kimliği üretir).
- `GET /api/lab/advisor/reports/{report_id}`.
- `GET /api/lab/policy` → `{revision, sha256, text}` (mevcut dosya, salt okunur) ve
  `GET /api/lab/policy/revisions`.
- `POST /api/lab/policy/apply` (D10.1: tek mutasyon ya da tek grup),
  `POST /api/lab/policy/rollback/{revision}` (gövde `{base_revision, base_sha256}` zorunlu),
  `POST /api/lab/shadow/toggle` (`{enabled, sample_rate?, max_per_day?, base_revision,
  base_sha256}`).
- Mevcut `/models` ve `/executions`'a `lane` süzgeci (varsayılan `primary`) eklenir.
- **Disk ↔ canlı ayrımı:** `/stats`, `/shadow` ve `/advisor/analyze` politikayı DİSKTEN okur
  (eşikler, danışman girdisi); `/shadow/status` ve yeni koşular CANLI (bellekteki `hub.policy`)
  politikayı kullanır. Politika dosyasının elle düzenlenmesi bir sonraki `apply`/`rollback`/
  `toggle` ya da daemon yeniden başlatmasına kadar canlıya geçmez. `GET /policy` yanıtındaki
  `live_revision` canlı revizyonu gösterir; `revision`'dan farklıysa ayrışma vardır. Canlıya
  geçirme olay döngüsünde yapılır (`call_soon_threadsafe`); başarısızsa ERROR günlüğü düşer ve
  `live_revision` eski kalır.
- **Hata gövdelerinde yol maskeleme:** `ConfigError`/`PolicyManagerError` iletilerindeki mutlak
  yollar yanıtta `…/dosya.yaml` olur; tam ayrıntı günlüğe (WARNING) yazılır.
- Devre olayı yazımı (`circuit_events`) olay döngüsünü bloklamaz: tek arka plan iş parçacığı
  kuyruğu boşaltır, kapanışta kuyruk tamamen yazılır.

**Lab ekranı** (`ui/src/screens/Lab.tsx` sekmelere bölünür; bileşenler `ui/src/components/lab/`):
1. **İstatistik:** pencere seçici (7/30/90 gün, revizyon), kırılım tablosu (oranlar + GA
   çubuğu, `insufficient_data` soluk + "az veri" rozeti), kategori × model FPY ısı haritası,
   eskalasyon nedeni dağılımı, devre olayları özeti. Mevcut tablolar korunur.
2. **Gölge deneyler:** açık/kapalı anahtarı + bugünkü kullanım sayacı, liderlik tablosu, deney
   listesi (durum: tamamlandı / önalındı / kota nedeniyle atlandı / hata).
3. **Danışman:** "Analiz et" düğmesi, özet, her mutasyon için kart (kural, gerekçe metrikleri,
   YAML diff, risk), seçip "Uygula" (onay iletişim kutusu), revizyon geçmişi + "Bu revizyona geri
   dön", öncesi/sonrası karşılaştırma bağlantısı (istatistik sekmesi `revision` süzgeciyle).

**OSEvent:** yeni tür **yok** (ADR-006 K8 ile aynı gerekçe: Lab olayları koşuya bağlı değildir,
küresel durum REST'tedir; UI Lab sekmesi açıkken 30 s yoklar). Gölge bilgilendirmesi
`task.progress` (D2.6).
**Havuz olay yükü** (`task.progress` köprüsü ve `ProviderPool.subscribe` aboneleri; serbest
sözlük, OSEvent türü değildir): bir `invoke` sırasında yayınlanan her olay `lane: "primary" |
"shadow"` taşır; çağrı dışı olaylarda (`reset`, durum sorgusundaki tembel `tick`, `flush` hatası)
`lane` alanı yoktur. Yeni yük türü `pool.shadow_no_fallback` (D3.4: gölge yedeğe düşmez).
Devre olayları (`pool.circuit_*`, `quota.circuit_opened`) `from_state` (önceki durum) ve
`updated_at` (geçiş anı, ISO-8601) taşır; `CircuitEventRecorder` bunları tahmin etmeden kaydeder.
Dolayısıyla `events.gen.ts` değişmez; `schema.gen.ts` yeni uçlar ve
`ExecutionTelemetry` alanları için `npm run gen:types` ile yenilenir (`gen:types:check` kapısı).

### D12 — Saf modüller ve import yönü
- **CLAUDE.md saflık listesine eklenecekler:** `lab/stats.py`, `lab/advisor.py`,
  `lab/policy_patch.py`, `lab/shadow_policy.py` — I/O yok, LLM yok, saat/rastgelelik yok,
  asyncio yok; yalnız `contracts/` (+ birbirleri ve stdlib `__future__`, `math`,
  `statistics`, `hashlib`, `json`, `typing`, `collections`, `dataclasses`, `itertools`,
  `functools`, `re`, `enum`, `bisect`, `fractions` — `test_import_rules.LAB_PURE_STDLIB` ile
  birebir). `test_import_rules.LAB_PURE_MODULES`'ta listelenir; `lab/` **kapalı dünyadır**: her
  modül ya `LAB_PURE_MODULES`'ta ya da `LAB_IO_MODULES`'ta (`__init__`, `store`, `run_store`,
  `policy_manager`) olmalı, bilinmeyen dosya testi kırar; bu dört modül için `aios_daemon.lab`
  yasağı "yalnız saf lab kardeşleri" istisnasıyla daraltılır (`lab.store`, `lab.run_store`,
  `lab.policy_manager` yasak). Saf kardeş her import biçimiyle alınabilir (`from
  aios_daemon.lab.stats import …`, `from aios_daemon.lab import stats`, `from . import stats`);
  çıplak `import aios_daemon.lab` ya da I/O kardeşi içeren `from . import …` reddedilir (biçim
  testi `test_lab_pure_sibling_import_forms`). `datetime` yasağı korunur (D8: pencereyi depo uygular; `now`/gün
  anahtarı parametre olarak `str`/`int` gelir).
- **Katmanlar:** `contracts/lab.py` (şemalar) ◄ `lab/*` (saf + depolar + `policy_manager`) ◄
  `core/shadow_runner.py` (havuz, worktree, kapı, `lab/shadow_policy`, `LabStore` — I/O katmanı)
  ◄ `api/`. Plandaki `lab/shadow.py` yerine çalıştırıcı **`core/`'dadır**: `core/gate_runner`,
  `core/agents` ve `core/control_loop`'u kullanır; `lab/` `core/`'u import edemez (§10).
- `core/shadow_runner.py` `workspace.integrator`'ı import edemez (yeni import kuralı testi, D2.3).
- `lab/policy_manager.py` `config/loader` (doğrulama) ve `osutil/fsperm`'i kullanır; `api/`
  tarafından çağrılır; `core/` onu import etmez (politika yazımı yalnız REST'ten).

## Plandan sapmalar (`docs/plan-v0.2.md` Faz 7)
1. **Eşzamanlı → boşta + önalım (D3, K1):** düz öncelikli semafor dolu yuvayı geri alamaz; "asla
   yavaşlatmaz" ancak boşta çalıştırma + iptal ile tutulur. `PrioritySemaphore` ikinci savunma
   hattı olarak kalır. DoD "birincil işçiyle eşzamanlı" yerine "üretim geldiğinde gölge iptal
   edilir, birincil bekleme süresi 0" hedeflenir (garanti birim testlerinde kanıtlanır).
2. **Kör hakem yok, yerine aynı denetçi (D6, K4 b):** tek aileli varsayılan yapılandırmada 3. aile
   yok; token ve gizlilik maliyeti. Plan "yalnız kapı + opsiyonel hakem" der; bunun yerine gölge
   adayı birincilin 1. denemesini denetleyen **aynı denetçiyle aynı kademede** denetlenir (deney
   başına en çok 2 çağrı). Sözleşme alanı (`blind_winner`) korunur.
3. **Danışman LLM'siz (D9, K3):** plan 2. kademeyi "semantik yorumlayıcı" (LLM) olarak tanımlar;
   taslak kural tabanlıdır. `ContextSuggestion` metin üretmez.
4. **`lab/shadow.py` → `core/shadow_runner.py` + saf `lab/shadow_policy.py`** (import yönü, D12).
5. **`api/routes.py` → `api/routes_lab.py`; `ui/views/LabView.tsx` → `ui/src/screens/Lab.tsx`**
   (mevcut dosya düzeni).
6. **`policy_revisions` runs.db'de** (D10.6; plan lab.db) — operasyonel geçmiş analitik veriyle
   silinmesin (ADR-006 K2 ile aynı gerekçe).
7. **`telemetry.policy_revision` nullable** (D7; SQLite `ADD COLUMN NOT NULL` kısıtı, eski satırlar).
8. **Ekler:** `task_outcomes`, `circuit_events`, `advisor_reports` tabloları; `lane`,
   bulgu sayıları, `subject_family` sütunları; günlük gölge tavanı; deterministik örnekleme;
   yasak alan izin listesi; iyimser kilit; yorum koruyan YAML yazımı; Wilson GA + McNemar.
9. **Gölge kapsamı yalnız işçi** (D1); istem varyantları ertelendi.

## Sonuçlar
- (+) Politika değişiklikleri ölçülebilir (revizyon başına istatistik) ve tek tıkla geri alınır.
- (+) Gölge deneyler üretimi bekletmez; disk izi geçicidir (ağaç anında silinir, açılışta GC).
- (+) Tüm istatistik ve öneriler 0 token, deterministik, birim testli.
- (−) Gölge deney abonelik kotasını gerçekten tüketir (deney başına en çok 2 çağrı → günde en
  çok 6); günlük tavan ve kota sinyalinde durma ile sınırlanır ama sıfırlanamaz.
- (+) K4 b ile FPY eşleştirmesi plan metriğiyle (kapı ∧ denetim) aynı tanımı kullanır; yalnız
  kapıyla ölçülen "geçti" denetçinin yakaladığı hataları gizlerdi.
- (−) Boşta çalıştırma, yoğun kullanımda deneylerin seyrek olması demektir; önalınan deneyde
  harcanan token boşa gider.
- (−) Varsayılan (yalnız Claude) kurulumda gölge yalnız Claude modelleri arasında; çapraz aile
  ve kör hakem metrikleri çoğu kurulumda "veri yok" gösterir.
- (−) Yeni bağımlılık (`ruamel.yaml`) ve iki şema göçü; sürüm düşürmede eski daemon yeni
  sütunları/tabloları yok sayar (`user_version` yüksekse göç yapılmaz).

## Riskler ve açık işler
- **Denetçi gürültüsü (K4 b):** aynı denetçi aynı diff'e farklı bulgu verebilir (LLM
  belirlenimci değil); tek ölçümlük eşleştirmede bu gürültü her iki tarafa da biner. McNemar
  yalnız uyuşmayan çiftlere bakar ve `n ≥ 20` + p < 0.10 + FPY farkı ≥ 0.15 eşikleri (R1) tek
  tük gürültüden öneri doğmasını engeller.
- **Denetçi ↔ aday aynı aile:** `require_cross_family: true` iken birincil 1. denemenin denetçisi
  birincil işçiden farklı ailedendir; aday (bugün yalnız Claude) aynı aileden olduğu için çapraz
  aile koşulu gölgede de sağlanır. İleride düzenleyebilen başka aile aday olursa ve denetçiyle
  aynı aileye düşerse aday **örneklemede** elenir (D5 `cross_family`; yalnız politika anlık
  görüntüsünde `require_cross_family: true` iken, LLM çağrısından önce, bütçe harcanmaz, `error`
  sayılmaz; eşleştirme bozulmasın diye denetçi değiştirilmez). Varsayılan tek aileli kurulumda
  kural uygulanmaz ve deneyler çalışır.
- **Token ölçümü:** Gemini `text` kipi ve doğrulanmamış (DOĞRULANMADI) `stream-json`/`json`
  alanları `tokens_in/out`'u `None` bırakabilir; R1b ve token metrikleri yalnız iki tarafın da
  token bildirdiği satırları kullanır, bilinmeyen oranı R4 uyarısıdır.
- **Sessiz model düşürme** (ADR-006, DOĞRULANMADI): telemetri `result.model`'i yazar; sürücü
  düşürmeyi bildirmezse istatistik yanlış modele atfedilir.
- **Kapı yan etkileri:** gölge kapısı kullanıcının proje komutlarını ikinci kez çalıştırır
  (ağ/dış servis kullanan testler). Boşta çalıştırma ve günlük tavan etkisini sınırlar; proje
  bazında `shadow_enabled` kapatılabilir (`project.yaml` alanı ileride).
- **Baseline önbelleği** bellektedir; koşu bittikten sonra gölge baseline'ı geçici temiz ağaçta
  yeniden hesaplar (ADR-001 K2 yolu) — ek süre, token yok.
- **Çökmede çağrı sayısı:** D3.1 yer tutucusu her çağrıdan **önce** artırıldığından çökmede
  `llm_calls` gerçek çağrı sayısının **üst sınırıdır** (çağrı başlamadan çökülürse bir fazla);
  artırma çağrıdan sonra yapılsaydı alt sınır olur ve bütçe eksik sayılırdı — temkinli taraf
  seçildi. Token alanları çökmede bilinmez (`None` → `tokens_unknown` sayacı).
- **Önalım yarışı:** iptal sinyali ile sürücü sürecinin ölmesi arasında kısa bir pencere;
  `PrioritySemaphore` (D3.4) birincilin yuva beklemesini engeller.
- **Kişisel veri hacmi küçük:** 50 koşu/ay mertebesinde `min_samples_advise=20` eşiğine
  dilim başına ulaşmak haftalar sürebilir; danışman çoğu zaman "yetersiz veri" diyecektir
  (bilinçli tercih, K8).
- **Mimar haritası çalışma ağacından okur** (ADR-006 D10 bilinen sınır) — Lab kapsamı dışı; ayrı iş.

## Test stratejisi
Gerçek CLI'ye bağlı zorunlu test yoktur; tüm ajan çağrıları `MockAdapter`/sahte ikili ile.
- **Saf birim:** `test_stats.py` (sentetik 50 koşuluk `StatsInput` fikstürü
  `tests/fixtures/lab_synthetic.py` — elle hesaplanmış FPY/Parity/GA/McNemar beklentileri,
  `n<10` → `insufficient_data`, bilinmeyen token ayrımı, belirlenimcilik: iki çağrı eşit
  snapshot ve `snapshot_hash`); `test_shadow_policy.py` (örnekleme kuralları, sabit tuz ile
  oran yakınsaması, günlük tavan, kategori/diff süzgeci, `compare` tablosu);
  `test_advisor.py` (R1–R4 her kural için tetiklenen/tetiklenmeyen, `n<20`'de mutasyon yok,
  `max_attempts`/`require_cross_family` asla mutasyon); `test_policy_patch.py` (izin listesi,
  `old_value` uyuşmazlığı, yeni profil grubu atomikliği).
- **Depo:** lab.db 2→3 göçü (var olan satırlar korunur, `lane='primary'`, `policy_revision`
  NULL), yeni tablolara yazma/okuma; runs.db 3→4; `model_stats` FPY düzeltmesi.
- **Havuz:** `PrioritySemaphore` (bekleyen birincil varken gölge alamaz; `max_concurrency-1`
  sınırı; iptalde yuva bırakma), `invoke(lane=…)`.
- **Gölge çalıştırıcı (entegrasyon, gerçek geçici git reposu):** ağaç `_lab/` altında açılır, iş
  bitince ağaç/dal/ref yok; staging HEAD ve `base_branch` değişmez; deney hatası birincil akışı
  etkilemez; önalım: sahte yavaş işçi + yeni koşu → gölge iptal, süreç grubu ölü, `preempted`;
  kota → `skipped_quota` ve gün boyu durma; açılış GC'si yarım `_lab` ağacını siler.
- **Politika yöneticisi:** atomik yazma (yarıda kesilen yazma eski dosyayı bozmaz), yedek
  izinleri `0600`/`0700`, iyimser kilit 409, doğrulama hatasında diske dokunulmaz, yorumlar
  korunur, geri alma yeni revizyon üretir, `set_policy` süren koşuyu etkilemez.
- **API:** yeni uçlar (token, 404/409/422 eşlemesi), `lane` süzgeci varsayılanı.
- **UI:** sekmeler, GA/az veri rozetleri, mutasyon kartı seçim/onay, geri alma, gölge anahtarı.
- **E2E (DoD):** aşağıda.

### DoD
1. [x] **7A yan etkisizlik + öncelik:** MockAdapter ile tam koşu; gölge açık (`sample_rate=1`) →
   koşu onay beklerken gölge çalışır, `_lab` ağacı açılıp silinir, `shadow_experiments`'ta
   `completed` satır, staging/base değişmez; `light`/`full` kademede gölge işçi + birincilinkiyle
   aynı denetçi (profil/model/kademe) çağrılır, ikisi de `lane="shadow"` telemetri satırı
   üretir, `llm_calls=2`, kazanan D6 tanımıyla; `skip` kademede denetçi çağrılmaz
   (`llm_calls=1`); denetçi çağrısı sonrası da staging HEAD/dal/olay akışı değişmez (olay akışı: test_e2e_shadow_hook.py); ikinci koşu gölge sürerken başlatılır → gölge
   `preempted`, ikinci koşu normal ilerler; "yuva için beklemez" garantisi
   `test_priority`/`test_pool` birim testlerinde kanıtlanır, e2e önalım ve temizliği doğrular.
2. [x] **7B istatistik:** sentetik 50 koşuluk lab.db (fikstürden yazılmış gerçek SQLite) →
   `GET /api/lab/stats` beklenen FPY/Parity/GA'yı döner; `n<10` dilim `insufficient_data`.
3. [x] **7B danışman + politika:** aynı veriyle `POST /advisor/analyze` en az bir geçerli
   `PolicyMutation` (R1) üretir, `n<20` dilimden üretmez; `apply` → dosya yeni revizyon, yedek
   var, yeni koşu telemetrisinde yeni `policy_revision`; `rollback` → önceki içerik yeni
   revizyon olarak geri gelir.
4. [x] CLAUDE.md kalite kapılarının tümü yeşil (daemon, ui + `gen:types:check`, desktop). — daemon + ui yeşil (G); desktop: ana oturum Rust kapısını koştu (`cargo fmt --check` temiz, `clippy -D warnings` temiz, `cargo test` 35 test (16+19) geçti, ardından `cargo clean`).
5. [x] `test_import_rules`'ta ADR-007 kaynaklı `pytest.skip` kalmadı (saf lab modülleri ve
   `core/shadow_runner.py` mevcut; `lab/` kapalı dünya testi yeşil).

## Kararlar (kullanıcı onayı 2026-12-14)

| No | Konu | Seçilen | Gerekçe |
| --- | --- | --- | --- |
| K1 | Gölge ne zaman çalışır | **(b)** yalnız sistem boştayken; yeni üretim işi gelince gölge iptal (önalım). `PrioritySemaphore` ikinci savunma hattı | "Asla yavaşlatmaz"ı garanti eden tek seçenek; (a) dolu yuvayı geri alamaz, (c) veri toplamaz (D3) |
| K2 | Kota tavanı | **(a)** günde (UTC) en çok 3 deney; kota uyarısında o gün durur | Abonelik kotası paylaşılır; 3/gün ayda ~60–90 örnek verir. K4 b ile günde en çok 6 gölge çağrısı (D4) |
| K3 | Danışman motoru | **(a)** yalnız kurallar, 0 token | Deterministik, test edilebilir, kota harcamaz; (b) LLM özeti sonra eklenebilir (D9) |
| K4 | Gölge değerlendirmesi | **(b)** işçi + **denetçi** — taslağın önerisi (a)'dan farklı | Plan FPY'si "kapı ∧ denetim"dir; yalnız kapı, denetçinin yakaladığı hataları gizler. Birincil 1. denemenin denetçi profili/modeli ve kademesi aynen kullanılır (`skip` → denetim yok); deney başına en çok 2 çağrı, ikisi de günlük bütçeye ve token bütçesine sayılır; denetçi salt okur, `lane="shadow"` telemetri üretir, staging/commit yan etkisi yok. Kazanan = "ilk denemede geçti" (kapı ∧ blocker/major yok; `skip`'te yalnız kapı) — birincil için de aynı tanım; McNemar eşleştirmesi bu tanımla. Kör 3. aile hakem yok (sözleşme alanı korunur) (D1, D4, D6, D8) |
| K5 | Öneriler nasıl uygulanır | **(a)** her öneri tek tek açık onayla | Plan değişmez kuralı (insan onayı); az veride otomatik ayar riskli (D10.1) |
| K6 | Uygulanan değişiklik ne zaman geçerli | **(a)** hemen, yeni koşularda (süren koşular eskiyle biter) | Tek tık deneyimi; revizyon telemetride izlenir (D10.7) |
| K7 | Ayar dosyasındaki açıklamalar | **(a)** korunur (`ruamel.yaml`; V adımında eklenir) | Kullanıcının notları kaybolmaz; (c) kırılgan (D10.5) |
| K8 | Kaç örnekten sonra karar | **(b)** gösterimde 10, öneride 20 (`min_samples_display`, `min_samples_advise`) | Tabloda erken sinyal, öneride daha sağlam zemin (D8) |

### Değerlendirilen alternatifler
- **K1:** (a) birincil işçiyle eşzamanlı + öncelikli semafor (plan); (c) yalnız elle tetiklenen
  "geçmiş görevde deney yap".
- **K2:** (b) günde en çok 10; (c) gün tavanı yok, yalnız örnekleme oranı.
- **K3:** (b) kurallar + isteğe bağlı LLM özeti (düğmeyle; öneri üretemez); (c) LLM yorumlayıcı (plan).
- **K4:** (a) yalnız işçi, tek deneme, yalnız test/lint kapısı (taslağın önerisi: deney başına 1
  çağrı; reddedildi çünkü denetçinin yakaladığı hatalar ölçülmezdi); (c) + 3. aile kör hakem
  (çoğu kurulumda mümkün değil, gizlilik).
- **K5:** (b) "güvenli" eşik ayarları otomatik, bildirimle; (c) toplu "hepsini uygula".
- **K6:** (b) uygulama yeniden başlatılınca.
- **K7:** (b) dosya yeniden yazılır, açıklamalar yalnız yedekte kalır; (c) yalnız değişen satır
  metin olarak düzenlenir.
- **K8:** (a) her şey için 10 (plan); (c) her şey için 30.

## Faz 6'dan devralınanlar (Faz 7'yi etkileyenler)
- `ExecutionTelemetry.profile_name` lab.db'de (göç 2) → kırılım anahtarına eklendi (D8); eski
  satırlar `NULL` → "bilinmiyor" dilimi.
- Gemini/Codex çıktıları ve bayrakları DOĞRULANMADI → token metrikleri güvenilmez olabilir (Riskler);
  Gemini K1 ve Codex `can_edit_files=False` nedeniyle gölge işçi adayı değiller (D1).
- Varsayılan şablon tek aile (`require_cross_family: false`) → Cross-Family Catch Rate ve kör
  hakem çoğu kurulumda "veri yok" (D6, D8).
- Mimar çağrısı 300 s zaman aşımı "izlenecek" (ADR-006 D10) → R4 uyarısı (D9).
- ADR-006 DoD 5: kapandı — 2190b12 sonrası daemon (1378 passed), ui (189 passed + build +
  `gen:types:check`) ve desktop (fmt/clippy/test 16+19) yeşil (taban).
- `model_stats` FPY hatası ve sıkıştırıcı telemetrisi eksikliği (Mevcut durum 5, 7) bu fazda kapanır.

## Uygulama adımları (dosya sahipliği çakışmaz)
Yollar `daemon/` ve `ui/` altına görelidir; `src/aios_daemon/` öneki atlanmıştır.

- **B0 — sözleşmeler, yapılandırma, şemalar** (bağımlılık yok). Dosyalar: `contracts/lab.py`
  (yeni: `is_first_pass`/`compare_first_pass` (K4 b tanımı), `PrimaryFirstAttempt` (birincil 1.
  deneme + denetçi profili/modeli/kademesi), `ShadowJob`, `ShadowExperimentRecord`,
  `SampleDecision`, `TaskOutcome`, `CircuitEvent`, `Rate`, `StatsInput`,
  `StatsParams`, `StatsSlice`, `LabStatsSnapshot`, `AdvisorParams`, `PolicyMutation`,
  `ContextSuggestion`, `AdvisorReport`, `PolicyRevision`, REST yanıt modelleri),
  `contracts/telemetry.py` (D7 alanları), `contracts/config.py` (`LabExperiments` D4 alanları),
  `config/loader.py` (`validate_cross`: gölge adayı düzenleyebilen sürücü), `lab/store.py`
  (göç 3 + yeni tabloların yazma/okuma yöntemleri + `fetch_stats_input` + `lane` süzgeci +
  `model_stats` düzeltmesi), `lab/run_store.py` (göç 4 + `policy_revisions` yöntemleri),
  `config_templates/routing.yaml`, `tests/unit/{test_contracts_lab,test_config_loader,
  test_lab_store,test_run_store,test_import_rules}.py`; belgeler: bu ADR (durum), `CLAUDE.md`
  saflık listesi, `docs/ARCHITECTURE.md` (yalnız ADR referansı).
- **A — saf istatistik** (B0'dan sonra; P, C, V ile paralel). `lab/stats.py`,
  `tests/fixtures/lab_synthetic.py`, `tests/unit/test_stats.py`. D8. Not: liderlik tablosunda
  `tier_mismatch` deneyleri ayrıca sayılır/işaretlenir; `tier_source="candidate"` çiftleri
  eşleştirmeye girer; `POLICY_REVISION_UNKNOWN` dilimi `"bilinmiyor"` etiketiyle gösterilir.
- **P — öncelikli semafor** (B0'dan sonra; A, C, V ile paralel). `drivers/priority.py` (yeni),
  `drivers/pool.py` (`lane` parametresi, `max_concurrency-1` kuralı, küresel olay aboneliği
  noktası), `tests/unit/test_priority.py`, `tests/unit/test_pool.py`. D3.4.
- **C — telemetri zenginleştirme** (B0'dan sonra; A, P, V ile paralel). `core/agents.py`
  (`policy_revision`, `lane`, `experiment_id`, `subject_family`), `core/task_runner.py` (bulgu
  sayıları, `task_outcomes`, `staging_failed`, `first_verify_tier`, 1. deneme `first_pass` ve
  gölge için `PrimaryFirstAttempt` — denetçi `ModelRef`/profil/kademe), `core/compressor.py`
  (telemetri döndürür), `core/orchestrator.py` (görev sonucu kaydı, `_Run` başına politika
  anlık görüntüsü), `tests/unit/test_agents.py`, `tests/integration/…`. D7, D10.7'nin çekirdek
  tarafı. Not: `ExecutionTelemetry`'nin `lane ↔ experiment_id` doğrulayıcısı yalnız kurucuda
  (`model_validate`/kurucu) çalışır; gölge satırı **kurucu ile** üretilir,
  `model_copy(update=…)` ile `lane`/`experiment_id` verilmez (doğrulamayı atlar).
- **V — danışman + politika yaması + yöneticisi** (B0'dan sonra; A, P, C ile paralel; testler
  `contracts` fikstürleriyle). `lab/advisor.py`, `lab/policy_patch.py`,
  `lab/policy_manager.py`, `pyproject.toml`/`uv.lock` (`ruamel.yaml`), `tests/unit/
  {test_advisor,test_policy_patch,test_policy_manager}.py`. D9, D10.1–6, D10.8.
- **S — gölge çalıştırıcı** (P ve C'den sonra). `lab/shadow_policy.py`, `core/shadow_runner.py`
  (işçi + K0–K2 + aynı denetçiyle salt-okur K4, en çok 2 çağrı; D6; `tier_source` kuralı;
  `candidate_tier_would_be`; denetçi devresi işçiden sonra açıksa `error`; gölge telemetrisi
  kurucu ile — `model_copy(update)` yok),
  `workspace/worktree.py` (`_lab` ağacı + ref sabitleme), `core/reconciler.py` (`_lab` GC
  doğrulaması + açılışta artık `refs/aios/lab/*` ref'lerinin budanması — çalışan deney yokken
  hepsi; D2.2), `core/orchestrator.py` (yalnız terminal görevde `ShadowRunner.offer` çağrısı ve
  boşta/önalım bildirimi — C birleştikten sonra), `tests/unit/test_shadow_policy.py`,
  `tests/integration/test_shadow_runner.py`. D1–D6.
- **D — API ve bağlama** (A, V, S'den sonra). `api/routes_lab.py`, `api/app.py` (ShadowRunner
  yaşam döngüsü, `circuit_events` aboneliği, `PolicyManager`, tuz dosyası), `api/hub.py`
  (`set_policy`, aktif koşu durumu sorgusu), `api/deps.py`, `tests/api/test_lab*.py`. D10.7,
  D11 REST. Notlar: `PolicyManager` eşzamanlıdır (dosya yazımı + `fsync`) — uçlar onu
  `asyncio.to_thread` ile çağırır, olay döngüsünü bloklamaz. `CircuitEventRecorder` için havuz
  olay yüküne `updated_at` ve `from_state` eklendi — **uygulandı** (F2; olay anı ve geçişin
  kaynağı kayıtta tahmin edilmez). P adımının havuz olaylarına `lane` alanı eklendi —
  **uygulandı** (F2; çağrı dışı olaylarda yok, D11) — gölge kaynaklı devre/kota olayları ayırt
  edilebilir.
- **E — UI** (D'nin OpenAPI çıktısından sonra; bileşen iskeleti D ile paralel başlayabilir).
  `ui/src/screens/Lab.tsx`, `ui/src/components/lab/*` (+testler), `ui/src/api/{schema.gen.ts,
  types.ts,client.ts}`, `ui/src/lib/labels.ts` (+test). D11 UI; `npm run gen:types`.
- **G — uçtan uca DoD + belgeler** (D, E'den sonra). `tests/e2e/test_e2e_shadow.py`,
  `tests/e2e/test_e2e_lab_advisor.py`, `docs/ARCHITECTURE.md` (§4, §6, §8b, §9.B, §10 içerik),
  bu ADR'nin "Uygulama durumu" bölümü. DoD'ye ek: `test_import_rules`'ta "dosya yok" skip'leri
  kalmadı (saf lab modülleri ve `core/shadow_runner.py` var, kurallar gerçekten koşuyor).

Paralellik: B0 → (**A**, **P**, **C**, **V** aynı anda) → **S** (P ve C'yi bekler) → **D** (A, V,
S'yi bekler) → **E** → **G**. `core/orchestrator.py` C ve S'de **sıralı** değişir (S, C
birleştikten sonra başlar). Denetim her adımdan sonra taze alt ajanla yapılır (CLAUDE.md).

## Uygulama durumu
- **B0 (e362c3a; cila 2a141aa):** `contracts/lab.py` (yeni),
  `contracts/telemetry.py` (`FailureTag`, `Lane`, D7 alanları + `lane ↔ experiment_id`
  doğrulayıcısı), `contracts/config.py` (`LabExperiments` D4/K8 alanları, gölge sabitleri),
  `config/loader.py` (aday: düzenleyebilen sürücü + yineleme denetimi), `lab/store.py` (göç 3,
  açık sütun listeleri, `lane` süzgeci varsayılan `primary`, `task_outcomes`/`shadow_experiments`/
  `circuit_events`/`advisor_reports` yöntemleri, `shadow_usage`, `fetch_stats_input`,
  `model_stats` FPY düzeltmesi + regresyon testi), `lab/run_store.py` (göç 4
  `policy_revisions`), `config_templates/routing.yaml`, testler (`test_contracts_lab.py` yeni,
  `test_lab_store.py`, `test_run_store.py`, `test_config_loader.py`, `test_import_rules.py`:
  saf lab modülleri — dosya yoksa atlanır —, `lab` ◄ `core`, `core` ↛ `policy_manager`,
  `shadow_runner` ↛ `integrator`), `CLAUDE.md` saflık listesi.
  **B0 düzeltme turu (bağımsız denetim):** `tier_source`/`candidate_tier_would_be` (+ türetilmiş
  `tier_mismatch`) ve gevşetilmiş kademe doğrulayıcıları (M1), `SampleReason="cross_family"`
  (M2), `skipped_quota ⇒ llm_calls=0`, `PolicyApplyRequest.group_id` + tek birim doğrulayıcısı,
  `TaskOutcome` terminal/`TaskCategory`, `StatsParams` advise ≥ display, sha256 hex deseni,
  `ShadowStatusResponse` token alanları, `shadow_experiments`/`telemetry.lane` CHECK'leri, satır
  bazında bozuk satır atlama, `POLICY_REVISION_UNKNOWN`, `ShadowUsage` (token dahil),
  `lab/` kapalı dünya import testi; `ui/src/api/schema.gen.ts` yenilendi. `ExecutionTelemetry` alanları
  `/api/lab/executions` şemasını değiştirdiği için UI `schema.gen.ts` B0 düzeltme turunda
  yenilendi (`gen:types:check` yeşil).
  **B0 2. düzeltme turu (bağımsız denetim):** `ShadowJob` politika anlık görüntüsünü dondurur
  (`verification`, `critical_paths`, `tier_verifiers: {light|full → ResolvedVerifier}`,
  `candidate_family`, `primary_final_state`/`primary_attempts`; gerekli kademe/aynı denetçi/çapraz
  aile doğrulayıcısı — D3.1, D5, D6); günlük tavan: `today_count` tanımı (D5), başlangıçta yeniden
  denetim → `dropped`/`daily_cap`, çökme yer tutucusu `LabStore.begin_shadow_experiment` +
  `contracts/lab.shadow_stub_record` (D3.1); `ShadowExperimentRecord` doğrulayıcısı (completed ⇒
  ≥1 çağrı, denetlenen completed ⇒ bulgu sayısı ∧ 2 çağrı, dropped ⇒ 0 çağrı, `tier_source="primary"`
  ⇒ birincil kapıyı geçti); `_parse_rows` atlanan sayıyı döndürür (`skipped_rows`, `ShadowPage`),
  telemetri okumaları da satır bazında atlar; `POLICY_REVISION_UNKNOWN` `contracts/config`'e taşındı
  ve revizyon adı olarak reddedilir; CHECK ↔ `Literal` kalıcı testi; saf lab kardeş import
  biçimleri (D12).
  **B0 cila (bağımsız denetim bulguları, geriye uyumlu):** `ShadowExperimentRecord` completed
  dalı: aday kapıyı geçtiyse `verify_tier` zorunlu (birincil skip → `"skip"`; `None` = kademe
  seçilmedi), aday precheck'te düştüyse `candidate_gate_passed=None`; `primary_gate_passed ∧
  verify_tier ⇒ tier_source="primary"` mevcut kurallardan çıkar (testli). `shadow_stub_record`'a
  isteğe bağlı kademe parametreleri (`verify_tier`, `tier_source`, `verifier`,
  `candidate_precheck_passed`, `candidate_gate_passed`, `candidate_tier_would_be`) — S adımı
  denetçi öncesi yer tutucuyu elle `model_validate` etmez. `LabStore.begin_shadow_experiment`
  korumaları (tek kilit altında): `llm_calls` azalamaz, `created_at` değişemez, terminal kaydın
  (`finished_at` dolu ya da `error`/`interrupted` dışı) üzerine yazılamaz. `SHADOW_REASON_DISABLED`
  sabiti; `PrimaryFirstAttempt`: `verifier` verildiyse `verifier_profile` zorunlu (ShadowJob aynı
  profil denetimi artık birebir eşitlik). D11'e `today_count` tanım notu. Testler: yer tutucu →
  1 → 2 çağrı (primary/candidate kaynaklı) → completed akışı.
- **A, P, C, V (P 48566cb, merge fe94f04; A cfd2367, merge aca9c2e; C 642b145, merge 72c15bb; V c94b345, merge 695f90c; düzeltme turu F1+F2 21ca89b):** A — saf `lab/stats.py` + sentetik fikstür;
  P — `drivers/priority.py` + havuz `lane`; C — telemetri zenginleştirme, `task_outcomes`, 1.
  deneme özeti; V — `lab/advisor.py`, `lab/policy_patch.py`, `lab/policy_manager.py`.
  **A/V düzeltme turu (bağımsız denetim FixPacket):** `ShadowLeaderboardRow.tier_mismatch` +
  `token_ratio_n` (≤ n doğrulayıcısı; `tier_mismatch_counts` yardımcısı kaldırıldı);
  `compute(inp, params)` duvar saati almaz — açık devre süresi yerine `CircuitSummary.open_since`
  (D8); danışmanın isteğe bağlı `inp: StatsInput` parametresi kaldırıldı, imza D9'daki gibi
  `advise(snapshot, policy, params)`; R2–R4 toplamları snapshot'a taşındı
  (`tier_miss_by_category`, `full_verify`, `provider_calls`, `escalation_by_category`,
  `architect_timeout`; `StatsParams.recent_full_window`); `report_id` artık `AdvisorParams`
  özetini de içerir; R1 kategori içi en iyi aday, R1b `token_ratio_n ≥ min`, R2 "artır" dalında
  `new ≤ cur` atlanır, `insufficient_data_slices` görev düzeyi (`calls = 0`) dilimleri saymaz;
  `wilson` varsayılan `z` taşımaz; boş sağlayıcı → `"bilinmiyor"` dilimi; eskalasyon dağılımı
  yalnız denenmiş görevler. Testler: naive/aware karışımı, aynı `started_at`'te `event_id`
  eşitlik bozma, yalnız `tokens_out=None`, tek örnekte p90. F2 (paralel): `policy_manager`
  symlink `resolve()`, havuz olaylarına `lane` (D10/D adımı notları bu ADR'de).
- **S (gölge çalıştırıcı) uygulandı (f9abe22, merge b3d62de; düzeltmeler F3 767fb67, F4 52eeabb):** `core/shadow_runner.py`,
  `workspace/worktree.py` (`_lab`, ref sabitleme), `core/reconciler.py`. Düzeltme turu: sonuç
  temizlikten önce kaydedilir ve temizlik önalımda da tamamlanır (D3.2); görev hiç çalışmadan
  iptal edilirse sabitleme ref'i silinir; `llm_calls=0` önalım günlük tavana sayılmaz (D4);
  önalımda gerçek alt süreç grubunun öldüğünü doğrulayan entegrasyon testi; ruamel
  `ScalarBoolean` (çapalı bool) `to_plain`'de bool kalır (sahte tür farkı yok).
- **D (API ve bağlama) uygulandı (6efc1dd, merge 932fcc5):** `api/routes_lab.py` (D11 uçları; bloklayıcı iş
  `asyncio.to_thread`), `api/app.py`, `api/hub.py` (`set_policy`), `api/deps.py`
  (`DaemonState.policy_manager`; `policy` artık `hub.policy` özelliği), `api/errors.py`
  (`PolicyManagerError` → 404/409/422), `contracts/lab.py` (`AdvisorAnalyzeRequest`,
  `PolicyRollbackRequest`, `PolicyApplyResponse`), testler `tests/api/test_lab_policy.py` ve
  `test_lab_wiring.py`. Uçlar (hepsi token korumalı, hata `ApiError`):
  `GET /api/lab/stats?project=&days=30&revision=` → `LabStatsSnapshot`;
  `GET /api/lab/shadow?project=&days=&revision=&limit=&offset=` → `ShadowExperimentPage`;
  `GET /api/lab/shadow/status` → `ShadowStatusResponse` (canlı politika + `shadow_usage` +
  `ShadowRunner.queue_len/running/last_skip_reason`); `POST /api/lab/shadow/toggle`;
  `POST /api/lab/advisor/analyze` (`{project?, days=30, revision?}` → `AdvisorReport`,
  idempotent, `advisor_reports`'a yazılır); `GET /api/lab/advisor/reports/{report_id}`;
  `GET /api/lab/policy` (`PolicyDocument`); `GET /api/lab/policy/revisions`;
  `POST /api/lab/policy/apply`; `POST /api/lab/policy/rollback/{revision}` (gövde
  `{base_revision, base_sha256}` zorunlu). Yazma uçları `PolicyApplyResponse{revision, document}`
  döner; 404 `not_found` (rapor/yedek/dosya), 409 `conflict` (iyimser kilit, `old_value`),
  422 `config_invalid`/`validation_error`. `/models` ve `/executions`'a `lane` süzgeci
  (varsayılan `primary`) eklendi. `stats` ve `analyze` politikayı **diskten** okur (elle
  düzenleme sonrası da doğru `policy_revision`); `group_by` parametresi eklenmedi (snapshot
  kırılımları sabit, D8). Bağlama (`create_app`): `PolicyManager(on_applied → hub.set_policy)`
  (yeni koşular yeni politikayı alır, süren koşu `_Run.policy` görüntüsüyle biter; çalışan
  orkestratörlerin `policy`si de güncellenir); `CircuitEventRecorder`, `pool.subscribe` ile
  bağlanır (runs.db `provider_health` ile tohumlu; açılışta 180 günden eski olaylar budanır;
  kapanışta abonelik bırakılır); `ShadowRunner(pool, lab_store, policy=lambda: hub.policy,
  salt=<aios_home>/lab_salt)` — tuz yoksa `secrets` ile üretilip `O_EXCL` + 0600 yazılır —
  `reconcile_all` sonrası `start()`, kapanışta `aclose()` **hub.shutdown'dan önce**; yedekler
  `<aios_home>/policy_history/`. S düzeltmeleri: `_cleanup_finish` tam bitişte gelen iptali
  `uncancel()` eder, `_cleanup` beklenmeyen istisnada olayı yine yayınlar, önalım testi gerçek
  süreç grubunu (`getpgid` önalımdan önce) doğrular.
- **E (UI Lab sekmeleri) uygulandı (bb2c27f, merge 2daefa7):** `ui/src/screens/Lab.tsx` + `screens/lab/{StatsTab,
  ShadowTab,AdvisorTab,shared}.tsx`, `components/ConfirmDialog.tsx`, `lib/labels.ts`,
  `api/{schema.gen.ts,types.ts,client.ts}`. İstatistik/Gölge/Danışman sekmeleri; yazan işlemler
  açık onay kutusuyla, iyimser kilit tabanı onaydan hemen önce taze `GET /api/lab/policy` ile.
  F5+F6 (ee371b2): politika canlıya olay döngüsünde geçer, kuyruklu devre yazıcısı
  (`api/circuit_writer.py`), atomik tuz dosyası, hata gövdelerinde yol maskeleme; Lab arayüzü
  erişilebilirlik ve sayfalama.
- **G (uçtan uca DoD + belgeler) uygulandı (bu commit):**
  `daemon/tests/e2e/test_e2e_shadow.py` (5 test) ve `test_e2e_lab_advisor.py` (4 test);
  `docs/ARCHITECTURE.md` (§8b Lab maddesi, §9.B `lab_experiments`, §10 ağaç, Faz 7 durumu).
  `test_import_rules`'ta ADR-007 kaynaklı skip yok (saf lab modülleri ve `core/shadow_runner.py`
  için `assert path.is_file()` kontrolleri). Küçük düzeltmeler: `mask_paths` (`/api/` rota yolları
  maskelenmez, ev dizini `~` olarak önce maskelenir — boşluklu kullanıcı adı sızmaz, `file://`
  URL'leri maskelenir); `app.py` açılış hata temizliği try/finally zinciri (yazıcı kapanışı
  patlasa da `run_store`/`lab_store` kapanır); `load_or_create_salt` fdopen öncesi hatada
  tanıtıcıyı kapatır; `QueuedCircuitRecorder.flush_blocking` kaldırıldı; `ConfirmDialog`:
  çift gönderim kilidi `onConfirm`'in döndürdüğü promise'e bağlı, busy bitince odak Vazgeç'e
  döner, Escape yukarı yayılmaz; AdvisorTab başarıda odak sonuç bildirimine (`tabIndex=-1`);
  Lab sekmelerinde Home/End ve odaklanabilir tabpanel; kararsız vitest avı: 10 yük altı koşuda
  yeniden üretilemedi, tek gerçek zamanlı (1 s geri çekilme + 3 s `waitFor`) test
  (`notify.test.tsx` "açılmadan kapanışta refreshToken") sahte zamanlayıcıya alındı.

### DoD eşlemesi (G adımı)
- DoD 1 (7A) → `tests/e2e/test_e2e_shadow.py`: `test_shadow_runs_idle_side_effect_free_and_records`
  (gölge onay beklerken çalışır; `_lab` ağacı/ref/dal gölge sürerken var, bitince yok; main HEAD,
  `refs/aios/*` ve `aios/*` dalları değişmez; `completed` satır; kademe `full` → `llm_calls=2`, aynı
  denetçi; telemetri `lane="shadow"` + `experiment_id`; birincil koşu sonra normal birleşir),
  `test_new_primary_run_preempts_shadow_and_cleans_up` (önalım; ikinci koşunun işçi çağrısında
  bekleyen birincil = 0 — gölge işçisi kapıda sürerken ilerler; `_lab` artığı yok),
  `test_daily_cap_drops_fourth_experiment`, `test_cap_lowered_before_start_records_dropped_daily_cap`
  (`dropped`/`daily_cap`, 0 çağrı), `test_rest_shadow_endpoints_show_completed_experiment`
  (`/api/lab/shadow`, `/shadow/status`, `/executions?lane=`). `skip` kademede `llm_calls=1`:
  `tests/integration/test_shadow_runner.py::test_skip_tier_single_call`; bekleme garantisi
  `tests/unit/test_priority.py`/`test_pool.py` birim testlerinde kanıtlanır; e2e önalımı ve temizliği doğrular.
  Sapmalar: "olay akışı değişmez" doğrudan karşılaştırılmadı (yalnız repo/ref/dal durumu; olay
  bağlaması `test_e2e_shadow_hook.py`); "ikinci koşu yuva için beklemez" iddiası e2e'de
  kanıtlanmaz (tek gölge işi ile PrioritySemaphore regresyonu da geçerdi; deneyle doğrulandı) —
  yalnız birim testlerde.
  Not: 4. deney ham günlük tavanda (sayı ≥ tavan) örnekleme anında `daily_cap` ile **örneklenmez**
  (kayıt yok, `last_skip_reason="daily_cap"`); `dropped`/`daily_cap` kaydı, kuyruktaki iş
  başlarken canlı politikada tavan dolmuşsa oluşur — ikisi de test edildi.
- DoD 2 (7B istatistik) → `test_e2e_lab_advisor.py::test_stats_from_synthetic_db_expected_rates_and_insufficient`
  (fikstürden yazılmış gerçek SQLite, REST; `feature` n=20 FPY 17/20 vs 10/20, parity 19/20;
  `bugfix` n=6 `insufficient_data`; `snapshot_hash` deterministik; 0 adaptör çağrısı).
- DoD 3 (7B danışman + politika) → `test_analyze_idempotent_zero_tokens_no_forbidden_and_min_samples`,
  `test_apply_single_new_revision_backup_runs_db_and_live_snapshot` (apply → dosya `lab-v1`, yedek
  `0600`, `runs.db policy_revisions`, süren koşu eski anlık görüntüde, yeni koşu `lab-v1`;
  rollback → önceki içerik `lab-v2` olarak), `test_group_applies_in_one_request_and_optimistic_lock`
  (`group_id` tek istek, eksik üye 422, eski kilit 409). Sapma: "yeni koşu telemetrisinde yeni
  `policy_revision`" doğrudan telemetri satırıyla değil, koşunun politika anlık görüntüsüyle
  (`_Run.policy.policy_revision`) doğrulanır (yavaş MockAdapter telemetri üretmez); telemetriye
  yazım `tests/e2e/test_e2e_lab_telemetry.py` ve C adımı birim testlerindedir.
- DoD 4 → daemon (ruff, format, pyright, pytest) ve ui (typecheck, test, build, `gen:types:check`)
  G adımında yeşil; desktop (Rust) kapısını ana oturum koştu (fmt, clippy -D warnings temiz;
  `cargo test` 35 test geçti; `cargo clean` yapıldı).
- DoD 5 → `test_import_rules`'ta skip yok; `lab/` kapalı dünya, `shadow_runner` ↛ `integrator`
  testleri koşuyor.
