"""Kontrol döngüsü K1 (autofix) ve K2 (fail-fast kapı + baseline düşme) — I/O'lu katman.

Komutlar shell'siz argv olarak çalışır; stdout/stderr ayrı tutulur. Sıkıştırma kuralları
`failure_digest` modülündedir (saf); burada yalnızca çalıştırma ve birleştirme yapılır.

Yan ürün yalıtımı: autofix, kapı ve baseline çağrılarının çalışma ağacında BIRAKTIĞI yeni
izlenmeyen dosyalar (gitignore'a takılmayanlar; ör. `__pycache__/*.pyc`) çağrı bitince silinir.
Bunlar işçinin işi değildir: kapsam denetimine (K0), checkpoint'e ve görev commit'ine girmemeli.
İşçinin kendi yazdığı dosyalar çağrıdan önce zaten vardır (K0 `add -A` ile indekstedir) →
dokunulmaz; izlenen dosyalardaki değişiklikler (autofix biçimlemesi) de korunur. Temizlik
hatası (ör. git çağrısı başarısız) uyarı olarak loglanır ve yutulur; kapı sonucu korunur.
"""

import asyncio
import contextlib
import hashlib
import logging
import os
import shlex
import sys
from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from aios_daemon.contracts.config import GateSpec, ProjectConfig
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.core.failure_digest import digest_gate_failure, is_infra_failure, parse_errors
from aios_daemon.osutil import proc
from aios_daemon.osutil.winargv import split_windows_cmdline
from aios_daemon.workspace.worktree import (
    baseline_tree_problem,
    discard_new_untracked,
    untracked_paths,
)

# Ucuzdan pahalıya
_GATE_ORDER = {"lint": 0, "typecheck": 1, "build": 2, "test": 3}
_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__", ".mypy_cache"})
_NOT_FOUND_EXIT = 127

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutofixResult:
    commands_run: list[str] = field(default_factory=list[str])
    failed_commands: list[str] = field(default_factory=list[str])
    changed: bool = False


@dataclass(frozen=True)
class GateBaseline:
    """Taban commit'te kapı başına mevcut hata anahtarları (satır numarasız)."""

    keys: dict[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])

    def keys_for(self, gate: str) -> frozenset[str]:
        return self.keys.get(gate, frozenset())


@dataclass(frozen=True)
class GateResult:
    name: str
    command: str
    required: bool
    exit_code: int | None  # None → zaman aşımı
    stdout: str
    stderr: str
    duration_ms: int
    passed: bool
    infra: bool = False
    digest: FailureDigest | None = None


@dataclass(frozen=True)
class GateOutcome:
    passed: bool
    results: list[GateResult]
    workdir: Path
    failed_gate: str | None = None
    digest: FailureDigest | None = None
    infra: bool = False
    failed_log: str = ""  # yalnız ayrıştırma/sıkıştırma için stdout + stderr


def _argv(command: str | Sequence[str], *, windows: bool | None = None) -> list[str]:
    if not isinstance(command, str):
        return list(command)
    if windows is None:
        windows = sys.platform == "win32"
    if not windows:
        return shlex.split(command)
    # Windows: POSIX kipi `C:\\Python\\python.exe` içindeki ters bölüleri yer (ADR-014); msvcrt
    # kuralları `osutil/winargv` içindedir. Tek tırnak Windows'ta tırnak değildir.
    return split_windows_cmdline(command)


