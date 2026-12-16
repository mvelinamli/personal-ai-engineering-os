export type Lang = "en" | "tr";
type Dict = Record<string, string>;

const en0: Dict = {
  "meta.title": "aios: AI agents do the work, you press merge",
  "meta.desc": "aios is an open-source desktop app and local daemon. It splits a request across AI agents in isolated git worktrees, checks the result, and hands you a diff to merge or reject. MIT licensed.",
  skip: "Skip to content",
  "nav.how": "How it works", "nav.feat": "Features", "nav.docs": "Docs", "nav.gh": "GitHub", "nav.cta": "Get started",
  "nav.label": "Main", "lang.label": "Language",

  "hero.h": "AI agents do the work. You press merge.",
  "hero.p": "aios is a desktop app and local daemon. It splits a request across agents working in isolated git worktrees, checks what comes back, and stops at a diff that only you can accept.",
  "hero.cta": "Get started", "hero.gh": "View on GitHub",
  "hero.meta": "v1.1.1 · MIT · macOS desktop app + local daemon",
  "hero.scroll": "See how it works",
  "alt.hero": "The aios desktop app: project file tree, an open file and the agent panel on the right.",

  "c1.k": "Ask, Design, Build", "c1.h": "One agent to talk to.",
  "c1.p": "You talk to a single main agent. It reads the request, splits it into tasks and routes each one to a model. Ask is read-only Q&A about your code. Design is a workshop where a different model family critiques the plan. Build starts a run.",
  "alt.1": "The agent panel with Ask, Design and Build modes and a request box.",
  "c2.k": "Worktrees", "c2.h": "Every worker gets its own room.",
  "c2.p": "Each task runs in its own git worktree, kept under ~/.aios/worktrees and outside your repository. Workers run in parallel, report back and are gone. Your repository stays exactly as it was until you merge.",
  "alt.2": "The same app window repeated as a stack of layers, one for your repository and one per worktree.",
  "tag.repo": "Your repository", "tag.wt": "Worktree",
  "c3.k": "Gates and review", "c3.h": "Cheap checks first. Then a second opinion.",
  "c3.p": "Before any model reviews anything, plain code runs precheck, autofix and a fail-fast lint, type and test gate. Only what survives is read by a verifier from a different model family, in read-only mode. How deep that review goes scales with the change, and every call is logged by role.",
  "alt.3": "AI Lab statistics table: one row each for planner, triage, verifier and worker, with calls, success rate, timing, tokens and verification tier.",
  "c4.k": "Merge approval", "c4.h": "Nothing merges until you press the button.",
  "c4.p": "A finished run stops at a merge card: the staged diff, the gate result, Merge and Reject. Read it side by side or unified. Reject aborts the run. The merge is yours to make.",
  "alt.4": "A merge approval card with Side by side, Unified, Reject and Merge buttons above a unified diff that adds a /version endpoint.",
  "c5.k": "AI Lab", "c5.h": "A lab that suggests and never decides.",
  "c5.p": "Telemetry stays in a local SQLite file. Optional shadow A/B experiments and a deterministic statistics advisor can propose routing changes, and a change is written only as a diff you approve.",
  "alt.5": "The AI Lab header: metrics, shadow comparisons and policy suggestions, with the note that nothing is applied without your approval.",
  "c6.k": "Connections", "c6.h": "Bring the subscriptions you already have.",
  "c6.p": "In Settings, Providers, Connections, aios looks for installed CLIs (Claude Code, Codex, Antigravity CLI) and local servers such as Ollama and LM Studio. Connect saves your choice to a local file. Detection never calls a model, and no API keys are needed for these drivers.",
  "alt.6": "Settings, System health: a diagnosis that reports Ready, with the core tools and configuration checks listed below.",
  "step.1": "Agent", "step.2": "Worktrees", "step.3": "Review", "step.4": "Merge", "step.5": "Lab", "step.6": "Connect",

  "fin.h": "Your machine. Your accounts. Your merge.",
  "fin.p": "The daemon listens on 127.0.0.1 only, there is no hosted service, and the whole project is MIT licensed.",
  "fin.cta": "Get started", "fin.gh": "Read the source",

  "feat.k": "Features", "feat.h": "Everything runs on your machine.",
  "feat.p": "A thin desktop shell, a Python daemon and a web UI. No hosted service in between.",
  "f1.t": "Ask and Design sessions", "f1.d": "Read-only code Q&A with AST context, and a repository-independent design workshop where a different model family critiques the design. Promote a design to a Build run.",
  "f2.t": "Multi-provider pool", "f2.d": "Drivers are the official subscription CLIs behind a ProviderPool with a persistent circuit breaker, so a failing provider is skipped instead of retried forever.",
  "f3.t": "Local models", "f3.d": "Any OpenAI-compatible local server works as a driver: Ollama, llama.cpp, LM Studio and others.",
  "f4.t": "IDE-style workspace", "f4.d": "Activity bar, side panel, editor tabs, a persistent agent panel and a status bar. Files are read-only; aios runs next to your IDE, not instead of it.",
  "f5.t": "A doctor that costs 0 tokens", "f5.d": "aios doctor checks your environment and drivers without calling any model. aios init registers a project and never commits or overwrites by default.",
  "f6.t": "Local and private", "f6.d": "Loopback only, a bearer token regenerated on every start, secrets never logged, worktrees outside your repository.",

  "ev.k": "Everyday", "ev.h": "Built for working in it all day.",
  "ev.pal": "Command palette. Cmd+K on macOS, Ctrl+K elsewhere.",
  "ev.search": "Project-wide search. Each result opens at its line.",
  "ev.add.t": "Add projects by browsing", "ev.add.d": "Click + Project and pick the folder in a file-browser dialog. It lists folders inside your home directory and marks git repositories and projects you have already added. Typing a path is still there as a fallback.",
  "ev.rm.t": "Remove them just as easily", "ev.rm.d": "Hover a project in the left menu and click x, or right-click it. Your files, git history and run history are untouched, and you can add the folder again later.",
  "alt.pal": "The command palette open over the app.", "alt.search": "The search panel listing project-wide matches.",

  "prov.k": "Providers", "prov.h": "Works with what you already run.",
  "prov.p": "Subscription CLIs and local OpenAI-compatible servers, side by side, with a circuit breaker per provider.",
  "prov.agy": "read-only roles only",
  "prov.note": "Antigravity CLI is limited to read-only roles (planner, verifier, architect, triage, Ask and Design). Its flags and output shapes are not yet verified against a live agy, so treat that driver as experimental.",

  "ins.k": "Install", "ins.h": "Running in a few commands.",
  "ins.p": "You need git 2.30+, Python 3.12+ with uv, Node.js 20+, and at least one driver: a logged-in CLI or a local server.",
  "ins.s1": "Install the daemon", "ins.s2": "Check your environment", "ins.s3": "Start the daemon", "ins.s4": "Open the UI", "ins.s5": "Or run the desktop app (macOS)",
  "ins.n2": "Exit code 0 means ready, 1 warnings, 2 blocking problems.",
  "ins.n4": "Then open http://localhost:5173. With no ~/.aios/config.yaml the daemon starts in setup mode and the UI offers a one-click bootstrap.",
  "ins.n5": "Starts and stops the daemon for you. Currently macOS arm64, unsigned, debug builds only.",
  "ins.mock": "No CLI or subscription yet? A built-in mock driver lets you try the daemon and UI with no model at all. It returns canned replies, so it cannot change code. The README walks through it.",
  "ins.readme": "Read the full README",
  "copy": "Copy", "copied": "Copied",

  "faq.k": "FAQ", "faq.h": "Questions, answered.",
  "q1": "Do I need API keys?", "a1": "No. The drivers are the official CLIs you already sign in to (Claude Code, Codex, Antigravity CLI) and local OpenAI-compatible servers such as Ollama. aios itself has no API keys and no per-token billing.",
  "q2": "Which providers and models does it support?", "a2": "Claude Code, Codex, Antigravity CLI, and any local OpenAI-compatible server (Ollama, llama.cpp, LM Studio). Gemini CLI no longer serves personal Google accounts, so use Antigravity CLI for those. Antigravity is limited to read-only roles.",
  "q3": "Does my code leave my machine?", "a3": "aios has no server of its own. The daemon listens on 127.0.0.1 and keeps its data in ~/.aios. When a role uses a provider CLI, that CLI sends its prompts to its provider under your own account and terms. With only local models, prompts stay on your machine.",
  "q4": "What does it cost?", "a4": "aios is free and MIT licensed. You pay for whatever your own subscriptions cost, or nothing extra if you only run local models.",
  "q5": "Does it work on Windows and Linux?", "a5": "The desktop app is macOS arm64 only for now, unsigned and debug builds. The daemon is Python and the UI is a web app, and the docs list Ctrl shortcuts for Windows and Linux, but the desktop app is the only packaged route today.",
  "q6": "Will agents change my files directly?", "a6": "No. Build work happens in git worktrees outside your repository, and a run ends at a merge card. Ask and Design sessions are read-only and never open worktrees. The file viewer in the UI is read-only too.",
  "q7": "Is it an IDE?", "a7": "No. The layout looks like one, but it runs next to your IDE and works on your git repositories.",
  "q8": "Can I try it without any model?", "a8": "Yes. The built-in mock driver returns canned replies with no processes or network, so you can exercise the pipeline end to end. It cannot plan or edit code.",

  "end.h": "Ready when you are.",
  "end.p": "Clone it, run the doctor, add a project, and hand the first task to an agent.",
  "foot.lic": "MIT License", "foot.repo": "GitHub repository", "foot.docs": "Documentation", "foot.top": "Back to top",
  "foot.disc": "aios is an independent open-source orchestration layer. It does not bundle, resell or bypass any third-party AI service. You invoke official CLI tools under your own accounts and terms of service, alongside local open-weight models. Screenshots use a scripted stand-in for the provider CLI, so no real model was involved.",
};

