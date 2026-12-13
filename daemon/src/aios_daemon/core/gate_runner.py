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

import contextlib
import hashlib
import logging
import os
import shlex
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from aios_daemon.contracts.config import GateSpec, ProjectConfig
from aios_daemon.contracts.control import FailureDigest
from aios_daemon.core.failure_digest import digest_gate_failure, is_infra_failure, parse_errors
from aios_daemon.osutil import proc
from aios_daemon.workspace.worktree import discard_new_untracked, untracked_paths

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


def _argv(command: str | Sequence[str]) -> list[str]:
    return shlex.split(command) if isinstance(command, str) else list(command)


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
            "yan ürün anlık görüntüsü alınamadı; silme atlanacak (%s)", type(exc).__name__
        )
        before = None
    try:
        yield
    finally:
        if before is not None:
            try:
                await discard_new_untracked(workdir, before)
            except Exception as exc:
                logger.warning("yan ürün temizliği başarısız (%s)", type(exc).__name__)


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

    İşçiden ÖNCE görev worktree'sinde çalışır: yan ürünleri silinmezse ilk checkpoint'e ve
    işçinin diff'ine girer (Faz 5: gitignore'suz depoda `.pyc` → sahte scope_violation)."""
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


class BaselineCache:
    """Bellek içi önbellek; anahtar: (base commit sha, kapı tanımı hash'i)."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], GateBaseline] = {}

    def get(self, base_sha: str, gates: Sequence[GateSpec]) -> GateBaseline | None:
        return self._items.get((base_sha, gates_hash(gates)))

    def put(self, base_sha: str, gates: Sequence[GateSpec], baseline: GateBaseline) -> None:
        self._items[(base_sha, gates_hash(gates))] = baseline

    async def get_or_compute(
        self, base_sha: str, workdir: Path, gates: Sequence[GateSpec]
    ) -> GateBaseline:
        cached = self.get(base_sha, gates)
        if cached is None:
            cached = await compute_baseline(workdir, gates)
            self.put(base_sha, gates, cached)
        return cached