def _snapshot(workdir: Path) -> str:
    h = hashlib.sha1()
    for root, dirs, files in os.walk(workdir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(files):
            p = Path(root) / name
            try:
                st = p.stat()
            except OSError:
                continue
            h.update(f"{p.relative_to(workdir)}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


async def _exec(argv: list[str], workdir: Path, timeout: float) -> proc.ProcResult:
    try:
        return await proc.run(argv, workdir, timeout=timeout)
    except (FileNotFoundError, PermissionError, NotADirectoryError) as exc:
        return proc.ProcResult(tuple(argv), _NOT_FOUND_EXIT, "", f"{exc}: command not found", 0)


@contextlib.asynccontextmanager
async def discarding_new_untracked(workdir: Path) -> AsyncGenerator[None]:
    """Blok içinde oluşan yeni izlenmeyen dosyaları blok bitince (hata olsa da) siler.

    Temizlik en iyi çabadır: anlık görüntü ya da silme sırasındaki hata yutulur ve yalnız
    istisna türü loglanır (yol/sır yok); kapı sonucu hiçbir durumda kaybolmaz. Anlık görüntü
    alınamadıysa silme atlanır (neyin yeni olduğu bilinmeden hiçbir şey silinmez)."""
    try:
        before = await untracked_paths(workdir)
    except Exception as exc:
        logger.warning(
            "could not snapshot side-product files; deletion will be skipped (%s)",
            type(exc).__name__,
        )
        before = None
    try:
        yield
    finally:
        if before is not None:
            try:
                await discard_new_untracked(workdir, before)
            except Exception as exc:
                logger.warning("side-product cleanup failed (%s)", type(exc).__name__)


async def run_autofix(
    workdir: Path, project: ProjectConfig, *, timeout: float = 300.0
) -> AutofixResult:
    """K1: autofix komutlarını sırayla çalıştırır; hata durdurmaz, dosya değişimi izlenir."""
    before = _snapshot(workdir)
    ran: list[str] = []
    failed: list[str] = []
    if project.autofix:
        async with discarding_new_untracked(workdir):
            for cmd in project.autofix:
                argv = _argv(cmd)
                if not argv:
                    continue
                ran.append(cmd)
                res = await _exec(argv, workdir, timeout)
                if not res.ok:
                    failed.append(cmd)
    return AutofixResult(ran, failed, _snapshot(workdir) != before)


def _order(gates: Sequence[GateSpec]) -> list[GateSpec]:
    return sorted(gates, key=lambda g: _GATE_ORDER.get(g.name, 99))


def _gate_timeout(spec: GateSpec, timeout: float | None) -> float:
    return float(spec.timeout_sec) if timeout is None else min(float(spec.timeout_sec), timeout)


async def _run_one(
    workdir: Path, spec: GateSpec, timeout: float | None, base_keys: frozenset[str]
) -> tuple[GateResult, str]:
    argv = _argv(spec.command)
    res = await _exec(argv, workdir, _gate_timeout(spec, timeout))
    log = f"{res.stdout}\n{res.stderr}" if res.stderr else res.stdout
    if res.ok:
        return GateResult(
            spec.name, spec.command, spec.required, 0, res.stdout, res.stderr, res.duration_ms, True
        ), log
    infra = is_infra_failure(res.exit_code, log)
    digest = digest_gate_failure(spec.name, log, res.exit_code, base_keys)
    return GateResult(
        spec.name,
        spec.command,
        spec.required,
        res.exit_code,
        res.stdout,
        res.stderr,
        res.duration_ms,
        digest is None,  # None → tüm hatalar baseline'da: geçti sayılır
        infra and digest is not None,
        digest,
    ), log


async def run_gates(
    workdir: Path,
    gates: Sequence[GateSpec],
    *,
    baseline: GateBaseline | None = None,
    timeout: float | None = None,
) -> GateOutcome:
    """K2: ucuzdan pahalıya; zorunlu kapı kırmızıysa durur. Kapıların bıraktığı yeni
    izlenmeyen dosyalar sonunda silinir (kapılar arası paylaşılır, ör. build → test)."""
    results: list[GateResult] = []
    async with discarding_new_untracked(workdir):
        for spec in _order(gates):
            base_keys = baseline.keys_for(spec.name) if baseline else frozenset[str]()
            result, log = await _run_one(workdir, spec, timeout, base_keys)
            results.append(result)
            if not result.passed and spec.required:
                return GateOutcome(
                    False, results, workdir, spec.name, result.digest, result.infra, log
                )
    return GateOutcome(True, results, workdir)


async def compute_baseline(
    workdir: Path, gates: Sequence[GateSpec], *, timeout: float | None = None
) -> GateBaseline:
    """Taban commit: tüm kapıları (fail-fast yok) çalıştırıp hata anahtarlarını toplar.

    Yalnız `HEAD == base_commit` ve temiz ağaçta çağrılır (`BaselineCache.get_or_compute`
    denetler; ADR-001 K2, ADR-002 §10): olağan ıskada işçiden ÖNCE yeni açılmış görev
    worktree'sinde, uygun ağaç yoksa geçici `_baseline` worktree'sinde. Yan ürünler silinir; yoksa
    görev ağacında ilk checkpoint'e ve işçinin diff'ine girerdi (Faz 5: gitignore'suz depoda
    `.pyc` → sahte scope_violation)."""
    keys: dict[str, frozenset[str]] = {}
    async with discarding_new_untracked(workdir):
        for spec in _order(gates):
            res = await _exec(_argv(spec.command), workdir, _gate_timeout(spec, timeout))
            if res.ok:
                continue
            log = f"{res.stdout}\n{res.stderr}" if res.stderr else res.stdout
            keys[spec.name] = frozenset(e.key for e in parse_errors(log))
    return GateBaseline(keys)


def gates_hash(gates: Sequence[GateSpec]) -> str:
    h = hashlib.sha1()
    for g in gates:
        h.update(g.model_dump_json().encode() + b"\n")
    return h.hexdigest()[:16]


class BaselineTreeError(RuntimeError):
    """Baseline, `base_commit`'te temiz olmayan bir ağaçta hesaplanmak istendi (ADR-001 K2).

    Sessiz maskeleme yerine açık hata: orkestratör bunu `infra` eskalasyonuna çevirir."""


# Önbellek ıskasında `base_commit`'ten geçici temiz worktree açıp blok sonunda kaldıran fabrika.
IsolatedTree = Callable[[], contextlib.AbstractAsyncContextManager[WorktreeInfo]]


class BaselineCache:
    """Bellek içi önbellek; anahtar: (base commit sha, kapı tanımı hash'i).

    Değişmez (ADR-001 K2, ADR-002 §10): baseline yalnız `base_sha`'da ve temiz ağaçta
    hesaplanır. Anahtar başına kilit: eşzamanlı aynı anahtar tek kez hesaplanır. Anahtar içerik
    adreslidir (commit + kapı tanımı); aynı anahtar için sonuç değişmez, geçersiz kılma gerekmez.
    """

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], GateBaseline] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    def get(self, base_sha: str, gates: Sequence[GateSpec]) -> GateBaseline | None:
        return self._items.get((base_sha, gates_hash(gates)))

    async def get_or_compute(
        self,
        base_sha: str,
        workdir: Path | None,
        gates: Sequence[GateSpec],
        *,
        isolated: IsolatedTree | None = None,
    ) -> GateBaseline:
        """Önbellekte yoksa hesaplar. `workdir` uygunsa (HEAD == base_sha, temiz) orada; değilse
        `isolated` ile açılan geçici ağaçta. İkisi de yoksa/uygun değilse `BaselineTreeError`."""
        key = (base_sha, gates_hash(gates))
        async with self._locks.setdefault(key, asyncio.Lock()):
            cached = self._items.get(key)
            if cached is not None:
                return cached
            problem = (
                await baseline_tree_problem(workdir, base_sha)
                if workdir is not None
                else "no tree given for computation"
            )
            if workdir is not None and problem is None:
                baseline = await compute_baseline(workdir, gates)
            elif isolated is not None:
                async with isolated() as info:
                    tree = Path(info.path)
                    if why := await baseline_tree_problem(tree, base_sha):
                        raise BaselineTreeError(f"temporary baseline tree is unsuitable: {why}")
                    baseline = await compute_baseline(tree, gates)
            else:
                raise BaselineTreeError(f"baseline not computed: {problem}")
            self._items[key] = baseline
            return baseline
