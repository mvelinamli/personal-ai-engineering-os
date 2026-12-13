# Personal AI Engineering OS — v0.2 Mimari ve Uygulama Planı (Faz 6–7)

Bu doküman, v0.1 çekirdeğinin (Faz 0–5) üzerine inşa edilecek **v0.2** sürümünün teknik tasarım anayasasıdır. v0.2 iki ana mühendislik hedefine odaklanır:

1. **Faz 6 (Girdi Optimizasyonu & Tam Çoklu Marka):** `tree-sitter` tabanlı AST bağlam dilimleme ile token tüketimini cerrahi biçimde düşürmek, staging dalı destekli tam DAG yürütmesine geçmek ve Google (Gemini CLI / Antigravity) sürücüsü + kalıcı devre kesiciyi eklemek.
2. **Faz 7 (Kapalı Döngü AI Lab):** Üretim işini yavaşlatmayan öncelik korumalı **Shadow A/B** deney motoru, sıfır token'lı istatistiksel motor (`stats.py`) ve insan onaylı `routing_policy.yaml` diff üreten **Lab Advisor** katmanını devreye almak.

---

## Faz 6: Token Hunisi, Tam DAG Yürütücüsü ve 3. Sağlayıcı

### 6.1. `tree-sitter` Tabanlı AST Bağlam Dilimleyici (`daemon/src/aios_daemon/context/`)

Embedding/vektör tabanlı RAG yerine sözdizimsel kesinlik sunan **AST Repo Map** kullanılır. Amaç, alt ajanlara projenin tüm implementasyon gövdesini değil, yalnızca görevle ilişkili 3 halkalı sembol haritasını vermektir.

#### 3 Aşamalı Dilimleme Algoritması
1. **Sembol ve Bağımlılık Çıkarımı (`ast_indexer.py`):**
   * Desteklenen diller (başlangıç: Python, TypeScript/JavaScript) `tree-sitter` ile ayrıştırılır.
   * Her dosya için dışa açık imzalar (sınıf, fonksiyon, metot, tip/arayüz tanımları — gövde hariç) ve `import` ilişkileri çıkarılır.
   * Sonuçlar `(file_path, content_sha256)` anahtarıyla yerel önbellekte tutulur; sonraki koşularda yalnızca değişen dosyalar yeniden ayrıştırılır.
2. **Graf Mesafesine Göre Derecelendirme (`slicer.py`):**
   * **0. Halka (Tam İçerik):** `TaskContract.allowed_paths` ve `context_files`.
   * **1. Halka (Yalnızca İmzalar):** 0. halkanın doğrudan `import` ettiği veya 0. halkayı çağıran komşu dosyalar.
   * **2. Halka (Özet):** Kalan proje dosyaları (yalnızca dosya yolu + tek satır modül özeti).
3. **Sert Bütçe Kırpma:** `max_context_chars` sınırını aşmayacak şekilde 0. halkadan dışa doğru paketlenir.

#### Veri Sözleşmesi (`contracts/context.py`)
```python
from typing import Literal
from pydantic import BaseModel

class SymbolSignature(BaseModel):
    kind: Literal["class", "function", "method", "interface", "type"]
    name: str
    signature: str                    # Gövde yok; örn: "async def invoke(self, req: InvokeRequest) -> InvokeResult"
    line_start: int
    line_end: int

class RepoMapSlice(BaseModel):
    full_files: list[str]             # 0. halka: tam içerik
    signature_map: dict[str, list[SymbolSignature]]  # 1. halka: yalnızca AST imzaları
    summary_files: list[str]          # 2. halka: yalnızca yol referansı
    estimated_chars: int
    budget_chars: int
```

---

### 6.2. Tam DAG Yürütücüsü ve Staging Dalı Topolojisi (`core/dag.py`)

Bağımlı alt görevlerin (`W1 → [W2, W3] → W4`) birbirinin doğrulanmış kodunu görebilmesi için geçici bir entegrasyon dalı kullanılır.

