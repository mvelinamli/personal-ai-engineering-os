"""Staging dalına uygulama (ADR-005 D1–D3, D9) ve ana dala güvenli birleştirme.

Onaylanan her görev commit'i koşunun kalıcı staging worktree'sine anında uygulanır (ff ya da tek
commit cherry-pick). Staging kapısının ve son TAM kapının koşulması çekirdeğin işidir
(`core/orchestrator`, `core/gate_runner`); bu modül yalnızca git tarafını yönetir.
"""

import logging
import os
from collections.abc import Awaitable, Callable
from pathlib import Path

from aios_daemon.contracts.workspace import MergeResult, StagingApplyResult, WorktreeInfo
from aios_daemon.workspace.git import GitError, git, git_out
from aios_daemon.workspace.worktree import STAGING_TASK_ID, WorktreeManager

logger = logging.getLogger(__name__)

# --- staging (ADR-005 D1–D3) -------------------------------------------------------------------


class StagingError(RuntimeError):
    """Staging uygulaması içerik çakışması dışı bir nedenle yapılamadı: ebeveyn uyuşmazlığı
    (görev commit'i `task_base` üzerine tek commit değil; merge commit dahil), beklenmeyen
    cherry-pick hatası ya da ön adım (staging temizliği, ref çözümleme) git/OS hatası. Orijinal
    hata `__cause__`'ta korunur. Çağıran (D adımı) tek tiple `infra` eşlemesi yapabilir."""


async def open_staging(mgr: WorktreeManager, run_id: str, base_commit: str) -> WorktreeInfo:
    """Koşunun kalıcı staging worktree'si: dal `aios/<run_id>/_staging`, `base_commit`'ten.

    Görev worktree'leri gibi depo kancalarıyla açılır (ADR-005 D1; `temporary()` yolu değil)."""
    return await mgr.create(run_id, STAGING_TASK_ID, base_commit)


async def reset_staging(staging: WorktreeInfo, head: str) -> None:
    """Staging'i `head`'e döndürür: `reset --hard` + `clean -fd` (gitignore'lu dosyalar korunur).

    Yarım kalmış cherry-pick durumu (CHERRY_PICK_HEAD) da temizlenir."""
    cwd = Path(staging.path)
    if (await git(cwd, "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD", check=False)).ok:
        await git(cwd, "cherry-pick", "--abort", check=False)
    await git(cwd, "reset", "--quiet", "--hard", head)
    await git(cwd, "clean", "-fdq")


async def apply_to_staging(
    staging: WorktreeInfo, staging_head: str, task_base: str, commit: str | None
) -> StagingApplyResult:
    """Onaylı görev commit'ini staging'e uygular (ADR-005 D3).

    Önce staging `staging_head`'e temizlenir (kapı yan ürünleri; daemon'a ait ağaç). Ardından:
    `commit is None` → `empty`. Aksi hâlde `commit`'in ebeveynleri tam olarak `[task_base]`
    olmalıdır (`commit_work` değişmezi; merge commit ya da başka tabana oturan commit →
    `StagingError`, staging `staging_head`'de kalır) — iki yolda da: `staging_head == task_base`
    → `ff`; değilse tek commit cherry-pick → `picked`, boş pick → `empty` (atlanır), içerik
    çakışması → `cherry-pick --abort` + `conflict` (HEAD `staging_head`'de, ağaç temiz,
    CHERRY_PICK_HEAD yok). `head` her durumda staging'in uygulamadan sonraki HEAD'idir.

    Hata tipi: çakışma dışı her başarısızlık (ön adımların `GitError`/`OSError`'ı dahil)
    `StagingError`'dır; orijinal hata `from` ile zincirlenir."""
    try:
        return await _apply_to_staging(staging, staging_head, task_base, commit)
    except (GitError, OSError) as exc:
        raise StagingError(f"staging uygulaması başarısız: {exc}") from exc


