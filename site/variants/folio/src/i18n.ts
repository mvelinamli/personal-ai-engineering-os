// English lives in the HTML (it is the no-JS fallback); this file holds the
// Turkish text and the language plumbing. Turkish is written, not translated.
export type Lang = "en" | "tr";
const KEY = "aios-folio-lang";

export const META = {
  en: {
    title: "aios: Let the agents write it. You decide what merges.",
    desc: "aios is an open-source local app that splits your request across AI coding agents in separate git worktrees, has a different model family review the result, and hands you a merge card. Your subscriptions, no API keys.",
  },
  tr: {
    title: "aios: Kodu ajanlar yazsın. Neyin birleşeceğine siz karar verin.",
    desc: "aios, isteğinizi ayrı git worktree'lerinde çalışan yapay zekâ kodlama ajanlarına bölen, sonucu başka bir model ailesine denetleten ve size bir merge kartı sunan açık kaynaklı yerel bir uygulama. Kendi aboneliklerinizle çalışır, API anahtarı gerekmez.",
  },
} as const;

export const tr: Record<string, string> = {
  "skip": "İçeriğe geç",
  "nav.how": "Nasıl çalışır", "nav.feat": "Özellikler", "nav.docs": "Belgeler", "nav.start": "Başlayın", "lang.label": "Dil",

  "hero.k": "Kişisel Yapay Zekâ Mühendislik İşletim Sistemi",
  "hero.h": "Kodu ajanlar yazsın. Neyin birleşeceğine siz karar verin.",
  "hero.sub": "aios, isteğinizi her biri kendi git worktree'sinde çalışan yapay zekâ kodlama ajanlarına bölen, sonucu başka bir model ailesine denetleten ve size bir merge kartı sunan yerel bir uygulama. Zaten sahip olduğunuz aboneliklerle çalışır. API anahtarı gerekmez.",
  "hero.cta1": "Başlayın", "hero.cta2": "Nasıl çalıştığına bakın",
  "hero.meta": "macOS uygulaması + yerel daemon",
  "hero.alt": "aios birleştirme onay ekranı: /version uç noktası ekleyen hazırlanmış bir diff ile Yan yana, Birleşik, Reddet ve Birleştir düğmeleri.",
  "pl.n": "Levha",
  "hero.cap": "Biten bir koşunun merge kartı. Kırmızı halka bizim; düğme sizin.",
  "pr.1": "API anahtarı yok", "pr.1d": "Zaten oturum açtığınız abonelik CLI'larını ve yerel modelleri sürer.",
  "pr.2": "Ajan başına bir worktree", "pr.2d": "Deponuzun dışında açılır. Koşu sürerken checkout'unuza dokunulmaz.",
  "pr.3": "Başka aileden bir denetleyici", "pr.3d": "Taze, salt okunur bir ajan işi size gelmeden önce kontrol eder.",
  "pr.4": "Yalnızca loopback", "pr.4d": "Daemon 127.0.0.1'i dinler ve her istek bir token ister.",

  "st.k": "Nasıl çalışır", "st.h": "Tek bir istekten tek bir birleştirmeye, on çizimde.",
  "st.p": "Çoğu yapay zekâ kodlama aracı size bir sohbet kutusu ve bir diff verir. aios ikisinin arasında olup bitenle ilgilenir: kim planlar, iş nerede yapılır, onu ne denetler ve kim karar verir. Kaydırmaya devam edin. Çizim siz okudukça yapılır; önemli yerlerde gerçek uygulamaya dönüşür.",

  "cap.0": "Şekil 1. Kopyala-yapıştır döngüsü, canlı modelden çizildi.",
  "cap.1": "Levha 2. Tek kutu: Ask, Design, Build. Gerçek ekran, kırmızı kalem bizim.",
  "cap.2": "Şekil 3. DAG olarak bir görev. Oklar, bitmesi gerekenden onu bekleyene doğru gider.",
  "cap.3": "Şekil 4. Beş işçi, beş worktree. Her kutu bir oda.",
  "cap.4": "Şekil 5. Çentikler kapıdır; her devirde dört tane.",
  "cap.5": "Şekil 6. Denetleyici işi kırmızı kalemle işaretler.",
  "cap.6": "Levha 7. Merge kartı. Çizgiler main'de buluşur, onayı bir insan verir.",
  "cap.7": "Levha 8. AI Lab. Kesikli olanlar: gölge rota, yerel defter, önerilen diff.",
  "cap.8": "Levha 9. Sistem sağlığı ve Sağlayıcılar. Her şey loopback çerçevesinin içinde.",
  "cap.9": "Şekil 10. Çizim bitti. Kırmızı kare basmanız için orada.",

  "tg.copy": "kopyala, yapıştır", "tg.again": "baştan anlat", "tg.tok": "token'lar yanıyor",
  "tg.you": "siz", "tg.main": "ana ajan", "tg.w1": "Ask, Design, Build", "tg.par": "paralel", "tg.wt": "kendi worktree'si",
  "tg.gates": "4 ucuz kapı", "tg.ver": "denetleyici: başka aile, salt okunur",
  "tg.mainb": "main", "tg.sign": "onay sizde", "tg.w2": "tek Birleştir düğmesi", "tg.shadow": "gölge rota", "tg.sql": "yerel SQLite",
  "tg.diff": "politika diff'i", "tg.w3": "siz onaylamadan uygulanmaz", "tg.loop": "yalnız 127.0.0.1",
  "tg.p4": "Ollama, LM Studio", "tg.key": "API anahtarı yok", "tg.w4": "Sağlayıcılar, elle düzenleme yok", "tg.btn": "düğme",

  "f.0": "Pano sorunu", "h.0": "Saat dört, ve pano sizsiniz.",
  "p.0a": "Hata çıktısını yapıştırdınız. Model, artık göremediği bir dosya için düzeltme önerdi; dosyayı da yapıştırdınız. Model kendi düzeltmesini düzeltti. Bu arada depoyu dördüncü kez anlattınız ve her anlatım token olarak ölçüldü.",
  "q.0": "Yavaş olan hiçbir zaman model değildi. Pencereler arasındaki mekik trafiğiydi.",

  "f.1": "Tek kapı", "h.1": "Tek bir ajanla konuşursunuz. Yalnızca birine.",
  "p.1a": "Hedefi Ana Ajan'a anlatın ve orada durun. Sistemde sizi dinleyen tek parça o. İşi böler, parçaları yönlendirir, dönen raporları okur.",
  "p.1b": "Yapmadığı şey ise deponuza dokunmak. Bu evin kuralı ve işe yarayan bir kural: sohbet ettiğiniz şey, dosyalarınızı düzenleyen şey değildir.",
  "n.look": "Sağa bakın", "n.1": "Bu, gerçek ajan paneli. Ask bir proje hakkında salt okunur soru-cevap, Design bir atölye, Build ise bir koşu başlatır.",

  "f.2": "Plan bir graf", "h.2": "Büyük görevler küçülür, küçükler sıralarını bilir.",
  "p.2a": "Ana Ajan görevi alt görevlerden oluşan bir DAG'a böler. Başka hiçbir şeye bağlı olmayanlar aynı anda çalışır; bağlı olanlar ebeveynlerini bekler. İlk ajan başlamadan önce planı siz okur ve onaylarsınız.",
  "n.gloss": "Sözlük", "n.2": "DAG: yönlü, döngüsüz graf. Neyin neyi beklettiğini bilen ve kendi kuyruğuna geri dönmeyen bir yapılacaklar listesi.",
  "p.2b": "Geriye bir sorun kalıyor. Aynı depoya yazan beş ajan, çok özel bir tür birleştirme çatışmasının reçetesidir.",

  "f.3": "Ayrı odalar", "h.3": "Her işçinin kendine ait bir odası var.",
  "p.3a": "Her alt ajan, deponuzun dışında açılmış kendi git worktree'sinde çalışır. İşi için gereken bağlam dilimini görür, değişikliklerini yazar, raporunu verir ve gider. Çalışma ağacınız orada biri olduğundan hiç haberdar olmaz.",
  "p.3b": "Ortak karalama dizini yok. Checkout'unuzda yarım uygulanmış düzenleme yok. Başka işçinin döküntüsünde yüzen işçi yok.",

  "f.4": "Önce ucuz olanlar", "h.4": "Pahalı model en son davet edilir.",
  "p.4a": "Herhangi bir LLM'den bir şeyi denetlemesi istenmeden önce iş, dört ucuz ve mekanik adımdan geçmek zorunda. Bunların yakaladığı her şey neredeyse bedavaya gelir.",
  "s.1": "Ön kontrol.", "s.1d": "Görev çalıştırılabilir mi?",
  "s.2": "Otomatik düzeltme.", "s.2d": "Araçların onarabildiğini araçlar onarsın.",
  "s.3": "Hızlı başarısız kapı.", "s.3d": "Lint, tipler, testler. İlk hatada dur.",
  "s.4": "Sıkıştırma.", "s.4d": "Log'u deterministik olarak kısa bir özete indir.",
  "p.4b": "Hata, işçiye koca bir log yığını olarak değil, bu özet olarak döner. İşçi de sonsuza kadar deneyemez: ilki dahil en fazla iki deneme hakkı var.",

  "f.5": "Bir yabancı okur", "h.5": "İkinci bir görüş, başka bir aileden.",
  "p.5a": "Kapılardan geçmek, kontrollerin geçtiğini kanıtlar. Değişikliğin doğru olduğunu kanıtlamaz. Bu yüzden başka bir model ailesinden taze bir ajan sonucu salt okunur kipte inceler.",
  "q.5": "Hiçbir model kendi ödevini notlamaz.",
  "p.5b": "Taze olması, işçinin akıl yürütmesini baştan sona dinlememiş olması demek; bağlam şişmez. Yalnızca blocker ya da major işaretli bulgular işi yeniden döndürür. Küçük olanlar ve ince ayarlar sizi bekler.",

  "f.6": "Karar sizin", "h.6": "Siz olmadan hiçbir şey birleşmez.",
  "p.6a": "Size ulaşan şey bir merge kartı: hazırlanan diff, kapıların sonucu ve iki düğme. Birleştir ya da Reddet. Denetleyicinin küçük notları da kartta durur; böylece başka bir ajan turu yerine bir bakışa mal olurlar.",
  "n.6": "Bu sayfadaki ekran görüntüleri sağlayıcı CLI yerine betikli bir taklit kullanır; gerçek bir model yoktur.",

  "f.7": "Not tutar", "h.7": "Kendi yönlendirmesini denetleyen bir laboratuvar.",
  "p.7a": "Telemetri yerel bir SQLite dosyasında kalır. İsterseniz AI Lab gölge A/B deneyleri çalıştırır, bir istatistik danışmanı sonuçları okur. Danışman deterministiktir ve token harcamaz.",
  "p.7b": "Yönlendirmenin değişmesi gerektiğini düşündüğünde değiştirmez. Değişikliği bir diff olarak yazar ve onayınızı bekler.",

  "f.8": "Sizin makineniz", "h.8": "Sizin oturumlarınız, sizin modelleriniz, sizin loopback'iniz.",
  "p.8a": "aios, zaten oturum açtığınız resmî komut satırı araçlarını sürer: Claude Code, Codex ve Google'ın Antigravity CLI'ı. Yerel modeller Ollama, LM Studio ya da llama.cpp ile katılır. Kendi API anahtarı da, token başına faturası da yoktur.",
  "p.8b": "Daemon yalnızca loopback'i dinler ve her istek, başlangıçta üretilen bir bearer token ister. Bir sağlayıcıyı bağlamak Ayarlar'da bir düğme; YAML ile uğraşmak değil.",

  "f.9": "Sıra sizde", "h.9": "Şimdi düğmeye siz basın.",
  "p.9a": "Makinenin tamamı bu. Açık kaynak, MIT lisanslı ve bir avuç komut uzağınızda.",
  "go.1": "aios'u kurun",

  "ft.k": "Özellikler", "ft.h": "Kutudan neler çıkıyor.",
  "ft.p": "On bir şey; her biri, aksi halde sizin adınıza verilecek ya da unutulacak bir karar.",
  "x.1": "Ask, Design, Build", "x.1d": "Kalıcı tek ajan panelinde üç kip. Ask, AST bağlamıyla salt okunur soru-cevap. Design, farklı bir ailenin eleştirdiği, depodan bağımsız bir atölye. Build, tüm boru hattını çalıştırıp bir merge kartıyla biter.",
  "x.2": "Planlar graftır", "x.2d": "Ana Ajan görevi bir DAG'a böler. Bağımsız alt görevler paralel çalışır, bağımlı olanlar bekler. İlk ajan başlamadan planı siz onaylarsınız.",
  "x.3": "Ajan başına bir worktree", "x.3d": "Her alt ajan, deponuzun dışında <code>~/.aios/worktrees/</code> altındaki kendi git worktree'sinde çalışır ve yalnızca kendi bağlam dilimini görür.",
  "x.4": "Önce ucuz kapılar", "x.4d": "Ön kontrol, otomatik düzeltme, hızlı başarısız lint/tip/test kapısı, ardından deterministik log sıkıştırma; hepsi hiçbir LLM bir şeyi denetlemeden önce. En fazla iki deneme.",
  "x.5": "Aileler arası denetim", "x.5d": "Başka bir model ailesinden taze bir ajan sonucu salt okunur kipte inceler. Yalnızca blocker ve major bulgular döngüyü yeniden başlatır.",
  "x.6": "Merge kartı", "x.6d": "Hazırlanan diff, yan yana ya da birleşik; kapı sonucu ve iki düğme: Birleştir ve Reddet. Birine basmadan branch'inize hiçbir şey inmez.",
  "x.7": "Öneren ama uygulamayan bir AI Lab", "x.7d": "Yerel SQLite dosyasında telemetri, isteğe bağlı gölge A/B koşuları ve deterministik bir istatistik danışmanı. Yönlendirme değişiklikleri diff olarak yazılır, yalnızca siz onaylayınca uygulanır.",
  "x.8": "Yapılandırma dosyası değil, bağlantılar", "x.8d": "Ayarlar &rsaquo; Sağlayıcılar &rsaquo; Bağlantılar, kurulu CLI'ları ve yerel sunucuları (Ollama, LM Studio, llama.cpp) bulur, kopyalayabileceğiniz kurulum ve oturum açma komutlarını gösterir; Bağlan ayrı bir <code>providers.local.yaml</code> yazar. <code>config.yaml</code> dosyanız asla yeniden yazılmaz.",
  "x.9": "Yazmadan seçtiğiniz, istediğinizde kaldırdığınız projeler", "x.9d": "+ Proje, yol alanı yerine bir klasör seçici açar (ana dizininizin içinde, git depoları işaretli). Projeyi sol menüden x ile ya da sağ tıkla kaldırırsınız; yalnızca listedeki kayıt gider, dosyalarınıza ve geçmişinize dokunulmaz.",
  "x.10": "Salt okunur IDE düzeni", "x.10d": "Gezgin, proje araması, sekmeler, kalıcı bir ajan paneli, komut paleti (<code>Cmd/Ctrl+K</code>) ve dosyaya git (<code>Cmd/Ctrl+P</code>). Dosyalar salt okunurdur: editörünüzün yerine değil, yanında çalışır.",
  "x.11": "Doctor, bootstrap ve kurulum kipi", "x.11d": "<code>aios bootstrap</code> hiçbir şeyin üzerine yazmadan ilk yapılandırmanızı üretir, <code>aios doctor</code> ortamı model çağırmadan denetler; yapılandırması olmayan daemon, tek tıkla bootstrap sunan bir kurulum kipinde açılır.",

  "pa.k": "Uygulamada", "pa.h": "Gerçek ekranlar, maket yok.",
  "pa.p": "Arayüzden doğrudan alınmış görüntüler. Sağlayıcı CLI yerine betikli bir taklitle çekildiler; yani bu koşuları gerçek bir model üretmedi. Tam boyut için bir levhaya tıklayın.",
  "pa.1": "Çalışma alanı. Solda projeler ve dosyalar, ortada sekmeler, sağda ajan paneli.", "pa.1a": "Ana aios çalışma alanı: etkinlik çubuğu, dosya ağacı, açık bir dosya sekmesi, ajan paneli ve durum çubuğu.",
  "pa.2": "Komut paleti, <code>Cmd/Ctrl+K</code>.", "pa.2a": "Çalışma alanının üzerinde açık aios komut paleti.",
  "pa.3": "Proje araması. Her sonuç ilgili satırda açılır.", "pa.3a": "aios'ta proje genelinde arama sonuçları; her biri kendi satırında açılır.",
  "pa.4": "AI Lab: model başına istatistikler ve koşu geçmişi; Shadow ve Advisor sekmeleriyle.", "pa.4a": "AI Lab: model başına istatistikler ve koşu geçmişi.",
  "pa.5": "Sistem sağlığı. <code>aios doctor</code> ile aynı denetimler, model çağrısı yok.", "pa.5a": "Ayarlar ve Sistem sağlığı: ortam teşhisi ve sürücü durumu.",
  "pa.6": "Birleştirme onayı. Yan yana ya da birleşik, sonra Birleştir ya da Reddet.", "pa.6a": "Biten bir koşunun birleştirme onay ekranı.",

  "pv.k": "Bağlayın", "pv.h": "Zaten ödediğiniz abonelikleri getirin.",
  "pv.p": "aios hiçbir modeli yeniden satmaz ya da araya girip aktarmaz. Resmî CLI'ları kendi hesabınızla, yerel açık ağırlıklı modellerin yanında çalıştırır. Uygulamada Ayarlar &rsaquo; Sağlayıcılar &rsaquo; Bağlantılar, nelerin kurulu olduğunu bulur ve bağlantıyı sizin yerinize yazar. Algılama hiçbir model çağırmaz.",
  "pv.agy": "yalnızca okuma rolleri", "pv.local": "Yerel sunucular", "pv.locald": "Ollama, LM Studio, llama.cpp", "pv.gem": "yalnızca ücretli API anahtarı ya da Code Assist",
  "n.dated": "Tarihli not", "n.8": "Gemini CLI, 18 Haziran 2026'da kişisel Google hesaplarına hizmet vermeyi bıraktı. Kişisel hesap için Antigravity CLI kurun. Sürücüsü yalnızca okuma rolleriyle (planlama, denetim, Ask, Design) sınırlı, çünkü agy'nin belgelenmiş katı bir salt okunur kipi yok; bunu aios kendisi uygular. Bayrakları ve çıktı biçimleri henüz gerçek bir agy karşısında doğrulanmadı.",
  "c.agy": "Antigravity CLI, kişisel Google hesabı",

  "in.k": "Başlayın", "in.h": "Klonlayın, çalıştırın, ilk birleştirmenizi onaylayın.",
  "in.p": "Açık kaynak, MIT, bir avuç komut. git 2.30+, uv ile Python 3.12+, Node.js 20+ ve en az bir sürücü gerekir: oturum açılmış bir claude, codex ya da agy CLI'ı veya Ollama gibi yerel bir OpenAI uyumlu sunucu.",
  "c.1": "1. Daemon", "c.2": "2. Arayüz, ikinci bir terminalde", "c.3": "Ya da masaüstü uygulaması (macOS)", "copy": "Kopyala",
  "in.n1": "Henüz yapılandırma yok mu? Daemon kurulum kipinde açılır, arayüz tek tıkla bootstrap sunar.",
  "in.n2": "Elinizde model yok mu? Yerleşik mock sürücüyle her şeyi LLM olmadan deneyebilirsiniz; nasıl olduğu, geçici bir HOME ile README'de.",
  "in.n3": "Masaüstü uygulaması şimdilik yalnızca macOS arm64, imzasız, yalnızca debug derlemeleri.",
  "in.readme": "Hızlı başlangıcın tamamını okuyun",

  "fq.k": "Sorular", "fq.h": "Daha önce soruldu, belgelerden yanıtlandı.",
  "q1": "API anahtarı gerekiyor mu?", "a1": "Hayır. Sürücüler resmî abonelik CLI'ları (claude, codex, agy) ve OpenAI uyumlu yerel sunucular; yani aios'tan API anahtarı da, token başına fatura da gelmez. Ücretli bir Gemini API anahtarı olanlar için bir Gemini sürücüsü de var.",
  "q2": "Hangi sağlayıcılar çalışıyor?", "a2": "Claude Code, Codex, Antigravity CLI ve Ollama, LM Studio, llama.cpp gibi OpenAI uyumlu yerel sunucular. Antigravity sürücüsü şimdilik yalnızca okuma rolleriyle sınırlı; bayrakları ve çıktı biçimleri henüz gerçek bir agy karşısında doğrulanmadı.",
  "q3": "Kodum makinemden çıkıyor mu?", "a3": "aios'un kendi barındırdığı bir hizmet yok. Daemon yalnızca loopback'i dinler, lab telemetrisi yerel bir SQLite dosyasıdır. Bir rol claude, codex ya da agy'ye yönlendirildiğinde, o CLI istemi kendi sağlayıcısına, siz çalıştırsanız nasıl gönderirse öyle, kendi hesabınız ve koşullarınız altında gönderir. Bir rolü yerel bir modele yönlendirirseniz her şey makinenizde kalır.",
  "q4": "Maliyeti ne?", "a4": "aios MIT lisanslı ve ücretsiz. Tasarım hedefi sıfır API maliyeti: zaten sahip olduğunuz abonelikleri kullanır; kullanım o planlardan düşer. Bütçeleri ve devre kesicileri bir model değil, deterministik Python uygular.",
  "q5": "Windows ya da Linux'ta çalışır mı?", "a5": "Masaüstü uygulaması şimdilik yalnızca macOS arm64 ve imzasız debug derlemesi. Daemon Python, arayüz bir web uygulaması ve belgeler Windows ile Linux için Ctrl kısayollarını sayıyor; ama bunun ötesinde bir platform sözü vermiyorlar, biz de vermiyoruz.",
  "q6": "Bir editör mü?", "a6": "Hayır. Düzen IDE tarzı ama dosyalar salt okunur. Editörünüzün yanında çalışır ve git depolarınız üzerinde iş yapar; değişiklikler branch'inize yalnızca merge kartıyla ulaşır.",
  "q7": "Bir koşu başarısız olursa ne olur?", "a7": "Bir işçinin ilki dahil en fazla iki denemesi var. Engellenme, ilerleme olmaması ve altyapı hataları ile aynı parmak izli tekrarlayan hatalar döngüye girmez, size yükseltilir.",

  "fn.h": "Siz bakmadan hiçbir şey birleşmez.", "fn.p": "Açık kaynak, kendi makinenizde çalışır ve son düğme sizin.", "fn.gh": "GitHub'da görün",

  "disc": "aios bağımsız, açık kaynaklı bir orkestrasyon katmanıdır. Üçüncü taraf hiçbir yapay zekâ hizmetini paketlemez, yeniden satmaz ya da atlatmaz: resmî CLI araçlarını kendi hesaplarınız ve kullanım koşullarınız altında, yerel açık ağırlıklı modellerin yanında çalıştırırsınız.",
  "foot.p": "Ürün", "foot.q": "Proje", "foot.prod": "Ürün", "foot.proj": "Proje",
  "foot.repo": "GitHub deposu", "foot.arch": "Mimari", "foot.con": "Katkıda bulunun", "foot.lic": "MIT Lisansı", "foot.top": "Başa dön",
};

