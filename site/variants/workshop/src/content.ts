export type Lang = "en" | "tr";

export interface Chapter {
  /** short station name, shown in the header counter */
  name: string;
  /** mono kicker on the tag */
  k: string;
  t: string;
  d: string;
  /** optional list rendered as a stamped checklist */
  list?: string[];
  /** big number + caption */
  metric?: [string, string];
  /** red stencil stamp */
  stamp?: string;
  /** teaser leading into the next station */
  n: string;
}

export interface Content {
  htmlLang: string;
  title: string;
  desc: string;
  skip: string;
  stations: string;
  brandSub: string;
  langName: string;
  langSwitch: string;
  github: string;
  progress: string;
  of: string;
  scroll: string;
  chips: string[];
  chapters: Chapter[];
  cta: {
    lead: string;
    step1: string;
    step2: string;
    step3: string;
    note: string;
    github: string;
    shotCap: string;
    shotAlt: string;
    license: string;
    local: string;
  };
}

export const en: Content = {
  htmlLang: "en",
  title: "aios | The workshop for AI-assisted engineering",
  desc: "aios is an open-source AI engineering OS: talk to one main agent, let sub-agents work in isolated git worktrees, have a different model family review it, and approve the merge yourself. Runs on your machine, no API keys.",
  skip: "Skip to content",
  stations: "Stations",
  brandSub: "Personal AI Engineering OS",
  langName: "English",
  langSwitch: "Türkçe",
  github: "GitHub",
  progress: "Tour progress",
  of: "of",
  scroll: "Scroll to start the tour",
  chips: ["copy / paste", "explain it again", "tokens, burning"],
  chapters: [
    {
      name: "The pile",
      k: "Personal AI Engineering OS / aios",
      t: "Your last prompt is still on the clipboard.",
      d: "For a while now you have been the conveyor belt between a chat window and your repo: copy, paste, explain it again, watch the tokens burn. aios is the machine that takes that job.",
      n: "So who should you be talking to? Just one agent.",
    },
    {
      name: "The foreman",
      k: "Main agent",
      t: "One door. One agent behind it.",
      d: "You tell the main agent what you want. It splits the work, decides who does what and reads the reports. It never touches your repository itself. That is not shyness, it is the job description.",
      stamp: "One voice",
      n: "A big job does not fit in one head, though. Watch the crate.",
    },
    {
      name: "The sorter",
      k: "Planning / DAG",
      t: "Crate in, task graph out.",
      d: "The main agent cuts the job into a DAG of sub-tasks. Independent branches run side by side, anything that depends on something waits its turn. You read the plan and approve it before a single worker starts.",
      stamp: "Plan first",
      n: "Many agents writing into one repo is how merge conflicts are born. So nobody writes into yours.",
    },
    {
      name: "The booths",
      k: "Isolation / git worktrees",
      t: "Every worker gets its own booth.",
      d: "Each sub-agent works in its own git worktree, kept outside your repository under ~/.aios/worktrees/. It sees only its slice of the context, hands in its report and disappears. Your working tree never finds out.",
      stamp: "Hands off main",
      n: "Workers make mistakes. What keeps the bill from ballooning?",
    },
    {
      name: "The stamps",
      k: "Cheap gates / max 2 attempts",
      t: "Cheap stamps first. Expensive opinions last.",
      d: "Before any LLM looks at the work it passes four cheap stations. A failure goes back to the worker as a short digest. Two attempts, the first included, then the line stops and a red flag goes up.",
      list: [
        "Precheck",
        "Autofix",
        "Fail-fast gate (lint, types, tests; known failures subtracted)",
        "Deterministic log compression",
      ],
      metric: ["2", "attempts at most, the first one included"],
      n: "Passing the stamps is not the same as being right. Who checks?",
    },
    {
      name: "The inspector",
      k: "Verification",
      t: "The reviewer is a stranger.",
      d: "A fresh agent from a different model family reviews the result, read-only. No accumulated context, and no model grading its own homework. Only blocker and major findings restart the loop. Minor notes wait for you.",
      stamp: "Read-only",
      n: "Then the block rolls up to the one gate nobody else can open.",
    },
    {
      name: "The lever",
      k: "Merge approval",
      t: "The lever is on your side.",
      d: "A merge card arrives: the staged diff, the gate result, Merge or Reject. Nothing lands in your branch unless you pull this.",
      metric: ["1", "approval needed, and it is yours"],
      n: "The machine keeps notes while it works. They do not leave the building.",
    },
    {
      name: "The ledger",
      k: "AI Lab",
      t: "A ledger that argues with itself.",
      d: "Telemetry goes into a local SQLite file, ~/.aios/lab.db. Optional shadow A/B runs compare routing choices, a deterministic statistics advisor reads the numbers, and every change to the routing policy arrives as a diff you approve.",
      list: ["Shadow A/B", "Statistics advisor", "Policy diffs you approve"],
      metric: ["0", "tokens spent by the advisor"],
      n: "Which models run all this? Probably the ones you already pay for.",
    },
    {
      name: "Your desk",
      k: "Your machine",
      t: "All of it runs on your desk.",
      d: "aios drives the official CLIs you are already signed in to (Claude Code, Codex, Google Antigravity CLI) and local models through Ollama or LM Studio. The Antigravity driver is limited to read-only roles for now. No API keys, no per-token billing. The daemon listens on loopback only.",
      metric: ["0", "API keys required"],
      n: "Enough diorama. Plug it in.",
    },
    {
      name: "Plug it in",
      k: "Get started",
      t: "Clone it. Plug it in. Pull the lever.",
      d: "Open source, MIT licensed, a handful of commands. You need Python 3.12+, uv and Node.",
      n: "",
    },
  ],
  cta: {
    lead: "Two terminals, a few commands, and the first merge card is yours.",
    step1: "Fetch it",
    step2: "Start the daemon",
    step3: "Open the UI",
    note: "aios bootstrap never overwrites an existing config. aios doctor tells you which provider CLIs it found.",
    github: "Open on GitHub",
    shotCap: "The real UI: a finished run waiting for Merge or Reject.",
    shotAlt: "Screenshot of the aios merge approval screen",
    license: "MIT licensed",
    local: "Everything on loopback, 127.0.0.1",
  },
};