const tr0: Dict = {
  "meta.title": "aios: Yapay zekâ ajanlar çalışır, birleştirmeyi siz yaparsınız",
  "meta.desc": "aios açık kaynaklı bir masaüstü uygulaması ve yerel daemon. İsteği izole git worktree'lerinde çalışan yapay zekâ ajanlarına böler, sonucu denetler ve size birleştireceğiniz ya da reddedeceğiniz bir diff bırakır. MIT lisanslı.",
  skip: "İçeriğe geç",
  "nav.how": "Nasıl çalışır", "nav.feat": "Özellikler", "nav.docs": "Belgeler", "nav.gh": "GitHub", "nav.cta": "Başlayın",
  "nav.label": "Ana menü", "lang.label": "Dil",

  "hero.h": "Yapay zekâ ajanlar çalışır. Birleştirmeyi siz yaparsınız.",
  "hero.p": "aios bir masaüstü uygulaması ve yerel daemon. İsteği izole git worktree'lerinde çalışan ajanlara böler, dönen işi denetler ve yalnızca sizin onaylayabileceğiniz bir diff'te durur.",
  "hero.cta": "Başlayın", "hero.gh": "GitHub'da görün",
  "hero.meta": "v1.1.1 · MIT · macOS masaüstü uygulaması + yerel daemon",
  "hero.scroll": "Nasıl çalıştığını görün",
  "alt.hero": "aios masaüstü uygulaması: proje dosya ağacı, açık bir dosya ve sağda ajan paneli.",

  "c1.k": "Ask, Design, Build", "c1.h": "Konuşacağınız tek bir ajan.",
  "c1.p": "Tek bir ana ajanla konuşursunuz. İsteği okur, görevlere böler ve her birini bir modele yönlendirir. Ask, kodunuz hakkında salt okunur soru-cevaptır. Design, farklı bir model ailesinin planı eleştirdiği bir atölyedir. Build ise bir koşu başlatır.",
  "alt.1": "Ask, Design ve Build kiplerinin ve istek kutusunun bulunduğu ajan paneli.",
  "c2.k": "Worktree'ler", "c2.h": "Her işçinin kendi odası var.",
  "c2.p": "Her görev, deponuzun dışında ~/.aios/worktrees altında tutulan kendi git worktree'sinde çalışır. İşçiler paralel çalışır, raporunu verir ve kaybolur. Siz birleştirene kadar deponuz olduğu gibi kalır.",
  "alt.2": "Aynı uygulama penceresinin katman yığını olarak tekrarı: biri depo, diğerleri worktree.",
  "tag.repo": "Deponuz", "tag.wt": "Worktree",
  "c3.k": "Kapılar ve inceleme", "c3.h": "Önce ucuz kontroller. Sonra ikinci bir göz.",
  "c3.p": "Hiçbir model bir şeyi incelemeden önce sıradan kod precheck, autofix ve hızlı düşen bir lint, tip ve test kapısı çalıştırır. Bunlardan geçenleri farklı bir model ailesinden gelen bir denetçi salt okunur kipte okur. İncelemenin derinliği değişikliğe göre ölçeklenir ve her çağrı role göre kaydedilir.",
  "alt.3": "AI Lab istatistik tablosu: planner, triage, verifier ve worker için çağrı sayısı, başarı oranı, süre, token ve doğrulama kademesi.",
  "c4.k": "Birleştirme onayı", "c4.h": "Siz düğmeye basıncaya kadar hiçbir şey birleşmez.",
  "c4.p": "Biten bir koşu bir birleştirme kartında durur: hazırlanan diff, kapı sonucu, Birleştir ve Reddet. Yan yana ya da birleşik görünümle okuyun. Reddetmek koşuyu iptal eder. Birleştirme kararı sizindir.",
  "alt.4": "Yan yana, Birleşik, Reddet ve Birleştir düğmeleri ve /version uç noktası ekleyen bir diff içeren birleştirme onay kartı.",
  "c5.k": "AI Lab", "c5.h": "Öneren ama asla karar vermeyen bir laboratuvar.",
  "c5.p": "Telemetri yerel bir SQLite dosyasında kalır. İsteğe bağlı gölge A/B deneyleri ve deterministik bir istatistik danışmanı yönlendirme değişiklikleri önerebilir; değişiklik yalnızca onayladığınız bir diff olarak yazılır.",
  "alt.5": "AI Lab başlığı: metrikler, gölge karşılaştırmaları ve politika önerileri; onayınız olmadan hiçbir şey uygulanmaz.",
  "c6.k": "Bağlantılar", "c6.h": "Zaten sahip olduğunuz abonelikleri getirin.",
  "c6.p": "Ayarlar, Sağlayıcılar, Bağlantılar bölümünde aios kurulu CLI'ları (Claude Code, Codex, Antigravity CLI) ve Ollama ile LM Studio gibi yerel sunucuları arar. Bağla seçiminizi yerel bir dosyaya kaydeder. Algılama hiçbir modeli çağırmaz; bu sürücüler için API anahtarı gerekmez.",
  "alt.6": "Ayarlar, Sistem Sağlığı: Hazır sonucunu veren bir teşhis; altta çekirdek araçlar ve yapılandırma kontrolleri.",
  "step.1": "Ajan", "step.2": "Worktree", "step.3": "İnceleme", "step.4": "Birleştir", "step.5": "Lab", "step.6": "Bağlan",

  "fin.h": "Makineniz. Hesaplarınız. Birleştirme kararınız.",
  "fin.p": "Daemon yalnızca 127.0.0.1'i dinler, barındırılan bir hizmet yoktur ve proje tamamen MIT lisanslıdır.",
  "fin.cta": "Başlayın", "fin.gh": "Kaynak kodu okuyun",

  "feat.k": "Özellikler", "feat.h": "Her şey kendi makinenizde çalışır.",
  "feat.p": "İnce bir masaüstü kabuğu, bir Python daemon'u ve bir web arayüzü. Aradaki barındırılan hizmet yok.",
  "f1.t": "Ask ve Design oturumları", "f1.d": "AST bağlamıyla salt okunur kod soru-cevabı ve farklı bir model ailesinin tasarımı eleştirdiği, depodan bağımsız bir tasarım atölyesi. Tasarımı bir Build koşusuna dönüştürebilirsiniz.",
  "f2.t": "Çok sağlayıcılı havuz", "f2.d": "Sürücüler, kalıcı devre kesicili bir ProviderPool arkasındaki resmî abonelik CLI'larıdır; hata veren sağlayıcı sonsuza dek denenmek yerine atlanır.",
  "f3.t": "Yerel modeller", "f3.d": "OpenAI uyumlu her yerel sunucu sürücü olarak çalışır: Ollama, llama.cpp, LM Studio ve diğerleri.",
  "f4.t": "IDE tarzı çalışma alanı", "f4.d": "Etkinlik çubuğu, yan panel, editör sekmeleri, kalıcı ajan paneli ve durum çubuğu. Dosyalar salt okunurdur; aios IDE'nizin yerine değil, yanında çalışır.",
  "f5.t": "0 token'lık doctor", "f5.d": "aios doctor, hiçbir modeli çağırmadan ortamınızı ve sürücüleri denetler. aios init bir projeyi kaydeder; varsayılan olarak ne commit eder ne de üzerine yazar.",
  "f6.t": "Yerel ve gizli", "f6.d": "Yalnızca loopback, her başlangıçta yenilenen bearer token, asla loglanmayan sırlar ve deponuzun dışındaki worktree'ler.",

  "ev.k": "Günlük kullanım", "ev.h": "Gün boyu içinde çalışmak için yapıldı.",
  "ev.pal": "Komut paleti. macOS'ta Cmd+K, diğerlerinde Ctrl+K.",
  "ev.search": "Proje genelinde arama. Her sonuç kendi satırında açılır.",
  "ev.add.t": "Projeleri gözatarak ekleyin", "ev.add.d": "+ Project'e tıklayın ve klasörü bir dosya gözatma penceresinden seçin. Ana dizininizdeki klasörleri listeler, git depolarını ve zaten eklediğiniz projeleri işaretler. Yol yazmak hâlâ yedek olarak duruyor.",
  "ev.rm.t": "Kaldırmak da aynı kolaylıkta", "ev.rm.d": "Sol menüde bir projenin üzerine gelip x'e tıklayın ya da sağ tıklayın. Dosyalarınız, git geçmişiniz ve koşu geçmişiniz olduğu gibi kalır; klasörü sonra yeniden ekleyebilirsiniz.",
  "alt.pal": "Uygulamanın üzerinde açık komut paleti.", "alt.search": "Proje genelindeki eşleşmeleri listeleyen arama paneli.",

  "prov.k": "Sağlayıcılar", "prov.h": "Zaten kullandıklarınızla çalışır.",
  "prov.p": "Abonelik CLI'ları ve yerel OpenAI uyumlu sunucular yan yana, her sağlayıcı için ayrı devre kesiciyle.",
  "prov.agy": "yalnızca salt okunur roller",
  "prov.note": "Antigravity CLI yalnızca salt okunur rollerle sınırlıdır (planner, verifier, architect, triage, Ask ve Design). Bayrakları ve çıktı biçimleri canlı bir agy ile henüz doğrulanmadı; bu sürücüyü deneysel saymanızı öneririz.",

  "ins.k": "Kurulum", "ins.h": "Birkaç komutta çalışır.",
  "ins.p": "git 2.30+, uv ile Python 3.12+, Node.js 20+ ve en az bir sürücü gerekir: oturum açılmış bir CLI ya da yerel bir sunucu.",
  "ins.s1": "Daemon'u kurun", "ins.s2": "Ortamınızı denetleyin", "ins.s3": "Daemon'u başlatın", "ins.s4": "Arayüzü açın", "ins.s5": "Ya da masaüstü uygulamasını çalıştırın (macOS)",
  "ins.n2": "Çıkış kodu 0 hazır, 1 uyarı, 2 engelleyici sorun demektir.",
  "ins.n4": "Ardından http://localhost:5173 adresini açın. ~/.aios/config.yaml yoksa daemon kurulum kipinde başlar ve arayüz tek tıkla bootstrap sunar.",
  "ins.n5": "Daemon'u sizin yerinize başlatıp durdurur. Şu an yalnızca macOS arm64, imzasız, debug derlemeleri.",
  "ins.mock": "Henüz CLI ya da aboneliğiniz yok mu? Yerleşik mock sürücü, daemon ve arayüzü hiç model olmadan denemenizi sağlar. Hazır yanıtlar döndüğü için kodu değiştiremez. README adım adım anlatır.",
  "ins.readme": "README'nin tamamını okuyun",
  "copy": "Kopyala", "copied": "Kopyalandı",

  "faq.k": "SSS", "faq.h": "Merak edilenler.",
  "q1": "API anahtarı gerekir mi?", "a1": "Hayır. Sürücüler zaten oturum açtığınız resmî CLI'lar (Claude Code, Codex, Antigravity CLI) ve Ollama gibi yerel OpenAI uyumlu sunuculardır. aios'un kendi API anahtarı ya da token başına faturası yoktur.",
  "q2": "Hangi sağlayıcılar ve modeller destekleniyor?", "a2": "Claude Code, Codex, Antigravity CLI ve her türlü yerel OpenAI uyumlu sunucu (Ollama, llama.cpp, LM Studio). Gemini CLI artık kişisel Google hesaplarına hizmet vermiyor; bunlar için Antigravity CLI kullanın. Antigravity yalnızca salt okunur rollerle sınırlıdır.",
  "q3": "Kodum makinemden çıkar mı?", "a3": "aios'un kendi sunucusu yoktur. Daemon 127.0.0.1'i dinler ve verilerini ~/.aios içinde tutar. Bir rol sağlayıcı CLI'ı kullanırsa o CLI istemlerini kendi hesabınız ve kullanım koşullarınız altında sağlayıcısına gönderir. Yalnızca yerel modellerle istemler makinenizde kalır.",
  "q4": "Maliyeti nedir?", "a4": "aios ücretsizdir ve MIT lisanslıdır. Ödediğiniz tek şey kendi aboneliklerinizin bedelidir; yalnızca yerel model çalıştırırsanız ek bir ücret yoktur.",
  "q5": "Windows ve Linux'ta çalışır mı?", "a5": "Masaüstü uygulaması şimdilik yalnızca macOS arm64 için, imzasız ve debug derlemeleriyle sunuluyor. Daemon Python, arayüz bir web uygulaması ve belgeler Windows ile Linux için Ctrl kısayollarını listeliyor; ancak bugün paketlenmiş tek yol masaüstü uygulaması.",
  "q6": "Ajanlar dosyalarımı doğrudan değiştirir mi?", "a6": "Hayır. Build işleri deponuzun dışındaki git worktree'lerinde yapılır ve koşu bir birleştirme kartında biter. Ask ve Design oturumları salt okunurdur ve worktree açmaz. Arayüzdeki dosya görüntüleyici de salt okunurdur.",
  "q7": "Bu bir IDE mi?", "a7": "Hayır. Düzeni IDE'ye benzer ama IDE'nizin yanında çalışır ve git depolarınız üzerinde iş yapar.",
  "q8": "Hiç model olmadan deneyebilir miyim?", "a8": "Evet. Yerleşik mock sürücü süreç ya da ağ kullanmadan hazır yanıtlar döndürür; böylece tüm hattı baştan sona deneyebilirsiniz. Plan yapamaz ya da kod düzenleyemez.",

  "end.h": "Hazır olduğunuzda biz de hazırız.",
  "end.p": "Depoyu klonlayın, doctor'ı çalıştırın, bir proje ekleyin ve ilk görevi bir ajana verin.",
  "foot.lic": "MIT Lisansı", "foot.repo": "GitHub deposu", "foot.docs": "Belgeler", "foot.top": "Başa dön",
  "foot.disc": "aios bağımsız, açık kaynaklı bir orkestrasyon katmanıdır. Üçüncü taraf hiçbir yapay zekâ hizmetini paketlemez, yeniden satmaz ya da atlatmaz. Resmî CLI araçlarını kendi hesaplarınız ve kullanım koşullarınız altında, yerel açık ağırlıklı modellerin yanında çalıştırırsınız. Ekran görüntülerinde sağlayıcı CLI yerine betikli bir taklit kullanıldı; gerçek bir model yoktur.",
};

