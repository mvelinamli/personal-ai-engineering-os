"""`~/.aios/worktrees/<proje>/<run>/<task>` yaşam döngüsü + adım bazlı checkpoint.

Checkpoint'ler dalı ilerletmez: çalışma ağacının anlık görüntüsü `commit-tree` ile ayrı bir
commit nesnesine yazılır ve `refs/aios/ckpt/<run>/<task>/a<deneme>` altında tutulur. Böylece
görev dalında yalnızca işçinin son commit'i kalır ve entegrasyon temiz cherry-pick olur.
"""

import asyncio
import contextlib
import hashlib
import logging
import os
import re
import shutil
import tempfile
from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
from pathlib import Path
from stat import S_ISLNK, S_ISREG

from aios_daemon.contracts.control import DiffStats, FileChange
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.osutil.proc import ProcResult, run
from aios_daemon.workspace.git import AIOS_IDENTITY, GitError, git, git_out

logger = logging.getLogger(__name__)

# Salt okunur diff: indekse ve object db'ye yazmaz; kullanıcı yapılandırması çıktıyı değiştirmez.
_RO_GIT = ("git", *AIOS_IDENTITY, "--no-optional-locks")
_RO_DIFF_OPTS = (
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--no-renames",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)
# Kullanıcı ortamındaki pathspec davranışını değiştiren değişkenler `:(exclude,literal)` ve "."
# anlamını bozar; salt okunur git çağrılarından temizlenir.
_PATHSPEC_ENV_VARS = (
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
)
# `git diff` --pathspec-from-file desteklemez: dışlamalar argv'dedir, bu yüzden sayı sınırlanır.
_MAX_ARGV_EXCLUDES = 500


def ro_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _PATHSPEC_ENV_VARS}


@contextlib.asynccontextmanager
async def private_index_env(cwd: Path) -> AsyncGenerator[dict[str, str], None]:
    """Salt okunur `git diff` için gerçek indeksin ÖZEL kopyasını gösteren ortam.

    `git diff <commit>` (porselen) `--no-optional-locks`'a rağmen indeksi tazelemek için kısa
    süre `<gitdir>/index.lock` tutar (builtin/diff.c `refresh_index_quietly`); aynı anda çekirdeğin
    `git add -A`'sı "Unable to create index.lock" ile düşer. Kopya üzerinde çalışınca kilit
    geçici kopyanın yanında oluşur, gerçek indekse hiç dokunulmaz. İndeks atomik rename ile
    yazıldığından kopya her zaman tutarlı bir sürümdür. İndeks yoksa/okunamazsa ortam değişmez."""
    env = ro_env()
    tmp: str | None = None
    try:
        idx = await run(
            (*_RO_GIT, "rev-parse", "--git-path", "index"), cwd=cwd, env=env, timeout=30.0
        )
        if idx.ok and idx.stdout.strip():
            src = Path(idx.stdout.strip())
            if not src.is_absolute():
                src = cwd / src
            tmp = await asyncio.to_thread(_copy_index, src)
    except (OSError, FileNotFoundError):
        tmp = None
    if tmp is not None:
        env["GIT_INDEX_FILE"] = tmp
    try:
        yield env
    finally:
        if tmp is not None:
            for suffix in ("", ".lock"):
                with contextlib.suppress(OSError):
                    os.unlink(tmp + suffix)


def _copy_index(src: Path) -> str | None:
    fd, tmp = tempfile.mkstemp(prefix="aios-index-")
    os.close(fd)
    try:
        # Zaman damgaları korunur: git "racy-clean" denetimi indeks mtime'ını girdi mtime'larıyla
        # (saniye çözünürlüğü) karşılaştırır; kopya "şimdi" damgalı olursa aynı saniyedeki aynı
        # boyutlu değişiklikler görünmez olur. Kaynak kopyadan ÖNCE stat'lenir.
        # Açık os.utime zorunlu: copy2 yalnız kopya SONRASI damgaları taşır; sıralama stat-önce.
        st = os.stat(src)
        shutil.copy2(src, tmp)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        return None
    return tmp


async def untracked_paths(cwd: Path) -> frozenset[str] | None:
    """`cwd` kökündeki izlenmeyen (indekste olmayan, gitignore'a takılmayan) dosyalar.

    `cwd` bir git çalışma ağacının KÖKÜ değilse `None`: üst dizindeki başka bir depoya ait
    dosyalar asla listelenmez (dolayısıyla `discard_new_untracked` onlara dokunmaz). Salt
    okunur: indekse yazmaz, kilit almaz."""
    try:
        top = await run(
            (*_RO_GIT, "rev-parse", "--show-toplevel"), cwd=cwd, env=ro_env(), timeout=30.0
        )
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return None
    if not top.ok or Path(top.stdout.strip()).resolve() != cwd.resolve():
        return None
    # `-z` yerine satır başına bir yol: tek dev satır `proc.run` satır sınırına takılmaz.
    # `core.quotePath=true` → ASCII dışı / özel baytlar C-tırnaklı sekizlik kaçışla gelir;
    # bayt düzeyinde çözülüp `os.fsdecode` ile (surrogateescape) doğru dosya adına dönülür.
    res = await run(
        (*_RO_GIT, "-c", "core.quotePath=true", "ls-files", "--others", "--exclude-standard"),
        cwd=cwd,
        env=ro_env(),
        timeout=60.0,
    )
    if not res.ok:
        return None
    return frozenset(_unquote_git_path(line) for line in res.stdout.split("\n") if line)


_C_ESCAPES = {
    "a": 0x07,
    "b": 0x08,
    "t": 0x09,
    "n": 0x0A,
    "v": 0x0B,
    "f": 0x0C,
    "r": 0x0D,
    '"': 0x22,
    "\\": 0x5C,
}


def _git_path_form(p: str, *, windows: bool | None = None) -> str:
    """Git'in yazdığı yolu karşılaştırma biçimine getirir. Windows'ta git `C:/Users/x` (ileri
    eğik çizgi) yazar; `\\\\?\\` öneki atılır, ayırıcı birleştirilir ve büyük/küçük harf
    normalize edilir (daemon'a ait yollar yalnız harf büyüklüğüyle ayrışamaz). realpath yok."""
    if windows is None:
        windows = os.sep == "\\"
    if not windows:
        return p
    p = p.replace("/", "\\")
    if p.startswith("\\\\?\\") and not p.startswith("\\\\?\\UNC\\"):
        p = p[4:]
    return p.lower()