async def _apply_to_staging(
    staging: WorktreeInfo, staging_head: str, task_base: str, commit: str | None
) -> StagingApplyResult:
    cwd = Path(staging.path)
    await reset_staging(staging, staging_head)
    head = await git_out(cwd, "rev-parse", "--verify", "HEAD^{commit}")
    if commit is None:
        return StagingApplyResult(status="empty", head=head)
    sha = await git_out(cwd, "rev-parse", "--verify", f"{commit}^{{commit}}")
    base = await git_out(cwd, "rev-parse", "--verify", f"{task_base}^{{commit}}")
    parents = (await git_out(cwd, "rev-list", "--parents", "-n", "1", sha)).split()[1:]
    if parents != [base]:
        # Pick yolunda bu denetim olmasaydı yalnız son commit'in farkı inerdi: işçinin önceki
        # commit'lerindeki dosyalar sessizce kaybolurdu (ff yolu ile asimetri).
        raise StagingError(
            f"{sha[:12]} commit'inin ebeveyni görev tabanı {base[:12]} değil "
            f"(ebeveynler: {', '.join(p[:12] for p in parents) or 'yok'})"
        )
    if head == base:
        # `merge --ff-only` `post-merge` kancasını çalıştırırdı; `reset --hard` kanca çalıştırmaz.
        await git(cwd, "reset", "--quiet", "--hard", sha)
        return StagingApplyResult(status="ff", head=sha)
    # cherry-pick `prepare-commit-msg` ve `post-commit` kancalarını çalıştırır (git 2.51'de
    # testle sabit: tests/integration/test_staging.py). Yalnız bu çağrıda kapatılır: görev
    # commit'i zaten `--no-verify` ile yazıldı; staging commit'i ve ağacı kanca çıktısıyla
    # değişmez (ADR-005 yükümlülük 5). rerere kullanıcı ayarı çakışmayı sessizce çözemez.
    res = await git(
        cwd,
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "rerere.enabled=false",
        "cherry-pick",
        sha,
        check=False,
    )
    if res.ok:
        return StagingApplyResult(
            status="picked", head=await git_out(cwd, "rev-parse", "--verify", "HEAD^{commit}")
        )
    # Sınıflandırma (`_conflict_files`, `_empty_pick_in_progress`, `--skip`) hata atsa da geri
    # alma (`--abort` + `reset_staging`) her yolda çalışır; staging yarım cherry-pick'te kalmaz.
    # Sınıflandırma sonucu geri almadan SONRA döner (carry_over ile aynı desen).
    conflicts: list[str] = []
    primary: BaseException | None = None
    rollback = True
    try:
        conflicts = await _conflict_files(cwd)
        if not conflicts and await _empty_pick_in_progress(cwd):
            await git(cwd, "cherry-pick", "--skip")
            rollback = False
            return StagingApplyResult(status="empty", head=head)
    except BaseException as exc:
        primary = exc
        raise
    finally:
        if rollback:
            await _cleanup(
                primary,
                lambda: git(cwd, "cherry-pick", "--abort", check=False),
                lambda: reset_staging(staging, head),
            )
    if conflicts:
        return StagingApplyResult(status="conflict", head=head, conflict_files=conflicts)
    raise StagingError(f"cherry-pick başarısız: {res.stderr.strip()[:500]}")


async def carry_over(wt: WorktreeInfo, commit: str) -> list[str]:
    """D9: eski görev commit'ini yeni açılmış görev worktree'sine commit'lemeden uygular
    (`cherry-pick --no-commit`). Temizse değişiklikler çalışma ağacında (indekste) kalır, HEAD
    değişmez ve boş liste döner. Çakışırsa uygulama geri alınır (ağaç HEAD'e döner, CHERRY_PICK
    durumu kalmaz) ve çakışan yollar döner. Kancalar ve rerere kapalıdır (staging ile aynı).
    Çakışma dışı hata → `GitError` (ağaç yine HEAD'e döndürülmeye çalışılır)."""
    cwd = Path(wt.path)
    res = await git(
        cwd,
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "rerere.enabled=false",
        "cherry-pick",
        "--no-commit",
        commit,
        check=False,
    )
    if res.ok:
        return []
    primary: BaseException | None = None
    try:
        conflicts = await _conflict_files(cwd)
    except BaseException as exc:
        primary = exc
        raise
    finally:
        # `_conflict_files` hata atsa bile ağaç yarım cherry-pick'te kalmaz (HEAD'e döner);
        # temizlik hatası asıl hatayı maskelemez (`_cleanup`).
        await _cleanup(
            primary,
            lambda: git(cwd, "cherry-pick", "--abort", check=False),
            lambda: git(cwd, "reset", "--quiet", "--hard", "HEAD"),
            lambda: git(cwd, "clean", "-fdq"),
        )
    if conflicts:
        return conflicts
    raise GitError(res)


