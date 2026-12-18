// English lives in the HTML (it is the no-JS fallback); this file holds the
// Turkish text, the step captions and the language plumbing.
export type Lang = "en" | "tr";
const KEY = "aios-console-lang";

export const META = {
  en: {
    title: "aios: Delegate the diff. Keep the merge.",
    desc: "aios is an open-source local orchestrator for the AI CLIs you already use. One main agent, sub-agents in isolated git worktrees, cheap checks before any model review, a verifier from another model family, and a merge card only you can approve.",
  },
  tr: {
    title: "aios: Farkı devret, birleştirmeyi elinde tut.",
    desc: "aios, zaten kullandığınız yapay zekâ CLI'ları için açık kaynak yerel bir orkestratör. Tek ana ajan, yalıtılmış git worktree'lerinde alt ajanlar, model denetiminden önce ucuz kontroller, başka bir model ailesinden denetleyici ve yalnızca sizin onaylayabileceğiniz bir birleştirme kartı.",
  },
} as const;

export interface StepText { t: string; d: string }

export const STEPS: Record<Lang, StepText[]> = {
  en: [
    { t: "Start with a diagnosis, not a guess.", d: "aios doctor checks git, uv, Python, your config and every configured provider. It is deterministic, costs 0 tokens, and its exit code is 0, 1 or 2." },
    { t: "Register a repo with one command.", d: "aios init writes .aios/project.yaml and context.md and detects your gates. It never commits and never overwrites existing files." },
    { t: "You talk to one agent.", d: "The main agent reads a context slice, not the whole repository, and never touches your working tree." },
    { t: "You approve the plan first.", d: "The plan is a DAG of tasks, each with its allowed paths. Independent tasks run in parallel. Nothing starts until you press Approve plan." },
    { t: "Every worker gets its own room.", d: "Each task runs in a git worktree under ~/.aios/worktrees/, outside your repository. Tasks that depend on another wait for it." },
    { t: "Cheap checks before any model.", d: "Precheck, autofix, then a fail-fast gate. A failure comes back as a short digest, not a log. Two attempts per task, the first included." },
    { t: "A different model family reviews.", d: "A fresh, read-only reviewer from another family reads each result. Only blocker and major findings send work back." },
    { t: "The merge is yours.", d: "One card: staged diff, gate result, review summary. Merge or Reject. Nothing lands on main without you." },
    { t: "The run becomes local data.", d: "Telemetry goes to ~/.aios/lab.db. The AI Lab shows statistics, and policy changes arrive only as a diff you approve." },
  ],
  tr: [
    { t: "Tahminle değil, teşhisle başlayın.", d: "aios doctor; git, uv, Python, yapılandırmanız ve ayarlı her sağlayıcıyı denetler. Deterministiktir, 0 token harcar, çıkış kodu 0, 1 veya 2'dir." },
    { t: "Bir depoyu tek komutla tanıtın.", d: "aios init, .aios/project.yaml ve context.md dosyalarını yazar, kapılarınızı (gate) bulur. Hiçbir şeyi commit etmez, var olan dosyaların üzerine yazmaz." },
    { t: "Tek bir ajanla konuşursunuz.", d: "Ana ajan tüm depoyu değil, bir bağlam dilimini okur. Çalışma ağacınıza dokunmaz." },
    { t: "Önce planı siz onaylarsınız.", d: "Plan, her biri izinli yollarıyla birlikte görevlerden oluşan bir DAG'dır. Bağımsız görevler paralel çalışır. Plan onayına basmadan hiçbir şey başlamaz." },
    { t: "Her işçinin kendi odası var.", d: "Her görev, deponuzun dışında ~/.aios/worktrees/ altındaki bir git worktree'sinde çalışır. Başka bir göreve bağlı olanlar onu bekler." },
    { t: "Model devreye girmeden ucuz kontroller.", d: "Ön kontrol, otomatik düzeltme, sonra ilk hatada duran kapı. Hata uzun bir log olarak değil kısa bir özet olarak döner. Görev başına iki deneme, ilki dahil." },
    { t: "Başka bir model ailesi denetler.", d: "Başka bir aileden, taze ve salt okunur bir denetleyici her sonucu okur. Yalnızca blocker ve major bulgular işi geri çevirir." },
    { t: "Birleştirme sizin kararınız.", d: "Tek bir kart: hazırlanmış diff, kapı sonucu, denetim özeti. Merge ya da Reject. Siz onaylamadan main'e hiçbir şey inmez." },
    { t: "Koşu yerel veriye dönüşür.", d: "Telemetri ~/.aios/lab.db dosyasına gider. AI Lab istatistikleri gösterir; politika değişiklikleri yalnızca sizin onaylayacağınız bir diff olarak gelir." },
  ],
};