def _unquote_git_path(s: str) -> str:
    """git'in C-tırnaklı yolunu (`"a\\303\\251.txt"`) bayt düzeyinde çözer → `os.fsdecode`.

    Tırnaksız yol olduğu gibi döner (quotePath=true iken yalnız ASCII içerir)."""
    if len(s) < 2 or not (s.startswith('"') and s.endswith('"')):
        return s
    body = s[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 >= len(body):
            out += ch.encode("utf-8", "surrogateescape")
            i += 1
            continue
        nxt = body[i + 1]
        octal = body[i + 1 : i + 4]
        if len(octal) == 3 and all(c in "01234567" for c in octal):
            out.append(int(octal, 8) & 0xFF)
            i += 4
        elif nxt in _C_ESCAPES:
            out.append(_C_ESCAPES[nxt])
            i += 2
        else:
            out += nxt.encode("utf-8", "surrogateescape")
            i += 2
    return os.fsdecode(bytes(out))


async def discard_new_untracked(cwd: Path, before: frozenset[str] | None) -> list[str]:
    """`before` anlık görüntüsünden sonra ortaya çıkan izlenmeyen dosyaları siler.

    Kapı / autofix / baseline komutlarının yan ürünleri (ör. gitignore'suz depoda
    `compileall`'ın `__pycache__/*.pyc`'si) böylece ne sonraki checkpoint'e, ne kapsam
    denetimine, ne de görev commit'ine girer. Yalnız dosyalar (symlink'in kendisi) silinir;
    iç içe depo dizinleri (`dir/`) atlanır; boşalan üst dizinler `rmdir` ile kaldırılır
    (özyinelemeli silme yok). `before is None` (git kökü değil) → hiçbir şey yapılmaz."""
    if before is None:
        return []
    after = await untracked_paths(cwd)
    if after is None:
        return []
    root = cwd.resolve()
    removed: list[str] = []
    for rel in sorted(after - before):
        if rel.endswith("/") or ".." in Path(rel).parts:
            continue
        path = root / rel
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            continue  # silinemeyen yan ürün kalır; kapsam denetimi onu yine görür
        removed.append(rel)
        parent = path.parent
        while parent != root and parent.is_relative_to(root):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return removed


_BINARY_SNIFF = 8000  # git'in ikili sezgisiyle aynı: ilk 8000 baytta NUL

BASELINE_TASK_ID = "_baseline"
STAGING_TASK_ID = "_staging"
# Daemon'a ait (işçi işi içermeyen) ağaçlar: `--force` ile kaldırılabilir (ADR-005 D10).
DAEMON_OWNED: frozenset[str] = frozenset({STAGING_TASK_ID, BASELINE_TASK_ID})
# Daemon'a ayrılmış görev kimliği öneki: planlayıcı `_` ile başlayan task_id üretemez.
RESERVED_TASK_PREFIX = "_"
# Daemon'un ürettiği run_id: `uuid4().hex[:12]` (core/orchestrator). Yalnız küçük harf ASCII:
# büyük/küçük harf duyarsız dosya sisteminde `R1`/`r1` karışıklığı kesilir (ADR-005 D10).
_RUN_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_DIRTY_SAMPLE = 5  # hata mesajında gösterilen kirli yol sayısı
# Gölge deney ağaçları (ADR-007 D2.1): `root/_lab/<experiment_id>`, dal `aios/_lab/<experiment_id>`.
# `list_managed` bunları `run_id="_lab"` olarak görür; koşu kimliği `_` ile başlayamadığından
# (`_RUN_ID_RE`) gerçek bir koşuyla çakışmaz. Deneyin tabanı `refs/aios/lab/<experiment_id>` ile
# sabitlenir (D2.2); deney bitince ağaç, dal ve ref kaldırılır.
LAB_RUN_ID = "_lab"
LAB_REF_PREFIX = "refs/aios/lab/"
_LAB_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


async def baseline_tree_problem(cwd: Path, commit: str) -> str | None:
    """Baseline kaynağı olabilir mi (ADR-002 §10)? `None` → evet; aksi hâlde neden.

    Koşul: `HEAD == commit` ve ağaç temiz (izlenen değişiklik yok, izlenmeyen dosya yok;
    gitignore'lu dosyalar sayılmaz). Git çağrısı başarısızsa da uygun değildir (sessiz geçiş yok).
    """
    try:
        head = await git_out(cwd, "rev-parse", "--verify", "HEAD^{commit}")
        want = await git_out(cwd, "rev-parse", "--verify", f"{commit}^{{commit}}")
        if head != want:
            return f"HEAD is not at the base commit ({head[:12]} != {want[:12]})"
        # Ham stdout: `git_out` baştaki boşluğu da kırpar; porcelain'in ilk satırı ` M yol`
        # olduğunda `ln[3:]` yolun ilk karakterini keserdi.
        status = (await git(cwd, "status", "--porcelain=v1", "--untracked-files=all")).stdout
    except (GitError, OSError) as exc:
        return f"could not verify the tree ({type(exc).__name__})"
    lines = [ln for ln in status.splitlines() if ln.strip()]
    if lines:
        sample = ", ".join(ln[3:] for ln in lines[:_DIRTY_SAMPLE])
        more = f" (+{len(lines) - _DIRTY_SAMPLE} more)" if len(lines) > _DIRTY_SAMPLE else ""
        return f"tree is not clean (tracked change or untracked file: {sample}{more})"
    return None


class TreeSnapshotError(RuntimeError):
    """Kapı öncesi anlık görüntü alınamadı ya da karşılaştırılamadı (ADR-005 D4, M2).

    Çağıran bunu `infra` sayar: görüntü olmadan kapının izlenen dosyalara dokunup dokunmadığı
    bilinemez ve Değişmez S sessizce bozulabilirdi."""


class WorkCommitError(RuntimeError):
    """`commit_work` görev commit'ini `base_commit` üzerine tek commit olarak yazamadı: HEAD
    görev dalında değil ya da `base_commit`'in soyundan gelmiyor (işçi dalı/tabanı değiştirdi).
    İşçinin ağacı ve dalı olduğu gibi bırakılır (sessiz ezme yok)."""


GATE_MODIFIED_SAMPLE = 5  # `gate_modified_tracked` uyarısında gösterilen yol sayısı (ADR-005 D4)


async def _scratch_tree(cwd: Path) -> str:
    """İzlenen + izlenmeyen içeriğin (gitignore hariç) ağacı; gerçek indekse dokunmaz.

    ADR-002 §2'deki `add -A → write-tree` mekanizması, ama indeksin geçici bir kopyası üzerinde
    (`GIT_INDEX_FILE`): HEAD, gerçek indeks ve çalışma ağacı değişmez. Yazılan blob/ağaç
    nesneleri object db'ye girer (checkpoint ile aynı; erişilemezse gc toplar)."""
    index = Path(await git_out(cwd, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    fd, tmp_name = tempfile.mkstemp(prefix="aios-index-", dir=index.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        if index.exists():
            await asyncio.to_thread(shutil.copyfile, index, tmp)
        else:
            tmp.unlink()  # git boş indeksten başlar
        env = {**os.environ, "GIT_INDEX_FILE": str(tmp)}
        tree = ""
        for args in (("add", "-A"), ("write-tree",)):
            res = await run(("git", *AIOS_IDENTITY, *args), cwd=cwd, env=env, timeout=120.0)
            if not res.ok:
                raise GitError(res)
            tree = res.stdout.strip()
        return tree
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


async def snapshot_tree(cwd: Path) -> str:
    """Kapıdan hemen önce çalışma ağacının anlık görüntüsü (ağaç SHA'sı; ADR-005 D4).

    HEAD ve gerçek indeks değişmez. Başarısızlık → `TreeSnapshotError` (çağıran `infra`)."""
    try:
        return await _scratch_tree(cwd)
    except (GitError, OSError) as exc:
        raise TreeSnapshotError(f"could not take a snapshot: {exc}") from exc


async def restore_tree_if_changed(
    cwd: Path, snapshot: str, *, limit: int = GATE_MODIFIED_SAMPLE
) -> list[str]:
    """Kapı sonrası ağaç görüntüden farklıysa görüntüye döndürür; değişen yolları döner.

    Karşılaştırma: kapı sonrası `add -A → write-tree` ağacı ≠ `snapshot` (ADR-005 M2). Fark varsa
    `read-tree -u --reset <snapshot>` + `clean -fd`: kapının değiştirdiği/sildiği izlenen ve
    görüntüdeki izlenmeyen dosyalar geri gelir, kapının yarattığı izlenmeyen dosyalar silinir;
    görüntüdeki (işçinin) dosyalar ve gitignore'lu dosyalar korunur. HEAD değişmez. Değişiklik
    yoksa boş liste ve hiçbir yazma yapılmaz. Dönen liste sıralı ve en çok `limit` yol.
    Başarısızlık → `TreeSnapshotError`.

    Geri alınan kapsam: yalnız izlenen dosyalar + gitignore'lanmamış izlenmeyen yan ürünler
    (görüntü `add -A` ile alındığından). Gitignore'lu dosyalar ne karşılaştırılır ne geri alınır
    (kapının bunlara yazdığı değişiklik kalır, hermetiklik varsayımı). Alt modüllere inilmez
    (kapsam dışı; yalnız gitlink kaydı karşılaştırılır).

    Geri alma sonrası yan etkiler: gerçek indeks görüntü ağacına eşitlenir — işçinin izlenmeyen
    dosyaları artık indekste stage'li görünür (`diff_stats`/`commit_work` zaten `add -A`
    yaptığından zararsız). `clean -fd` kapının açtığı ve boş kalan dizinleri, ayrıca görüntüde
    zaten boş olan (git'in izlemediği) dizinleri de siler."""
    try:
        after = await _scratch_tree(cwd)
        if after == snapshot:
            return []
        changed = (
            await git_out(cwd, "diff-tree", "-r", "--name-only", "--no-renames", snapshot, after)
        ).splitlines()
        await git(cwd, "read-tree", "-u", "--reset", snapshot)
        await git(cwd, "clean", "-fdq")
    except (GitError, OSError) as exc:
        raise TreeSnapshotError(f"could not restore the snapshot: {exc}") from exc
    return sorted(changed)[:limit]


@dataclass(frozen=True)
class ReadOnlyDiff:
    text: str
    files: list[FileChange]
    truncated: bool


class _DiffLimitReached(Exception):
    pass


class _CappedText:
    """Akan diff satırlarını `limit` bayta kadar biriktirir; aşınca alt süreci durdurur."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.parts: list[bytes] = []
        self.size = 0
        self.truncated = False

    def feed(self, line: str) -> None:
        data = (line + "\n").encode()
        room = self.limit - self.size
        if len(data) > room:
            self.parts.append(data[: max(room, 0)])
            self.size = self.limit
            self.truncated = True
            raise _DiffLimitReached
        self.parts.append(data)
        self.size += len(data)

    def text(self) -> str:
        return b"".join(self.parts).decode(errors="ignore")


async def _stream_git(
    cwd: Path,
    args: tuple[str, ...],
    sink: _CappedText,
    ok: set[int],
    *,
    strict_stderr: bool = False,
    env: dict[str, str] | None = None,
) -> None:
    """`strict_stderr`: `diff --no-index` hem "fark var" hem gerçek hata için 1 döner; gerçek
    hata stderr'e `error:`/`fatal:` yazar. O durumda çıkış kodu kabul edilse de hata sayılır
    (uyarılar — ör. satır sonu dönüşümü — hata değildir)."""
    if sink.truncated:
        return
    try:
        res = await run((*_RO_GIT, *args), cwd=cwd, on_stdout_line=sink.feed, env=env or ro_env())
    except _DiffLimitReached:
        return  # süreç grubu proc.run tarafından öldürüldü
    except ValueError:  # tek satır akış sınırını aştı → kırpılmış say
        sink.truncated = True
        return
    failed = strict_stderr and any(
        line.startswith(("error:", "fatal:")) for line in res.stderr.splitlines()
    )
    if res.exit_code not in ok or failed:
        raise GitError(res)


def _symlink_diff(rel: str, target: str) -> list[str]:
    """İzlenmeyen symlink için git biçiminde yeni dosya diff'i (mode 120000, tek satır hedef)."""
    return [
        f"diff --git a/{rel} b/{rel}",
        "new file mode 120000",
        "--- /dev/null",
        f"+++ b/{rel}",
        "@@ -0,0 +1 @@",
        f"+{target}",
        "\\ No newline at end of file",
    ]


def _feed_lines(sink: _CappedText, lines: list[str]) -> None:
    if sink.truncated:
        return
    with contextlib.suppress(_DiffLimitReached):
        for line in lines:
            sink.feed(line)


@dataclass(frozen=True)
class _UntrackedStat:
    added: int
    binary: bool = False
    unreadable: bool = False


_UNREADABLE_NOTE = "\\ aios: file unreadable (permission denied); content and line count not shown"
_UNREADABLE_TRACKED_NOTE = (
    "\\ aios: file unreadable; it may have changed (content and line count not shown)"
)


def _unreadable_diff(rel: str) -> list[str]:
    """Okunamayan (ör. 000 izinli) izlenmeyen dosya için başlık + not satırı. Satır sayısı
    bilinmediğinden hunk yazılmaz; diff'in geri kalanı kaybolmaz."""
    return [
        f"diff --git a/{rel} b/{rel}",
        "new file",
        "--- /dev/null",
        f"+++ b/{rel}",
        _UNREADABLE_NOTE,
    ]


def _unreadable_tracked_diff(rel: str) -> list[str]:
    """Okunamayan İZLENEN dosya: yalnız başlık + not (hunk yok)."""
    return [f"diff --git a/{rel} b/{rel}", _UNREADABLE_TRACKED_NOTE]


def _scan_unreadable(cwd: Path, paths: list[str]) -> list[str]:
    """Diskte var olup (symlink/dizin değil) okunamayan yollar; silinmiş dosyalar sayılmaz.
    Üst dizini aranamayan (`lstat` izin hatası) izlenen dosyalar da okunamaz sayılır."""
    out: list[str] = []
    for rel in paths:
        full = cwd / rel
        try:
            st = os.lstat(full)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:  # PermissionError vb.: üst dizine erişilemiyor
            out.append(rel)
            continue
        if S_ISLNK(st.st_mode) or not S_ISREG(st.st_mode):
            continue
        if not os.access(full, os.R_OK):
            out.append(rel)
    return out


def _untracked_stat(path: Path) -> _UntrackedStat | None:
    """Eklenen satır / ikili mi / okunamadı mı; dosya bu arada silindiyse None.

    Okunamayan dosya (`PermissionError` ve diğer `OSError`) 0 satır + `unreadable` sayılır:
    tek bir dosya yüzünden bütün diff kaybolmaz."""
    try:
        if path.is_symlink():
            return _UntrackedStat(1)
        lines = 0
        last = b""
        with path.open("rb") as f:
            head = f.read(_BINARY_SNIFF)
            if b"\0" in head:
                return _UntrackedStat(0, binary=True)
            chunk = head
            while chunk:
                lines += chunk.count(b"\n")
                last = chunk[-1:]
                chunk = f.read(1 << 20)
        return _UntrackedStat(lines + (1 if last not in (b"", b"\n") else 0))
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return None
    except OSError:
        return _UntrackedStat(0, unreadable=True)


def _parse_numstat(out: str) -> list[FileChange]:
    files: list[FileChange] = []
    for entry in out.split("\0"):
        if not entry:
            continue
        added, deleted, path = entry.split("\t", 2)
        files.append(
            FileChange(
                path=path,
                added=int(added) if added != "-" else 0,
                deleted=int(deleted) if deleted != "-" else 0,
            )
        )
    return files


class WorktreeManager:
    def __init__(self, repo: Path, worktree_root: Path, project_id: str) -> None:
        self.repo = repo.expanduser().resolve()
        self.root = (worktree_root.expanduser().resolve() / project_id).resolve()
        if self.root.is_relative_to(self.repo):
            raise ValueError(f"worktree root must be outside the target repo: {self.root}")
        # Paylaşılan .git meta verisini değiştiren komutlar (worktree add/remove, dal silme) sıralı.
        self._meta_lock = asyncio.Lock()

    # --- yaşam döngüsü ------------------------------------------------------------------------

    async def resolve_commit(self, ref: str) -> str:
        return await git_out(self.repo, "rev-parse", "--verify", f"{ref}^{{commit}}")

    async def create(
        self, run_id: str, task_id: str, base_commit: str, *, run_hooks: bool = True
    ) -> WorktreeInfo:
        """`run_hooks=False`: `post-checkout` vb. depo kancaları çalışmaz (`core.hooksPath`
        `os.devnull`'a yönlendirilir) — geçici baseline ağacı kanca yan ürünüyle kirlenmesin."""
        path = self.root / run_id / task_id
        branch = f"aios/{run_id}/{task_id}"
        base = await self.resolve_commit(base_commit)
        path.parent.mkdir(parents=True, exist_ok=True)
        no_hooks = () if run_hooks else ("-c", f"core.hooksPath={os.devnull}")
        info = WorktreeInfo(
            run_id=run_id, task_id=task_id, path=str(path), branch=branch, base_commit=base
        )

        async def add() -> None:
            async with self._meta_lock:
                await git(
                    self.repo,
                    *no_hooks,
                    "worktree",
                    "add",
                    "--quiet",
                    "-b",
                    branch,
                    str(path),
                    base,
                )

        # `git worktree add` iptalle SIGKILL'lenirse worktree `locked initializing` olarak (ve dalı
        # ile birlikte) kalır; `worktree remove --force` kilitli ağacı kaldırmaz → sızıntı. Bu
        # yüzden ekleme iptalden korunur: iptalde bitmesi beklenir, açılan ağaç hemen kaldırılır
        # (çağıran henüz `info` almadığından kimse onu temizlemez), iptal yeniden yükseltilir.
        task = asyncio.ensure_future(add())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            while not task.done():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait({task})
            if not task.cancelled() and task.exception() is None:
                with contextlib.suppress(GitError, OSError):
                    await self.remove(info, force=True)
            elif not task.cancelled():
                task.exception()  # "never retrieved" uyarısı çıkmasın
            raise
        return info

    async def remove(
        self, wt: WorktreeInfo, *, force: bool = False, delete_branch: bool = True
    ) -> None:
        """`force=False` iken kaydedilmemiş değişiklik varsa git reddeder (GitError)."""
        args = (
            ["worktree", "remove", wt.path]
            if not force
            else ["worktree", "remove", "--force", wt.path]
        )
        async with self._meta_lock:
            if Path(wt.path).exists():
                await git(self.repo, *args)
            await git(self.repo, "worktree", "prune")
            if delete_branch:
                await git(self.repo, "branch", "-D", wt.branch, check=False)

    def _check_daemon_owned(self, info: WorktreeInfo) -> None:
        """`--force` yalnız daemon'a ait ağaçta ve yalnız beklenen yerde (ADR-005 D10).

        `run_id` daemon üretimi desenine (`uuid4().hex[:12]` → küçük harf ASCII) bağlıdır:
        büyük/küçük harf duyarsız dosya sisteminde `R1` ile `r1`'in aynı dizine/ref'e çözülmesi
        burada kesilir."""
        if info.task_id not in DAEMON_OWNED:
            raise ValueError(f"not a daemon-owned worktree: {info.task_id!r}")
        run_id = info.run_id
        if not _RUN_ID_RE.fullmatch(run_id):
            raise ValueError(f"invalid run_id: {run_id!r}")
        expected = self.root / run_id / info.task_id
        if Path(info.path).expanduser().resolve() != expected:
            raise ValueError(f"unexpected worktree path: {info.path} (expected {expected})")
        if info.branch != f"aios/{run_id}/{info.task_id}":
            raise ValueError(f"beklenmeyen dal: {info.branch}")

    async def _registered_branch(self, path: Path) -> str | None:
        """`git worktree list --porcelain`'de yolu BİREBİR (büyük/küçük harf duyarlı string)
        `path` olan kaydın dalı (`refs/heads/` olmadan); kayıt yoksa None, dalsız kayıtta ""."""
        out = (await git(self.repo, "worktree", "list", "--porcelain", "-z")).stdout
        want = _git_path_form(str(path))
        current: str | None = None
        branch = ""
        for field in [*out.split("\0"), ""]:
            if field.startswith("worktree "):
                current, branch = _git_path_form(field[9:]), ""
            elif field.startswith("branch "):
                branch = field[7:].removeprefix("refs/heads/")
            elif field == "":
                if current is not None and current == want:
                    return branch
                current = None
        return None

    async def _branch_exists_exact(self, branch: str) -> bool:
        """Dal adı ref listesinde birebir (büyük/küçük harf duyarlı) var mı?"""
        out = await git_out(self.repo, "for-each-ref", "--format=%(refname)", "refs/heads/aios/")
        return f"refs/heads/{branch}" in out.splitlines()

    async def remove_daemon_owned(self, info: WorktreeInfo, *, delete_branch: bool = True) -> None:
        """Daemon'a ait ağacı (`_staging`, `_baseline`) kaldırır: önce `--force`'suz, git
        reddederse `--force` ile (ADR-002 §10, ADR-005 D10). Görev worktree'si ya da beklenen
        `root/<run_id>/<ad>` dışındaki yol → `ValueError` (hiçbir yazan git komutu çalışmaz).

        Ek doğrulama (büyük/küçük harf duyarsız dosya sistemi): git'in kayıtlı worktree
        listesinde yol birebir `root/<run_id>/<ad>` ve dalı birebir `aios/<run_id>/<ad>`
        olmalıdır; aksi hâlde `ValueError`. Yol diskte yoksa ve kayıt da yoksa (yarım kalmış
        önceki kaldırma) yalnız birebir adla var olan dal silinir; o da yoksa hiçbir şey
        yapılmaz."""
        self._check_daemon_owned(info)
        expected = self.root / info.run_id / info.task_id
        registered = await self._registered_branch(expected)
        if registered is None:
            if os.path.lexists(info.path):
                raise ValueError(f"not an exactly registered worktree in git: {info.path}")
            if delete_branch and await self._branch_exists_exact(info.branch):
                async with self._meta_lock:
                    await git(self.repo, "worktree", "prune")
                    await git(self.repo, "branch", "-D", info.branch)
            return
        if registered != info.branch:
            raise ValueError(
                f"worktree {info.path} is not on the expected branch: "
                f"{registered or 'detached HEAD'} "
                f"!= {info.branch}"
            )
        try:
            await self.remove(info, delete_branch=delete_branch)
        except GitError:
            # Yarım kalmış açılıştan (`locked initializing`, ör. süreç öldürüldü) arta kalan kilit
            # `--force` ile aşılmaz: daemon'a ait olduğundan kilit açılıp yeniden denenir.
            await git(self.repo, "worktree", "unlock", info.path, check=False)
            await self.remove(info, force=True, delete_branch=delete_branch)

    @contextlib.asynccontextmanager
    async def temporary(
        self, run_id: str, task_id: str, base_commit: str
    ) -> AsyncGenerator[WorktreeInfo]:
        """Daemon'a ait geçici worktree (ör. baseline): blok bitince (hata/iptal dahil) kaldırılır.

        İşçi işi içermez; `--force`'suz kaldırma reddedilirse (kapı izlenen dosyayı değiştirdi)
        yalnız bu ağaç için `--force` kullanılır (ADR-002 §10). Kaldırma iptale karşı korunur.
        Açılışta depo kancaları çalıştırılmaz (`run_hooks=False`)."""
        info = await self.create(run_id, task_id, base_commit, run_hooks=False)
        try:
            yield info
        finally:
            await asyncio.shield(self._remove_temporary(info))

    async def _remove_temporary(self, info: WorktreeInfo) -> None:
        try:
            await self.remove(info)
        except (GitError, OSError):
            try:
                await self.remove(info, force=True)
            except (GitError, OSError) as exc:
                # Asıl sonucu/istisnayı örtmez; kalan ağacı açılış çöp toplaması alır.
                logger.warning("could not remove temporary worktree (%s)", type(exc).__name__)

    async def cleanup_run(self, run_id: str, worktrees: list[WorktreeInfo]) -> None:
        for wt in worktrees:
            await self.remove(wt)
        refs = await git_out(
            self.repo, "for-each-ref", "--format=%(refname)", f"refs/aios/ckpt/{run_id}/"
        )
        async with self._meta_lock:
            for ref in refs.splitlines():
                await git(self.repo, "update-ref", "-d", ref)
        # Yalnızca BOŞ dizinler kaldırılır (rmdir; asla özyinelemeli silme). Eşzamanlı `create`
        # araya girerse rmdir "dizin boş değil" ile başarısız olur ve yutulur.
        for empty in (self.root / run_id, self.root):
            with contextlib.suppress(OSError):
                empty.rmdir()

    # --- gölge deney ağaçları (ADR-007 D2) ------------------------------------------------------

    @staticmethod
    def _check_lab_id(experiment_id: str) -> None:
        if not _LAB_ID_RE.fullmatch(experiment_id):
            raise ValueError(f"invalid experiment id: {experiment_id!r}")

    def lab_info(self, experiment_id: str, base_commit: str = "") -> WorktreeInfo:
        """Deney ağacının beklenen yolu/dalı (açılmış olması gerekmez)."""
        self._check_lab_id(experiment_id)
        return WorktreeInfo(
            run_id=LAB_RUN_ID,
            task_id=experiment_id,
            path=str(self.root / LAB_RUN_ID / experiment_id),
            branch=f"aios/{LAB_RUN_ID}/{experiment_id}",
            base_commit=base_commit,
        )

    @staticmethod
    def lab_ref(experiment_id: str) -> str:
        return f"{LAB_REF_PREFIX}{experiment_id}"

    async def pin_lab_ref(self, experiment_id: str, commit: str) -> str:
        """Deneyin tabanını `refs/aios/lab/<id>` ile sabitler (D2.2); ref adını döner."""
        self._check_lab_id(experiment_id)
        sha = await self.resolve_commit(commit)
        ref = self.lab_ref(experiment_id)
        async with self._meta_lock:
            await git(self.repo, "update-ref", ref, sha)
        return ref

    async def unpin_lab_ref(self, experiment_id: str) -> None:
        """Ref'i siler; yoksa sessizce geçer."""
        self._check_lab_id(experiment_id)
        async with self._meta_lock:
            await git(self.repo, "update-ref", "-d", self.lab_ref(experiment_id), check=False)

    async def create_lab(self, experiment_id: str) -> WorktreeInfo:
        """Sabitlenmiş ref'ten gölge ağacı açar. Depo kancaları çalışmaz (`run_hooks=False`):
        gölge ağacı kanca yan ürünüyle kirlenmez ve kullanıcının kancaları ikinci kez koşmaz."""
        self._check_lab_id(experiment_id)
        return await self.create(
            LAB_RUN_ID, experiment_id, self.lab_ref(experiment_id), run_hooks=False
        )

    async def remove_lab(self, info: WorktreeInfo) -> None:
        """Gölge ağacını (ve dalını) kaldırır: önce `--force`'suz, reddedilirse `--force` ile —
        ağaç daemon'a aittir, işçi işi asla birleştirilmez (ADR-007 D2.1, ADR-002 §6).

        Yalnız `root/_lab/<id>` yolunda ve `aios/_lab/<id>` dalında, git'te birebir kayıtlı ağaç
        kaldırılır; aksi hâlde `ValueError` (hiçbir yazan git komutu çalışmaz). Kayıt yoksa ve yol
        da yoksa (yarım kalmış kaldırma) yalnız birebir adla var olan dal silinir."""
        if info.run_id != LAB_RUN_ID:
            raise ValueError(f"not a shadow tree: {info.run_id!r}")
        expected = self.lab_info(info.task_id)
        if Path(info.path).expanduser().resolve() != Path(expected.path):
            raise ValueError(f"unexpected shadow tree path: {info.path}")
        if info.branch != expected.branch:
            raise ValueError(f"unexpected shadow branch: {info.branch}")
        registered = await self._registered_branch(Path(expected.path))
        if registered is None:
            if os.path.lexists(expected.path):
                raise ValueError(f"not an exactly registered worktree in git: {expected.path}")
            if await self._branch_exists_exact(expected.branch):
                async with self._meta_lock:
                    await git(self.repo, "worktree", "prune")
                    await git(self.repo, "branch", "-D", expected.branch)
        else:
            if registered != expected.branch:
                raise ValueError(
                    f"shadow tree {expected.path} is not on the expected branch: "
                    f"{registered or 'detached HEAD'} != {expected.branch}"
                )
            try:
                await self.remove(expected)
            except GitError:
                await self.remove(expected, force=True)
        with contextlib.suppress(OSError):
            (self.root / LAB_RUN_ID).rmdir()  # yalnız boşsa

    async def list_lab_refs(self) -> list[str]:
        """`refs/aios/lab/*` altındaki deney kimlikleri."""
        out = await git_out(self.repo, "for-each-ref", "--format=%(refname)", LAB_REF_PREFIX)
        return [r.removeprefix(LAB_REF_PREFIX) for r in out.splitlines() if r]

    async def prune_lab_refs(self, keep: set[str] | frozenset[str] = frozenset()) -> list[str]:
        """Artık `refs/aios/lab/*` ref'lerini siler (açılışta: çalışan deney yokken hepsi; D2.2).
        Silinen ref adlarını döner."""
        removed: list[str] = []
        for exp in await self.list_lab_refs():
            if exp in keep:
                continue
            ref = f"{LAB_REF_PREFIX}{exp}"
            async with self._meta_lock:
                await git(self.repo, "update-ref", "-d", ref, check=False)
            removed.append(ref)
        return removed

    async def list_managed(self) -> list[WorktreeInfo]:
        """Bu projenin kökü altındaki, git'in bildiği tüm worktree'ler."""
        out = await git_out(self.repo, "worktree", "list", "--porcelain")
        found: list[WorktreeInfo] = []
        path: Path | None = None
        head = ""
        for line in [*out.splitlines(), ""]:
            if line.startswith("worktree "):
                path, head = Path(line[9:]).resolve(), ""
            elif line.startswith("HEAD "):
                head = line[5:]
            elif line.startswith("branch ") and path is not None and path.is_relative_to(self.root):
                rel = path.relative_to(self.root).parts
                if len(rel) == 2:
                    found.append(
                        WorktreeInfo(
                            run_id=rel[0],
                            task_id=rel[1],
                            path=str(path),
                            branch=line[7:].removeprefix("refs/heads/"),
                            base_commit=head,
                        )
                    )
            elif line == "":
                path = None
        return found

    async def find_orphans(self, active_run_ids: set[str]) -> list[WorktreeInfo]:
        """Açılış çöp toplaması için: aktif olmayan koşulara ait worktree'ler."""
        async with self._meta_lock:
            await git(self.repo, "worktree", "prune")
        return [wt for wt in await self.list_managed() if wt.run_id not in active_run_ids]

    # --- checkpoint ---------------------------------------------------------------------------

    async def checkpoint(self, wt: WorktreeInfo, attempt: int) -> str:
        cwd = Path(wt.path)
        await git(cwd, "add", "-A")
        tree = await git_out(cwd, "write-tree")
        sha = await git_out(
            cwd,
            "commit-tree",
            tree,
            "-p",
            "HEAD",
            "-m",
            f"aios checkpoint {wt.run_id}/{wt.task_id} a{attempt}",
        )
        ref = f"refs/aios/ckpt/{wt.run_id}/{wt.task_id}/a{attempt}"
        await git(cwd, "update-ref", ref, sha)
        return ref

    async def keep_commit(self, wt: WorktreeInfo, label: str, sha: str) -> str:
        """`sha`'yı görevin checkpoint ref alanında saklar: `refs/aios/ckpt/<run>/<task>/<label>`
        (ADR-005 D9: worktree ve dal kaldırılsa da eski commit erişilebilir kalır; `cleanup_run`
        koşu bitince siler). Ref adını döner."""
        ref = f"refs/aios/ckpt/{wt.run_id}/{wt.task_id}/{label}"
        await git(self.repo, "update-ref", ref, sha)
        return ref

    async def restore(self, wt: WorktreeInfo, ref: str) -> None:
        """Çalışma ağacını checkpoint'e döndürür; HEAD ve gitignore'lu dosyalar korunur."""
        cwd = Path(wt.path)
        await git(cwd, "read-tree", "-u", "--reset", ref)
        await git(cwd, "clean", "-fdq")

    # --- diff ---------------------------------------------------------------------------------

    async def diff_stats(self, wt: WorktreeInfo, since: str | None = None) -> DiffStats:
        """Çalışma ağacının (izlenmeyen dosyalar dahil) `since` commit'ine göre farkı."""
        cwd = Path(wt.path)
        since = since or wt.base_commit
        await git(cwd, "add", "-A")
        numstat = (
            await git(cwd, "diff", "--cached", "--no-renames", "--numstat", "-z", since)
        ).stdout
        files: list[FileChange] = []
        for entry in numstat.split("\0"):
            if not entry:
                continue
            added, deleted, path = entry.split("\t", 2)
            files.append(
                FileChange(
                    path=path,
                    added=int(added) if added != "-" else 0,
                    deleted=int(deleted) if deleted != "-" else 0,
                )
            )
        patch = (await git(cwd, "diff", "--cached", "--no-renames", "--binary", since)).stdout
        return DiffStats(files=files, diff_hash=hashlib.sha1(patch.encode()).hexdigest())

    async def diff_text(self, wt: WorktreeInfo, since: str | None = None, context: int = 3) -> str:
        cwd = Path(wt.path)
        await git(cwd, "add", "-A")
        return (
            await git(
                cwd, "diff", "--cached", "--no-renames", f"-U{context}", since or wt.base_commit
            )
        ).stdout

    async def read_only_diff(
        self, wt: WorktreeInfo, max_bytes: int, *, since: str | None = None, context: int = 3
    ) -> ReadOnlyDiff:
        """API için diff: gerçek indekse dokunmaz, kilit almaz, object db'ye yazmaz.

        İzlenen dosyalar `git diff <base>` (çalışma ağacı ↔ base), izlenmeyenler (gitignore hariç)
        tek tek `git diff --no-index /dev/null <f>` ile eklenir.
        Metin akarken `max_bytes`'ta kesilir.
        Çekirdeğin `add -A` tabanlı ölçümüyle eşzamanlı çalışabilir: `git diff` indeksi tazelerken
        `index.lock` tuttuğundan (`--no-optional-locks` bunu engellemez) git, indeksin özel
        kopyası üzerinde çalıştırılır (`private_index_env`).
        """
        async with private_index_env(Path(wt.path)) as env:
            return await self._read_only_diff(wt, max_bytes, since, context, env)

    async def _read_only_diff(
        self,
        wt: WorktreeInfo,
        max_bytes: int,
        since: str | None,
        context: int,
        env: dict[str, str],
    ) -> ReadOnlyDiff:
        cwd = Path(wt.path)
        base = since or wt.base_commit
        sink = _CappedText(max_bytes)

        # Hızlı yol: pathspec'siz. Okunamayan (ör. 000 izinli) izlenen dosya git'i hataya düşürür
        # (diff + numstat); o durumda yalnız o dosyalar dışlanıp bir kez daha denenir ve "okunamadı"
        # olarak işaretlenir. Aksi halde tek dosya yüzünden bütün diff kaybolurdu.
        specs: tuple[str, ...] = ()
        numstat = await run(
            (*_RO_GIT, "diff", *_RO_DIFF_OPTS, "--numstat", "-z", base, "--"), cwd=cwd, env=env
        )
        tracked_unreadable: list[str] = []
        if numstat.ok:
            # Aranamayan/okunamayan DİZİN altındaki izlenen dosyalar git'i düşürmez, "silinmiş"
            # görünür: silinmiş görünenlerden diskte erişim hatası verenler okunamaz sayılır.
            gone = [
                f.path for f in _parse_numstat(numstat.stdout) if f.added == 0 and f.deleted > 0
            ]
            tracked_unreadable = await asyncio.to_thread(_scan_unreadable, cwd, gone)
        else:
            all_tracked = await run((*_RO_GIT, "ls-files", "-z"), cwd=cwd, env=env)
            if all_tracked.ok:
                tracked_unreadable = await asyncio.to_thread(
                    _scan_unreadable, cwd, [p for p in all_tracked.stdout.split("\0") if p]
                )
        if tracked_unreadable:
            excludes = [f":(exclude,literal){p}" for p in tracked_unreadable]
            if len(excludes) <= _MAX_ARGV_EXCLUDES:
                specs = ("--", ".", *excludes)
                numstat = await run(
                    (*_RO_GIT, "diff", *_RO_DIFF_OPTS, "--numstat", "-z", base, *specs),
                    cwd=cwd,
                    env=env,
                )
            else:
                raise GitError(
                    replace(
                        numstat,
                        stderr=(
                            f"{len(excludes)} unreadable tracked files (limit "
                            f"{_MAX_ARGV_EXCLUDES}; `git diff` does not support a pathspec file): "
                            f"{numstat.stderr.strip()[:200]}"
                        ),
                    )
                )
        if not numstat.ok:
            raise GitError(numstat)
        files = _parse_numstat(numstat.stdout)
        files.extend(FileChange(path=p, added=0, deleted=0) for p in tracked_unreadable)
        tracked = {f.path for f in files}

        listed: ProcResult = await run(
            (*_RO_GIT, "ls-files", "-z", "--others", "--exclude-standard"), cwd=cwd, env=env
        )
        if not listed.ok:
            raise GitError(listed)
        # "dir/" → iç içe repo; `git rm --cached` edilmiş yol zaten izlenenlerde silme olarak var.
        untracked = sorted(
            p for p in listed.stdout.split("\0") if p and not p.endswith("/") and p not in tracked
        )
        unreadable: set[str] = set()
        for rel in untracked:
            stat = await asyncio.to_thread(_untracked_stat, cwd / rel)
            if stat is not None:
                files.append(FileChange(path=rel, added=stat.added, deleted=0))
                if stat.unreadable:
                    unreadable.add(rel)

        diff_tail = specs or ("--",)
        await _stream_git(
            cwd,
            ("diff", *_RO_DIFF_OPTS, f"-U{context}", base, *diff_tail),
            sink,
            {0},
            env=env,
        )
        for rel in tracked_unreadable:
            _feed_lines(sink, _unreadable_tracked_diff(rel))
        for rel in untracked:
            if sink.truncated:
                break
            full = cwd / rel
            if not os.path.lexists(full):
                continue
            if full.is_symlink():
                # `--no-index` dizine giden symlink'i izlemeye çalışır ve hata verir: symlink git'in
                # kendi gösterimiyle (mode 120000, içerik = hedef yolu) elle yazılır.
                try:
                    target = os.readlink(full)
                except FileNotFoundError:
                    continue
                _feed_lines(sink, _symlink_diff(rel, target))
                continue
            if rel in unreadable or not os.access(full, os.R_OK):
                # `--no-index` okunamayan dosyada `error:` yazar → bütün diff GitError olurdu.
                _feed_lines(sink, _unreadable_diff(rel))
                continue
            args = ("diff", "--no-index", *_RO_DIFF_OPTS, f"-U{context}", "--", os.devnull, rel)
            await _stream_git(cwd, args, sink, {0, 1}, strict_stderr=True, env=env)

        files.sort(key=lambda f: f.path)
        return ReadOnlyDiff(text=sink.text(), files=files, truncated=sink.truncated)

    async def commit_work(self, wt: WorktreeInfo, message: str) -> str | None:
        """Onaylanan işi görev dalına `wt.base_commit` üzerine TEK commit olarak yazar.

        Değişmez: dönen commit'in tek ebeveyni `wt.base_commit`'tir (staging `ff`/`picked`
        yolları bunu `parents == [task_base]` ile denetler, ADR-005 D2–D3). İşçi worktree'de kendi
        commit(ler)ini attıysa (HEAD ≠ base_commit) bunlar `reset --soft <base_commit>` ile tek
        commit'e ezilir: indeks ve çalışma ağacı (işçinin tüm commit'lerindeki ve commit'lenmemiş
        değişiklikler) korunur, yalnız ara commit'ler daldan düşer (nesneleri ve checkpoint
        ref'leri yerinde kalır). Ezme yalnız HEAD `wt.branch` üzerindeyse ve `base_commit`'in
        soyundan geliyorsa yapılır; işçi dalı değiştirdiyse, HEAD'i ayırdıysa ya da tabanı
        `reset`/`rebase` ile değiştirdiyse sessiz ezme yerine `WorkCommitError`.
        Taban üzerindeki toplam fark boşsa (işçinin commit'leri birbirini götürdüyse dahil) None;
        bu durumda dal yine `base_commit`'e döner."""
        cwd = Path(wt.path)
        base = await git_out(cwd, "rev-parse", "--verify", f"{wt.base_commit}^{{commit}}")
        ref = (await git(cwd, "symbolic-ref", "-q", "HEAD", check=False)).stdout.strip()
        if ref != f"refs/heads/{wt.branch}":
            raise WorkCommitError(
                f"HEAD is not on the task branch "
                f"({ref or 'detached HEAD'} != refs/heads/{wt.branch})"
            )
        head = await git_out(cwd, "rev-parse", "--verify", "HEAD^{commit}")
        if head != base:
            anc = await git(cwd, "merge-base", "--is-ancestor", base, head, check=False)
            if anc.exit_code == 1:
                raise WorkCommitError(
                    f"HEAD {head[:12]} does not descend from the task base {base[:12]} "
                    "(the worker rewrote the branch via reset/rebase); squash not performed"
                )
            if not anc.ok:
                raise GitError(anc)
            await git(cwd, "reset", "--quiet", "--soft", base)
        await git(cwd, "add", "-A")
        if (await git(cwd, "diff", "--cached", "--quiet", check=False)).exit_code == 0:
            return None
        await git(cwd, "commit", "--quiet", "--no-verify", "-m", message)
        return await git_out(cwd, "rev-parse", "HEAD")
