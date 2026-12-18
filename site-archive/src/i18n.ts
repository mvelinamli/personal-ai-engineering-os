type Dict = Record<string, string>;

import { storyEn, storyTr } from "./story-i18n";

export const en: Dict = {
  ...storyEn,
  "feat.title": "Features",
  "feat.lead": "Everything runs locally on loopback. No hosted service, no API keys.",
  "f.pool.t": "Multi-provider pool", "f.pool.d": "Drivers are the official subscription CLIs (claude, codex and a Google CLI) behind a ProviderPool with a persistent circuit breaker, so a failing provider is skipped instead of retried forever.",
  "f.local.t": "Local models", "f.local.d": "Any OpenAI-compatible local server works as a driver: Ollama, llama.cpp, LM Studio and others.",
  "f.lab.t": "AI Lab", "f.lab.d": "Telemetry in a local SQLite file, optional shadow A/B experiments and a deterministic statistics advisor. Routing policy changes are written only as diffs you approve.",
  "f.sess.t": "Ask and Design sessions", "f.sess.d": "Read-only code Q&A with AST context, and a repository-independent design workshop where a different model family critiques the design. Promote a design to a Build run.",
  "f.ide.t": "IDE-style layout", "f.ide.d": "Activity bar, side panel, editor tabs, bottom panel, a persistent agent panel and a status bar. Files are read-only; it runs next to your IDE.",
  "f.desk.t": "Desktop app", "f.desk.d": "A thin Tauri shell that starts and stops the daemon for you. Currently macOS arm64, unsigned, debug builds only.",
  "f.doc.t": "0-token doctor", "f.doc.d": "aios doctor diagnoses your environment and driver status without calling any LLM. aios init registers a project and never commits or overwrites by default.",
  "f.sec.t": "Local and private", "f.sec.d": "The daemon binds to loopback only, every request needs a per-start bearer token, and worktrees live outside your repository.",
  "gal.title": "The real app",
  "gal.lead": "Screenshots use a scripted stand-in for the provider CLI, so no real LLM was involved.",
  "gal.ide": "Main IDE view: activity bar, file tree, an open file tab, agent panel and status bar.",
  "gal.run": "Merge approval for a finished run: the staged diff, gate result and Merge / Reject actions.",
  "gal.lab": "AI Lab: per-model statistics and run history; shadow A/B and advisor tabs.",
  "gal.palette": "Command palette (Cmd+K / Ctrl+K).",
  "gal.search": "Search panel: project-wide results, each opening at its line.",
  "gal.settings": "Settings / System health: environment diagnosis and driver status.",
  "gal.close": "Close",
  "arch.title": "Architecture",
  "arch.lead": "Dependencies point one way only. The desktop shell contains no orchestration logic.",
  "arch.ui": "UI (React) / Desktop shell (Tauri)", "arch.api": "daemon api (FastAPI)",
  "arch.core": "core: control loop, DAG, router", "arch.session": "session: ASK / DESIGN", "arch.system": "system: doctor, init, bootstrap",
  "arch.drv": "drivers: ProviderAdapter, ProviderPool, circuit breaker", "arch.ws": "workspace: git worktrees", "arch.ctx": "context: AST slicer",
  "arch.cli": "Provider CLIs: claude, codex, Google CLI", "arch.local": "Local OpenAI-compatible server",
  "arch.link": "REST + WebSocket, loopback",
  "arch.note": "Details in docs/ARCHITECTURE.md. The architecture documents and ADRs are written in Turkish.",
  "start.title": "Get started",
  "start.lead": "Requires git 2.30+, Python 3.12+ with uv, Node.js 20+, and at least one driver: a logged-in claude or codex CLI, a Google CLI (such as the Antigravity CLI), or a local OpenAI-compatible server such as Ollama.",
  "start.cli": "Daemon and UI",
  "start.add": "Add a project",
  "start.desk": "Desktop app (macOS)",
  "start.note": "If ~/.aios/config.yaml does not exist, the daemon starts in setup mode and the UI offers a one-click bootstrap. You can also try it without any LLM using the built-in mock driver; see the README.",
  "start.copy": "Copy", "start.copied": "Copied",
  "disc": "aios is an independent open-source orchestration layer. It does not bundle, resell or bypass any third-party AI service. You invoke official CLI tools under your own accounts and terms of service, alongside local open-weight models.",
  "foot.license": "MIT License", "foot.repo": "GitHub repository", "foot.docs": "Documentation", "foot.top": "Back to top",
  "lang.label": "Language", "lang.switch": "Switch language",
};

