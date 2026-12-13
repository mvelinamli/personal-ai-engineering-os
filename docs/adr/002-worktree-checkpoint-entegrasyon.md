# ADR-002: Worktree, checkpoint ve entegrasyon mekaniği

- **Durum:** Kabul edildi (2026-12-13)
- **Kapsam:** `daemon/src/aios_daemon/workspace/` (Faz 1)

## Kararlar
1. **Yerleşim:** `~/.aios/worktrees/<proje>/<run>/<task>`, dal adı `aios/<run>/<task>`. Kök hedef
   reponun içindeyse `WorktreeManager` başlamayı reddeder.
2. **Checkpoint dalı ilerletmez.** Anlık görüntü `git add -A → write-tree → commit-tree -p HEAD` ile
   ayrı bir commit nesnesine yazılır ve `refs/aios/ckpt/<run>/<task>/a<n>` altında tutulur. Geri dönüş
   `read-tree -u --reset` + `clean -fd` ile yapılır: HEAD değişmez, gitignore'lu dosyalar
   (`node_modules/` vb.) silinmez. Böylece görev dalında yalnızca onaylanan işin tek commit'i kalır.
3. **Diff ölçümü** izlenmeyen dosyaları da kapsar (`add -A` + `diff --cached`). `diff_hash`, ikili dosyalar
   dahil yamanın SHA-1'idir; kontrol döngüsündeki `no_progress` tespiti buna dayanır. `since=<ckpt>`
   ile artımlı (delta) diff alınır.
4. **Entegrasyon:** Taban commit'inden açılan `_integration` worktree'sine görev dalları sırayla
   cherry-pick edilir. Daha önce uygulanmış dalların commit'leri dışlanır (bağımlı görev önceki dalın
   üstünden açılmış olabilir): yalnızca aynı SHA `^dal` ile elenir. `rev-list --cherry-pick`
   (patch-id) **kullanılmaz**: patch-id boşluk/girinti ve satır numarasını yok sayar; girintisi farklı
   ama gerçekten çakışan bir commit (ör. aynı satırın `if` bloğu içine eklenmesi) sessizce elenir ve
   onaylı iş kaybolurdu. Elmas bağımlılıkta cherry-pick ile kopyalanmış commit zaten boş cherry-pick
   olur (çakışmasız, indeks HEAD ile aynı) ve `--skip` ile atlanır. Savunma: dalında commit olduğu
   hâlde hiçbiri uygulanmayan görev `skipped_empty` ile döner; orchestrator `integration.skipped_empty`
   uyarı olayı yayınlar. Gerçek çakışmada cherry-pick
   geri alınır; çakışan görev ve dosyalar raporlanır.
5. **Ana dala birleştirme yalnızca fast-forward'dır.** Taban dal koşu sırasında ilerlediyse `base_moved`
   döner (sessiz rebase yok). Dal kullanıcı reposunda açıksa `merge --ff-only` kullanılır (kirli çalışma
   ağacıyla çakışırsa `worktree_dirty`), açık değilse ref atomik CAS ile (`update-ref new old`)
   güncellenir.
6. **Temizlik:** `remove()` varsayılan olarak `--force` kullanmaz; kaydedilmemiş iş varsa git reddeder.
   Görev/entegrasyon worktree'leri için `--force` **hiçbir yolda** kullanılmaz — kullanıcı `abort`
   dediğinde de (canlı ya da yeniden başlatma sonrası koşu): git reddederse worktree bırakılır,
   checkpoint ref'leri kurtarma için kalır ve `task.progress` uyarısı (`kept_worktrees`) yayınlanır
   (`core/orchestrator._cleanup_worktrees`). Tek istisna, işçi işi içermeyen geçici baseline
   ağacıdır (§10). `cleanup_run()` worktree, dal ve checkpoint ref'lerini birlikte siler.
7. **Paylaşılan `.git` meta verisi** (worktree add/remove, dal silme) bir `asyncio.Lock` ile sıralanır;
   işçilerin kendi worktree'lerindeki işleri paralel kalır.
8. **Alt süreçler** `start_new_session=True` ile açılır; zaman aşımı ya da iptal durumunda tüm süreç
   grubu `killpg` ile öldürülür (torun süreçler dahil). stdout ve stderr hiçbir zaman birleştirilmez.
