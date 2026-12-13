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
   `--force` yalnızca kullanıcı `abort` dediğinde açıkça istenir. `cleanup_run()` worktree, dal ve
   checkpoint ref'lerini birlikte siler.
7. **Paylaşılan `.git` meta verisi** (worktree add/remove, dal silme) bir `asyncio.Lock` ile sıralanır;
   işçilerin kendi worktree'lerindeki işleri paralel kalır.
8. **Alt süreçler** `start_new_session=True` ile açılır; zaman aşımı ya da iptal durumunda tüm süreç
   grubu `killpg` ile öldürülür (torun süreçler dahil). stdout ve stderr hiçbir zaman birleştirilmez.

## Açık kalanlar (Faz 3)
- Son birleşik hâl üzerinde tüm kapının yeniden koşulması (`core/gate_runner`).
- `base_moved` durumunda yeni tabana otomatik yeniden entegrasyon kararı.
- Koşu durumunun kalıcı tutulması ve `find_orphans()` ile açılış çöp toplamasının bağlanması.