export const tr: Dict = {
  ...storyTr,
  "feat.title": "Özellikler",
  "feat.lead": "Her şey loopback üzerinde yerelde çalışır. Barındırılan hizmet yok, API anahtarı yok.",
  "f.pool.t": "Çok sağlayıcılı havuz", "f.pool.d": "Sürücüler resmî abonelik CLI'larıdır (claude, codex ve bir Google CLI'ı). Kalıcı devre kesicili bir ProviderPool arkasında çalışır; hata veren sağlayıcı sonsuza dek denenmek yerine atlanır.",
  "f.local.t": "Yerel modeller", "f.local.d": "OpenAI uyumlu her yerel sunucu sürücü olarak çalışır: Ollama, llama.cpp, LM Studio ve diğerleri.",
  "f.lab.t": "AI Lab", "f.lab.d": "Yerel bir SQLite dosyasında telemetri, isteğe bağlı gölge A/B deneyleri ve deterministik bir istatistik danışmanı. Yönlendirme politikası değişiklikleri yalnızca onayladığınız diff olarak yazılır.",
  "f.sess.t": "Ask ve Design oturumları", "f.sess.d": "AST bağlamıyla salt okunur kod soru-cevabı ve farklı bir model ailesinin tasarımı eleştirdiği, depodan bağımsız bir tasarım atölyesi. Tasarımı bir Build koşusuna dönüştürebilirsiniz.",
  "f.ide.t": "IDE tarzı düzen", "f.ide.d": "Etkinlik çubuğu, yan panel, editör sekmeleri, alt panel, kalıcı ajan paneli ve durum çubuğu. Dosyalar salt okunurdur; IDE'nizin yanında çalışır.",
  "f.desk.t": "Masaüstü uygulaması", "f.desk.d": "Daemon'u sizin yerinize başlatıp durduran ince bir Tauri kabuğu. Şu an yalnızca macOS arm64, imzasız, debug derlemeleri.",
  "f.doc.t": "0 token'lık doctor", "f.doc.d": "aios doctor, hiçbir LLM çağırmadan ortamınızı ve sürücü durumunu teşhis eder. aios init bir projeyi kaydeder; varsayılan olarak ne commit eder ne de üzerine yazar.",
  "f.sec.t": "Yerel ve gizli", "f.sec.d": "Daemon yalnızca loopback'e bağlanır, her istek başlangıçta üretilen bir bearer token ister ve worktree'ler deponuzun dışında durur.",
  "gal.title": "Gerçek uygulama",
  "gal.lead": "Ekran görüntüleri sağlayıcı CLI yerine betikli bir taklit kullanır, gerçek bir LLM yoktur.",
  "gal.ide": "Ana IDE görünümü: etkinlik çubuğu, dosya ağacı, açık dosya sekmesi, ajan paneli ve durum çubuğu.",
  "gal.run": "Biten bir koşunun birleştirme onayı: hazırlanan diff, kapı sonucu ve Birleştir / Reddet eylemleri.",
  "gal.lab": "AI Lab: model başına istatistikler ve koşu geçmişi; gölge A/B ve danışman sekmeleri.",
  "gal.palette": "Komut paleti (Cmd+K / Ctrl+K).",
  "gal.search": "Arama paneli: proje genelinde sonuçlar, her biri kendi satırında açılır.",
  "gal.settings": "Ayarlar / Sistem Sağlığı: ortam teşhisi ve sürücü durumu.",
  "gal.close": "Kapat",
  "arch.title": "Mimari",
  "arch.lead": "Bağımlılıklar yalnızca tek yöne işaret eder. Masaüstü kabuğunda orkestrasyon mantığı yoktur.",
  "arch.ui": "Arayüz (React) / Masaüstü kabuğu (Tauri)", "arch.api": "daemon api (FastAPI)",
  "arch.core": "core: kontrol döngüsü, DAG, yönlendirici", "arch.session": "session: ASK / DESIGN", "arch.system": "system: doctor, init, bootstrap",
  "arch.drv": "drivers: ProviderAdapter, ProviderPool, devre kesici", "arch.ws": "workspace: git worktree'leri", "arch.ctx": "context: AST dilimleyici",
  "arch.cli": "Sağlayıcı CLI'ları: claude, codex, Google CLI", "arch.local": "Yerel OpenAI uyumlu sunucu",
  "arch.link": "REST + WebSocket, loopback",
  "arch.note": "Ayrıntılar docs/ARCHITECTURE.md içinde. Mimari belgeler ve ADR'ler Türkçe yazılmıştır.",
  "start.title": "Başlayın",
  "start.lead": "git 2.30+, uv ile Python 3.12+, Node.js 20+ ve en az bir sürücü gerekir: oturum açılmış bir claude ya da codex CLI'ı, Antigravity CLI gibi bir Google CLI'ı ya da Ollama gibi yerel bir OpenAI uyumlu sunucu.",
  "start.cli": "Daemon ve arayüz",
  "start.add": "Proje ekleyin",
  "start.desk": "Masaüstü uygulaması (macOS)",
  "start.note": "~/.aios/config.yaml yoksa daemon kurulum kipinde başlar ve arayüz tek tıkla bootstrap sunar. Yerleşik mock sürücüyle hiç LLM olmadan da deneyebilirsiniz; ayrıntılar README'de.",
  "start.copy": "Kopyala", "start.copied": "Kopyalandı",
  "disc": "aios bağımsız, açık kaynaklı bir orkestrasyon katmanıdır. Üçüncü taraf hiçbir yapay zekâ hizmetini paketlemez, yeniden satmaz ya da atlatmaz. Resmî CLI araçlarını kendi hesaplarınız ve kullanım koşullarınız altında, yerel açık ağırlıklı modellerin yanında çalıştırırsınız.",
  "foot.license": "MIT Lisansı", "foot.repo": "GitHub deposu", "foot.docs": "Belgeler", "foot.top": "Başa dön",
  "lang.label": "Dil", "lang.switch": "Dili değiştir",
};