export const tr: Record<string, string> = {
  "skip": "İçeriğe geç",
  "nav.how": "Nasıl çalışır", "nav.features": "Özellikler", "nav.providers": "Sağlayıcılar", "nav.docs": "Dokümanlar",
  "nav.star": "GitHub'da yıldızla", "nav.install": "Kur", "lang.label": "Dil",
  "hero.pill": "Sürüm notları GitHub'da",
  "hero.h": "Farkı devret.<br>Birleştirmeyi elinde tut.",
  "hero.lede": "aios, zaten ödediğiniz yapay zekâ CLI'ları için yerel bir orkestratör. Tek bir ana ajanla konuşursunuz. O planlar, alt ajanları yalıtılmış git worktree'lerinde çalıştırır, önce ucuz ve deterministik kontrollerin patlamasına izin verir, sonucu başka bir model ailesine denetletir ve size bir birleştirme kartı verir.",
  "copy": "Kopyala", "copied": "Kopyalandı",
  "hero.cta1": "Başlayın", "hero.cta2": "Bir koşunun nasıl işlediğini görün", "hero.meta": "macOS uygulaması + yerel daemon",
  "alt.ide": "aios'un IDE düzenli penceresi: etkinlik çubuğu, dosya ağacı, açık bir dosya sekmesi, ajan paneli ve durum çubuğu.",
  "alt.run": "aios Run sekmesi: hazırlanmış diff, geçen kapı ve Merge ile Reject düğmeleri.",
  "alt.lab": "AI Lab: tamamlanan üç koşunun model bazlı istatistikleri ve geçmişi.",
  "alt.settings": "Ayarlar, Sistem sağlığı: ortam teşhisi ve sürücü durumu.",
  "fa.1t": "API anahtarı yok", "fa.1d": "Sürücüler, zaten oturum açtığınız resmî abonelik CLI'ları ya da yerel bir OpenAI uyumlu sunucudur.",
  "fa.2t": "Deponuz temiz kalır", "fa.2d": "Alt ajanlar deponuzun dışında, ~/.aios/worktrees/ altındaki git worktree'lerinde çalışır.",
  "fa.3t": "Modelden önce kontroller", "fa.3d": "Ön kontrol, otomatik düzeltme ve ilk hatada duran kapı düz Python ile çalışır. 0 token.",
  "fa.4t": "Yalnızca loopback", "fa.4d": "Daemon yalnızca 127.0.0.1'e bağlanır. Barındırılan bir hizmet yoktur.",
  "how.k": "Nasıl çalışır", "how.h": "Tek bir istek, doctor'dan merge'e.",
  "how.p": "Kaydırın. Solda bir oturumun tekrarı, sağda aynı koşu bir graf olarak: ajanlar düğüm, bağımlılıklar kenar, worktree'ler karo, kapılar halka.",
  "st.0": "Doctor", "st.1": "Init", "st.2": "İstek", "st.3": "Plan", "st.4": "Worktree", "st.5": "Kapılar", "st.6": "Denetim", "st.7": "Merge", "st.8": "Lab",
  "term.tag": "örnek oturum", "term.aria": "aios oturumunun örnek dökümü",
  "lg.p": "bekliyor", "lg.r": "çalışıyor / sizi bekliyor", "lg.g": "geçti", "lg.f": "başarısız",
  "nogl": "Koşu grafı WebGL gerektirir. Soldaki döküm aynı bilgiyi içerir.",
  "how.end": "Döngünün tamamı bu. İçinde deterministik olabilen her şey deterministik, geri alınamayan tek adım ise sizin.",
  "how.cta": "Denemelik bir depoda çalıştırın",
  "fe.k": "Özellikler", "fe.h": "Pahalı olan en sona kalsın diye tasarlandı.",
  "r1.h": "Diff'i okuyun, sonra birleştirin.",
  "r1.p": "Her koşu bir birleştirme onayıyla biter: hazırlanmış diff, kapı sonucu ve denetleyicinin kararı tek kartta. Merge ya da Reject. Engelleyici olmayan bulgular döngüyü yeniden başlatmaz, burada sizi bekler.",
  "r1.n": "Ekran görüntüleri sağlayıcı CLI'ın betikli bir taklidiyle alındı, gerçek LLM yok.",
  "r2.h": "Yalnızca öneren bir AI Lab.",
  "r2.p": "Telemetri yerel bir SQLite dosyasına, ~/.aios/lab.db'ye gider. Lab; model bazlı istatistikleri, isteğe bağlı gölge A/B çalışmalarını ve deterministik bir danışmanı gösterir. routing_policy.yaml değişiklikleri yalnızca onayladığınız bir diff olarak yazılır.",
  "r2.n": "Asgari örnek sayısının altındaki sonuçlar güvenilmez olduğu için gösterilmez.",
  "r3.h": "Başlamadan önce kurulumun çalıştığını bilin.",
  "r3.p": "Sistem sağlığı, aios doctor ile aynı teşhisi çalıştırır ve sürücü durumunu gösterir. ~/.aios/config.yaml yoksa daemon kurulum kipinde açılır ve tek tıkla bootstrap çalışır.",
  "g1.t": "Ask, Design, Build", "g1.d": "Salt okunur kod soru-cevabı, başka bir model ailesinin eleştirdiği bir tasarım atölyesi ve birleştirme kartıyla biten tam worktree derlemeleri.",
  "g2.t": "Kısa ömürlü işçiler", "g2.d": "Alt ajanlar yalnızca kendi bağlam dilimini görür, rapor verir ve ölür. Her denetimi taze bir ajan yapar; bağlam kartopu gibi büyümez.",
  "g3.t": "İki deneme, sonra siz", "g3.d": "Görev başına tavan iki denemedir, ilki dahil. Takılma, ilerlememe ve altyapı hataları ya da tekrarlanan bir hata doğrudan size yükselir.",
  "g4.t": "Aileler arası denetim", "g4.d": "Başka bir model ailesi salt okunur kipte denetler. Yalnızca blocker ve major bulgular işi yeniden başlatır.",
  "g5.t": "Devre kesiciler", "g5.d": "Sürekli hata veren bir sağlayıcıyı, yeniden denemelerinizi yakmadan kalıcı bir devre kesici devreden çıkarır.",
  "g6.t": "Önce klavye", "g6.d": "Cmd/Ctrl+K ile komut paleti, Cmd/Ctrl+P ile dosyaya git, eşleşen satırda açılan proje geneli arama.",
  "g7.t": "Salt okunur editör", "g7.d": "Dosya ağacı, sekmeler, ajan paneli ve durum çubuğu olan IDE düzeni. IDE'nizin yanında durur, dosya düzenlemez.",
  "g8.t": "Varsayılanı güvenli", "g8.d": "Bearer token her başlangıçta yenilenir, ~/.aios altındaki dosyalar yalnızca sahibine açıktır, sırlar günlüğe yazılmaz.",
  "pv.k": "Sağlayıcılar", "pv.h": "Elinizdeki abonelikleri getirin.",
  "pv.p": "Uygulamada Ayarlar > Providers > Connections kurulu CLI'ları ve yerel sunucuları bulur, kopyalayabileceğiniz kurulum ve oturum açma komutlarını gösterir; Connect ise ~/.aios/providers.local.yaml dosyasına yazar. Tespit hiçbir zaman model çağırmaz.",
  "pv.aria": "Desteklenen sürücüler",
  "pv.c1": "Sürücü", "pv.c2": "Hesap", "pv.c3": "Notlar",
  "pv.a1": "Kendi aboneliğiniz, resmî CLI", "pv.n1": "Kendi hesabınız ve kullanım koşullarınızla oturum açılır.",
  "pv.a2": "Kendi aboneliğiniz, resmî CLI", "pv.n2": "Kendi hesabınız ve kullanım koşullarınızla oturum açılır.",
  "pv.a3": "Kişisel Google hesabı", "pv.n3": "Yalnızca salt okunur roller: planlayıcı, denetleyici, mimar, triyaj, Ask ve Design. agy'nin belgelenmiş katı bir salt okunur kipi yok; bayrakları ve çıktı biçimleri gerçek bir agy karşısında doğrulanmadı (ADR-011).",
  "pv.a4": "API anahtarı veya Code Assist", "pv.n4": "18.06.2026'da kişisel Google hesaplarına hizmet vermeyi bıraktı. Ücretli API anahtarı ya da Code Assist Standard/Enterprise ile çalışır. Kişisel hesap için Antigravity kullanın.",
  "pv.a5": "Yerel, hesap yok", "pv.n5": "OpenAI uyumlu her sunucu. :11434, :1234 ve :8080 üzerinde aranır.",
  "in.k": "Kurulum", "in.h": "Klondan ilk koşuya.",
  "in.p": "git 2.30+, uv ile Python 3.12+, arayüz için Node.js 20+ ve en az bir sürücü gerekir: oturumu açık claude, codex ya da agy CLI'ı veya yerel bir OpenAI uyumlu sunucu.",
  "in.1t": "Daemon'u kurun ve yapılandırmayı üretin", "in.1d": "bootstrap ~/.aios yapılandırmasını yazar, var olan dosyaların üzerine yazmaz.",
  "in.2t": "Ortamınızı denetleyin", "in.2d": "Çıkış kodu 0 tamam, 1 uyarı, 2 engelleyici sorun demektir.",
  "in.3t": "Daemon'u ve arayüzü başlatın", "in.3d": "Masaüstü uygulamasını mı seversiniz? <code>npx tauri dev</code> daemon'u sizin yerinize açıp kapatır. Şimdilik yalnızca macOS arm64, imzasız, debug sürümleri.",
  "in.4t": "Bir proje ekleyin", "in.4d": "Ya da uygulamada <b>+ Project</b>'e tıklayıp klasörü <b>Browse&hellip;</b> ile seçin. init asla commit etmez, <code>--overwrite</code> vermedikçe üzerine yazmaz.",
  "in.try": "Henüz bir CLI ya da aboneliğiniz yok mu? README, yerleşik mock sürücüyle bütün hattı geçici bir ev dizininde nasıl deneyeceğinizi gösterir. Kod yazamaz, yalnızca tesisatın çalıştığını kanıtlar.",
  "fq.k": "SSS", "fq.h": "Sorular, dokümanlardan yanıtlandı.",
  "q1": "API anahtarına ihtiyacım var mı?", "a1": "Hayır. aios, oturumunuzun zaten açık olduğu resmî CLI'ları (claude, codex, agy) ve OpenAI uyumlu yerel sunucuları sürer. API anahtarı yok, aios'tan token başına faturalama yok.",
  "q2": "Hangi sağlayıcılar çalışıyor?", "a2": "Claude Code, Codex, Antigravity (yalnızca salt okunur roller, deneysel) ve Ollama, LM Studio, llama.cpp gibi yerel sunucular. Gemini CLI artık kişisel Google hesaplarına hizmet vermiyor; onlar için Antigravity kullanın.",
  "q3": "Kodum makinemden çıkıyor mu?", "a3": "aios'un kendisi çıkarmaz: daemon loopback üzerinde çalışır, barındırılan bir hizmet yoktur. Bir modelin ne gördüğü, yönlendirdiğiniz sürücüye bağlıdır. Bulut CLI'ı bağlam dilimini kendi hesabınız ve koşullarınızla o şirkete gönderir; yerel sunucu veriyi makinenizde tutar. Her alt ajan tüm depoyu değil yalnızca kendi dilimini alır.",
  "q4": "Maliyeti nedir?", "a4": "aios ücretsiz ve MIT lisanslı. Kullanım, zaten sahip olduğunuz abonelikler ya da yerel modeller üzerinden, onların koşullarıyla yürür.",
  "q5": "Ajanlar dosyalarımı doğrudan değiştirebilir mi?", "a5": "Hayır. Build işi deponuzun dışındaki git worktree'lerinde yapılır ve yalnızca birleştirme kartı üzerinden iner. Ask ve Design oturumları salt okunurdur, worktree açmaz.",
  "q6": "Windows ya da Linux?", "a6": "Masaüstü uygulaması yalnızca macOS arm64 (imzasız, debug sürümleri). Daemon Python, arayüz tarayıcıda çalışır ve kısayol tablosunda Windows ile Linux için Ctrl yazar; ancak dokümanlar Windows ya da Linux'u test edilmiş olarak iddia etmez.",
  "q7": "Kontroller sürekli başarısız olursa ne olur?", "a7": "Bir göreve ilki dahil iki deneme verilir; yeniden deneme tam log yerine kısa, deterministik bir özet alır. Ondan sonra ya da takılma, ilerlememe veya altyapı hatasında görev yükseltilir: sizin kararınızı bekler.",
  "q8": "Bir IDE mi?", "a8": "Hayır. Arayüz IDE düzenini kullanır ama dosyalar salt okunurdur. IDE'nizin yanında çalışır ve git depolarınız üzerinde iş yapar.",
  "fin.h": "Son tık sizin.", "fin.p": "Açık kaynak, MIT, kendi makinenizde.",
  "fin.gh": "GitHub'da görüntüle", "fin.again": "Oturumu yeniden oynat",
  "ft.tag": "Personal AI Engineering OS",
  "ft.disc": "aios bağımsız bir açık kaynak projesidir. Üçüncü taraf hiçbir yapay zekâ hizmetini paketlemez, yeniden satmaz ya da aşmaz; resmî CLI'ları kendi hesabınız ve koşullarınızla çalıştırırsınız.",
  "ft.p": "Ürün", "ft.d": "Doküman", "ft.arch": "Mimari", "ft.contrib": "Katkı", "ft.r": "Proje", "ft.rel": "Sürümler ve değişiklik günlüğü", "ft.lic": "MIT Lisansı",
};