export const tr: Content = {
  htmlLang: "tr",
  title: "aios | Yapay zekâ destekli mühendislik için atölye",
  desc: "aios açık kaynaklı bir yapay zekâ mühendislik işletim sistemi: tek bir ana ajanla konuşun, alt ajanlar yalıtılmış git worktree'lerinde çalışsın, sonucu başka bir model ailesi denetlesin, birleştirmeyi siz onaylayın. Makinenizde çalışır, API anahtarı gerekmez.",
  skip: "İçeriğe geç",
  stations: "İstasyonlar",
  brandSub: "Kişisel Yapay Zekâ Mühendislik İşletim Sistemi",
  langName: "Türkçe",
  langSwitch: "English",
  github: "GitHub",
  progress: "Tur ilerlemesi",
  of: "/",
  scroll: "Turu başlatmak için kaydırın",
  chips: ["kopyala / yapıştır", "baştan anlat", "token'lar yanıyor"],
  chapters: [
    {
      name: "Yığın",
      k: "Kişisel Yapay Zekâ Mühendislik İşletim Sistemi / aios",
      t: "Son prompt'unuz hâlâ panoda duruyor.",
      d: "Bir süredir sohbet penceresi ile deponuz arasındaki taşıyıcı bant sizsiniz: kopyala, yapıştır, baştan anlat, token'ların yanışını izle. aios bu işi sizden devralan makine.",
      n: "Peki kiminle konuşmalısınız? Tek bir ajanla.",
    },
    {
      name: "Ustabaşı",
      k: "Ana ajan",
      t: "Tek kapı, arkasında tek ajan.",
      d: "İstediğinizi ana ajana söylersiniz. İşi o böler, kimin neyi yapacağını o seçer, raporları o okur. Deponuza kendisi hiç dokunmaz. Çekingenlikten değil, iş tanımı bu.",
      stamp: "Tek muhatap",
      n: "Büyük iş tek kafaya sığmaz ama. Sandığa bakın.",
    },
    {
      name: "Ayırıcı",
      k: "Planlama / DAG",
      t: "Sandık girer, görev grafiği çıkar.",
      d: "Ana ajan işi alt görevlerden oluşan bir DAG'a keser. Bağımsız dallar yan yana yürür, bir şeye bağlı olan sırasını bekler. Tek bir işçi başlamadan önce planı siz okur, siz onaylarsınız.",
      stamp: "Önce plan",
      n: "Tek depoya yazan çok sayıda ajan, merge çatışmasının doğum yeri. O yüzden hiçbiri sizin deponuza yazmıyor.",
    },
    {
      name: "Kabinler",
      k: "Yalıtım / git worktree",
      t: "Her işçinin kendi kabini var.",
      d: "Her alt ajan, deponuzun dışında ~/.aios/worktrees/ altında kendi git worktree'sinde çalışır. Bağlamın yalnızca kendine düşen dilimini görür, raporunu bırakır ve kaybolur. Çalışma ağacınızın haberi bile olmaz.",
      stamp: "Ana dala dokunma",
      n: "İşçiler hata yapar. Peki fatura nasıl şişmez?",
    },
    {
      name: "Damgalar",
      k: "Ucuz kapılar / en fazla 2 deneme",
      t: "Önce ucuz damgalar. Pahalı fikir en sona.",
      d: "Bir LLM işe bakmadan önce dört ucuz istasyondan geçilir. Başarısız olan, işçiye kısa bir özetle geri döner. İlki dahil iki deneme; sonra hat durur ve kırmızı bayrak kalkar.",
      list: [
        "Ön kontrol",
        "Otomatik düzeltme",
        "Çabuk pes eden kapı (lint, tip, test; bilinen hatalar düşülür)",
        "Logların deterministik sıkıştırılması",
      ],
      metric: ["2", "deneme hakkı, ilki dahil"],
      n: "Damgaları geçmek haklı olmak demek değil. Kim bakıyor?",
    },
    {
      name: "Denetçi",
      k: "Doğrulama",
      t: "İncelemeyi bir yabancı yapar.",
      d: "Başka bir model ailesinden taze bir ajan sonucu salt okunur kipte inceler. Biriken bağlam yok, kimse kendi ödevini notlamıyor. Döngüyü yalnızca blocker ve major bulgular yeniden başlatır. Küçük notlar sizi bekler.",
      stamp: "Salt okunur",
      n: "Sonra iş, kapısını yalnızca sizin açabildiğiniz yere gelir.",
    },
    {
      name: "Kol",
      k: "Birleştirme onayı",
      t: "Kol sizin tarafta.",
      d: "Önünüze bir merge kartı gelir: hazırlanmış diff, kapı sonucu, Birleştir ya da Reddet. Siz çekmeden hiçbir şey dalınıza girmez.",
      metric: ["1", "onay şart, o da sizde"],
      n: "Makine çalışırken not tutar. O notlar binadan çıkmaz.",
    },
    {
      name: "Defter",
      k: "AI Lab",
      t: "Kendiyle tartışan bir defter.",
      d: "Telemetri yerel bir SQLite dosyasına, ~/.aios/lab.db'ye yazılır. İsteğe bağlı gölge A/B koşuları yönlendirme tercihlerini karşılaştırır, deterministik bir istatistik danışmanı sayıları okur ve yönlendirme politikasındaki her değişiklik, sizin onaylayacağınız bir diff olarak gelir.",
      list: ["Gölge A/B", "İstatistik danışmanı", "Onayladığınız politika diff'leri"],
      metric: ["0", "token, danışmanın harcaması"],
      n: "Bütün bunu hangi modeller yapıyor? Büyük ihtimalle zaten ödediklerinizle.",
    },
    {
      name: "Masanız",
      k: "Sizin makineniz",
      t: "Hepsi sizin masanızda çalışır.",
      d: "aios, zaten oturum açtığınız resmî CLI'ları sürer (Claude Code, Codex, Google Antigravity CLI), yerel modelleri de Ollama ya da LM Studio üzerinden. Antigravity sürücüsü şimdilik yalnızca okuma rollerinde çalışır. API anahtarı yok, token başına ücret yok. Daemon yalnızca loopback'i dinler.",
      metric: ["0", "gereken API anahtarı"],
      n: "Maket yeter. Fişi takın.",
    },
    {
      name: "Fişe takın",
      k: "Başlayın",
      t: "Klonlayın, fişe takın, kolu çekin.",
      d: "Açık kaynak, MIT lisanslı, bir avuç komut. Python 3.12+, uv ve Node gerekir.",
      n: "",
    },
  ],
  cta: {
    lead: "İki terminal, birkaç komut; ilk merge kartı sizin.",
    step1: "İndirin",
    step2: "Daemon'u başlatın",
    step3: "Arayüzü açın",
    note: "aios bootstrap var olan bir yapılandırmanın üzerine yazmaz. aios doctor hangi sağlayıcı CLI'larını bulduğunu söyler.",
    github: "GitHub'da aç",
    shotCap: "Gerçek arayüz: Birleştir ya da Reddet bekleyen tamamlanmış bir koşu.",
    shotAlt: "aios birleştirme onayı ekranının görüntüsü",
    license: "MIT lisanslı",
    local: "Her şey loopback'te, 127.0.0.1",
  },
};

export const content: Record<Lang, Content> = { en, tr };