export type Lang = "en" | "tr";
const KEY = "aios-site-lang";

export function initialLang(): Lang {
  const q = new URLSearchParams(location.search).get("lang");
  if (q === "en" || q === "tr") return q;
  try {
    const s = localStorage.getItem(KEY);
    if (s === "en" || s === "tr") return s;
  } catch { /* storage blocked */ }
  return navigator.language?.toLowerCase().startsWith("tr") ? "tr" : "en";
}

export function applyLang(lang: Lang): void {
  const d = lang === "tr" ? tr : en;
  document.documentElement.lang = lang;
  document.title = d["meta.title"]!;
  document.querySelector('meta[name="description"]')?.setAttribute("content", d["meta.desc"]!);
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    const v = d[el.dataset.i18n!];
    if (v !== undefined) el.textContent = v;
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-attr]").forEach((el) => {
    // format: attr:key
    const [attr, key] = el.dataset.i18nAttr!.split(":");
    const v = d[key!];
    if (attr && v !== undefined) el.setAttribute(attr, v);
  });
  document.querySelectorAll<HTMLImageElement>("img[data-shot]").forEach((img) => {
    img.src = `./img/${img.dataset.shot}${lang === "tr" ? "-tr" : ""}.png`;
  });
  try { localStorage.setItem(KEY, lang); } catch { /* ignore */ }
}
