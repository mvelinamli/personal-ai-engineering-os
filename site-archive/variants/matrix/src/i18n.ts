// English lives in the HTML (it is the no-JS fallback); this file holds the
// Turkish text and the language plumbing.
export type Lang = "en" | "tr";
const KEY = "aios-matrix-lang";

export const META = {
  en: {
    title: "aios: Agents do the work. You own the merge.",
    desc: "aios is an open-source local orchestrator for the AI CLIs you already use. One main agent, sub-agents in isolated git worktrees, cheap checks before any model review, a verifier from another model family, and a merge card only you can approve.",
  },
  tr: {
    title: "aios: İşi ajanlar yapar. Birleştirme sizin.",
    desc: "aios, zaten kullandığınız yapay zekâ CLI'ları için açık kaynak yerel bir orkestratör. Tek ana ajan, yalıtılmış git worktree'lerinde alt ajanlar, model denetiminden önce ucuz kontroller, başka bir model ailesinden denetleyici ve yalnızca sizin onaylayabileceğiniz bir birleştirme kartı.",
  },
} as const;

export const tr: Record<string, string> = {
  "skip": "İçeriğe geç",
  "nav.how": "Nasıl çalışır", "nav.features": "Özellikler", "nav.specs": "Teknik özellikler", "nav.docs": "Dokümanlar", "nav.cta": "Başlayın",
  "lang.label": "Dil", "ticks.label": "Aşamalar",
  "hero.eb": "AI CLI'ları için yerel orkestratör",
  "hero.h": "İşi ajanlar yapar.<br>Birleştirme sizin.",
  "hero.lede": "aios, zaten ödediğiniz yapay zekâ CLI'ları için yerel bir orkestratör. Tek bir ana ajanla konuşursunuz. O planlar, alt ajanları yalıtılmış git worktree'lerinde çalıştırır, önce ucuz ve deterministik kontrollerin patlamasına izin verir, sonucu başka bir model ailesine denetletir ve size bir birleştirme kartı verir.",
  "hero.cta1": "Başlayın", "hero.cta2": "Bir koşunun nasıl işlediğini görün", "hero.meta": "macOS uygulaması + yerel daemon",
  "hero.cap": "Diyagram: ana ajan, nokta matrisinden bir küre olarak. Kaydırdıkça biçim değiştirir.",
  "fa.1t": "API anahtarı", "fa.1d": "Sürücüler, zaten oturum açtığınız resmî abonelik CLI'ları ya da yerel bir OpenAI uyumlu sunucudur.",
  "fa.2t": "Görev başına en fazla deneme", "fa.2d": "İlk deneme dahil. Sonrasında görev size yükseltilir.",
  "fa.3t": "Yalnızca loopback", "fa.3d": "Daemon yalnızca 127.0.0.1'e bağlanır. Barındırılan bir hizmet yoktur.",
  "fa.4t": "Sizin onayladığınız birleştirme kartı", "fa.4d": "Siz Merge'e basmadan main'e hiçbir şey inmez.",
  "how.k": "Nasıl çalışır", "how.h": "Tek istek, sekiz aşama, tek karar.",
  "how.p": "Kaydırın. Tek bir nokta alanı her aşamada biçim değiştirir: soketler, küre, graf, çerçeve içinde küpler, halkalar, sekizyüzlü, bir çubuk. Bu, rollerin diyagramıdır; canlı veri değildir.",
  "c1.k": "Sağlayıcılar · doctor · init", "c1.h": "Elinizdekini takın.",
  "c1.p": "aios, oturum açtığınız resmî CLI'ları (claude, codex, agy) ve OpenAI uyumlu yerel sunucuları sürer. aios doctor; git, uv, Python, yapılandırmanızı ve her sağlayıcıyı denetler. Deterministiktir, 0 token harcar, 0, 1 veya 2 koduyla çıkar.",
  "c1.l": "Biçim: sıradaki dört soket sağlayıcılardır.",
  "c2.k": "Ana ajan", "c2.h": "Tek bir ajanla konuşursunuz.",
  "c2.p": "Ana ajan deponuzun tamamını değil, bir bağlam dilimini okur ve çalışma ağacınıza dokunmaz. İşi böler, kirli işlerin hepsini devreder.",
  "c2.l": "Biçim: küre ana ajan, halka onun bağlam dilimidir.",
  "c3.k": "Planlayıcı · DAG", "c3.h": "Önce planı siz onaylarsınız.",
  "c3.p": "Plan, her biri izinli yollarıyla birlikte görevlerden oluşan bir DAG'dır. Bağımsız görevler paralel çalışır, başka bir göreve bağlı olan onu bekler. Plan onayına basmadan hiçbir şey başlamaz.",
  "c3.l": "Biçim: düğüm grafı, planlayıcının DAG'ıdır.",
  "c4.k": "İşçiler · worktree'ler", "c4.h": "Her işçinin kendi odası var.",
  "c4.p": "Her görev, deponuzun dışında ~/.aios/worktrees/ altındaki bir git worktree'sinde çalışır. İşçiler kısa ömürlüdür: kendi dilimlerini alır, rapor verir ve ölür. Düzeltme taze bir işçiye gider.",
  "c4.l": "Biçim: şeffaf çerçevenin içindeki küp, worktree'sindeki işçidir.",
  "c5.k": "Kapılar · 0 token", "c5.h": "Model devreye girmeden ucuz kontroller.",
  "c5.p": "Ön kontrol, otomatik düzeltme, sonra ilk hatada duran kapı. Taban commit'te zaten var olan hatalar düşülür. Hata uzun bir log olarak değil kısa bir özet olarak döner. Görev başına iki deneme, ilki dahil.",
  "c5.l": "Biçim: üst üste dört halka; ön kontrol, otomatik düzeltme, kapı ve log sıkıştırma.",
  "c6.k": "Denetleyici · salt okunur", "c6.h": "Başka bir model ailesi denetler.",
  "c6.p": "Başka bir aileden, taze ve salt okunur bir denetleyici her sonucu okur. Yalnızca blocker ve major bulgular işi geri çevirir. Küçük bulgular birleştirme kartında bekler.",
  "c6.l": "Biçim: sekizyüzlü denetleyicidir. Kırmızı, bir bulgu işaretlediği anlamına gelir.",
  "c7.k": "Birleştirme kartı", "c7.h": "Birleştirme sizin kararınız.",
  "c7.p": "Tek bir kart: hazırlanmış diff, kapı sonucu ve denetim özeti. Merge ya da Reject. Siz onaylamadan main'e hiçbir şey inmez.",
  "c7.l": "Biçim: işçiler tek bir çubukta, main'de toplanır. Kırmızı hücre, sizi bekleyen onaydır.",
  "c8.k": "AI Lab · yerel SQLite", "c8.h": "Koşu yerel veriye dönüşür.",
  "c8.p": "Telemetri ~/.aios/lab.db dosyasına gider. AI Lab model bazlı istatistikleri, isteğe bağlı gölge A/B koşularını ve deterministik bir danışmanı gösterir. Politika değişiklikleri yalnızca sizin onaylayacağınız bir diff olarak gelir.",
  "c8.l": "Biçim: nokta çubuk grafik. Temsilidir: yükseklikler veri değildir.",
  "t1": "Sağlayıcılar", "t2": "Ajan", "t3": "Plan", "t4": "İşçiler", "t5": "Kapılar", "t6": "Denetleyici", "t7": "Birleştirme", "t8": "Lab",
  "tag.ill": "Temsili",
  "fe.k": "Özellikler", "fe.h": "Pencerede neler var.",
  "r1.h": "Depolarınız, IDE düzenli tek pencerede.",
  "r1.p": "Etkinlik çubuğu, dosya ağacı, sekmeler, kalıcı bir ajan paneli ve durum çubuğu. Dosyalar salt okunurdur: aios IDE'nizin yerine değil, yanında çalışır.",
  "r1.b1": "Projeyi Gözat… ile ekleyin: bir klasör penceresi. Yol yazmak yok.",
  "r1.b2": "Projeyi x ile çalışma alanından kaldırın. Dosyalarınız, git geçmişiniz ve koşu geçmişiniz olduğu gibi kalır.",
  "r1.b3": "Ajan panelinde Ask, Design ve Build kipleri.",
  "f1.c": "Ana pencere",
  "r2.h": "Diff'i okuyun, sonra birleştirin.",
  "r2.p": "Her koşu bir birleştirme onayıyla biter: hazırlanmış diff, kapı sonucu ve denetleyicinin kararı tek kartta. Merge ya da Reject. Engelleyici olmayan bulgular döngüyü yeniden başlatmak yerine burada bekler.",
  "r2.n": "Ekran görüntüleri, sağlayıcı CLI'ının betikli bir taklidini kullanır; gerçek LLM yoktur.",
  "f2.c": "Run sekmesi, birleştirme onayı",
  "r3.h": "Yalnızca öneride bulunan bir AI Lab.",
  "r3.p": "Telemetri yerel bir SQLite dosyasına, ~/.aios/lab.db'ye gider. Lab, model bazlı istatistikleri, isteğe bağlı gölge A/B koşularını ve deterministik bir danışmanı gösterir. routing_policy.yaml değişiklikleri yalnızca sizin onaylayacağınız bir diff olarak yazılır.",
  "r3.n": "Asgari örnek sayısının altındaki sonuçlar güvenilmez olduğu için gösterilmez.",
  "f3.c": "AI Lab",
  "r4.h": "YAML düzenlemeden modelleri bağlayın.",
  "r4.p": "Ayarlar > Sağlayıcılar > Bağlantılar, kurulu CLI'ları ve yerel sunucuları (Ollama, LM Studio, llama.cpp) bulur, kopyalayabileceğiniz kurulum ve oturum açma komutlarını gösterir; Connect ise ~/.aios/providers.local.yaml dosyasına yazar. Algılama hiçbir zaman model çağırmaz. Sistem sağlığı, aios doctor ile aynı teşhisi çalıştırır.",
  "f4.c": "Ayarlar, sistem sağlığı", "f5.c": "Komut paleti, Cmd/Ctrl+K", "f6.c": "Proje genelinde arama",
  "alt.ide": "aios'un IDE düzenli penceresi: etkinlik çubuğu, dosya ağacı, açık bir dosya sekmesi, ajan paneli ve durum çubuğu.",
  "alt.run": "aios Run sekmesi: hazırlanmış diff, geçen kapı ve Merge ile Reject düğmeleri.",
  "alt.lab": "AI Lab: tamamlanan üç koşunun model bazlı istatistikleri ve geçmişi.",
  "alt.settings": "Ayarlar, Sistem sağlığı: ortam teşhisi ve sürücü durumu.",
  "alt.palette": "Komut paleti.",
  "alt.search": "Arama paneli: proje genelindeki sonuçlar, her biri kendi satırında açılır.",
  "sp.k": "Teknik özellikler", "sp.h": "Kısa hali, bir tablo olarak.",
  "s1k": "Sürücüler", "s1v": "claude, codex, agy (Antigravity CLI) ve Ollama, LM Studio, llama.cpp gibi OpenAI uyumlu yerel sunucular. API anahtarı yok, aios'tan token başı ücret yok.",
  "s2k": "Roller", "s2v": "triage, planner, worker, compressor, verifier. Antigravity yalnızca salt okunur rolleri üstlenir; bayrakları ve çıktısı canlı bir agy'ye karşı doğrulanmamıştır.",
  "s3k": "Yalıtım", "s3v": "Görev başına bir git worktree, deponuzun dışında ~/.aios/worktrees/ altında. Ask ve Design oturumları salt okunurdur, worktree açmaz.",
  "s4k": "Kapılar", "s4v": "Ön kontrol, otomatik düzeltme, ilk hatada duran kapı, deterministik log sıkıştırma. Hepsi düz Python: 0 token.",
  "s5k": "Denemeler", "s5v": "Görev başına max_attempts = 2, ilki dahil. Blocked, no-progress ve infra hataları hemen yükseltilir.",
  "s6k": "Doğrulama", "s6v": "Başka bir model ailesi, salt okunur. Yalnızca blocker ve major bulgular döngüyü yeniden başlatır.",
  "s7k": "Birleştirme", "s7v": "Birleştirme kartında insan onayı: Merge ya da Reject.",
  "s8k": "Depolama", "s8v": "Yerel SQLite (~/.aios/lab.db). Yapılandırma ~/.aios/ altında. aios hiçbir şey yüklemez.",
  "s9k": "Ağ", "s9v": "Yalnızca loopback (127.0.0.1). Her istek, her başlatmada yenilenen bir bearer token ister.",
  "s10k": "Platformlar", "s10v": "Masaüstü uygulaması: macOS arm64, imzasız, debug sürümleri. Daemon: Python 3.12+ ve git 2.30+. Arayüz: bir tarayıcı. Windows ve Linux test edilmiş olarak iddia edilmez.",
  "s11k": "Diller", "s11v": "Arayüz varsayılan olarak İngilizcedir, Türkçe seçilebilir.",
  "s12k": "Lisans", "s12v": "MIT.",
  "in.k": "Kurulum", "in.h": "İlk koşuya dört komut.",
  "in.p": "git 2.30+, uv ile Python 3.12+, Node.js 20+ ve en az bir sürücü gerekir: oturum açılmış bir claude, codex ya da agy CLI'ı veya Ollama gibi yerel bir sunucu. Önce harcanabilir bir depoda deneyin.",
  "in.1t": "Daemon'u kurun ve yapılandırmayı üretin", "in.1h": "~/.aios içindeki mevcut dosyaların üzerine hiçbir zaman yazılmaz.",
  "in.2t": "Ortamınızı denetleyin", "in.2h": "Çıkış kodu 0 tamam, 1 uyarı, 2 engelleyen sorun demektir.",
  "in.3t": "Önce daemon'u, sonra arayüzü başlatın", "in.3h": "İkinci komutu başka bir terminalde, depo kökünden çalıştırın, sonra http://localhost:5173 adresini açın. ~/.aios/config.yaml yoksa daemon kurulum kipinde başlar.",
  "in.4t": "Bir proje ekleyin", "in.4h": "Ya da uygulamada + Project'e tıklayıp klasörü Gözat… ile seçin. aios init hiçbir şeyi commit etmez, var olan dosyaların üzerine yazmaz.",
  "in.5t": "Google hesabı mı? Antigravity CLI kullanın.",
  "in.5p": "Gemini CLI, 2026-06-18 tarihinde kişisel Google hesaplarına hizmet vermeyi bıraktı. Kişisel hesap için Antigravity CLI'ı kurup oturum açın. Sürücüsü yalnızca salt okunur rollerle sınırlıdır ve bazı kısımları canlı bir agy'ye karşı doğrulanmamıştır.",
  "in.6t": "Masaüstü uygulamasını mı tercih edersiniz?",
  "in.6p": "Tauri kabuğu daemon'u sizin için başlatır ve durdurur. Yalnızca macOS arm64, imzasız, debug sürümleri. Bu yol için Rust gerekir.",
  "copy": "Kopyala", "copied": "Kopyalandı",
  "fq.k": "SSS", "fq.h": "Dokümanlardan yanıtlanan sorular.",
  "q1": "API anahtarı gerekir mi?", "a1": "Hayır. aios, zaten oturum açtığınız resmî CLI'ları (claude, codex, agy) ve OpenAI uyumlu yerel sunucuları sürer. API anahtarı yok, aios'tan token başı ücret yok.",
  "q2": "Hangi sağlayıcılar çalışır?", "a2": "Claude Code, Codex, Antigravity (yalnızca salt okunur roller, kısmen doğrulanmamış) ve Ollama, LM Studio, llama.cpp gibi yerel sunucular. Gemini CLI artık kişisel Google hesaplarına hizmet vermiyor; onlar için Antigravity kullanın.",
  "q3": "Kodum makinemden çıkıyor mu?", "a3": "aios'un kendisi çıkarmaz: daemon loopback üzerinde çalışır ve barındırılan bir hizmet yoktur. Bir modelin ne gördüğü, yönlendirdiğiniz sürücüye bağlıdır. Bulut CLI'ı, bağlam dilimini kendi hesabınız ve şartlarınız altında o sağlayıcıya gönderir; yerel sunucu makinenizde tutar. Her alt ajan yalnızca kendi dilimini alır, deponun tamamını değil.",
  "q4": "Maliyeti nedir?", "a4": "aios ücretsiz ve MIT lisanslıdır. Kullanım, zaten sahip olduğunuz abonelikler ya da yerel modeller üzerinden, onların şartlarına göre yürür.",
  "q5": "Ajanlar dosyalarımı doğrudan değiştirebilir mi?", "a5": "Hayır. Build işi deponuzun dışındaki git worktree'lerinde yapılır ve yalnızca birleştirme kartı üzerinden iner. Ask ve Design oturumları salt okunurdur.",
  "q6": "Windows ya da Linux?", "a6": "Masaüstü uygulaması yalnızca macOS arm64 (imzasız, debug sürümleri). Daemon Python, arayüz tarayıcıda çalışır ve kısayol tablosunda Windows ile Linux için Ctrl yazar; ancak dokümanlar Windows ya da Linux'u test edilmiş olarak iddia etmez.",
  "q7": "Kontroller sürekli başarısız olursa ne olur?", "a7": "Bir görev iki deneme alır, ilki dahil; yeniden denemeye tam log yerine kısa, deterministik bir özet verilir. Sonrasında ya da blocked, no-progress veya infra hatasında görev yükseltilir: sizin kararınızı bekler.",
  "q8": "Bir IDE mi?", "a8": "Hayır. Arayüz IDE tarzı bir düzen kullanır ama dosyalar salt okunurdur. IDE'nizin yanında çalışır ve git depolarınız üzerinde iş yapar.",
  "ft.p": "Önce harcanabilir bir depoda deneyin. Geri dönüşsüz tek adım sizindir.",
  "ft.rel": "Sürümler", "ft.con": "Katkıda bulunun", "ft.lic": "Lisans (MIT)",
  "ft.d": "aios bağımsız, açık kaynak bir orkestrasyon katmanıdır. Üçüncü taraf hiçbir yapay zekâ hizmetini pakete dahil etmez, yeniden satmaz ya da atlatmaz. Kullanıcılar resmî CLI araçlarını kendi hesapları ve hizmet şartları altında, yerel açık ağırlıklı modellerin yanında çalıştırır. Bu sayfadaki sahneler diyagramdır; gösterilen sayı ya da çubuklar temsilidir.",
};

export function initialLang(): Lang {
  const q = new URLSearchParams(location.search).get("lang");
  if (q === "en" || q === "tr") return q;
  try {
    const s = localStorage.getItem(KEY);
    if (s === "en" || s === "tr") return s;
  } catch { /* storage blocked */ }
  return navigator.language?.toLowerCase().startsWith("tr") ? "tr" : "en";
}

export function saveLang(l: Lang): void {
  try { localStorage.setItem(KEY, l); } catch { /* storage blocked */ }
}

export function t(lang: Lang, key: string, en: string): string {
  return lang === "tr" ? (tr[key] ?? en) : en;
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