const enX: Dict = {
  "meta.title": "aios: AI agents do the work, you press merge",
  "nav.ov": "Overview",
  "hero.eyebrow": "Version 1.1.1",
  "hero.h1a": "AI agents do the work.", "hero.h1b": "You press merge.",
  "hero.p": "A desktop app and local daemon that splits a request across agents in isolated git worktrees, checks what comes back, and stops at a diff only you can accept.",
  "hero.cta": "Get started", "hero.gh": "View on GitHub",
  "hero.meta": "macOS desktop app · MIT licensed · runs on loopback",
  "hero.scroll": "Scroll",
  "c3.k": "Gates, review, merge", "c3.h": "Cheap checks first. Then your merge.",
  "c3.p": "Before any model reviews anything, plain code runs precheck, autofix and a fail-fast lint, type and test gate. Only what survives is read by a verifier from a different model family, in read-only mode. A finished run stops at a merge card with the staged diff and the gate result. Reject aborts the run. The merge is yours to make.",
  "alt.3": "A merge approval card with Side by side, Unified, Reject and Merge buttons above a unified diff that adds a /version endpoint.",
  "c2.leg": "Layers: your repository and three worktrees",
  "wt.1": "Worktree 1", "wt.2": "Worktree 2", "wt.3": "Worktree 3",
  "fin.k": "Get started", "fin.h": "Your machine. Your accounts. Your merge.",
  "fin.p": "The daemon listens on 127.0.0.1 only, there is no hosted service, and the project is MIT licensed. Clone it, run the doctor, add a project, hand the first task to an agent.",
  "fin.cta": "Build the app", "fin.gh": "Read the source",
  "chapters": "Chapters",
  "rail.1": "Agent", "rail.2": "Worktrees", "rail.3": "Review and merge", "rail.4": "AI Lab", "rail.5": "Connections", "rail.6": "Get started",
  "feat.k": "Features", "feat.h": "Everything runs on your machine.",
  "feat.p": "A thin desktop shell, a Python daemon and a web UI. No hosted service in between.",
  "r1.k": "Everyday", "r1.h": "Built for working in it all day.",
  "r1.p": "The layout is IDE-style: activity bar, side panel, editor tabs, a persistent agent panel and a status bar. Files are read-only, because aios runs next to your IDE, not instead of it.",
  "r2.k": "Projects", "r2.h": "Search everything. Add projects by browsing.",
  "r3.k": "Providers", "r3.h": "Works with what you already run.",
  "r3.p": "Subscription CLIs and local OpenAI-compatible servers, side by side, with a persistent circuit breaker per provider so a failing one is skipped instead of retried forever.",
  "spec.k": "Tech specs", "spec.h": "The short version.",
  "sp.1": "Drivers", "sv.1": "Claude Code, Codex and Antigravity CLIs; any OpenAI-compatible local server (Ollama, llama.cpp, LM Studio)",
  "sp.2": "Platforms", "sv.2": "Desktop app: macOS arm64, unsigned debug builds. Daemon (Python 3.12+) and web UI: build from source",
  "sp.3": "Storage", "sv.3": "Local SQLite (~/.aios/lab.db) and plain files in ~/.aios",
  "sp.4": "Network", "sv.4": "Loopback only, 127.0.0.1. No hosted service; Lab telemetry stays in the local database",
  "sp.5": "Access", "sv.5": "Bearer token regenerated on every start; secrets are never logged",
  "sp.6": "Isolation", "sv.6": "One git worktree per task, kept in ~/.aios/worktrees outside your repository",
  "sp.7": "Setup check", "sv.7": "aios doctor, 0 tokens: no model is called",
  "sp.8": "License", "sv.8": "MIT",
  "ins.h": "Running in a few commands.",
  "end.h": "Ready when you are.",
  "cap.shot": "Screenshots use a scripted stand-in for the provider CLI, so no real model was involved.",
};