function store(): Storage | null {
  try { return window.localStorage; } catch { return null; }
}

export function initialLang(): Lang {
  const q = new URLSearchParams(location.search).get("lang");
  if (q === "en" || q === "tr") return q;
  const saved = store()?.getItem(KEY);
  if (saved === "en" || saved === "tr") return saved;
  return navigator.language?.toLowerCase().startsWith("tr") ? "tr" : "en";
}

export function saveLang(lang: Lang): void {
  try { store()?.setItem(KEY, lang); } catch { /* storage blocked */ }
}

export function t(lang: Lang, key: string, fallback: string): string {
  return lang === "tr" ? (tr[key] ?? fallback) : fallback;
}

export function applyLang(lang: Lang): void {
  document.documentElement.lang = lang;
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    el.dataset.en ??= el.textContent ?? "";
    el.textContent = lang === "tr" ? (tr[el.dataset.i18n!] ?? el.dataset.en) : el.dataset.en;
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-html]").forEach((el) => {
    el.dataset.en ??= el.innerHTML;
    el.innerHTML = lang === "tr" ? (tr[el.dataset.i18nHtml!] ?? el.dataset.en) : el.dataset.en;
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-attr]").forEach((el) => {
    const [attr, key] = el.dataset.i18nAttr!.split(":") as [string, string];
    const k = `data-en-${attr}`;
    if (!el.hasAttribute(k)) el.setAttribute(k, el.getAttribute(attr) ?? "");
    const en = el.getAttribute(k)!;
    el.setAttribute(attr, lang === "tr" ? (tr[key] ?? en) : en);
  });
  document.querySelectorAll<HTMLImageElement>("img[data-shot]").forEach((img) => {
    img.src = `./img/${img.dataset.shot}${lang === "tr" ? "-tr" : ""}.png`;
  });
  const m = META[lang];
  document.title = m.title;
  document.querySelector('meta[name="description"]')?.setAttribute("content", m.desc);
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang)));
}