const en: Record<string, string> = {};
const enHtml: Record<string, string> = {};
let captured = false;

/** Strings that carry inline markup (<code>) are swapped as HTML; they are ours, never user input. */
const isHtml = (v: string): boolean => v.includes("<code>") || v.includes("&rsaquo;");

function capture(): void {
  if (captured) return;
  captured = true;
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    const k = el.dataset.i18n!;
    if (el.children.length > 0 || (tr[k] && isHtml(tr[k]!))) enHtml[k] = el.innerHTML;
    else en[k] = el.textContent ?? "";
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-attr]").forEach((el) => {
    const [attr, key] = el.dataset.i18nAttr!.split(":");
    en[key!] = el.getAttribute(attr!) ?? "";
  });
}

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
  capture();
  const d = lang === "tr" ? tr : en;
  const h = lang === "tr" ? tr : enHtml;
  document.documentElement.lang = lang;
  document.title = META[lang].title;
  document.querySelector('meta[name="description"]')?.setAttribute("content", META[lang].desc);
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    const k = el.dataset.i18n!;
    if (k in enHtml) {
      const v = h[k];
      if (v !== undefined) el.innerHTML = v;
    } else {
      const v = d[k];
      if (v !== undefined) el.textContent = v;
    }
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-attr]").forEach((el) => {
    const [attr, key] = el.dataset.i18nAttr!.split(":");
    const v = d[key!];
    if (v !== undefined) el.setAttribute(attr!, v);
  });
  const sfx = lang === "tr" ? "-tr" : "";
  document.querySelectorAll<HTMLImageElement>("img[data-shot]").forEach((img) => {
    img.src = `./img/${img.dataset.shot}${sfx}.png`;
  });
  document.querySelectorAll<HTMLAnchorElement>("a[data-shot-href]").forEach((a) => {
    a.href = `./img/${a.dataset.shotHref}${sfx}.png`;
  });
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang));
  });
  try { localStorage.setItem(KEY, lang); } catch { /* ignore */ }
}
