export const copy = {
  tr: {
    tour:'Hızlı bakış', pause:'Duraklat', resume:'Sürdür', exit:'Turu bitir',
    stages:['Plan','Kod','Test','Denetim','Karar'],
    comparison:[['Elle','aios ile'],['Her ajana ayrı talimat','Tek istek ve görev planı'],['Çalışma dizinlerini hazırla','Otomatik Git worktree'],['Sonuçları tek tek incele','Denetim ve onay kartı']],
    title:'Yapay zekâ<br>ajanlarınız,<br><span>tek merkezde.</span>',
    intro:'Aboneliklerinizi ve yerel modellerinizi aynı projede kullanın. aios işi böler, kodu bağımsız denetimden geçirir. Son karar sizin.',
    badges:'Açık kaynak  ·  Yerel yönetim  ·  MIT lisansı',
    next:'Kaydır', back:'Başa dön', docs:'Dokümantasyon', start:'Demoyu başlat', guide:'Kurulum kılavuzu',
    scenes:['Giriş','Sorun','Sağlayıcılar','Çalışma modları','Görevler','İzolasyon','Yerel kontroller','Denetim','AI Lab','Birleştirme','Gizlilik','Kurulum'],
    menu:'Sahneler', skip:'Kuruluma geç', motion:'Animasyonları durdur', play:'Animasyonları oynat', close:'Kapat',
    problem:['Tek istek, <span>çok sayıda iş.</span>','“Projeye karanlık mod ekle.” Renkleri kim belirleyecek? Tema düğmesi ve testler aynı anda hazırlanabilir mi? Her ajana işi yeniden anlatmak yerine bu örnekte bir kez talimat verin.'],
    trust:['Kendi deponuzda, <span>sizin kontrolünüzde.</span>','aios, IDE’nizin yanında makinenizde çalışır. AI Lab kayıtları yerel SQLite veritabanında tutulur. Bulut modeli seçtiğinizde ilgili kod ve istemler sağlayıcıya iletilebilir.'],
    setup:['İlk görevinizi <span>başlatın.</span>','Git, Python 3.12+, uv, Node.js ve npm gerekir. Komutları sırayla çalıştırın.'],
    paths:['Kendi modellerim','Modelsiz dene'],
    steps:['Depo','Kontrol','Sunucu','Arayüz'],
    hints:['Terminalde projeyi indirin.','Depo kökünden çalıştırın.','Engelleri giderip daemon dizininden başlatın.','İkinci terminali depo kökünde açın.'],
    mock:['Depo kökünde Bash veya Zsh kullanın. Geçici bir kullanıcı dizini ve hazır yanıtlar kullanılır.','Aynı terminalde devam edin. Model çağrısı yapılmaz.'],
    clipboard:['Komutları kopyala','Kopyalandı.','Seçili komutları elle kopyalayın.'],
    faq:'Sık sorulan sorular',
    questions:[
      ['Bağlam dilimleme ne kadar fark yaratıyor?', 'İki küçük yapay projede, modele ayrılan metin Python için 9.446 karakterden 1.851’e (%80,4), TypeScript için 4.138’den 1.435’e (%65,3) düştü. Bu deney yalnızca karakter sayısını ölçer. Token ve maliyet etkisi göreve göre değişir. <a href="https://github.com/mvelinamli/personal-ai-engineering-os/blob/03b7488eab00a3d4bdd7b52cbf6bb51c24d1c164/daemon/tests/unit/test_context_slicer.py">Test kodu · 03b7488 ↗</a>'],
      ['Bu demo depomda değişiklik yapar mı?','Hayır. Karanlık mod örneği bir simülasyondur. Ürün ekranları gerçek aios arayüzünden, veriler ise örnek bir çalışmadan alınmıştır.'],
      ['API anahtarı veya abonelik gerekir mi?','Desteklenen CLI araçlarıyla mevcut hesabınızı kullanabilirsiniz. Sağlayıcının ücretleri ve kullanım sınırları geçerlidir. Modelsiz deneme için abonelik gerekmez.'],
      ['İnternetsiz kullanabilir miyim?','Bağımlılıklar ve modeller yerelde hazırsa yerel modellerle çalışabilirsiniz. Bulut sağlayıcıları ve ağ gerektiren proje görevleri için bağlantı gerekir.'],
      ['Ana dalım nasıl korunur?','Alt ajanlar ayrı Git çalışma ağaçlarında çalışır. Birleştirme kartındaki değişiklikleri inceleyip kabul veya reddedebilirsiniz.'],
      ['Kod editörümü değiştirmem gerekir mi?','Hayır. aios dosyaları salt okunur gösterir. Kodunuzu kendi editörünüzde düzenlemeye devam edebilirsiniz.']
    ]
  },
  en: {
    tour:'Quick tour', pause:'Pause', resume:'Resume', exit:'End tour',
    stages:['Plan','Code','Test','Review','Decision'],
    comparison:[['Manual','With aios'],['Brief each agent','One request and plan'],['Set up working folders','Automatic Git worktrees'],['Check each result','Review and approval card']],
    title:'Your AI<br>agents,<br><span>one hub.</span>',
    intro:'Use existing subscriptions and local models on one project. aios splits the work and coordinates independent code reviews. You make the final call.',
    badges:'Open source  ·  Local orchestration  ·  MIT license',
    next:'Scroll', back:'Back to top', docs:'Docs', start:'Start demo', guide:'Setup guide',
    scenes:['Home','Problem','Providers','Modes','Tasks','Isolation','Local checks','Review','AI Lab','Merge','Privacy','Setup'],
    menu:'Scenes', skip:'Skip to setup', motion:'Pause animations', play:'Play animations', close:'Close',
    problem:['One request, <span>many moving parts.</span>','“Add dark mode to the project.” Who defines the colors? Can the switch and tests be built in parallel? In this example, explain the task once for the entire team.'],
    trust:['Your repository. <span>Your control.</span>','aios runs on your machine alongside your IDE. AI Lab stores records in a local SQLite database. When you select a cloud model, relevant code and prompts may be sent to that provider.'],
    setup:['Start your <span>first task.</span>','Install Git, Python 3.12+, uv, Node.js and npm. Run the steps in order.'],
    paths:['My models','Try without a model'],
    steps:['Clone','Check','Serve','UI'],
    hints:['Clone the project in your terminal.','Run from the repository root.','Resolve blockers, then start from the daemon directory.','Open a second terminal at the repository root.'],
    mock:['Use Bash or Zsh at the repository root. This uses a temporary home directory and scripted responses.','Continue in the same terminal. No model calls are made.'],
    clipboard:['Copy commands','Copied.','Copy the selected commands manually.'],
    faq:'Frequently asked questions',
    questions:[
      ['How much does context slicing change?', 'On two small synthetic projects the text selected for the model shrank from 9,446 to 1,851 characters for Python (80.4%) and from 4,138 to 1,435 for TypeScript (65.3%). This test measures characters only. Token and cost effects vary by task. <a href="https://github.com/mvelinamli/personal-ai-engineering-os/blob/03b7488eab00a3d4bdd7b52cbf6bb51c24d1c164/daemon/tests/unit/test_context_slicer.py">Test source · 03b7488 ↗</a>'],
      ['Will this demo change my repository?','No. The dark mode task is a simulation. Screenshots show the actual aios interface with sample data.'],
      ['Do I need an API key or subscription?','Use your existing account with supported CLI tools. Provider charges and usage limits still apply. The mock setup needs no subscription.'],
      ['Can I work offline?','Once dependencies and models are installed, you can use local models offline. Cloud providers and network-dependent tasks require a connection.'],
      ['How is my main branch protected?','Agents work in separate Git worktrees. Inspect the changes on the merge card before accepting or rejecting them.'],
      ['Do I have to switch editors?','No. aios displays files in read-only mode. Continue editing code in your preferred editor.']
    ]
  }
}
