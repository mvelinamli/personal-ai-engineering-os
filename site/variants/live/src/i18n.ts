export type Lang = "en" | "tr";
const KEY = "aios-live-lang";

export const META = {
  en: {
    title: "aios: Many agents work. You approve the merge.",
    desc: "aios is an open-source local orchestrator for the AI CLIs you already use. Sub-agents build in isolated git worktrees, cheap checks fail first, a model from another family reviews, and nothing lands until you press Merge.",
  },
  tr: {
    title: "aios: Birçok ajan çalışır. Birleştirmeyi siz onaylarsınız.",
    desc: "aios, zaten kullandığınız yapay zekâ CLI'ları için açık kaynak yerel bir orkestratör. Alt ajanlar yalıtılmış git worktree'lerinde çalışır, ucuz kontroller önce patlar, başka bir model ailesi denetler ve siz Birleştir'e basmadan hiçbir şey inmez.",
  },
} as const;

export const CHAPTERS = 8;

/** English strings for keys used by script (the rest of English lives in the HTML). */
export const en: Record<string, string> = {
  "st.PENDING": "Pending",
  "st.WORKTREE_READY": "Worktree ready",
  "st.WORKING": "Working",
  "st.GATE_CHECKING": "Gate check",
  "st.APPROVED": "Approved",
  "st.BLOCKED_UPSTREAM": "Waiting on upstream task",
  "st.AWAITING_PLAN_APPROVAL": "Awaiting plan approval",
  "st.EXECUTING_TASKS": "Running tasks",
  "st.AWAITING_MERGE_APPROVAL": "Awaiting merge approval",
  "st.COMPLETED": "Completed",
  "st.VERIFYING": "Reviewing",
  "st.signedIn": "Signed in",
  "st.connected": "Connected",
  "st.installed": "Installed",
  "d.pulse": "2 agents working in parallel",
  "d.att1": "attempt 1/2",
  "d.att2": "attempt 2/2",
  "d.merged": "Merged",
  "d.approved": "Approved",
  "d.connect": "Connect",
  "copy": "Copy",
  "u.plan.approve": "Approve plan",
  "u.merge.merge": "Merge",
  "copied": "Copied",
};

