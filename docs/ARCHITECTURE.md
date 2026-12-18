# aios — Mimari ve Uygulama Başlangıç Paketi

Bu doküman, açık kaynaklı **aios** projesinin fikirsel tasarım aşamasında mühürlenen tüm mimari kararlarını, veri sözleşmelerini, protokollerini ve v0.1 uygulama yol haritasını tek bir kaynakta toplar.

---

## 1. Proje Vizyonu ve Temel Amaçlar

Mevcut kodlama ajanlarının tek bir sağlayıcıya kilitlenen ve uzun sohbetlerde bağlamı (context) şişiren yapısını aşarak; farklı markalara ait modelleri (Anthropic, OpenAI, Google/Antigravity) ve yerel modelleri **sıfır API maliyetiyle** (mevcut abonelik CLI'ları + yerel sunucu) tek bir mühendislik işletim sistemi altında birleştirmek.

**5 Temel Hedef:**
1. **Sıfır Sürtünmeli Çoklu Sağlayıcı İş Birliği:** Farklı model ailelerinin aynı görev hattında birbirinin güçlü yönlerini kullanması.
2. **Token Minimizasyonu:** Geçici (ephemeral) alt ajanlar, yerel hata sıkıştırma, deterministik ön eleme ve Hızlı Yol (Fast Path) ile karesel token artışını kırmak.
3. **Verimlilik Maksimizasyonu:** İzole `git worktree` alanlarında paralel yürütme ve çapraz model ailesiyle otomatik kör denetim.
4. **Ölçülebilir AI Lab Ortamı:** Her koşunun telemetrisini yerel SQLite'ta biriktirmek, A/B (gölge) testleri yapmak ve veriyi insan onaylı politika önerilerine dönüştürmek.
5. **Sağlayıcıdan Bağımsız İşletim Sistemi:** Ana ajan (Planner) dahil hiçbir katmanın tek bir markaya bağımlı olmaması.

---

## 2. Temel Mimari Kararlar (ADR Özeti)

* **Desen — Ephemeral Orchestrator–Worker–Verifier:** Kullanıcı yalnızca Ana Ajan ile konuşur. Ana ajan işi böler, raporları okur, asla "kirli işe" (kod düzenleme, uzun log tarama) girmez. Alt ajanlar paralel çalışır, standart raporunu bırakır ve ölür. Düzeltme gerekirse eski ajan uyandırılmaz, taze bir alt ajan gönderilir.
* **Çekirdek Ayrımı — Deterministik Çekirdek vs. Değiştirilebilir Beyin:** İş kuyruğu, `git worktree`, bütçe, zaman aşımı ve devre kesici tamamen deterministik Python koduyla (0 token) yönetilir. LLM'ler yalnızca Kara Tahta (`.aios/` + SQLite) üzerinden kendi bağlam dilimini okuyup karar/kod üretir.
* **Maliyet Modeli — Sıfır API Maliyeti (CLI-First + Local Runtime):** Varsayılan sürücüler resmi abonelik CLI'ları (`claude -p`, `codex exec`, `gemini -p` / Antigravity) ve yerel OpenAI-uyumlu HTTP sunucularıdır (Ollama, MLX, llama.cpp).
* **Çekirdek Dili — Python (`uv`):** `Pydantic v2` ile tek kaynaktan JSON Schema üretimi, `asyncio` ile I/O alt süreç yönetimi ve AI Lab analitik ekosistemine doğal uyum.
* **Arayüz ve Dağıtım — Saf Kabuk (Thin Tauri Shell) + Python Headless Daemon:**
  * Günlük kullanımda bağımsız, koyu temalı, düşük bellekli bir **Tauri v2 masaüstü uygulaması** (System Tray + yerel OS bildirimleri) olarak çalışır.
  * Rust katmanında **sıfır iş mantığı** vardır; arayüz Python Daemon ile standart `127.0.0.1:7337` HTTP + WebSocket üzerinden konuşur.
  * Bu sayede pencere kapansa da görevler arka planda kesintisiz sürer ve tarayıcı erişimi ücretsiz yan özellik olarak kalır.

---

## 3. Teknoloji Yığını

| Katman | Teknoloji / Araç | Gerekçe |
| :--- | :--- | :--- |
| **Paket & Ortam** | `uv` + `pyproject.toml` | Hızlı, deterministik kilit dosyası ve kolay açık kaynak kurulumu |
| **Çekirdek & Süreçler** | Python 3.12+, `asyncio` | Paralel CLI alt süreçleri, semaforlar, PGID süreç temizliği |
| **Kontrat & Şema** | `Pydantic v2` | Katı doğrulama + CLI'lara doğrudan `--output-schema` / `--json-schema` üretimi |
| **Daemon API** | `FastAPI` + `WebSocket` | İnce istemci iletişimi ve otomatik OpenAPI -> TypeScript tip üretimi |
| **Bellek & AI Lab** | `SQLite` (WAL modu) | Sıfır kurulum, tek dosya taşınabilirlik, paralel okuma/yazma güvenliği |
| **Yerel Model İstemcisi** | `httpx` (Async) | Ollama / MLX / llama.cpp yerel sunucularına düşük gecikmeli bağlantı |
| **Arayüz (UI)** | `Vite` + `React` + `TypeScript` + `Tailwind` | Hızlı geliştirme, zengin diff ve AI Lab görselleştirme |
| **Masaüstü Kabuğu** | `Tauri v2` (Thin Shell) | Native WebView (düşük RAM), System Tray, OS bildirimleri, Daemon boot |
| **Kalite Kapıları** | `ruff`, `pyright`, `pytest` | Statik tip güvenliği ve 0 maliyetli Mock çekirdek testleri |

---

## 4. Yol Haritası ve MVP Sınırları

| Bileşen | v0.1 — Çalışan Çekirdek (MVP) | v0.2 — Optimizasyon & AI Lab | v0.3+ — Ekosistem |
| :--- | :--- | :--- | :--- |
| **Orkestratör** | Çift katmanlı durum makinesi, paralel/sıralı görevler, Fast Path, Turn-Level Checkpoint | Tam DAG yürütme, akıllı yeniden planlama | Eklenti mimarisi, özel iş akışı şablonları |
| **Sürücüler** | 2 Bulut CLI (`claude_cli`, `codex_cli`) + 1 Yerel (`local_http`), semafor & circuit breaker | 3. Bulut sürücüsü (Gemini CLI / Antigravity adaptörü) | Topluluk katkısı için opsiyonel API sürücüleri |
| **İzolasyon** | Repo dışında `~/.aios/worktrees/`, `scope_guard`, sıralı entegrasyon | `tree-sitter` AST sembol haritası ile otomatik bağlam dilimleme | Çoklu repo desteği |
| **Doğrulama** | Deterministik kapı (lint/typecheck/test) + yerel hata sıkıştırma + çapraz aile kör denetimi | Değişen satır etkisine göre dinamik denetleyici seçimi | Çoklu hakem (multi-verifier) oylaması |
| **AI Lab** | `lab.db` eksiksiz telemetri kaydı + temel istatistik tablosu | **A/B Gölge Modu** + **Lab Advisor** (doğal dil yorum + insan onaylı `routing_policy.yaml` diff) | Hata kümeleme, paylaşılabilir benchmark export |
| **Arayüz** | Thin Tauri + 3 ekran (Workspace, Audit/Diff, temel Lab tablosu) | Lab Advisor etkileşimli yama onay ekranı + opsiyonel FastMCP köprüsü | Bağımsız tek-tık installer / sidecar paketleme |

**v0.1 Bitti Sayılma Kriteri (Definition of Done):** Gerçek bir projede 2–3 dosyaya dokunan bir özelliğin masaüstü uygulamasından tek istekle verilmesi; plan onayından sonra paralel `git worktree` işçilerinin kodu yazması, test kapısından geçmesi, farklı bir model ailesinin `git diff`'i denetlemesi, kullanıcı onayıyla ana dala birleşmesi ve koşu telemetrisinin `lab.db`'de görünmesi.

---

## 5. Çift Katmanlı Durum Makinesi ve Değişmez Kurallar

### A. Koşu Durum Makinesi (`RunState`)
```text
[INTAKE] ──► [TRIAGING (Yerel LLM)]
                  │
                  ├── (Basit / Tek dosya) ──► [FAST_PATH] ──────────────────┐
                  │                                                         │
                  └── (Çok parçalı) ──► [PLANNING (Ana Ajan)]               │
                                              │                             │
                                              ▼                             │
                                   [AWAITING_PLAN_APPROVAL] ◄── (Revizyon)  │
                                              │                             │
                                         (Onaylandı)                        │
                                              ▼                             │
                                  [EXECUTING_TASKS (Paralel)]               │
                                              │                             │
                                     (Tüm görevler PASS)                    │
                                              ▼                             │
                                 [INTEGRATING (Son Kapı)]     ◄─────────────┘
                                              │
                                              ▼
                                  [AWAITING_MERGE_APPROVAL]
                                              │
                                         (Onaylandı)
                                              ▼
                                         [COMPLETED]
```

### B. Alt Görev Durum Makinesi (`TaskState`) — Token-Optimize Kontrol Döngüsü

Şemadaki desen aynen korunur (işçi raporunu verir ve ölür; denetimi her zaman **yeni** bir alt ajan yapar; düzeltme gerekirse yine **yeni** alt ajan gider). Değişen tek şey, işçi ile denetleyici arasındaki **kontrol döngüsünün** pahalı LLM çağrısına ancak gerçekten gerektiğinde ulaşmasıdır.

```text
[PENDING] ──► [WORKTREE_READY + CHECKPOINT] ──► [WORKING (Geçici İşçi)]
                                                         │ (Rapor & Ölüm)
                                                         ▼
                                     K0 [PRECHECK]  — 0 token ────────────────┐
                                        rapor blocked? / boş diff? /           │
                                        önceki denemeyle aynı diff? /          │
                                        scope ihlali?                          │
                                                         │ (temiz)             │
                                                         ▼                     │
                                     K1 [AUTOFIX]   — 0 token                  │
                                        project.yaml → autofix komutları       │
                                                         ▼                     │
                                     K2 [GATE_CHECKING] — 0 token              │
                                        ucuzdan pahalıya, ilk hatada dur;      │
                                        baseline'da zaten kırık olanlar düşülür│
                                          │ (FAIL)               │ (PASS)      │
                                          ▼                      ▼             │
                      K3 [COMPRESSING_ERR]          K4 [VERIFY_TIER]           │
                         1) deterministik ayrıştırıcı   SKIP  → doğrudan STAGING
                         2) yerel LLM (yalnız ayrışmazsa)  LIGHT → yerel/ucuz çapraz aile
                         3) son 40 satır                FULL  → bulut çapraz aile
                                          │             (delta modu: yalnız önceki
                                          │              bulgular + artımlı diff)
                                          │                  │REJECT   │APPROVE
                                          ▼                  ▼         ▼
                                     K5 [RETRY_CHECK] ◄──────┘   [STAGING] ──► [APPROVED]
                                      │            │
                      (deneme < max,  │            │ (deneme == max / aynı parmak izi /
                       yeni parmak izi)            │  altyapı hatası / işçi blocked)
                                      ▼            ▼
                     Taze işçi + FixPacket      [ESCALATED] ◄─────────────────┘
                     (kontrat + ≤15 satır özet       (İnsan müdahalesi)
                      + yalnız blocker/major)
```

**Staging ve hata yayılımı (Faz 6B, ADR-005):**
* `STAGING`: onaylanan görevin (SKIP kademesi ya da denetçi onayı) tek commit'i koşunun kalıcı
  staging dalına (`aios/<run_id>/_staging`) koşu başına tek kilit altında uygulanır. Staging HEAD
  (`RunSnapshot.staging_head`, yalnız doğrulanmış HEAD) görevin tabanıysa fast-forward, değilse
  tek commit cherry-pick. Başarı → `APPROVED`
  ("staging'e indi"); boş pick → `integration.skipped_empty` uyarısı ile `APPROVED`; çakışma →
  pick geri alınır, staging değişmez, `ESCALATED(integration_conflict)`. ff olmayan her
  uygulamadan sonra staging'de TAM kapı koşar; kırmızıysa staging önceki doğrulanmış HEAD'e döner,
  görev `ESCALATED(integration_gate_failed)` (kapı altyapı hatasıysa `ESCALATED(infra)`, staging yine
  geri alınır). `staging_head` yalnız başarılı uygulama + gerekiyorsa yeşil kapıdan sonra ilerler;
  görevler ve yeniden denemeler yalnız ondan (staging kilidi altında) dallanır. Görev kapısının
  izlenen (ve gitignore'lanmamış izlenmeyen) dosyalarda yaptığı değişiklikler commit'ten önce geri
  alınır (uyarı `gate_modified_tracked`; autofix değişiklikleri korunur). İçerik çakışması dışı
  uygulama hatası ve görev commit'inin yazılamaması (`WorkCommitError`) `ESCALATED(infra)`'dır.
  `APPROVED`'a yalnız `STAGING`'den girilir. `STAGING → {APPROVED, ESCALATED, INTERRUPTED}`.
  Staging'de düşen görev yeniden denenirken güncel `staging_head`'den yeniden açılır, eski commit
  temizse taşınır (ADR-005 D9).
* `BLOCKED_UPSTREAM`: `PENDING` görevin
  herhangi bir atası `ESCALATED` ise ya da `ESCALATED`'dan yeniden deneniyor ve henüz `APPROVED`
  değilse görev bu duruma alınır (`TaskRecord.blocked_by` = engelleyen kök atalar). Engelleyen
  atalarının tümü `APPROVED` olunca `PENDING`'e döner; herhangi bir ata `SKIPPED` olunca `SKIPPED`.
  `BLOCKED_UPSTREAM → {PENDING, SKIPPED, INTERRUPTED}`.
  Grafın bağımsız dalları çalışmaya devam eder.

### C. Kontrol Döngüsü Token Kuralları (v0.1'de zorunlu)

| # | Kural | Neyi kurtarır |
|---|---|---|
| K0 | **Precheck:** `blocked`/`needs_clarification` raporu doğrudan `ESCALATED` olur (yeniden deneme tokenı harcanmaz); boş diff yeniden denemeye, önceki denemeyle **aynı diff hash'i** `no_progress` ile `ESCALATED`'a gider; scope ihlali kapıdan önce yakalanır. | Anlamsız gate + denetleyici çağrıları |
| K1 | **Autofix:** `project.yaml → autofix` (ör. `ruff --fix`, formatter) kapıdan önce deterministik koşar. | Yalnızca biçim/lint hatası için açılan düzeltme işçileri |
| K2 | **Fail-fast + Baseline:** Kapılar ucuzdan pahalıya sıralı, ilk zorunlu hatada durur. Taban commit'te kapı `(base_sha, gates_hash)` başına bir kez koşulur (önbellek) — yalnız `HEAD == base_commit` olan temiz ağaçta: olağan ıskada işçiden önce yeni açılmış görev worktree'si, uygun ağaç yoksa geçici `_baseline` worktree'si (ADR-001 K2, ADR-002 §10); işçinin hata kümesi taban hatalarının alt kümesiyse **geçti** sayılır. | Önceden var olan hataları kovalayan işçiler |
| K3 | **Deterministik sıkıştırma önce:** pytest/ruff/pyright/tsc çıktıları regex ile ayrıştırılır, satır numarasız **parmak izi** üretilir. Yerel LLM yalnızca ayrıştırılamayan loglar için; o da yoksa son 40 satır. | Yerel model gecikmesi, bulut tokenı |
| K4 | **Kademeli denetim (risk tabanlı):** `critical_paths` dokunuşu → FULL; yalnız doküman ya da `skip_categories` + küçük diff → SKIP; küçük `light_categories` diff → LIGHT (yerel/ucuz model, yine çapraz aile); aksi → FULL. Denetleyiciye yalnızca kabul kriterleri + `git diff -U3` (+ diffstat) gider, `diff_char_budget` ile sınırlıdır; en fazla `max_findings` adet **yalnız blocker/major** bulgu istenir. | Denetleyici giriş/çıkış tokenları |
| K5 | **Delta yeniden denetim:** Ret sonrası yeni denetleyici tüm diff'i baştan okumaz; önceki blocker/major bulgular kontrol listesi + önceki denemeden bu yana artımlı diff alır. Kademe hiçbir zaman düşmez. | Tekrar denetim maliyeti |
| K6 | **FixPacket:** Taze düzeltme işçisi sohbet geçmişi değil; kontrat + ≤15 satırlık hata özeti + `focus_files` + checkpoint ref'i alır. Altyapı hatası (komut yok, zaman aşımı) model hatası sayılmaz → doğrudan `ESCALATED`. Şema/zaman aşımı hatasında sonraki deneme yedek profile geçer. | Bağlam şişmesi ve boşa denemeler |

Her karar `ExecutionTelemetry.verify_tier` ve `compressor` alanlarıyla `lab.db`'ye yazılır; böylece v0.2'de Lab Advisor SKIP/LIGHT kademelerinin kaçırdığı hataları (sonradan geri alınan merge'ler) ölçüp eşikleri insan onaylı diff olarak önerebilir.

Saf karar mantığı: `daemon/src/aios_daemon/core/control_loop.py` ve `core/failure_digest.py` (I/O yok, LLM yok, birim testli). ADR: `docs/adr/001-token-optimize-kontrol-dongusu.md`.

### 6 Değişmez Mühendislik Kuralı (Invariants)
1. **Ölü İşçi Kuralı:** Düzeltme turunda eski işçinin sohbet geçmişi asla canlandırılmaz; sıfır bağlamla taze işçi gider.
2. **Adım Bazlı Checkpoint:** Her `WORKING` turundan önce worktree içinde hafif Git snapshot alınır.
3. **Sert Deneme Tavanı (`max_attempts = 2`):** Sonsuz ping-pong döngüsünü önlemek için toplam 2 başarısız denemede (ilk deneme + 1 düzeltme) görev `ESCALATED` olur ve OS bildirimi atılır. Aynı hata parmak izi (fingerprint) iki kez görülürse veya hata altyapı kaynaklıysa tavan beklenmeden erken `ESCALATED` olunur.
4. **Çakışmasız Paralellik (Disjoint Ownership):** Paralel çalışan iki görev aynı `allowed_paths` dosya yollarına sahip olamaz; çakışan görevler otomatik sıralı (`depends_on`) işaretlenir. Eklenen otomatik kenarlar gizli kalmaz: `RunSnapshot.auto_edges` (`DependencyEdge{from_task, to_task, patterns}`) ve `plan.proposed` olay yükünde kullanıcıya plan onayından önce gösterilir (ADR-005 D7).
5. **Staging ve Son Kapı:** Onaylanan her görev anında koşunun staging dalına uygulanır (ff ya da tek commit cherry-pick); ff olmayan her uygulamadan sonra ve koşu sonunda bir kez daha staging HEAD'inde tüm kapı (baseline = `base_commit`) koşulur. Bağımlı görevler güncel **doğrulanmış** staging HEAD'inden (`RunSnapshot.staging_head`) açılır. **Değişmez S:** `staging_head`'in zorunlu kapı hata kümesi her an `baseline(base_commit)` hata kümesinin alt kümesidir; `ff` adımı kapıların hermetik olduğunu (sonucun yalnız izlenen içeriğe bağlı olduğunu) varsayar (ADR-005 D4).
6. **Açılışta Çöp Toplama (Startup Reconciliation):** Daemon her başladığında yarım kalmış koşuları `INTERRUPTED` işaretler ve sahipsiz worktree/PID'leri temizler.

---

## 6. Pydantic v2 Veri Sözleşmeleri (Blackboard ABI)

```python
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field

class TaskContract(BaseModel):
    task_id: str
    title: str
    objective: str
    depends_on: list[str] = Field(default_factory=list)
    context_files: list[str]
    allowed_paths: list[str]
    acceptance_criteria: list[str]
    task_category: Literal["feature", "bugfix", "refactor", "test", "docs", "chore"]
    assigned_profile: str
    max_attempts: int = 2          # toplam deneme tavanı (ilk deneme dahil)
    timeout_sec: int = 300

class WorkerReport(BaseModel):
    task_id: str
    attempt: int
    status: Literal["completed", "blocked", "needs_clarification"]
    summary: str = Field(max_length=800)
    modified_files: list[str]
    decisions_made: list[str]
    known_risks: list[str] = Field(default_factory=list)
    block_reason: str | None = None

class GateCheckItem(BaseModel):
    name: Literal["build", "lint", "typecheck", "test"]
    command: str
    passed: bool
    duration_ms: int
    raw_log_path: str

class GateResult(BaseModel):
    task_id: str
    attempt: int
    all_passed: bool
    checks: list[GateCheckItem]
    compressed_failure_summary: str | None = None

class ReviewFinding(BaseModel):
    severity: Literal["blocker", "major", "minor", "nit"]
    file_path: str
    line_hint: int | None = None
    issue: str
    suggested_fix: str

class VerifierVerdict(BaseModel):
    task_id: str
    attempt: int
    verdict: Literal["approve", "request_changes"]
    confidence: float = Field(ge=0.0, le=1.0)
    criteria_met: list[CriterionCheck]
    findings: list[ReviewFinding] = Field(default_factory=list)
    summary: str = Field(max_length=600)

class ExecutionTelemetry(BaseModel):
    event_id: str
    run_id: str
    task_id: str | None = None
    project_name: str
    project_lang: str
    role: Literal["triage", "planner", "worker", "compressor", "verifier"]
    task_category: str
    attempt: int
    provider: str
    model_family: str
    model_name: str
    started_at: datetime
    duration_ms: int
    prompt_chars: int
    tokens_in: int | None = None
    tokens_out: int | None = None
    lines_added: int = 0
    lines_deleted: int = 0
    process_exit_code: int
    schema_valid: bool
    gate_passed: bool | None = None
    verifier_approved: bool | None = None
    verify_tier: Literal["skip", "light", "full"] | None = None
    compressor: Literal["deterministic", "local_llm", "tail"] | None = None
    failure_tag: Literal[
        "none", "quota_limit", "timeout", "schema_error",
        "scope_violation", "gate_fail", "verifier_reject",
        "no_progress", "infra_error", "worker_blocked"
    ] = "none"
```

---

## 7. Olay Protokolü ve REST Komutları

> **Faz 7.5 notu:** ASK/DESIGN oturumlarının akışı `OSEvent`'ten **ayrı** `SessionEvent` zarfı ve `/ws/sessions/{id}` ile taşınır; `OSEvent` ve `/ws/events` değişmez ([ADR-008](adr/008-ask-design-oturumlari.md) D10).

Pencere kapanıp açıldığında durum kaybını önlemek için **Snapshot + Monotonik `seq_id` WebSocket Akışı** kullanılır (`GET /api/runs/{id}/snapshot` + `ws://127.0.0.1:7337/ws/runs/{id}?after_seq=N`).

```python
class OSEvent(BaseModel):
    seq_id: int
    timestamp: datetime
    run_id: str
    task_id: str | None = None
    event_type: Literal[
        "run.state_changed", "plan.proposed", "task.state_changed",
        "task.progress", "gate.completed", "verifier.completed",
        "quota.circuit_opened", "run.ready_to_merge", "run.escalation_needed",
        "run.completed", "run.interrupted", "integration.skipped_empty"
    ]
    payload: dict
```

**Faz 6B olay yükleri (ADR-005):** `plan.proposed` yükü çekirdeğin eklediği otomatik sıralama
kenarlarını `auto_edges: [{from_task, to_task, patterns}]` olarak taşır (planlayıcının
`PlanProposal` şeması değişmez). Staging'de koşan kapıların `gate.completed` yükü
`scope: "staging"` taşır (bugünkü `"integration"` değerinin yerini alır): uygulama sonrası kapı
olay düzeyinde görevin `task_id`'siyle, koşu sonundaki son kapı `task_id`'siz yayınlanır. Görev
worktree'sindeki kapının yükü değişmez. `task.state_changed`
yeni durumları (`STAGING`, `BLOCKED_UPSTREAM`) taşır; hedef `BLOCKED_UPSTREAM` iken yükte
`blocked_by` (engelleyen kök atalar) bulunur. Durum değişmeden yalnız `blocked_by` değişirse aynı
olay `from == to == "BLOCKED_UPSTREAM"` ile yeniden yayınlanır (yeni olay türü yok); `PENDING`'e
dönüşte `blocked_by: []`. UI yükü idempotent uygular (ADR-005 D8). Görev kapısı izlenen dosya
değiştirdiğinde `task.progress` uyarısı `gate_modified_tracked` yayınlanır (ADR-005 D4).

**6 Deterministik REST Komutu:**
* `POST /api/runs` — Yeni görev başlatır.
* `POST /api/runs/{id}/plan/approve` — Planı (varsa model override'larıyla) onaylar.
* `POST /api/runs/{id}/plan/revise` — Ana ajandan plan revizyonu ister.
* `POST /api/runs/{id}/tasks/{tid}/resolve` — `ESCALATED` görevi çözer (yeniden dene / model değiştir / atla).
* `POST /api/runs/{id}/merge` — Değişiklikleri ana dala birleştirir ve worktree'leri temizler.
* `POST /api/runs/{id}/abort` — Alt süreç gruplarını (`os.killpg`) sonlandırır ve temizlik yapar.

**Karar kuralları:** terminal (COMPLETED/ABORTED) koşuya her karar, `abort` dahil, 409 `conflict` döner. Birleştirme sürerken (merge kararı kabul edildi, sonuç gelmedi) ikinci `merge` ve `abort` 409 `conflict` alır. Daemon kapanışı yürüyen `merge_into_base`'i yarıda kesmez: en çok 30 sn bitmesi beklenir (kullanıcı reposunda `index.lock` kalmasın), başarılıysa COMPLETED kaydedilir. **Bu süreçte yürümeyen koşular** (yeniden başlatma sonrası ESCALATED/INTERRUPTED): snapshot 200; `abort` runs.db'de ABORTED + `run.state_changed` olayı yazar, sonra worktree/dal/checkpoint temizliği `--force` OLMADAN yapılır (git reddederse worktree bırakılır, `task.progress` uyarısı `kept_worktrees`); **görev eskalasyonlu ESCALATED koşuda** `retry_escalated`/`switch_profile_retry`/`skip_task` koşuyu kalıcı kayıttan yeniden devralır (`Orchestrator.adopt_run`, ADR-005 değişiklik 2026-12-16; worktree yoksa 409 `worktree_missing`, proje yoksa 409 `project_unavailable`); diğer kararlar 409 `run_not_resumable`. Canlı koşuda `abort` da aynı `--force`'suz temizliği kullanır; `--force` yalnız daemon'a ait ağaçlarda — geçici baseline ağacı ve koşunun `_staging` ağacı — kullanılır (ADR-002 §6, §10; ADR-005 D10).

**Küresel olay akışı `GET /ws/events`** (Faz 5, masaüstü bildirimleri; ayrıntı ADR-003 §8,
uygulama `api/ws_events.py`): `ws://127.0.0.1:7337/ws/events?token=T[&after_seq=N][&types=a,b]`.
* Parametreler: `token` zorunlu (REST ile aynı oturum token'ı); `after_seq` (int ≥ 0) isteğe bağlı;
  `types` virgülle ayrılmış `event_type` listesi, isteğe bağlı (yalnız bunlar gönderilir, geçmiş dahil).
* **hello:** `after_seq` yoksa ilk mesaj `{"type":"hello","last_seq":M}` (M = o anki en büyük
  küresel `seq_id`), ardından yalnız `seq_id > M` olaylar; geçmiş gönderilmez. `after_seq` varsa
  hello yok: önce `seq_id > after_seq` geçmişi (sayfalı), sonra canlı olaylar.
* Tüm koşuların olayları tek bağlantıdan, boşluksuz/tekrarsız ve `seq_id` artan sırada akar
  (`/ws/runs` ile aynı `stream_events` uygulaması).
* **ping:** boşta 20 sn'de bir `{"type":"ping","last_seq":N}`; N son GÖNDERİLEN olay (süzülen türler
  ilerletmez), yeniden bağlanırken `after_seq=N` güvenlidir. `event_type` alanı olmayan mesajlar
  (hello/ping) olay değildir.
* **Kapanış kodları:** el sıkışma reddi — yanlış/eksik token, yabancı Host/Origin ve geçersiz
  `after_seq` (negatif/sayı değil) — accept'ten önce kapatılır: sunucu **HTTP 403** döner,
  tarayıcı/WKWebView istemcisi **1006** görür (1008 değil). Accept sonrası: bilinmeyen/boş `types`
  → **1008** `unknown_event_type`; daemon hazır değil → **1011**; istemci geride kaldı, kuyruk taştı →
  **1013** (son `seq_id` ile `after_seq` vererek yeniden bağlan; kayıp yok).

`POST /api/runs` gövdesi `{project_id, request}`'tir: koşu yalnız **kayıtlı** bir projede başlar, serbest repo yolu kabul edilmez.

**Proje kaydı uçları** (runs.db `projects` tablosu; koşu → proje eşlemesi `run_projects`):
* `GET /api/projects` / `GET /api/projects/{id}` — kayıtlı projeler (`ProjectInfo{id, name, path, added_at}`).
* `POST /api/projects` — `{path, name?}`. Yol mutlak olmalı, symlink'ler çözülür; var olan bir git reposunun **kök** dizini olmalı; `/`, ev dizini, `~/.aios` ve worktree kökü (ya da bunları kapsayan dizinler) reddedilir (422); aynı gerçek yol ikinci kez 409.
* `DELETE /api/projects/{id}` — yalnız kaydı siler (repo/worktree'ye dokunmaz); etkin (terminal/INTERRUPTED olmayan) koşusu varsa 409 `project_busy` (yeniden başlatma sonrası ESCALATED kalan koşu da sayılır; `abort` ile ABORTED olunca proje serbest kalır). `start_run` ile silme aynı proje kilidi altında sıralanır: başlatılmakta olan koşu silmeyi 409'a düşürür.
* `GET /api/health` — token'sız; yalnız `{"status":"ok","mode":"setup"|"normal"}` döner (ADR-009 D8). Kurulum modunda (config.yaml yok) yalnız bu uç ve `/api/system/*` çalışır; diğer HTTP uçları/WS **503 `setup_required`** (geçiş başarısızsa `setup_failed`). `GET /api/system/doctor` (`DoctorReport`), `POST /api/system/bootstrap` (`BootstrapResult`; güvenlik reddi 409 `unsafe_home`; kurulum modunda başarıyla süreç içi normal moda geçirir, host/port/token_path/aios_home farkı → `restart_required`), `POST /api/projects/init` (`ProjectInitResult`; 400 `invalid_project`/`not_git_repo`, 403 `forbidden_path`/`unsafe_target`, 500 `init_failed`; başarıda projeyi kaydeder) — hepsi token/Origin/Host korumalı. CLI: `aios doctor|init|bootstrap|serve` (`cli.py`).

**Yerel güvenlik modeli (Faz 4):**
* **Yalnız loopback:** daemon `127.0.0.1`'e bağlanır; `daemon.host` loopback değilse açılış reddedilir.
* **Tek örnek kilidi:** lifespan'ın EN BAŞINDA (reconcile ve token yazımından önce) `~/.aios/daemon.lock` (aios_home altında) üzerinde `flock(LOCK_EX|LOCK_NB)` alınır; alınamazsa açılış `DaemonAlreadyRunning` ile reddedilir ve runs.db/token'a dokunulmaz (ikinci örnek birincinin koşularını INTERRUPTED yapamaz, token'ını ezemez/silemez). Kilit kapanışta bırakılır; dosya silinmez.
* **Oturum token'ı:** her açılışta `secrets.token_urlsafe(32)` üretilir, `~/.aios/daemon.token`'a 0600 izinle atomik yazılır, kapanışta silinir. REST: `Authorization: Bearer <token>`; WS: `?token=<token>` sorgu parametresi. Karşılaştırma sabit zamanlıdır. **Günlükte maskeleme:** `access_log=False` yetmez — uvicorn WS el sıkışmasını (`"WebSocket /ws/runs/…?token=…" [accepted]`) `uvicorn.error`'a INFO yazar. Bu yüzden `uvicorn.error` ve `uvicorn.access` günlükçülerine (ve uvicorn işleyicilerine) `TokenRedactFilter` takılır: `token=<değer>` → `token=***` (hem `msg` hem `args`). Gerçek uvicorn ile test edilir (`tests/api/test_log_redaction.py`).
* **Host beyaz listesi** (`127.0.0.1:<port>`, `localhost:<port>`) DNS rebinding'e karşı (yanlış Host → 400); **Origin beyaz listesi** (`daemon.allowed_origins`, varsayılan Vite dev + `tauri://localhost`) REST ve WS için (yabancı Origin → 403); CORS yalnız bu origin'lere. Origin başlığı olmayan istemciler (CLI/curl) yalnız token ile kabul edilir.
* Hata gövdesi her zaman `ApiError{code, message}`. Yalnız alan istisnaları (`contracts/errors.py`) eşlenir: `RunNotFound`/`ProjectNotFound`/`TaskNotFound`→404 `not_found`, `DecisionRejected`/`InvalidTransition`→409 `conflict`, `RunNotResumable`→409 `run_not_resumable`, `PlanError`→422 `plan_invalid`, `ConfigError`→422 `config_invalid`. Çıplak `KeyError`/`ValueError` (pydantic `ValidationError`, `JSONDecodeError` dahil) ve diğer her şey 500 `internal_error` döner ve `logger.exception` ile günlüğe yazılır (ayrıntı istemciye gitmez).
* Orkestratör **proje başınadır** (`Orchestrator` bir `ProjectConfig` ve repoya bağlı `WorktreeManager` ister); `api/hub.py::OrchestratorHub` bunları ilk ihtiyaçta kurar, havuz/politika/depolar paylaşılır. Açılışta yarım koşular projeden bağımsız bir kez INTERRUPTED yapılır (kayıtlı proje olmasa da), sahipsiz worktree GC'si proje başına çalışır.

---

## 8. Sürücü Katmanı (`ProviderAdapter` & `ProviderPool`)

* **Yetenek Matrisi (`AdapterCapabilities`):** `can_edit_files`, `supports_readonly_sandbox`, `supports_json_schema`, `reports_exact_tokens`, `model_family`.
* **Salt Okunur Denetim:** `verifier` rolü her zaman `mode="read_only"` ile çağrılır.
* **Eşzamanlılık ve Devre Kesici:** `ProviderPool`, sağlayıcı başına `asyncio.Semaphore` tutar; kota sinyali (`429` / `usage limit`) geldiğinde sağlayıcıyı soğumaya (`open`) alır ve otomatik yedek sürücüye geçer. Faz 6C ([ADR-006](adr/006-google-surucu-kalici-devre-kesici.md) D3–D9) ile:
  * **Durum makinesi** `closed → open → half_open → closed|open` saf `drivers/circuit.py`'dedir; havuz bellekte sağlayıcı başına bir `ProviderHealth` tutar (süreç içinde tek doğruluk kaynağı) ve duvar saatini yalnız enjekte edilen `now`'dan okur (`registry.build_pool(now=…)`; aynı saat Google sürücüsünün `quota_resets_at` hesabına da geçer). Monotonik `clock` parametresi kaldırıldı.
  * **İki kota türü** (`InvokeResult.quota_scope`): `rate` (RPM) → geri çekilme `min(60·2^(n−1), 120)`; `window` (günlük/pencere) → `cooldown_on_quota_sec`; tür belirsiz → `min(60·2^(n−1), cooldown_on_quota_sec)` (60, 120, … 900). Sağlayıcının bildirdiği `quota_resets_at` her türde alt sınırdır; tek üst sınır saat sıçraması kırpması (7 gün). `unavailable` 60 s, `auth_error` süresiz (elle sıfırlama ya da yeniden başlatmada K3).
  * **Yarı açık:** süre dolunca (tembel `tick`) yalnız **tek** deneme çağrısı geçer; eşzamanlı diğer çağrılar `devre yarı açık (deneme sürüyor)` ile atlanıp yedeğe gider. Deneme yedek türünde biterse `open` (n+1), değilse `closed` (sayaç 0). Devre açılmadan önce başlamış eski çağrılar devreyi kapatamaz/sayacı artıramaz.
  * **Yalıtım reddi:** sürücünün `workspace_refusal(workdir)` sonucu doluysa (Gemini: worktree'de `.gemini`/`.agents`/`.env`/`.geminiignore`) aday çağrılmadan atlanır (`pool.fallback`, `reason: "workspace_refusal"`); devreye dokunulmaz.
  * **Olaylar:** `quota.circuit_opened` / `pool.circuit_opened|half_open|closed` / `pool.health_persist_failed` yükleri `state`, `quota_scope`, `cooldown_until`, `consecutive_failures` taşır; koşu akışına köprülenir (`OSEvent` tür listesi değişmedi). Küresel durum REST'tedir: `GET /api/providers/health` (`server_time` + sağlayıcı başına görünüm: `state`, `reason`, `cooldown_until`, `cooldown_remaining_sec`, `permanent`, `active`, `binary_found`) ve `POST /api/providers/{p}/reset`. UI üst çubuğu (`ProviderHealthBar`) 30 s yoklama + olayla anında yenileme yapar.
* **Süreç ve Ortam Güvenliği:** Alt süreçler `start_new_session=True` ile kendi PGID'sinde açılır (sıfır zombi süreç); Daemon başlarken `$SHELL -lc 'env'` ile kullanıcının gerçek `PATH` değerini yakalar (GUI `PATH` körlüğünü çözer).
* **Faz 2 Notları:**
  * `VerifierVerdict.criteria_met` artık `list[CriterionCheck]`'tir (strict JSON Schema serbest anahtarlı objeye izin vermez).
  * Claude CLI'da `--bare` kullanılmaz (OAuth yerine API anahtarı ister; sıfır-API-maliyet ihlali); `--restricted` kullanılır.
  * Worker'lara Bash verilmez; testleri deterministik kapı (gate) koşturur.
  * Havuz yedeğe yalnız `quota_limit` / `auth_error` / `unavailable` hatalarında geçer.
  * Yerel modeller dosya düzenleyemez; `docs`/`chore` → `coder_light` (Sonnet) profiline yönlenir (Faz 3 kararı).
  * Codex CLI bayrakları henüz canlı doğrulanmadı.
  * Codex `can_edit_files=False`: `workspace-write` sandbox'ı kabuk komutu çalıştırabilir ve bu "worker'lara Bash verilmez" kuralıyla çelişir; bu yüzden yalnız `read_only`/`text_only` rolde (denetçi/triage) kullanılır. Kabuksuz düzenleme modu canlı doğrulanınca açılacaktır. Havuz `workspace_write` isteğinde `require_edit` uygular; yetenek reddi (`crash`) devre açmaz.
* **Faz 6C — Google (Gemini CLI) sürücüsü** (`drivers/google_cli.py`, `driver: "google_gemini_cli"`, `model_family="google"`; ADR-006 D1, D2, D4):
  * Yalnız okuma kipleri (K1): planlayıcı/denetçi/mimar/triage; `can_edit_files=False`, `workspace_write` reddedilir. Her çağrıda ikiliden hemen sonra zorunlu güvenlik argümanları eklenir: `--approval-mode plan --skip-trust -e none --allowed-mcp-server-names __aios_none__` (kullanıcı `gemini_extensions`/`gemini_mcp_servers`'a ad yazarsa `-e <ad>`/`--allowed-mcp-server-names <ad>`).
  * `command_template` sabit dilbilgisine tabidir (`{binary}` + `{model}` zorunlu yuva + `{output_format}`/`-p` metni; konumsal öğe, yuva dışı bayrak ve güvenlik bayrağı yasak). İstem asla argv'ye girmez, stdin'den gider. `parser_mode`: `stream_json` (varsayılan) / `json` / `text` (token bilgisi yok, sayı uydurulmaz).
  * Çalışma alanı yalıtımı: `--skip-trust` worktree ayarlarını yüklediği için `.gemini`/`.agents`/`.env`/`.geminiignore` bulunan alanda gemini hiç başlatılmaz (havuz yedeğe geçer); ortamdan K1'i ya da repo yalıtımını delen `GEMINI_*` değişkenleri kaldırılır. Kişisel `~/.gemini` ayarları açıktır; plan reddini ezebilecek kullanıcı izinleri (`tools.allowed`, `policyPaths`, `policies/*.toml`) yalnız uyarı (`task.progress`) üretir.
  * Hata sınıflandırması (DOĞRULANMADI metinler): RPM → `quota_limit`/`rate`, günlük → `window`, diğer 429 → tür belirsiz; kimlik → `auth_error`; ikili yok → `unavailable`; `retryDelay`/"retry in N s" → `quota_resets_at`. CLI kurulu değilse açılış reddedilmez; `binary_found` REST'te görünür (`{binary} --version`, açılışta arka planda, 5 dk TTL).

---

## 8b. Faz 3 Kararları

* **Koşu durumu `~/.aios/runs.db`'de** (ayrı SQLite); `lab.db` yalnız analitik/telemetri içindir. Faz 6C: sağlayıcı sağlığı da operasyonel durumdur ve runs.db'dedir (göç 3, `provider_health(provider PK, state, reason, quota_scope, cooldown_until, consecutive_failures, last_error, opened_at, updated_at)`, upsert; satırlar silinmez). Açılış sırası: kilit → yapılandırma → RunStore/LabStore → havuz (`persistence=RunStore`) → `load_health` (süresi geçmiş `open` ve süresiz auth `open` → `half_open`) → `flush`. Doğrulanamayan (bozuk) satır açılışı engellemez: uyarı günlüğe yazılır, sağlayıcı temiz `closed` başlar, ilk geçişte üzerine yazılır. lab.db göç 2: `telemetry.profile_name` (mimar ↔ planlayıcı ayrımı).
* **Entegrasyonda `base_moved` → `ESCALATED`:** kullanıcıya sorulur, otomatik rebase yapılmaz.
* **`docs`/`chore` → Sonnet** (`coder_light`); yerel model kurulu değil, hiçbir varsayılan profil ona bağımlı değildir. `validate_cross`, worker'a yönlenen her profilin zincirinde dosya düzenleyebilen (`claude_code_cli`) sağlayıcı bulunmasını zorlar.
* **Açılışta yarım koşular** `INTERRUPTED` durumuna alınır; `EscalationReason`: blocked, no_progress, infra, repeated_fingerprint, max_attempts, base_moved, worktree_dirty, integration_conflict, integration_gate_failed, plan_invalid, no_approved_tasks. Her eskalasyonun bir nedeni vardır (`None` yok).
* **Durum tablosu eklemeleri:** `AWAITING_MERGE_APPROVAL → ESCALATED` (base_moved / worktree_dirty). `WORKING → RETRY_CHECK` (sürücü hatası) ve `PRECHECK → RETRY_CHECK` (boş diff / scope ihlali): hak varsa taze işçi, yoksa `max_attempts`/`repeated_fingerprint` ile `ESCALATED`. Sürücü hatası ve scope ihlalinde çalışma ağacı hem yeniden denemeden hem eskalasyondan önce son checkpoint'e döndürülür.
* **K6 yedeğe geçiş:** `switch_to_fallback` (timeout / schema_error / crash) → sonraki deneme profil zincirinde başarısız adaydan sonraki adaylarla yapılır; zincirde aday kalmadıysa aynı zincir kullanılır.
* **Bağımlılık atlanırsa** (`skip_task`) bağımlı görevler de zincirleme `SKIPPED` olur; bağımlılığı `ESCALATED` olan görev insan kararına dek `BLOCKED_UPSTREAM` durumunda (`blocked_by` ile) bekler (ADR-005 D8; Faz 6B öncesi koşularda `PENDING`); ata yeniden denenirken de engel sürer, tüm engelleyen atalar `APPROVED` olunca `PENDING`'e döner. Koşu sonundaki staging kapısı kırmızıysa suçlanacak görev yoktur: koşu `ESCALATED` (`integration_gate_failed` ya da `infra`) olur ve yalnız `abort` kabul edilir (ADR-005 D6). Bir görev coroutine'i çökerse çalışan diğer görevler iptal edilip `INTERRUPTED` olur, koşu `infra` ile `ESCALATED` olur.
* **Kararlar tek seferliktir:** işlenmemiş bir karar varken ya da koşu karar beklemiyorken gelen `resolve` `ValueError` ile reddedilir; koşu durumu değişmez.
* `core/state_machine.py`, `core/router.py` ve `core/dag.py` (Faz 6B, ADR-005 D7; asyncio da yok) de `control_loop.py` gibi saf kalır (I/O, LLM, saat, rastgelelik yok).
* `drivers/circuit.py` (Faz 6C, ADR-006 D5) devre kesici durum geçişleri için saf kalır: I/O, LLM, saat okuma, rastgelelik, asyncio yok; yalnız `contracts/`. Duvar saati yalnız `ProviderPool`'a enjekte edilen `now` ile okunur.

* **Lab (Faz 7, [ADR-007](adr/007-golge-ab-istatistik-lab-danismani.md)):**
  * `lab/stats.py` (saf, 0 token): `lab.db`'den `StatsInput` → `LabStatsSnapshot` (ilk geçiş başarısı/FPY, Parity, Wilson aralığı, McNemar, kademe kaçırma, devre özeti); `n < min_samples_display` dilim "az veri". Aynı girdi aynı `snapshot_hash`.
  * `lab/advisor.py` (saf, 0 token): kurallar R1–R4 → `AdvisorReport` (`report_id` girdi + parametre özetinden türetilir, idempotent). `max_attempts`, `require_cross_family`, `block_on_severities` ve `lab_experiments` asla önerilmez; `n < min_samples_advise` dilimden öneri yok. Birlikte uygulanması gereken öneriler `group_id` taşır.
  * `lab/policy_patch.py` (saf) + `lab/policy_manager.py` (G/Ç): `ruamel.yaml` ile yorum koruyan yama, atomik yazma, `<aios_home>/policy_history/` yedekleri (`0600`/`0700`), iyimser kilit (`base_revision` + `base_sha256`; uyuşmazlık 409), her yazım `runs.db policy_revisions`'a yeni revizyon (`lab-vN`; geri alma da yeni revizyon). Onaylanan politika `hub.set_policy` ile **yeni** koşulara geçer; süren koşu `_Run.policy` anlık görüntüsüyle biter.
  * `drivers/priority.py` + `ProviderPool.invoke(lane=…)`: gölge kanal yalnız `max_concurrency-1` yuvaya girebilir, bekleyen birincil varken yuva alamaz.
  * `lab/shadow_policy.py` (saf) örnekleme kararı (deterministik, tuz dosyası `<aios_home>/lab_salt`); `core/shadow_runner.py` gölge çalıştırıcı: yalnız sistem boştayken, yeni birincil iş gelince önalım; `_lab/` ağacı + `refs/aios/lab/*` ile staging/base'e hiç yazmadan aday işçi + aynı denetçi (≤ 2 çağrı), telemetri `lane="shadow"`; günlük tavan `shadow_max_per_day`, kota hatasında o gün durur.
  * `api/routes_lab.py` (token korumalı): `GET /api/lab/{models,executions,stats,shadow,shadow/status,policy,policy/revisions,advisor/reports/{id}}`, `POST /api/lab/{shadow/toggle,advisor/analyze,policy/apply,policy/rollback/{rev}}`. Bloklayıcı dosya/SQLite işi `asyncio.to_thread`; devre olayları `api/circuit_writer.py` kuyruğuyla yazılır; hata gövdelerinde dosya yolları maskelenir (`api/errors.mask_paths`).
  * UI: Lab ekranı sekmeleri Genel / İstatistik / Gölge / Danışman (`ui/src/screens/Lab.tsx`, `screens/lab/*`); yazan işlemler `ConfirmDialog` ile açık onay ister, iyimser kilidin tabanı onaydan hemen önce taze `GET /api/lab/policy` ile okunur; "hepsini uygula" yoktur.
  * `lab.db` göç 3 (`lane`, `task_outcomes`, `shadow_experiments`, `circuit_events`, `advisor_reports`), `runs.db` göç 4 (`policy_revisions`).
  * Uçtan uca doğrulama: `daemon/tests/e2e/test_e2e_shadow.py`, `test_e2e_lab_advisor.py`.

---

## 8c. Faz 7.5: ASK ve DESIGN Oturumları ([ADR-008](adr/008-ask-design-oturumlari.md))

BUILD'in yanına iki **kod yazmayan** mod eklendi. Oturum (`Session`) bir `Run` değildir: worktree açmaz, orkestratör durum makinesine girmez, yalnız `text_only`/`read_only` kipinde çağrı yapar (`workspace_write` hiçbir yolda üretilmez).

* **ASK:** kayıtlı bir projeye salt okunur kod soru-cevabı. Bağlam = AST dilimi (`context/`, 0 token; gizli desen, `protected_paths` ve `.gitignore` dosyaları süzülür) + modelin salt okunur araçları (claude `read_only`: Read/Grep/Glob, çalışma dizini proje kökü). Gizli dosya desenleri claude'a `--disallowedTools Read(**/<desen>)` (`InvokeRequest.deny_read_globs`) olarak iletilir; `ask_tools=false` iken `text_only` + nötr dizin. Gemini `workspace_refusal` sessizce düşmez, `turn_failed` olur.
* **DESIGN:** repo gerektirmeyen tasarım atölyesi. Ham sohbet yerine **Karar Defteri** (`DecisionLedger`: kararlar, reddedilenler, açık sorular, revize kararlar, aktif spec) taşınır; bulut istemi = defter + son 3 tur. Defter, her 4 kullanıcı turunda ve model ailesi değişiminde arka planda ucuz bir modelle (haiku) sıkıştırılır; hata/kota durumunda son 6 turluk kayan pencereye düşülür, oturum kesilmez. Her revizyon saklanır ve geri alınabilir. Model oturum içinde değiştirilebilir; sessiz yedek yoktur (kota → `turn_failed`).
* **Çapraz aile eleştirisi:** eleştirmen daima aktif modelden **farklı** aileden seçilir (yalnız defteri görür, ham sohbeti değil); aynı aile kalırsa 409 `no_cross_family`. Bulgular tek tek "Karar Defterine İşle" ile yeni defter revizyonuna dönüşür.
* **Promote → BUILD:** iki aşamalı ve açık onaylıdır. `promote/prepare` hiçbir şey yazmaz, plan döner; `promote/confirm` hedef dizini (boşsa `git init` + ilk commit, `project.yaml`) hazırlar, spec'i `.aios/specs/<ad>.md` olarak yazar (mevcut repoda commit atılmaz), isteğe bağlı projeyi kaydeder ve `RunStarter` portu üzerinden BUILD koşusunu başlatır; `sessions.promoted_run_id` bağlanır, ikinci Promote 409. `session/` `core/`'u import etmez; `RunStarter`/`ProjectRegistrar` portları yalnız `api/session_wiring.py`'de `OrchestratorHub`/`ProjectRegistry` üstüne bağlanır.
* **Depo:** ayrı `~/.aios/sessions.db` (SQLite WAL, `0600`; oturumlar, turlar, defter + revizyonlar, eleştiri kartları, kalıcı `session_events` seq'i, maliyet için `session_calls`). `lab.db` ve `runs.db` değişmez; taslak spec'ler `~/.aios/drafts/<oturum>/` (`0700`). Açılışta `streaming` kalıntısı turlar `interrupted`/`daemon_restart` olur; kapanışta uçuştaki turlar iptal edilir.
* **Uçlar (hepsi token korumalı, yabancı Origin reddedilir):** `POST/GET /api/sessions`, `GET/PATCH/DELETE /api/sessions/{id}`, `GET /api/sessions/usage`, `GET .../snapshot`, `GET/POST .../turns` (202), `POST .../turns/cancel`, `PATCH .../model`, `GET .../ledger`, `GET .../ledger/revisions`, `POST .../ledger/revert`, `POST .../critique` (202), `POST .../critiques/{id}/apply`, `POST .../promote/prepare`, `POST .../promote/confirm`. Canlı akış: `ws://127.0.0.1:7337/ws/sessions/{id}?since_seq=N&token=...` — `SessionEvent` zarfı (`hello`/`ping` ve `session.turn_started`, `session.message_delta`, `session.turn_completed`, `session.turn_failed`, `session.ledger_updated`, `session.critique_ready`, `session.model_changed`, `session.limit_warning`). Kalıcı olaylar `seq` taşır ve yeniden bağlanmada boşluksuz/tekrarsız yeniden oynatılır; `message_delta` geçicidir (`seq=null`), uçuştaki tur için `offset` + delta halkasıyla devam eder. `OSEvent` ve `/ws/events` değişmez.
* **Arayüz:** tek sekme, üç mod: başlıkta **Ask | Design | Build** anahtarı (`ui/src/App.tsx`). Ask/Design `ui/src/screens/session/*` (oturum listesi, sohbet, defter paneli, eleştiri kartı, Promote iletişim kutusu; `ui/src/api/sessionWs.ts` reducer'ı bayat snapshot ve delta boşluğunu yönetir); Build mevcut ekran. Rust/Tauri koduna dokunulmadı.
* **Uçtan uca doğrulama:** `daemon/tests/e2e/test_e2e_sessions.py` (sahte `claude` CLI ile ASK, DESIGN → eleştiri → Promote → BUILD koşusu, yeniden başlatma, token).

---

## 9. Üç Katmanlı Yapılandırma Şablonları

### A. `~/.aios/config.yaml` (Makine Altyapısı — AI Lab dokunmaz)
Güncel şablon: `daemon/config_templates/app.yaml` (Faz 6C alanları orada yorumlarıyla). Aşağıdaki
özet, Faz 6C'nin opsiyonel Google sağlayıcısını içerir.
```yaml
version: 1
daemon:
  host: "127.0.0.1"
  port: 7337
  worktree_root: "~/.aios/worktrees"
  lab_db_path: "~/.aios/lab.db"

providers:
  claude_cli:
    driver: "claude_code_cli"
    binary: "claude"
    max_concurrency: 2
    cooldown_on_quota_sec: 900
    models: { fable: "claude-fable-5-2", opus: "claude-opus-5-5", sonnet: "claude-sonnet-5-5" }
  codex_cli:
    driver: "openai_codex_cli"
    binary: "codex"
    max_concurrency: 2
    cooldown_on_quota_sec: 900
    models: { default: "gpt-5.3-codex" }
  # google_cli:                       # opsiyonel (ADR-006); yalnız okuma kipleri
  #   driver: "google_gemini_cli"
  #   binary: "gemini"
  #   parser_mode: "stream_json"      # stream_json | json | text
  #   max_concurrency: 1
  #   cooldown_on_quota_sec: 900      # window kotası; tür belirsizde geri çekilme tavanı
  #   rate_backoff_base_sec: 60       # RPM: 60 → 120 s
  #   rate_backoff_max_sec: 120
  #   models: { pro: "gemini-2.5-pro", flash: "gemini-2.5-flash" }
  #   gemini_extensions: []           # boş → -e none
  #   gemini_mcp_servers: []          # boş → hiçbir MCP sunucusu
  local_ollama:
    driver: "openai_compatible_http"
    base_url: "http://127.0.0.1:11434/v1"
    max_concurrency: 1
    models: { fast: "qwen2.5-coder:7b", balanced: "qwen2.5-coder:14b" }
```

Yerel HTTP sağlayıcılarında isteğe bağlı `thinking: false` isteğe `reasoning_effort: none`,
`thinking: true` ise `reasoning_effort: medium` ekler. Sunucu ve model bu seçeneği desteklemelidir.
`max_tokens: 256` gibi pozitif bir tam sayı, düşünme dahil çıktı bütçesini sınırlar. Bütçe
dolarsa JSON yarım kalabilir. Belirtilmeyen ayarlar için sunucunun varsayılanları geçerlidir.
Sağlayıcı güncellenirken gönderilmeyen değerler korunur, açık `null` değeri ayarı kaldırır.

### B. `~/.aios/routing_policy.yaml` (Yönlendirme Politikası — AI Lab diff önerebilir)
```yaml
version: 1
policy_revision: "manual-v1"
profiles:
  triage:                    # yerel model kurulana dek Claude (haiku); yerel sağlayıcı opsiyonel
    primary: { provider: "claude_cli", model: "haiku" }
    fallback: []
  coder_light:               # docs/chore: Sonnet
    primary: { provider: "claude_cli", model: "sonnet" }
    fallback: []
  err_compressor:
    primary: { provider: "local_ollama", model: "fast" }
    fallback: []
  planner_default:
    primary: { provider: "claude_cli", model: "fable" }   # şemadaki "Ana agent: Fable (bazen Opus)"
    fallback: [{ provider: "codex_cli", model: "default" }]
  architect_wide_context:    # Faz 6C (ADR-006 D10): complex triage ya da dosya > architect_min_files
    primary: { provider: "claude_cli", model: "opus" }  # google_cli açıksa: google_cli/pro + Claude yedek
    fallback: []
    context_budget_chars: 400000       # 6A dilimleyici repo haritası bütçesi (yalnız mimar okur)
  coder_standard:
    primary: { provider: "claude_cli", model: "sonnet" }
    fallback: [{ provider: "codex_cli", model: "default" }]
  coder_reasoning:
    primary: { provider: "codex_cli", model: "default" }
    fallback: [{ provider: "claude_cli", model: "opus" }]
  verifier_light:            # küçük/düşük riskli diff'ler
    candidates:
      - { provider: "local_ollama", model: "balanced" }
      - { provider: "codex_cli", model: "default" }
  verifier_full:             # büyük, kritik veya rededilmiş diff'ler
    candidates:
      - { provider: "codex_cli", model: "default" }
      - { provider: "claude_cli", model: "sonnet" }

routing_rules:
  fast_path_max_files: 1
  architect_min_files: 8      # Faz 6C: tahmini dosya > 8 → architect_wide_context
  by_category:
    feature: "coder_standard"
    bugfix: "coder_reasoning"
    refactor: "coder_standard"
    test: "coder_standard"
    docs: "coder_light"
    chore: "coder_light"

verification:
  require_cross_family: true          # router, işçiyle aynı model_family'yi her kademede eler
  block_on_severities: ["blocker", "major"]
  max_attempts: 2
  # Kontrol döngüsü kademe eşikleri (bkz. Bölüm 5.C)
  skip_categories: ["docs", "chore"]
  skip_max_changed_lines: 40
  light_categories: ["test", "refactor", "docs", "chore"]
  light_max_changed_lines: 120
  max_findings: 5
  diff_char_budget: 24000

lab_experiments:               # Faz 7 (ADR-007): danışman bu bölümü asla değiştirmez
  shadow_enabled: false        # yalnız Lab > Gölge anahtarıyla (onaylı, yedekli) açılır
  shadow_sample_rate: 0.0
  shadow_max_per_day: 3        # UTC günü başına en çok deney (deney başına ≤ 2 LLM çağrısı)
  shadow_categories: [test, refactor, docs, chore]
  shadow_max_changed_lines: 200
  min_samples_display: 10      # altında dilim "az veri"
  min_samples_advise: 20       # altındaki dilimden öneri üretilmez
  candidates: []               # dosya düzenleyebilen sağlayıcı/model adayları
```

### C. `<proje>/.aios/project.yaml` (Repo Kontratı)
```yaml
project_name: "ornek-proje"
primary_language: "python"
base_branch: "main"
context_file: ".aios/context.md"
protected_paths: [".env*", ".aios/project.yaml"]
critical_paths: ["src/**/auth/**", "migrations/**"]   # her zaman FULL denetim
max_parallel_tasks: 3                                # aynı anda aktif görev (ADR-005 D11)
autofix:                                             # 0 token: kapıdan önce koşar
  - "uv run ruff check --fix ."
  - "uv run ruff format ."
gates:                                               # ucuzdan pahalıya, ilk hatada durur
  - { name: "lint", command: "uv run ruff check .", required: true }
  - { name: "typecheck", command: "uv run pyright", required: true }
  - { name: "test", command: "uv run pytest -q", required: true }
```

---

## 10. Monorepo Yapısı ve Bağımlılık Kuralı

```text
personal-ai-os/
├── CLAUDE.md                        # Kodlama ajanları için değişmez mimari kurallar
├── docs/ARCHITECTURE.md             # Bu doküman
├── daemon/                          # Python Headless OS Çekirdeği (uv)
│   └── src/aios_daemon/
│       ├── contracts/               # Sadece Pydantic v2 şemaları (0 I/O, 0 iç import)
│       ├── config/                  # YAML loader & login-shell env_resolver
│       ├── core/                    # state_machine, orchestrator, router, gate_runner
│       ├── workspace/               # worktree, scope_guard, integrator
│       ├── drivers/                 # base, pool, claude_cli, codex_cli, local_http
│       ├── lab/                     # store/run_store (SQLite WAL), stats, advisor, policy_patch, shadow_policy (saf), policy_manager (G/Ç)
│       ├── context/                 # tree-sitter AST bağlam dilimleyici (v0.2, ADR-004; 0 token)
│       ├── session/                 # ASK/DESIGN oturumları (Faz 7.5, ADR-008): ask_runner, service, ledger*, critique, promoter, store (sessions.db); core/ ile kardeş
│       ├── system/                  # doctor/init/bootstrap (Faz 8, ADR-009): report, detect (saf), ports, doctor, initializer, bootstrap; core/ ile kardeş
│       ├── cli.py                   # `aios` giriş katmanı (doctor/init/bootstrap/serve; ADR-009); API tarafı: api/routes_system.py + api/runtime.py (kurulum modu, AppRuntime)
│       └── api/                     # FastAPI server, routes, WebSocket event_bus
├── ui/                              # Vite + React + TypeScript + Tailwind (Build 3 ekran + Ask/Design oturum ekranı; mod anahtarı)
└── desktop/                         # Thin Tauri v2 kabuğu (pencere, tray, daemon_boot.rs)
```

**Tek Yönlü Import Hiyerarşisi:**
`contracts/  ◄──  config/, workspace/, drivers/, lab/  ◄──  core/  ◄──  api/`

`context/` (v0.2) yalnızca `contracts/`, `osutil/` ve tree-sitter kullanır; LLM çağrısı yapmaz: `contracts/  ◄──  config/, workspace/, drivers/, lab/, context/  ◄──  core/  ◄──  api/`. Ayrıntı: [ADR-004](adr/004-ast-baglam-dilimleyici.md), plan: [plan-v0.2.md](plan-v0.2.md).

`session/` (Faz 7.5, ASK & DESIGN oturumları; `sessions.db`, `/api/sessions`, `/ws/sessions`; bkz. §8c) `core/` ile **kardeştir**: `... ◄──  core/  ◄──  api/` ve `... ◄──  session/  ◄──  api/`; ikisi birbirini import etmez, BUILD'e bağ yalnız `api/`'de bağlanan portlarla kurulur. Ayrıntı ve kurallar: [ADR-008](adr/008-ask-design-oturumlari.md).

`system/` (Faz 8, ADR-009: `aios doctor`, `aios init`, bootstrap/kurulum modu; `/api/system/*`) `core/` ve `session/` ile **kardeştir**: `... ◄──  system/  ◄──  api/`. `aios_daemon/cli.py` (`aios` komutu) en üst giriş katmanıdır: `system/`, `config/`, `contracts/`, `osutil/` import eder; `api/`, `core/`, `session/` import etmez; kimse `cli`'yi import etmez. `system/` yalnız `contracts/`, `osutil/`, `config/`, `workspace/git`+`globs` import eder; `core/`, `session/`, `lab/`, `api/`, `context/` ve `drivers/` import etmez. Ayrıntı: [ADR-009](adr/009-sistem-teshis-init-arayuz.md).

---

## 11. v0.1 Uygulama Fazları (Claude Code Çalışma Planı)

1. **Faz 0 — İskelet & Anayasa:** Monorepo dizinleri, `uv` kurulumu, `CLAUDE.md`, `contracts/` Pydantic şemaları. *(Kapı: `ruff`, `pyright`, `pytest` yeşil)*
2. **Faz 1 — İzolasyon & Lab Deposu:** `workspace/` (`git worktree`, checkpoint, `scope_guard`, `integrator`) + `lab/store.py` (SQLite WAL). *(Kapı: geçici git reposunda 2 paralel worktree entegrasyon testi)*
3. **Faz 2 — Sürücüler & Havuz:** `MockAdapter`, `LocalHTTPAdapter`, `ClaudeCLIAdapter`, `CodexCLIAdapter` + `ProviderPool`. *(Kapı: JSON şema smoke testleri ve kota fallback testi)*
4. **Faz 3 — Orkestratör Çekirdeği:** `core/` (Durum makinesi, router, deterministik kapı, yerel hata sıkıştırıcı, çapraz denetim, açılış çöp temizleyici). *(Kapı: Mock sürücülerle %100 uçtan uca test)*
5. **Faz 4 — FastAPI + Thin UI:** `api/` (6 REST komutu + `seq_id` WS) + `ui/` (Workspace, Audit/Diff, temel Lab tablosu). *(Kapı: tarayıcıdan gerçek görev koşusu ve merge)*
6. **Faz 5 — Saf Tauri Kabuğu:** `desktop/` (Tauri v2 pencere, System Tray, OS bildirimleri, `daemon_boot.rs`). *(Kapı: masaüstü uygulaması açılır, pencere kapansa da görev arka planda bitip bildirim atar)*

**Faz 5 durumu — tamamlandı.** Tauri v2 ince kabuk (`desktop/`): pencere (kapat = gizle), sistem
tepsisi, OS bildirimleri (webview'dan, `/ws/events` kaynaklı), `daemon_boot.rs` ile daemon
başlatma/durdurma (`external` daemon'a dokunulmaz), webview onaylı çıkış (`QuitGuard` + ack kuralı).
Rust'ta iş mantığı yoktur; capability yalnız `main` penceresine 10 izin verir. Sözleşme ve
kararlar: [ADR-003](adr/003-tauri-ince-kabuk.md). Derleme/çalıştırma: README.

Bilinen sınırlamalar (kabul edildi):
* Dock "Çık", oturum kapatma ve dış `quit` Apple olayı (`terminate:`) **onay sormaz**; ama
  uygulamanın başlattığı daemon `RunEvent::Exit`'te 35 sn grace ile **temiz kapanır** (yarım koşular
  sonraki açılışta INTERRUPTED olur).
* Uygulama SIGKILL ile öldürülür ya da çökerse daemon (ayrı `setsid` süreç grubu) **yetim kalabilir**;
  sonraki açılış onu `external` olarak bulur, elle durdurulması gerekir.
* Cross-family (çapraz aile) denetim ertelendi; tek sağlayıcı (Claude).
* `.app` derleme anında gömülen repo yoluna (`<repo>/daemon`, `uv` ile) bağlıdır: daemon paketlenmez,
  uygulama yalnız bu repoyu içeren makinede çalışır (imzasız, yalnız `--debug`, macOS arm64).

**Faz 6B durumu — tamamlandı (v0.2, `docs/plan-v0.2.md` §6.2).** Tam DAG yürütücüsü (saf
`core/dag.py`, `max_parallel_tasks`, görünür otomatik kenarlar), ephemeral staging dalı
(`aios/<run_id>/_staging`, uygulama sonrası staging kapısı, son TAM kapı) ve `BLOCKED_UPSTREAM`
hata yayılımı. Kararlar: [ADR-005](adr/005-dag-staging.md). DoD (elmas `W1 → [W2, W3] → W4`, W1
hatasında yalnız soy `BLOCKED_UPSTREAM`): `daemon/tests/e2e/test_e2e_dag.py`.

**Faz 6C durumu — tamamlandı (v0.2, `docs/plan-v0.2.md` §6.3).** Kararlar:
[ADR-006](adr/006-google-surucu-kalici-devre-kesici.md) (ayrıntılar §8, §8b, §9). DoD 1–5 kapalı;
E (UI, c08599b/4f0e6a8) ve G (2190b12) sonrası daemon, ui + `gen:types:check` ve desktop kapıları
yeşil.
* **Sağlayıcı bağlama ve Antigravity CLI** (ADR-011, [adr/011](adr/011-saglayici-baglama-antigravity.md)):
  kullanıcının `config.yaml`'ı yeniden yazılmaz; arayüzden eklenen sağlayıcılar
  `~/.aios/providers.local.yaml` katmanına (atomik, 0600) yazılır ve `load_app_config` tarafından
  birleştirilir (ad çakışmasında `config.yaml` kazanır). `GET /api/system/providers/detect`,
  `GET|POST /api/system/providers`, `DELETE /api/system/providers/{ad}`,
  `POST /api/system/providers/{ad}/check` (0 token; kurulum modunda da açık). Gemini CLI kişisel
  Google hesaplarına hizmet vermediği için yeni sürücü `google_antigravity_cli` (`drivers/antigravity_cli.py`,
  ikili `agy`): yalnız okuma rolleri; `text_only` boş geçici cwd, `read_only` sonradan çalışma ağacı
  doğrulaması (değişirse politika ihlali). `google_gemini_cli` (ücretli API anahtarı) aynen çalışır.
* **Google (Gemini CLI) sürücüsü** (`drivers/google_cli.py`): yalnız okuma kipleri, zorunlu
  güvenlik argümanları, sabit şablon dilbilgisi, istem stdin'de, çalışma alanı yalıtımı;
  sahte ikiliyle smoke + uçtan uca (`daemon/tests/e2e/test_e2e_google.py`). Bayrak/çıktı
  şekilleri canlı doğrulanana dek DOĞRULANMADI (`AIOS_LIVE=1` canlı smoke opsiyonel).
* **Kalıcı devre kesici:** saf `drivers/circuit.py`, runs.db `provider_health`, iki kota türü
  (rate/window), yarı açık tek deneme, yeniden başlatmada korunan `cooldown_until`
  (`daemon/tests/e2e/test_e2e_provider_health.py`).
* **`architect_wide_context` profili:** complex triage ya da tahmini dosya > 8 iken planlayıcının
  yerine 6A dilimleyicinin repo haritasıyla (gizli dosyalar süzülür; bütçe 400 000 karakter);
  telemetride `profile_name` (lab.db göç 2) (`daemon/tests/e2e/test_e2e_architect.py`).
* **Sağlık REST'i ve UI çubuğu:** `GET /api/providers/health`, `POST /api/providers/{p}/reset`,
  üst çubukta `ProviderHealthBar` (geri sayım `server_time`'a göre, auth için "Sıfırla").

**Faz 7 durumu — tamamlandı (v0.2, `docs/plan-v0.2.md` Faz 7).** Kararlar:
[ADR-007](adr/007-golge-ab-istatistik-lab-danismani.md) (gölge A/B yalnız boşta ve önalımlı,
işçi + aynı denetçiyle değerlendirme, 0 token istatistik/danışman, insan onaylı politika yazımı).
B0, A, P, C, V, S, D, E ve G adımları uygulandı; bileşen özeti §8b "Lab" maddesinde, adım adım
durum ve DoD eşlemesi ADR-007 "Uygulama durumu"nda.

---

## 12. `CLAUDE.md` İçin Hazır Mimari Kurallar

Implementasyona başlarken reponun kökündeki `CLAUDE.md` dosyasına şu kuralları doğrudan ekleyebilirsin:
* `contracts/` altındaki dosyalar hiçbir iç modülü import edemez.
* `core/` asla `api/` veya somut sürücü (`claude_cli.py` vb.) import edemez; yalnızca `ProviderAdapter` ve `ProviderPool` ile konuşur.
* `drivers/circuit.py` (devre kesici durum geçişleri) saf kalır: I/O, LLM, saat okuma (`now` parametre alır), rastgelelik ve asyncio yok; yalnız `contracts/` ([ADR-006](adr/006-google-surucu-kalici-devre-kesici.md) D5).
* `desktop/` (Rust/Tauri) içine hiçbir orkestrasyon, Git veya ajan mantığı yazılmaz.
* Tüm `git worktree` dizinleri mutlaka hedef reponun dışına (`~/.aios/worktrees/`) açılır.
* Alt süreçlerde `stdout` ve `stderr` asla birleştirilmez; her alt süreç `start_new_session=True` ile açılır.
* Yeni bir faz başlatılmadan önce mevcut fazın `ruff`, `pyright` ve `pytest` kapıları yeşil olmalıdır.
### AI Lab yerel model karşılaştırması (v1)

`GET /api/lab/benchmarks` yapılandırılmış yerel Ollama etiketlerini, çalışma durumunu ve son
20 tamamlanmış karşılaştırmayı döndürür. `POST /api/lab/benchmarks` gövdesi örneğin
`{"models":["qwen3.5:4b","qwen3.5:9b"],"suite":"engineering50"}` olabilir. Yalnızca yerel 11434 portundaki
bir veya iki kayıtlı modeli kabul eder. Aynı anda tek karşılaştırma yapılır. Seçili
modeller önceden yüklüyse boşaltılır. Başka model yüklüyse 409 döner. Bu sırada
aynı sunucuda başka iş başlatılmamalıdır.

Varsayılan `quick` paketi önceki üç soruyu ve puanlama yöntemini korur. Eski kayıtlar da
bu pakete aittir. `engineering50` on kategoride beşer kısa mühendislik sorusu içerir.
Cevaplar baş ve son boşlukları silinip `casefold` uygulandıktan sonra birebir karşılaştırılır.
Bu iki pakette kod çalıştırılmaz. GET yanıtında `completed` ve `total` tüm seçili modeller için
ilerlemeyi gösterir. Koşu bitince bu sayaçlar sıfırlanır.

Yükleme süresi ayrı tutulur. Her model sırayla belleğe alınır, seçilen soruları yanıtlar
ve bellekten çıkarılır. Bu iki paket için AIOS yerel HTTP sürücüsü, JSON şeması, düşünme kapalı, en çok
256 çıktı tokenı ve soru başına 120 saniye zaman aşımı kullanılır. Bağlam uzunluğu ve
örnekleme ayarları Ollama varsayılanlarına bağlıdır. Hatalı yanıt ile çağrı hatası
ayrı gösterilir. Her soru bir kez sorulduğundan bu ölçümler genel doğruluk tahmini
değildir. Sonuçlar lab.db yanında `benchmarks-v1.json` dosyasına atomik yazılır.
Yönlendirme, danışman ve gölge A/B istatistiklerine katılmaz.

`python12` paketinde altı Python fonksiyonu yazılır ve altı hatalı fonksiyon düzeltilir.
Düşünme kapalıdır. Her görevde tek deneme yapılır ve en fazla 768 çıktı tokenı kullanılır.
Yanıt doğrudan kod metnidir. Varsa Markdown kod bloğu ayıklanır. Yalnızca bu pakette
model kodu çalıştırılır. Docker ve yerelde `python:3.12-slim` imajı gereklidir.
Doğrulayıcı geçici, ağsız ve salt okunur bir konteyner kullanır. Altyapı hatası 503 döndürür.
Modelin görmediği beş örneğin tümü geçerse görev başarılıdır. Test sayıları
`tests_passed` ve `tests_total` alanlarında yer alır. Test süresi `test_ms`, model süresi
`duration_ms` alanında ayrı tutulur. Geçmiş, üretilen kodla birlikte eski sürümlerle uyum için
`benchmarks-python-v1.json` dosyasına yazılır. GET iki geçmişten en yeni 20 koşuyu gösterir.