#### Çalışma Kuralları
* **Ephemeral Staging Dalı:** Her koşu başlarken `base_branch` üzerinden `aios/run-{run_id}/staging` dalı açılır.
* **Dinamik Dallanma:** Kök görevler (`depends_on == []`) `staging` dalından paralel worktree olarak açılır. Bir görev `APPROVED` olduğunda commit'i anında `staging` dalına sırayla (`fast-forward` / `cherry-pick`) uygulanır. Bağımlılığı çözülen alt görevler **güncel `staging` HEAD'inden** yeni worktree ile başlatılır.
* **Kahn Algoritması Plan Doğrulaması:** Plan kullanıcıya sunulmadan önce deterministik olarak iki kontrol yapılır:
  1. Grafta döngü (cycle) olmamalıdır.
  2. Aralarında bağımlılık zinciri bulunmayan (paralel çalışabilecek) iki görevin `allowed_paths` kümeleri kesişemez. Kesişiyorsa çekirdek planı reddeder veya otomatik `depends_on` kenarı ekler.
* **Hata Yayılımı (Failure Isolation):** Bir görev `ESCALATED` durumuna düşerse, ona doğrudan veya dolaylı bağlı alt görevler `BLOCKED_UPSTREAM` durumuna alınır; ancak graftaki bağımsız dallar çalışmaya devam eder.

---

### 6.3. Google Sürücüsü (`drivers/google_cli.py`) ve Kalıcı Devre Kesici

* **Esnek Komut Şablonlu Sürücü:** Gemini CLI ile Antigravity abonelik köprülerinin bayrak değişimlerine dayanıklı olması için `config.yaml` üzerinden `command_template` ve `parser_mode` (`stream_json` | `plain_json`) yapılandırılır.
* **Yeni Uzmanlık Profili:** `routing_policy.yaml` içine geniş bağlamlı mimari analiz ve `.aios/context.md` üretimi için `architect_wide_context` profili eklenir.
* **Kalıcı Devre Kesici (`provider_health` SQLite tablosu):**
  * Daemon yeniden başlatıldığında açık devre kesici durumu kaybolmaz.
  * İki kota tipi ayrılır:
    * *Kısa vadeli hız sınırı (RPM burst):* 60–120 sn üstel geri çekilme (exponential backoff).
    * *Abonelik pencere kotası (5 saatlik / günlük limit):* `cooldown_until` zaman damgasına kadar kalıcı `OPEN` durumu ve UI üst çubuğunda geri sayım.

---

## Faz 7: AI Lab Gölge (Shadow A/B) Modu ve Semantik Yorumlayıcı

### 7.1. Öncelik Korumalı Gölge Deney Motoru (`lab/shadow.py`)

Üretim iş akışını sıfır riskle gölgeleyerek aday modellerin gerçek kod tabanındaki performansını ölçer.

#### Çalışma Prensibi
1. `routing_policy.yaml` içindeki `lab_experiments` kuralı eşleştiğinde (ör. `task_category == "test"`, `shadow_sample_rate: 0.25`), aynı `TaskContract` ve `RepoMapSlice` paketi gölge aday için ayrı bir izole worktree (`shadow-{task_id}`) içinde başlatılır.
2. **Öncelikli Semafor Koruması (`PrioritySemaphore`):** Gölge görevler her zaman düşük öncelikli kuyrukta çalışır. Birincil iş akışı aynı sağlayıcıyı isterse gölge bekler; adayın devre kesicisi baskı altındaysa gölge deney sessizce atlanır. **AI Lab asla üretim görevini yavaşlatmaz.**
3. **Sıfır Birleştirme & Kör Değerlendirme:** Gölge çıktısı asla `staging` dalına birleştirilmez. Birincil işçiyle aynı deterministik kapıdan (`lint`, `typecheck`, `test`) geçirilir. İki taraf da kapıyı geçerse opsiyonel olarak 3. bir model ailesi anonim (`A` vs `B`) kör puanlama yapar. Sonuç `shadow_experiments` tablosuna yazılır ve gölge worktree anında silinir.

#### Veri Sözleşmesi (`contracts/lab.py`)
```python
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field

class ShadowExperimentRecord(BaseModel):
    experiment_id: str
    run_id: str
    task_id: str
    task_category: str
    project_lang: str

    primary_provider: str
    primary_model: str
    primary_gate_passed: bool
    primary_duration_ms: int
    primary_tokens_est: int

    candidate_provider: str
    candidate_model: str
    candidate_gate_passed: bool
    candidate_duration_ms: int
    candidate_tokens_est: int

    blind_judge_model: str | None = None
    blind_winner: Literal["primary", "candidate", "tie", "not_judged"] = "not_judged"
    judge_rationale: str | None = None
```