9. **Kapı yan ürünleri atılır** (`core/gate_runner.discarding_new_untracked`,
   `workspace/worktree.untracked_paths` / `discard_new_untracked`). Autofix (K1), kapı (K2) ve
   baseline komutlarının çağrı süresince bıraktığı **yeni izlenmeyen** dosyalar (gitignore'a
   takılmayanlar; ör. gitignore'suz depoda `__pycache__/*.pyc`) çağrı bitince (hata olsa da)
   silinir; boşalan üst dizinler `rmdir` ile kalkar, özyinelemeli silme yoktur. Böylece bunlar
   kapsam denetimine, checkpoint'e ve görev commit'ine girmez.
   - **Kalanlar:** izlenen dosyalardaki değişiklikler (autofix biçimlemesi dahil) ve gitignore'lu
     dosyalar (git onları listelemez) korunur.
   - **İşçinin dosyaları korunur:** işçinin yazdığı dosyalar K0'da `add -A` ile indekslenmiştir ve
     çağrıdan önceki anlık görüntüde de vardır; "yeni" sayılmaz.
   - **Autofix'in ürettiği YENİ dosyalar bilinçli olarak atılır:** autofix yalnız mevcut dosyaları
     düzeltmekle sınırlıdır; yeni dosya üretimi işçinin işi değildir.
   - **İhlal değişmez:** işçinin `allowed_paths` dışına yazdığı dosya kapıdan önce zaten vardır,
     silinmez ve kapsam ihlali olarak kalır.
   - **Kök şartı:** `workdir` bir git çalışma ağacının kökü değilse hiçbir şey silinmez (üst
     dizindeki başka depoya dokunulmaz).
   - **Hata toleransı:** anlık görüntü ya da silme sırasındaki her hata yutulur, yalnız istisna türü
     uyarı olarak loglanır (yol/sır yok); kapı sonucu (`GateOutcome`/`AutofixResult`/baseline)
     her durumda korunur. Anlık görüntü alınamadıysa silme **atlanır** (neyin yeni olduğu
     bilinmeden hiçbir şey silinmez).
   - **Yol çözümü:** `git ls-files --others` `-z` olmadan, `core.quotePath=true` ile satır başına
     bir yol okunur (tek dev satır `proc.run` satır sınırına takılmaz); C-tırnaklı adlar bayt
     düzeyinde çözülüp `os.fsdecode` (surrogateescape) ile dosya adına çevrilir, böylece UTF-8
     olmayan adlarda da doğru dosya silinir.
10. **Baseline kaynağı (ADR-001 K2 değişmezi).** Baseline yalnızca `base_commit`'te ve temiz
    ağaçta hesaplanır: `HEAD == base_commit` ve `git status --porcelain --untracked-files=all`
    boş (gitignore'lu dosyalar sayılmaz). Doğrulama `workspace/worktree.baseline_tree_problem`,
    zorlama `core/gate_runner.BaselineCache.get_or_compute` içindedir.
    - **Olağan ıska:** görev worktree'si yeni açıldığında (işçiden önce) koşulu sağlıyorsa
      baseline orada hesaplanır (ek worktree maliyeti yok). Geçici ağaç yalnız uygun ağaç
      yoksa açılır.
    - **Entegrasyon/staging worktree'si** hiçbir zaman baseline kaynağı değildir; çağrı yolu ona
      ağaç vermez. Bağımlı görevin (taban dal başka görevin dalı) worktree'si de koşulu
      sağlamaz.
    - **Önbellek ıskası** ve uygun ağaç yoksa `WorktreeManager.temporary()` ile
      `~/.aios/worktrees/<proje>/<run>/_baseline` (dal `aios/<run>/_baseline`) açılır — depo
      kancaları (`post-checkout` vb.) çalıştırılmadan (`-c core.hooksPath=/dev/null`) —, temizliği
      yeniden doğrulanır (kirliyse hata mesajı ilk 5 kirli yolu listeler), baseline hesaplanır ve `finally` içinde (iptal dahil, `shield` ile)
      kaldırılır. Bu ağaç işçi işi içermez: kaldırma önce `--force`'suz denenir; git reddederse
      (kapının izlenen dosyayı değiştirmesi) yalnız bu daemon'a ait geçici ağaç için `--force`
      kullanılır (§6'nın tek istisnası).
    - **İhlal:** uygun ağaç yoksa ve geçici ağaç açma yolu da verilmemişse baseline hesaplanmaz,
      `BaselineTreeError` yükselir; orkestratör bunu `infra` eskalasyonuna çevirir.
    - **Kilit** önbellekle birlikte proje başına, `(base_sha, gates_hash)` anahtarı başınadır.
    - **Ayrılmış kimlikler:** `_baseline` / `_integration` daemon'un worktree adlarıdır; planlayıcı
      doğrulaması `_` ile başlayan `task_id`'leri reddeder (`PLAN_INVALID`).

## Açık kalanlar (Faz 3)
- Son birleşik hâl üzerinde tüm kapının yeniden koşulması (`core/gate_runner`).
- `base_moved` durumunda yeni tabana otomatik yeniden entegrasyon kararı.
- Koşu durumunun kalıcı tutulması ve `find_orphans()` ile açılış çöp toplamasının bağlanması.