export const tr: Record<string, string> = {
  "skip": "İçeriğe geç",
  "nav.how": "Nasıl çalışır", "nav.features": "Özellikler", "nav.install": "Kurulum", "nav.faq": "SSS", "nav.docs": "Dokümanlar",
  "nav.cta": "Başlayın", "nav.gh": "GitHub", "lang.label": "Dil",
  "hero.pill": "Sürüm notları GitHub'da",
  "hero.h": "Birçok ajan çalışır.<br>Birleştirmeyi siz onaylarsınız.",
  "hero.lede": "aios, zaten ödediğiniz yapay zekâ CLI'ları için açık kaynak bir orkestratör. Değişikliği bir kez tarif edin. Alt ajanlar onu yalıtılmış git worktree'lerinde yazar, ucuz kontroller önce patlar, başka bir model ailesi denetler ve siz Birleştir'e basmadan hiçbir şey inmez.",
  "hero.cta1": "Başlayın", "hero.cta2": "Bir koşuyu izleyin", "hero.meta": "macOS uygulaması + yerel daemon",
  "hero.cap": "Bu sayfadaki pencereler uygulamanın kendi arayüzüdür; gerçek etiketleriyle HTML olarak yeniden çizildi. İçerik örnektir.",
  "fa.1t": "API anahtarı yok", "fa.1d": "Sürücüler, zaten oturum açtığınız resmî abonelik CLI'ları ya da yerel bir OpenAI uyumlu sunucudur.",
  "fa.2t": "Deponuz temiz kalır", "fa.2d": "Alt ajanlar deponuzun dışında, ~/.aios/worktrees/ altındaki git worktree'lerinde çalışır.",
  "fa.3t": "Modelden önce kontroller", "fa.3d": "Ön kontrol, otomatik düzeltme ve ilk hatada duran kapı düz Python ile çalışır. 0 token.",
  "fa.4t": "Yalnızca loopback", "fa.4d": "Daemon yalnızca 127.0.0.1'e bağlanır. Barındırılan bir hizmet yoktur.",
  "how.k": "Nasıl çalışır", "how.h": "Tek bir cümleden tek bir birleştirmeye.",
  "how.p": "Tek bir koşuyu kaydırarak izleyin. Her pencere uygulamanın gerçek arayüzüdür, kendi etiketleriyle yeniden çizildi. İsterseniz düğmelere basın; kaydırmak aynı işi görür.",
  "how.skip": "Anlatımı atla", "how.rail": "Bölümler",
  "rl.0": "Ajan", "rl.1": "Plan", "rl.2": "Koşu", "rl.3": "Kapılar", "rl.4": "Denetim", "rl.5": "Merge", "rl.6": "Lab", "rl.7": "Bağlan",
  "c0.t": "Tek bir ajanla konuşursunuz.", "c0.d": "Ajan panelinden değişikliği düz bir dille isteyin. Ana ajan tüm depoyu değil bir bağlam dilimini okur ve çalışma ağacınıza dokunmaz.",
  "c1.t": "Önce planı siz onaylarsınız.", "c1.d": "Plan, her biri izinli yollarıyla birlikte görevlerden oluşan bir DAG'dır. Bağımsız görevler paralel çalışır. Planı Onayla'ya basmadan hiçbir şey başlamaz.", "c1.h": "Deneyin: Planı Onayla'ya basın ya da kaydırmaya devam edin.",
  "c2.t": "Her işçinin kendi worktree'si var.", "c2.d": "Her görev, deponuzun dışında ~/.aios/worktrees/ altındaki bir git worktree'sinde çalışır. Başka bir göreve bağlı olan görev onu bekler.",
  "c3.t": "Modelden önce ucuz kontroller.", "c3.d": "Ön kontrol, otomatik düzeltme ve ilk hatada duran kapı düz Python ile çalışır, 0 token harcar. Hata uzun bir log olarak değil kısa bir özet olarak döner. Görev başına iki deneme, ilki dahil.",
  "c4.t": "Başka bir model ailesi denetler.", "c4.d": "Başka bir model ailesinden taze, salt okunur bir denetleyici her sonucu okur. Yalnızca blocker ve major bulgular işi geri çevirir; gerisi merge kartında sizi bekler.",
  "c5.t": "Birleştirme sizin kararınız.", "c5.d": "Tek bir kart: hazırlanmış diff, kapı sonucu, denetim özeti. Birleştirin ya da reddedin. Siz onaylamadan ana dalınıza hiçbir şey inmez.", "c5.h": "Deneyin: Birleştir'e basın ya da kaydırmaya devam edin.",
  "c6.t": "Her koşu yerel veriye dönüşür.", "c6.d": "Telemetri ~/.aios/lab.db dosyasına gider. AI Lab model bazlı istatistikleri gösterir; yönlendirme politikasındaki değişiklikler yalnızca sizin onaylayacağınız bir diff olarak gelir.",
  "c7.t": "Elinizdeki abonelikleri getirin.", "c7.d": "Ayarlar, Bağlantılar kurulu CLI'ları ve yerel sunucuları hiçbir model çağırmadan bulur. Kişisel Google hesapları için Gemini CLI'ın yerini Antigravity CLI alır; salt okunur rollerde.", "c7.h": "Deneyin: Bağla'ya basın.",
  // recreated UI (app strings come from ui/src/i18n)
  "il.agent": "Uygulamanın çizimi: ajan paneli", "il.plan": "Uygulamanın çizimi: plan onayı kartı", "il.run": "Uygulamanın çizimi: koşu sekmesi",
  "il.gate": "Uygulamanın çizimi: t1 görevi için kapı kontrolleri", "il.review": "Uygulamanın çizimi: denetleyici kararı",
  "il.merge": "Uygulamanın çizimi: merge onayı kartı", "il.lab": "Uygulamanın çizimi: AI Lab", "il.conn": "Uygulamanın çizimi: Ayarlar, Bağlantılar",
  "u.agent": "Ajan", "u.ask": "Sor", "u.design": "Tasarla", "u.build": "İnşa",
  "u.chat.user": "POST /orders için hız sınırı ekle ve testlerle kapsa.",
  "u.chat.bot": "Bu bir inşa isteği. Üç göreve böleceğim ve hiçbir şey çalışmadan önce planı size göstereceğim.",
  "u.compose": "Değişikliği tarif edin…", "u.send": "Gönder",
  "u.sb.project": "Proje: shop-api", "u.sb.branch": "Dal main", "u.sb.clean": "temiz",
  "u.plan.label": "Plan onayı", "u.plan.approve": "Planı Onayla", "u.plan.revise": "Revize Et",
  "u.plan.par": "t1 ve t2 paralel çalışır; t3 ikisini de bekler.", "u.plan.started": "Plan onaylandı. Worktree'ler oluşturuluyor…",
  "u.t1": "Hız sınırı ara katmanı", "u.t2": "Ayarlar ve ortam değişkenleri", "u.t3": "/orders için testler",
  "u.t1p": "izinli yollar: app/middleware/**", "u.t2p": "izinli yollar: app/config.py", "u.t3p": "izinli yollar: tests/**",
  "u.run": "Koşu", "u.tab.graph": "Görev grafiği", "u.tab.changes": "Değişiklikler", "u.tab.ast": "AST dilimi", "u.tab.ledger": "Karar Defteri",
  "u.gate": "Kapı", "u.attempt1": "Deneme 1 / 2", "u.attempt2": "Deneme 2 / 2",
  "u.g.0": "diff izinli yolların içinde kalıyor", "u.g.1": "biçimlendirici uygulandı",
  "u.g.2": "testler: 1 başarısız, ilk hatada durdu", "u.g.3": "tam log yerine kısa bir özet", "u.g.6": "testler: geçti",
  "u.g.tok": "Bunların hepsi düz Python: 0 token.",
  "st.PRECHECK": "Ön kontrol", "st.AUTOFIX": "Otomatik düzeltme", "st.GATE_CHECKING": "Kapı kontrolü", "st.COMPRESSING_ERR": "Hata özetleniyor",
  "st.PENDING": "Bekliyor", "st.WORKTREE_READY": "Worktree hazır", "st.WORKING": "Çalışıyor", "st.APPROVED": "Onaylandı",
  "st.BLOCKED_UPSTREAM": "Üst görev bekleniyor", "st.AWAITING_PLAN_APPROVAL": "Plan onayı bekliyor", "st.EXECUTING_TASKS": "Görevler yürütülüyor",
  "st.AWAITING_MERGE_APPROVAL": "Merge onayı bekliyor", "st.COMPLETED": "Tamamlandı", "st.VERIFYING": "Denetleniyor",
  "st.running": "Çalışıyor", "st.notRunning": "Çalışmıyor", "st.signedIn": "Oturum açık", "st.connected": "Bağlı", "st.installed": "Kurulu",
  "u.review": "Denetim", "u.rv.worker": "İşçi", "u.rv.rev": "Denetleyici", "u.rv.ro": "salt okunur, farklı aile",
  "u.rv.f": "429 log satırında istemci kimliği yok.", "u.rv.v": "Onaylandı", "u.rv.vd": "Minor bulgular döngüyü yeniden başlatmaz. Merge kartında bekler.",
  "u.merge.label": "Merge onayı", "u.merge.gate": "Testler/kapı:", "u.merge.passed": "geçti", "u.merge.review": "Denetim:", "u.merge.tasks": "3/3 görev onaylı",
  "u.merge.applied": "Uygulanan görevler:", "u.merge.minor": "1 engellemeyen bulgu. Ayrıntı Diff çekmecesinde.", "u.merge.diff": "Diff İncele", "u.merge.merge": "Birleştir",
  "u.merge.done": "main'e birleştirildi. Worktree'ler temizlendi.", "u.diff.aria": "Örnek diff",
  "u.lab": "AI Lab", "u.lab.general": "Genel", "u.lab.stats": "İstatistik", "u.lab.shadow": "Gölge", "u.lab.adv": "Danışman",
  "u.lab.model": "Model istatistikleri", "u.col.role": "Rol", "u.col.prov": "Sağlayıcı", "u.col.calls": "Çağrı", "u.col.ok": "Başarı", "u.col.avg": "Ort. süre",
  "u.lab.advice": "Danışman: routing_policy.yaml için bir öneri. Yalnızca onaylayacağınız bir diff olarak yazılır.", "u.sample": "Örnek veri, gerçek ölçüm değildir.",
  "u.settings": "Ayarlar", "u.conn.title": "Bağlantılar", "u.conn.rescan": "Yeniden tara", "u.conn.subs": "Abonelikler ve API anahtarları", "u.conn.local": "Yerel modeller",
  "u.conn.connect": "Bağla",
  "u.n.claude": "Claude Code", "u.n.codex": "Codex", "u.n.agy": "Antigravity CLI",
  "u.note.claude": "Varsayılan; planlama, kodlama ve inceleme için kullanılır.",
  "u.note.codex": "Kod işleri ve ikinci görüş için kullanılır.",
  "u.note.agy": "Google'ın kişisel hesaplar için Gemini CLI yerine sunduğu araç. Salt okunur rollerde (planlama, inceleme) kullanılır; dosya düzenlemez.",
  "d.pulse": "2 ajan paralel çalışıyor", "d.att1": "deneme 1/2", "d.att2": "deneme 2/2", "d.merged": "Birleştirildi", "d.approved": "Onaylandı", "d.connect": "Bağla",
  "fe.k": "Özellikler", "fe.h": "Pahalı olan en sona kalsın diye tasarlandı.", "fe.p": "Döngüde deterministik olabilen her şey deterministiktir. Geri alınamayan tek adım ise sizin.",
  "g1.t": "Ask, Design, Build", "g1.d": "Salt okunur kod soru-cevabı, başka bir model ailesinin eleştirdiği bir tasarım atölyesi ve birleştirme kartıyla biten tam worktree derlemeleri.",
  "g2.t": "Kısa ömürlü işçiler", "g2.d": "Alt ajanlar yalnızca kendi bağlam dilimini görür, rapor verir ve ölür. Her denetimi taze bir ajan yapar; bağlam kartopu gibi büyümez.",
  "g3.t": "İki deneme, sonra siz", "g3.d": "Görev başına tavan iki denemedir, ilki dahil. Takılma, ilerlememe ve altyapı hataları ya da tekrarlanan bir hata doğrudan size yükselir.",
  "g4.t": "Aileler arası denetim", "g4.d": "Başka bir model ailesi salt okunur kipte denetler. Yalnızca blocker ve major bulgular işi yeniden başlatır.",
  "g5.t": "Devre kesiciler", "g5.d": "Sürekli hata veren bir sağlayıcıyı, yeniden denemelerinizi yakmadan kalıcı bir devre kesici devreden çıkarır.",
  "g6.t": "Yalnızca öneren bir AI Lab", "g6.d": "Model bazlı istatistikler, isteğe bağlı gölge A/B çalışmaları ve deterministik bir danışman. Politika değişiklikleri yalnızca onayladığınız bir diff olarak yazılır.",
  "g7.t": "Önce klavye", "g7.d": "Cmd/Ctrl+K ile komut paleti, Cmd/Ctrl+P ile dosyaya git, eşleşen satırda açılan proje geneli arama.",
  "g8.t": "Varsayılanı güvenli", "g8.d": "Bearer token her başlangıçta yenilenir, ~/.aios altındaki dosyalar yalnızca sahibine açıktır, sırlar günlüğe yazılmaz.",
  "in.k": "Kurulum", "in.h": "Klondan ilk koşuya.", "in.aria": "Kurulum komutu",
  "in.p": "git 2.30+, uv ile Python 3.12+, arayüz için Node.js 20+ ve en az bir sürücü gerekir: oturumu açık claude, codex ya da agy CLI'ı veya yerel bir OpenAI uyumlu sunucu.",
  "in.1t": "Daemon'u kurun ve yapılandırmayı üretin", "in.1d": "bootstrap ~/.aios yapılandırmasını yazar, var olan dosyaların üzerine yazmaz.",
  "in.2t": "Ortamınızı denetleyin", "in.2d": "Çıkış kodu 0 tamam, 1 uyarı, 2 engelleyici sorun demektir.",
  "in.3t": "Daemon'u ve arayüzü başlatın", "in.3d": "Masaüstü uygulamasını mı seversiniz? <code>npx tauri dev</code> daemon'u sizin yerinize açıp kapatır. Şimdilik yalnızca macOS arm64, imzasız, debug sürümleri.",
  "in.4t": "Bir proje ekleyin", "in.4d": "Ya da uygulamada <b>+ Project</b>'e tıklayıp klasörü <b>Browse&hellip;</b> ile seçin. init asla commit etmez, <code>--overwrite</code> vermedikçe üzerine yazmaz.",
  "in.try": "Henüz bir CLI ya da aboneliğiniz yok mu? README, yerleşik mock sürücüyle bütün hattı geçici bir ev dizininde nasıl deneyeceğinizi gösterir. Kod yazamaz, yalnızca tesisatın çalıştığını kanıtlar.",
  "copy": "Kopyala", "copied": "Kopyalandı",
  "fq.k": "SSS", "fq.h": "Sorular, dokümanlardan yanıtlandı.",
  "q1": "API anahtarına ihtiyacım var mı?", "a1": "Hayır. aios, oturumunuzun zaten açık olduğu resmî CLI'ları (claude, codex, agy) ve OpenAI uyumlu yerel sunucuları sürer. API anahtarı yok, aios'tan token başına faturalama yok.",
  "q2": "Hangi sağlayıcılar çalışıyor?", "a2": "Claude Code, Codex, Antigravity (yalnızca salt okunur roller, deneysel) ve Ollama, LM Studio, llama.cpp gibi yerel sunucular. Gemini CLI artık kişisel Google hesaplarına hizmet vermiyor; onlar için Antigravity kullanın.",
  "q3": "Kodum makinemden çıkıyor mu?", "a3": "aios'un kendisi çıkarmaz: daemon loopback üzerinde çalışır, barındırılan bir hizmet yoktur. Bir modelin ne gördüğü, yönlendirdiğiniz sürücüye bağlıdır. Bulut CLI'ı bağlam dilimini kendi hesabınız ve koşullarınızla o şirkete gönderir; yerel sunucu veriyi makinenizde tutar. Her alt ajan tüm depoyu değil yalnızca kendi dilimini alır.",
  "q4": "Maliyeti nedir?", "a4": "aios ücretsiz ve MIT lisanslı. Kullanım, zaten sahip olduğunuz abonelikler ya da yerel modeller üzerinden, onların koşullarıyla yürür.",
  "q5": "Ajanlar dosyalarımı doğrudan değiştirebilir mi?", "a5": "Hayır. Build işi deponuzun dışındaki git worktree'lerinde yapılır ve yalnızca birleştirme kartı üzerinden iner. Ask ve Design oturumları salt okunurdur, worktree açmaz.",
  "q6": "Windows ya da Linux?", "a6": "Masaüstü uygulaması yalnızca macOS arm64 (imzasız, debug sürümleri). Daemon Python, arayüz tarayıcıda çalışır ve kısayol tablosunda Windows ile Linux için Ctrl yazar; ancak dokümanlar Windows ya da Linux'u test edilmiş olarak iddia etmez.",
  "q7": "Kontroller sürekli başarısız olursa ne olur?", "a7": "Bir göreve ilki dahil iki deneme verilir; yeniden deneme tam log yerine kısa, deterministik bir özet alır. Ondan sonra ya da takılma, ilerlememe veya altyapı hatasında görev yükseltilir: sizin kararınızı bekler.",
  "q8": "Bir IDE mi?", "a8": "Hayır. Arayüz IDE düzenini kullanır ama dosyalar salt okunurdur. IDE'nizin yanında çalışır ve git depolarınız üzerinde iş yapar.",
  "fin.h": "Denemelik bir depoda deneyin.", "fin.p": "Açık kaynak, MIT, kendi makinenizde. Son tık sizin.",
  "fin.gh": "GitHub'da görüntüle", "fin.again": "Koşuyu yeniden izleyin",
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

/** Dynamic strings used by script. */
export function tx(lang: Lang, key: string): string {
  return lang === "tr" ? (tr[key] ?? en[key] ?? key) : (en[key] ?? key);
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
    const base = el.getAttribute(k)!;
    el.setAttribute(attr, lang === "tr" ? (tr[key] ?? base) : base);
  });
  const m = META[lang];
  document.title = m.title;
  document.querySelector('meta[name="description"]')?.setAttribute("content", m.desc);
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang)));
}