---

### 7.2. 1. Kademe: İstatistiksel Toplayıcı — Deterministik / 0 Token (`lab/stats.py`)

Tüm istatistikler SQL/Python ile deterministik olarak hesaplanır; LLM'e asla ham veritabanı satırları verilmez. `(project_lang, task_category, role, provider, model_name)` kırılımında 6 sert metrik üretilir:

| Metrik | Tanım |
| :--- | :--- |
| **First-Pass Yield (FPY)** | `attempt == 1` iken hem test kapısını hem denetimi geçen görev oranı |
| **Retry Amplification** | Tamamlanan görev başına ortalama deneme sayısı |
| **Scope Discipline** | `1 - (scope_violation / toplam)` |
| **Schema Reliability** | İlk denemede geçerli JSON döndürme oranı |
| **Cross-Family Catch Rate** | `(Yazan Aile → Denetleyen Aile)` çiftinin yakaladığı `blocker/major` oranı |
| **Shadow Parity Rate** | Gölge adayın birincil modele eşit veya üstün olduğu deney yüzdesi |

**İstatistiksel Gürültü Koruması:** `sample_count < 10` olan dilimler `"insufficient_data"` olarak damgalanır. Lab Advisor'ın bu dilimler için politika mutasyonu üretmesi kod seviyesinde yasaklanır.

---

### 7.3. 2. Kademe: Semantik Yorumlayıcı (`lab/advisor.py`) ve Politika Yöneticisi (`lab/policy_manager.py`)

Lab Advisor yalnızca 1. Kademenin ürettiği `LabStatsSnapshot` JSON'unu, başarısız görevlerin kısa `failure_tag` kümelerini ve mevcut `routing_policy.yaml` dosyasını okur.

#### Kök Neden Ayrımı
* **Model / Yönlendirme Uyuşmazlığı:** A modeli düşük FPY verirken B modeli veya gölge aday yüksek FPY veriyorsa → `PolicyMutation` önerir.
* **Bağlam / Şartname Eksikliği:** Aynı modülde iki farklı model ailesi birden üst üste hata yapıyorsa → `.aios/context.md` için `ContextSuggestion` önerir.
* **Verimsiz Denetim:** Rutin bir kategoride denetleyici son 20 koşuda sıfır `blocker/major` bulduysa → daha hafif/yerel denetleyici profili önerir.

#### Veri Sözleşmesi (`contracts/lab.py`)
```python
class PolicyMutation(BaseModel):
    yaml_path: str                    # örn: "routing_rules.by_category.test"
    old_value: str
    new_value: str
    expected_impact: str              # örn: "Haftalık bulut kotasında tahmini %30 tasarruf"
    supporting_metric: str            # örn: "local_ollama shadow parity: 14/15 (%93.3)"

class ContextSuggestion(BaseModel):
    target_project: str
    reason: str
    suggested_markdown_snippet: str

class AdvisorReport(BaseModel):
    generated_at: datetime
    based_on_policy_revision: str
    executive_summary: str
    policy_mutations: list[PolicyMutation] = Field(default_factory=list)
    context_suggestions: list[ContextSuggestion] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
```

#### İnsan Onaylı Uygulama ve Geri Alma (Rollback) Protokolü
1. Kullanıcı UI üzerinden uygulamak istediği `PolicyMutation` maddelerini seçer.
2. `policy_manager.py` yamayı bellek içinde uygular ve `RoutingPolicy` Pydantic şemasıyla doğrular.
3. Mevcut `~/.aios/routing_policy.yaml` dosyası `~/.aios/policy_history/routing_policy.{revision}.yaml` olarak yedeklenir.
4. `policy_revision` artırılır (ör. `lab-v2`), dosya diske yazılır ve `policy_revisions` tablosuna işlenir.
5. `ExecutionTelemetry` tablosuna `policy_revision` sütunu eklenir; böylece her politika değişikliğinin öncesi/sonrası etkisi ölçülebilir ve tek tıkla geri alınabilir.

---

## Veritabanı, API ve Arayüz Genişlemeleri