const trX: Dict = {
  "meta.title": "aios: Yapay zekâ ajanlar çalışır, birleştirmeyi siz yaparsınız",
  "nav.ov": "Genel bakış",
  "hero.eyebrow": "Sürüm 1.1.1",
  "hero.h1a": "Yapay zekâ ajanlar çalışır.", "hero.h1b": "Birleştirmeyi siz yaparsınız.",
  "hero.p": "İsteği izole git worktree'lerinde çalışan ajanlara bölen, dönen işi denetleyen ve yalnızca sizin onaylayabileceğiniz bir diff'te duran bir masaüstü uygulaması ve yerel daemon.",
  "hero.cta": "Başlayın", "hero.gh": "GitHub'da görün",
  "hero.meta": "macOS masaüstü uygulaması · MIT lisanslı · loopback üzerinde çalışır",
  "hero.scroll": "Kaydırın",
  "c3.k": "Kapılar, inceleme, birleştirme", "c3.h": "Önce ucuz kontroller. Sonra sizin birleştirmeniz.",
  "c3.p": "Hiçbir model bir şeyi incelemeden önce sıradan kod precheck, autofix ve hızlı düşen bir lint, tip ve test kapısı çalıştırır. Bunlardan geçenleri farklı bir model ailesinden gelen bir denetçi salt okunur kipte okur. Biten bir koşu, hazırlanan diff ve kapı sonucuyla bir birleştirme kartında durur. Reddetmek koşuyu iptal eder. Birleştirme kararı sizindir.",
  "alt.3": "Yan yana, Birleşik, Reddet ve Birleştir düğmeleri ve /version uç noktası ekleyen bir diff içeren birleştirme onay kartı.",
  "c2.leg": "Katmanlar: deponuz ve üç worktree",
  "wt.1": "Worktree 1", "wt.2": "Worktree 2", "wt.3": "Worktree 3",
  "fin.k": "Başlayın", "fin.h": "Makineniz. Hesaplarınız. Birleştirme kararınız.",
  "fin.p": "Daemon yalnızca 127.0.0.1'i dinler, barındırılan bir hizmet yoktur ve proje MIT lisanslıdır. Depoyu klonlayın, doctor'ı çalıştırın, bir proje ekleyin ve ilk görevi bir ajana verin.",
  "fin.cta": "Uygulamayı derleyin", "fin.gh": "Kaynak kodu okuyun",
  "chapters": "Bölümler",
  "rail.1": "Ajan", "rail.2": "Worktree'ler", "rail.3": "İnceleme ve birleştirme", "rail.4": "AI Lab", "rail.5": "Bağlantılar", "rail.6": "Başlayın",
  "feat.k": "Özellikler", "feat.h": "Her şey kendi makinenizde çalışır.",
  "feat.p": "İnce bir masaüstü kabuğu, bir Python daemon'u ve bir web arayüzü. Aradaki barındırılan hizmet yok.",
  "r1.k": "Günlük kullanım", "r1.h": "Gün boyu içinde çalışmak için yapıldı.",
  "r1.p": "Düzen IDE tarzıdır: etkinlik çubuğu, yan panel, editör sekmeleri, kalıcı ajan paneli ve durum çubuğu. Dosyalar salt okunurdur; çünkü aios IDE'nizin yerine değil, yanında çalışır.",
  "r2.k": "Projeler", "r2.h": "Her şeyi arayın. Projeleri gözatarak ekleyin.",
  "r3.k": "Sağlayıcılar", "r3.h": "Zaten kullandıklarınızla çalışır.",
  "r3.p": "Abonelik CLI'ları ve yerel OpenAI uyumlu sunucular yan yana; her sağlayıcı için kalıcı bir devre kesici, hata veren sağlayıcı sonsuza dek denenmek yerine atlanır.",
  "spec.k": "Teknik özellikler", "spec.h": "Kısa özet.",
  "sp.1": "Sürücüler", "sv.1": "Claude Code, Codex ve Antigravity CLI'ları; OpenAI uyumlu her yerel sunucu (Ollama, llama.cpp, LM Studio)",
  "sp.2": "Platformlar", "sv.2": "Masaüstü uygulaması: macOS arm64, imzasız debug derlemeleri. Daemon (Python 3.12+) ve web arayüzü: kaynaktan derlenir",
  "sp.3": "Depolama", "sv.3": "Yerel SQLite (~/.aios/lab.db) ve ~/.aios içinde düz dosyalar",
  "sp.4": "Ağ", "sv.4": "Yalnızca loopback, 127.0.0.1. Barındırılan hizmet yok; Lab telemetrisi yerel veritabanında kalır",
  "sp.5": "Erişim", "sv.5": "Her başlangıçta yenilenen bearer token; sırlar asla loglanmaz",
  "sp.6": "Yalıtım", "sv.6": "Görev başına bir git worktree, deponuzun dışında ~/.aios/worktrees altında",
  "sp.7": "Kurulum denetimi", "sv.7": "aios doctor, 0 token: hiçbir model çağrılmaz",
  "sp.8": "Lisans", "sv.8": "MIT",
  "ins.h": "Birkaç komutta çalışır.",
  "end.h": "Hazır olduğunuzda biz de hazırız.",
  "cap.shot": "Ekran görüntülerinde sağlayıcı CLI yerine betikli bir taklit kullanıldı; gerçek bir model yoktur.",
};

export const en: Dict = { ...en0, ...enX };
export const tr: Dict = { ...tr0, ...trX };

const KEY = "aios-device-lang";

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
    for (const pair of el.dataset.i18nAttr!.split(";")) {
      const [attr, key] = pair.split(":");
      const v = d[key!];
      if (attr && v !== undefined) el.setAttribute(attr, v);
    }
  });
  document.querySelectorAll<HTMLImageElement>("img[data-shot]").forEach((img) => {
    img.src = `./img/${img.dataset.shot}${lang === "tr" ? "-tr" : ""}.webp`;
  });
  document.querySelectorAll<HTMLButtonElement>("button[data-lang]").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang)));
  try { localStorage.setItem(KEY, lang); } catch { /* ignore */ }
}