async def _cleanup(primary: BaseException | None, *steps: Callable[[], Awaitable[object]]) -> None:
    """Geri alma adımlarını sırayla çalıştırır; her adım AYRI denenir (bir adımın hatası
    sonrakileri atlatmaz: ör. `reset --hard` başarısız olsa da `clean` çalışır).

    Hatalar toplanır. Asıl hata (`primary`) yokken ilk temizlik hatası yükselir, diğerleri ona
    `add_note` ile eklenir. Asıl hata varken temizlik hataları asıl hatayı MASKELEMEZ: hepsi
    günlüğe yazılır, asıl istisnaya not olarak eklenir ve yutulur; çağıranın `raise`'i asıl
    hatayı yükseltmeye devam eder. Yalnız `Exception` toplanır (iptal/`KeyboardInterrupt`
    beklendiği gibi hemen yayılır)."""
    errors: list[Exception] = []
    for step in steps:
        try:
            await step()
        except Exception as exc:
            errors.append(exc)
    if not errors:
        return
    notes = [f"geri alma da başarısız: {type(e).__name__}: {e}" for e in errors]
    if primary is None:
        first = errors[0]
        for note in notes[1:]:
            first.add_note(note)
        raise first
    for note in notes:
        primary.add_note(note)
        logger.warning("%s (asıl hata: %s: %s)", note, type(primary).__name__, primary)


async def _conflict_files(cwd: Path) -> list[str]:
    """Birleştirilmemiş (çakışan) yollar, sıralı. `-z`: boşluklu / ASCII dışı / özel karakterli
    yollar tırnaklanmadan ve bölünmeden gelir (ham stdout; `git_out` kırpması uygulanmaz)."""
    out = (await git(cwd, "diff", "--name-only", "-z", "--diff-filter=U")).stdout
    return sorted({p for p in out.split("\0") if p})


async def _empty_pick_in_progress(cwd: Path) -> bool:
    """Yarım cherry-pick çakışmasız ve indeks HEAD ile aynı mı (boş commit)?"""
    pending = await git(cwd, "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD", check=False)
    if not pending.ok:
        return False
    staged = await git(cwd, "diff", "--cached", "--quiet", "HEAD", check=False)
    unstaged = await git(cwd, "diff", "--quiet", check=False)
    return staged.exit_code == 0 and unstaged.exit_code == 0


async def merge_into_base(
    repo: Path, base_branch: str, expected_base: str, new_head: str
) -> MergeResult:
    """Yalnızca fast-forward. Taban dal koşu sırasında ilerlediyse `base_moved` döner."""
    tip = await git_out(repo, "rev-parse", "--verify", f"refs/heads/{base_branch}")
    if tip != expected_base:
        return MergeResult(
            status="base_moved",
            base_branch=base_branch,
            detail=f"{base_branch} {expected_base[:8]} → {tip[:8]} ilerledi",
        )
    current = (await git(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False)).stdout.strip()
    if current == base_branch:
        res = await git(repo, "merge", "--ff-only", "--quiet", new_head, check=False)
        if not res.ok:
            return MergeResult(
                status="worktree_dirty", base_branch=base_branch, detail=res.stderr.strip()[:500]
            )
    else:
        await git(repo, "update-ref", f"refs/heads/{base_branch}", new_head, expected_base)
    return MergeResult(status="merged", base_branch=base_branch, new_head=new_head)