### SQLite (`~/.aios/lab.db`) Yeni Tablolar ve Sütunlar
* `telemetry` tablosuna `policy_revision TEXT NOT NULL` sütunu eklenir.
* `provider_health (provider PRIMARY KEY, state, cooldown_until, last_error, updated_at)`
* `shadow_experiments (experiment_id PRIMARY KEY, run_id, task_id, ..., blind_winner, created_at)`
* `policy_revisions (revision PRIMARY KEY, parent_revision, applied_at, diff_json, summary)`

### Yeni REST Uç Noktaları (`api/routes.py`)
* `GET /api/lab/stats?project=&days=30` — 1. Kademe deterministik metrikler.
* `GET /api/lab/shadow` — Gölge A/B deney sonuçları.
* `POST /api/lab/advisor/analyze` — 2. Kademe semantik analiz tetikler ve `AdvisorReport` döner.
* `POST /api/lab/policy/apply` — Seçili `PolicyMutation` listesini doğrular, yedekler ve uygular.
* `POST /api/lab/policy/rollback/{revision}` — Önceki politika revizyonuna döner.

### UI Yükseltmeleri (`ui/src/views/`)
* **WorkspaceView:** Düz görev listesi yerine bağımlılık okları ve `BLOCKED_UPSTREAM` rozetli DAG görünümü + üst çubukta sağlayıcı devre kesici geri sayımı.
* **LabView:** FPY/Kota tasarrufu ısı haritası, Shadow A/B liderlik tablosu ve Lab Advisor doğal dil özeti + tek tıkla onay/geri alma destekli YAML diff kartları.

---

## Faz 6–7 Uygulama Sırası ve Doğrulama Kapıları (Definition of Done)

Her alt faz bitmeden bir sonrakine geçilmez; `uv run ruff check .`, `uv run pyright` ve `uv run pytest` kapıları yeşil olmalıdır.

| Alt Faz | Kapsam / Modüller | Faz Bitti Testi (Definition of Done) |
| :--- | :--- | :--- |
| **Faz 6A: AST Dilimleyici** | `contracts/context.py`, `context/{ast_indexer,slicer}.py` | Python ve TypeScript test reposunda 0./1./2. halka dilimi üretir; bütçe sınırı altında ham dosya dökümüne göre ölçülebilir karakter tasarrufu sağlar ve önbellek hit testi geçer. |
| **Faz 6B: Tam DAG + Staging** | `core/dag.py`, `workspace/integrator.py` | 4 düğümlü elmas DAG (`W1 → [W2, W3] → W4`) gerçek geçici Git reposunda çalışır; `W2/W3`, `W1`'in commit'ini görür; `W1` fail olduğunda yalnızca downstream düğümler `BLOCKED_UPSTREAM` olur. |
| **Faz 6C: Google Sürücüsü & Kalıcı CB** | `drivers/google_cli.py`, `drivers/pool.py`, `lab/store.py` | Google sürücüsü smoke testten geçer; daemon yeniden başlatıldığında açık devre kesici (`cooldown_until`) durumunu SQLite'tan korur. |
| **Faz 7A: Shadow A/B Motoru** | `contracts/lab.py`, `lab/shadow.py`, `drivers/pool.py` (`PrioritySemaphore`) | Birincil işçiyle eşzamanlı gölge işçi izole worktree'de çalışır, birleştirilmeden silinir, `shadow_experiments` tablosuna yazılır; birincil görev geldiğinde öncelik kaybı yaşamaz. |
| **Faz 7B: Stats & Lab Advisor** | `lab/{stats,advisor,policy_manager}.py`, `api/routes.py`, `ui/views/LabView.tsx` | Sentetik 50 koşuluk `lab.db` verisiyle `stats` doğru FPY/Parity hesaplar, `min_samples < 10` dilimini korur, Advisor geçerli `PolicyMutation` üretir, UI'dan tek tıkla uygulanıp geri alınabilir. |

---

## Claude Code İçin v0.2 Değişmez Kuralları

* `context/` modülü yalnızca `contracts/` ve `tree-sitter` bağımlılıklarını kullanır; LLM çağrısı yapmaz (0 token).
* `lab/stats.py` tamamen deterministiktir; istatistik hesaplaması asla LLM'e devredilmez.
* `lab/shadow.py` tarafından üretilen hiçbir kod değişikliği `staging` veya `base_branch` dalına birleştirilemez.
* `lab/policy_manager.py` hiçbir değişikliği kullanıcı onayı ve Pydantic şema doğrulaması olmadan diske yazamaz.