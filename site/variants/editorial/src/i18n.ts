// English lives in the HTML (it is the no-JS fallback); this file holds the
// Turkish text and the language plumbing. Turkish is written, not translated.
export type Lang = "en" | "tr";
const KEY = "aios-editorial-lang";

export const META = {
  en: {
    title: "aios: Nothing merges until you have looked",
    desc: "A long read about aios, an open-source AI engineering OS: one main agent, workers in separate git worktrees, cheap gates before any LLM review, a verifier from another model family, and a merge button only you can press.",
  },
  tr: {
    title: "aios: Siz bakmadan hiçbir şey birleşmez",
    desc: "Açık kaynak yapay zekâ mühendislik işletim sistemi aios üzerine uzun bir yazı: tek ana ajan, ayrı git worktree'lerinde çalışan işçiler, LLM denetiminden önce ucuz kapılar, başka bir model ailesinden denetleyici ve yalnızca sizin basabileceğiniz bir birleştirme düğmesi.",
  },
} as const;

export const tr: Record<string, string> = {
  "skip": "Hikâyeye geç",
  "nav.toc": "İçindekiler", "nav.start": "Başlayın", "lang.label": "Dil",
  "hero.k": "Kod yazan bir makine üzerine uzun bir yazı",
  "hero.h": "Siz bakmadan hiçbir şey birleşmez.",
  "hero.deck": "Tek bir sohbet penceresinin nasıl bir ana ajana, ayrı git worktree'lerinde çalışan bir işçi grafiğine, ucuz bir engel parkuruna, hakem olarak bir yabancıya ve yalnızca sizin basabileceğiniz tek bir düğmeye dönüştüğü.",
  "hero.by": "aios · açık kaynak · MIT · kendi makinenizde çalışır",
  "hero.go": "Okumaya başla",
  "toc.h": "Bu sayıda",
  "toc.0": "Pano sorunu", "toc.1": "Tek kapı", "toc.2": "Plan bir graf", "toc.3": "Ayrı odalar", "toc.4": "Önce ucuz olanlar",
  "toc.5": "Bir yabancı okur", "toc.6": "Karar sizin", "toc.7": "Not tutar", "toc.8": "Sizin makineniz", "toc.9": "Sıra sizde",

  "cap.0": "Şekil 1. Kopyala-yapıştır döngüsü, canlı modelden çizildi.",
  "cap.1": "Şekil 2. Sisteme açılan tek kapı.",
  "cap.2": "Şekil 3. DAG olarak bir görev. Oklar, bitmesi gerekenden onu bekleyene doğru gider.",
  "cap.3": "Şekil 4. Beş işçi, beş worktree. Her kutu bir oda.",
  "cap.4": "Şekil 5. Çentikler kapıdır; her devirde dört tane.",
  "cap.5": "Şekil 6. Denetleyici işi kırmızı kalemle işaretler.",
  "cap.6": "Şekil 7. Çizgiler main'de buluşur, onayı bir insan verir.",
  "cap.7": "Şekil 8. Kesikli olanlar: gölge rota, yerel defter, önerilen diff.",
  "cap.8": "Şekil 9. Bütün makine, loopback çerçevesinin içinde.",
  "cap.9": "Şekil 10. Çizim bitti. Kırmızı kare basmanız için orada.",
  "cap.note": "Tarayıcıda çizgi parçalarından canlı çizilir. Kaydırdıkça çizilir.",

  "tg.copy": "kopyala, yapıştır", "tg.again": "baştan anlat", "tg.tok": "token'lar yanıyor",
  "tg.you": "siz", "tg.main": "ana ajan", "tg.par": "paralel", "tg.wt": "kendi worktree'si",
  "tg.gates": "4 ucuz kapı", "tg.ver": "denetleyici: başka aile, salt okunur",
  "tg.mainb": "main", "tg.sign": "onay sizde", "tg.shadow": "gölge rota", "tg.sql": "yerel SQLite",
  "tg.diff": "politika diff'i", "tg.loop": "yalnız 127.0.0.1",
  "tg.p4": "Ollama, LM Studio", "tg.key": "API anahtarı yok", "tg.btn": "düğme",

  "f.0": "Pano sorunu", "h.0": "Saat dört, ve pano sizsiniz.",
  "p.0a": "Hata çıktısını yapıştırdınız. Model, artık göremediği bir dosya için düzeltme önerdi; dosyayı da yapıştırdınız. Model kendi düzeltmesini düzeltti. Bu arada depoyu dördüncü kez anlattınız ve her anlatım token olarak ölçüldü.",
  "p.0b": "Bunların hiçbiri zor değil. Hepsi büro işi; siz elle yapıyorsunuz, çok pahalı bir stajyer de talimat bekliyor.",
  "q.0": "Yavaş olan hiçbir zaman model değildi. Pencereler arasındaki mekik trafiğiydi.",

  "f.1": "Tek kapı", "h.1": "Tek bir ajanla konuşursunuz. Yalnızca birine.",
  "p.1a": "Hedefi Ana Ajan'a anlatın ve orada durun. Sistemde sizi dinleyen tek parça o. İşi böler, parçaları yönlendirir, dönen raporları okur.",
  "p.1b": "Yapmadığı şey ise deponuza dokunmak. Bu alçakgönüllülük değil, evin kuralı; üstelik işe yarar bir kural: sohbet ettiğiniz şey, dosyalarınızı düzenleyen şey değildir.",
  "n.rule": "Ev kuralı", "n.1": "Konuştuğunuz ajan düşünür. Yazı işini başkaları yapar.",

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
  "p.4b": "Hata, işçiye koca bir log yığını olarak değil, bu özet olarak döner. İşçi de sonsuza kadar deneyemez.",
  "st.2": "deneme hakkı, ilki dahil. Üçüncüsü yok.",

  "f.5": "Bir yabancı okur", "h.5": "İkinci bir görüş, başka bir aileden.",
  "p.5a": "Kapılardan geçmek, kontrollerin geçtiğini kanıtlar. Değişikliğin doğru olduğunu kanıtlamaz. Bu yüzden başka bir model ailesinden taze bir ajan sonucu salt okunur kipte inceler.",
  "q.5": "Hiçbir model kendi ödevini notlamaz.",
  "p.5b": "Taze olması, işçinin akıl yürütmesini baştan sona dinlememiş olması demek; bağlam şişmez. Yalnızca blocker ya da major işaretli bulgular işi yeniden döndürür. Küçük olanlar ve ince ayarlar sizi bekler.",

  "f.6": "Karar sizin", "h.6": "Siz olmadan hiçbir şey birleşmez.",
  "p.6a": "Size ulaşan şey bir merge kartı: hazırlanan diff, kapıların sonucu ve iki düğme. Birleştir ya da Reddet. Denetleyicinin küçük notları da kartta durur; böylece başka bir ajan turu yerine bir bakışa mal olurlar.",
  "pl.1": "Levha 1.", "pl.1t": "Biten bir koşunun birleştirme onayı ekranı. Bu yazıdaki ekran görüntüleri sağlayıcı CLI yerine betikli bir taklit kullanır; gerçek bir model yoktur.",

  "f.7": "Not tutar", "h.7": "Kendi yönlendirmesini denetleyen bir laboratuvar.",
  "p.7a": "Telemetri yerel bir SQLite dosyasında kalır. İsterseniz AI Lab gölge A/B deneyleri çalıştırır, bir istatistik danışmanı sonuçları okur. Danışman deterministiktir ve token harcamaz.",
  "p.7b": "Yönlendirmenin değişmesi gerektiğini düşündüğünde değiştirmez. Değişikliği bir diff olarak yazar ve onayınızı bekler.",
  "df.c": "Örnek yer tutucu, gerçek çıktı değil.",
  "st.0": "token, danışmanın harcadığı.",

  "f.8": "Sizin makineniz", "h.8": "Sizin oturumlarınız, sizin modelleriniz, sizin loopback'iniz.",
  "p.8a": "aios, zaten oturum açtığınız resmî komut satırı araçlarını sürer: Claude Code, Codex ve Google'ın Antigravity CLI'ı. Yerel modeller Ollama ya da LM Studio ile katılır. Kendi API anahtarı da, token başına faturası da yoktur.",
  "p.8b": "Daemon yalnızca loopback'i dinler ve her istek, başlangıçta üretilen bir bearer token ister. Worktree'ler deponuzun dışında durur.",
  "n.dated": "Tarihli not", "n.8": "Gemini CLI, 18 Haziran 2026'da kişisel Google hesaplarına hizmet vermeyi bıraktı. Kişisel hesap için Antigravity CLI kurun; sürücüsü şimdilik yalnızca okuma rollerinde (planlama, denetim) çalışır. Kurulum ekranı elinizdekini bulur ve komutları gösterir; algılama hiçbir model çağırmaz.",
  "st.k": "gereken API anahtarı sayısı.",

  "f.9": "Sıra sizde", "h.9": "Klonlayın, çalıştırın, ilk birleştirmenizi onaylayın.",
  "p.9a": "Açık kaynak, MIT, bir avuç komut. git 2.30+, uv ile Python 3.12+, Node.js 20+ ve en az bir sürücü gerekir: oturum açılmış bir claude, codex ya da agy CLI'ı veya Ollama gibi yerel bir OpenAI uyumlu sunucu.",
  "c.1": "1. Daemon", "c.2": "2. Arayüz, ikinci bir terminalde", "copy": "Kopyala",
  "p.9b": "Henüz yapılandırma yok mu? Daemon kurulum kipinde açılır, arayüz tek tıkla bootstrap sunar. Elinizde model yok mu? Yerleşik mock sürücüyle her şeyi LLM olmadan deneyebilirsiniz; nasıl olduğu README'de.",
  "n.proj": "Projeler", "n.9": "Proje eklerken yol yazmak yok, Gözat'la seçersiniz. İşiniz bitince sol menüden kaldırırsınız; bu yalnızca listedeki kaydı siler, dosyalarınıza ve geçmişinize dokunmaz.",
  "pl.2": "Levha 2.", "pl.2t": "IDE tarzı düzen: dosya ağacı, editör sekmeleri, sağda ajan paneli. Dosyalar salt okunurdur; editörünüzün yanında durur.",
  "go.1": "Kaynak kod GitHub'da",
  "disc": "aios bağımsız, açık kaynaklı bir orkestrasyon katmanıdır. Üçüncü taraf hiçbir yapay zekâ hizmetini paketlemez, yeniden satmaz ya da atlatmaz: resmî CLI araçlarını kendi hesaplarınız ve kullanım koşullarınız altında, yerel açık ağırlıklı modellerin yanında çalıştırırsınız.",
  "foot.repo": "GitHub deposu", "foot.lic": "MIT Lisansı", "foot.top": "Başa dön",
};

const en: Record<string, string> = {};
let captured = false;

function capture(): void {
  if (captured) return;
  captured = true;
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    en[el.dataset.i18n!] = el.textContent ?? "";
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
  document.documentElement.lang = lang;
  document.title = META[lang].title;
  document.querySelector('meta[name="description"]')?.setAttribute("content", META[lang].desc);
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    const v = d[el.dataset.i18n!];
    if (v !== undefined) el.textContent = v;
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-attr]").forEach((el) => {
    const [attr, key] = el.dataset.i18nAttr!.split(":");
    const v = d[key!];
    if (v !== undefined) el.setAttribute(attr!, v);
  });
  document.querySelectorAll<HTMLImageElement>("img[data-shot]").forEach((img) => {
    img.src = `./img/${img.dataset.shot}${lang === "tr" ? "-tr" : ""}.png`;
  });
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang));
  });
  try { localStorage.setItem(KEY, lang); } catch { /* ignore */ }
}
