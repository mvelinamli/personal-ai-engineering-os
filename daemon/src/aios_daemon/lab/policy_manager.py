"""Politika yöneticisi (ADR-007 D10): insan onaylı, yedekli, atomik ``routing_policy.yaml`` yazımı.

I/O modülüdür (``LAB_IO_MODULES``); ``api/`` çağırır, ``core/`` import etmez (D12). Akış (D10):

1. **Tek birim onay (K5 a):** ``PolicyApplyRequest`` tek mutasyon ya da tek ``group_id`` grubu;
   kimliklerin rapordaki o grubun üyeleriyle **birebir** eşleşmesi burada denetlenir (422).
2. **İyimser kilit:** diskteki dosyanın sha256'sı ve ``policy_revision``'ı istekle eşleşmeli;
   her mutasyonun ``old_value``'su güncel değerle eşleşmeli → aksi ``PolicyConflictError`` (409).
3. **Bellekte uygula + doğrula:** saf ``policy_patch`` (izin listesi) → ``RoutingPolicy`` →
   ``validate_cross`` → yazılacak metin PyYAML ``safe_load`` ile yeniden okunup aynı değeri
   verdiği doğrulanır. **Kapsam denetimi:** eski ve yeni metnin (PyYAML ile okunmuş) yaprak
   farkı (``policy_revision`` hariç) yalnız onaylanan yollarda ya da onların altında olmalı —
   YAML anchor/alias (``&base``/``*base``) ya da merge-key (``<<: *base``) paylaşımı nedeniyle
   bir mutasyon onaylanmayan bir yolu da değiştiriyorsa yazılmaz. Hata → ``PolicyValidationError``
   (422), diske dokunulmaz.
4. **Yedek:** mevcut dosya ``<history>/routing_policy.<eski_revizyon>.<sha8>.yaml`` (dosya
   ``0600``, dizin ``0700``).
5. **Yazma:** yeni revizyon ``lab-v<n>``; geçici dosya → ``fsync`` → ``os.replace`` → dizin
   ``fsync``. Yorumlar/anahtar sırası ``ruamel.yaml`` gidiş-dönüşüyle korunur (K7 a).
6. **Kayıt:** runs.db ``policy_revisions`` (``RunStore.add_policy_revision``); kayıt başarısızsa
   (istisna) eski dosya geri yazılır. **Bilinen kenar durum:** süreç, yeni dosyanın
   ``os.replace``'i ile runs.db kaydı arasında **çökerse** (SIGKILL, güç kesintisi) disk yeni
   ``lab-v<n>`` revizyonunu taşır ama ``policy_revisions``'ta satırı yoktur; yedek dosyası
   ``<history>``'de durur. Sonuç güvenlidir: sonraki numara ``max(runs.db, dosyadaki lab-v<n>) + 1``
   olduğundan revizyon adı çakışmaz; yalnız o revizyonun geçmiş satırı (ve dolayısıyla ondan
   önceki revizyona "geri al" eşlemesi) eksik kalır — yedek dosyası elle geri yüklenebilir.
7. **Etkinleşme** D adımında: dönüş değeri (``ApplyResult.policy``) ve isteğe bağlı
   ``on_applied`` geri çağırması ``hub.set_policy``'ye bağlanır.
8. **Geri alma:** seçilen revizyonun içeriği (o revizyondan sonraki uygulamanın yedeği) aynı
   3–6 adımlarından **yeni** revizyon olarak yazılır (``source="rollback"``); yedek yok → 404.
   İyimser kilit (``base_revision`` + ``base_sha256``) burada da **zorunludur**.

Bağlar (symlink): ``policy_path`` bir bağ ise yazım ``resolve()`` edilmiş gerçek dosyaya atomik
yapılır (bağ korunur). ``history_dir`` (son bileşeni) bir bağ ise reddedilir
(``PolicyValidationError``): yedekler ``0700`` özel dizinde tutulur, bağın hedefinin izinleri
değiştirilmez.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import io
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString, SingleQuotedScalarString

from aios_daemon.config.loader import validate_cross
from aios_daemon.contracts.config import AppConfig, RoutingPolicy
from aios_daemon.contracts.lab import (
    AdvisorReport,
    PolicyApplyRequest,
    PolicyDiffEntry,
    PolicyDocument,
    PolicyMutation,
    PolicyRevision,
    PolicySource,
    ShadowToggleRequest,
)
from aios_daemon.lab import policy_patch
from aios_daemon.lab.policy_patch import PolicyChange, PolicyPatchError
from aios_daemon.lab.run_store import RunStore
from aios_daemon.osutil.fsperm import chmod_private, fchmod_private
from aios_daemon.osutil.proc import is_windows

log = logging.getLogger(__name__)

LAB_REVISION_PREFIX = "lab-v"
_LAB_REVISION_RE = re.compile(r"lab-v([0-9]+)")
_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
_DIR_MODE = 0o700
_FILE_MODE = 0o600

ErrorCode = Literal["conflict", "config_invalid", "not_found"]
# ruamel ``CommentedMap`` (dict alt sınıfı; tür bilgisi yok) — yorumlar bu nesnede taşınır.
Doc = dict[str, Any]


class PolicyManagerError(Exception):
    """Tipli hata; ``status`` REST eşlemesidir (D adımı ``ApiError``'a çevirir)."""

    code: ErrorCode = "config_invalid"
    status: int = 422

    def __init__(self, message: str, *, errors: Sequence[str] = ()) -> None:
        self.errors: list[str] = list(errors) or [message]
        super().__init__(message)


class PolicyConflictError(PolicyManagerError):
    """İyimser kilit: dosya/revizyon ya da bir mutasyonun ``old_value``'su güncel değil → 409."""

    code: ErrorCode = "conflict"
    status = 409


class PolicyValidationError(PolicyManagerError):
    """İstek ya da üretilen politika geçersiz (izin listesi, şema, ``validate_cross``) → 422."""

    code: ErrorCode = "config_invalid"
    status = 422


class PolicyNotFoundError(PolicyManagerError):
    """Rapor, politika dosyası ya da geri alınacak revizyonun yedeği yok → 404."""

    code: ErrorCode = "not_found"
    status = 404


@dataclass(frozen=True)
class ApplyResult:
    """Başarılı yazımın sonucu; ``policy`` canlı politikaya geçirilecek nesnedir (D adımı)."""

    revision: PolicyRevision
    policy: RoutingPolicy
    sha256: str
    text: str

    @property
    def document(self) -> PolicyDocument:
        return PolicyDocument(revision=self.revision.revision, sha256=self.sha256, text=self.text)


@dataclass(frozen=True)
class _Current:
    raw: bytes
    sha256: str
    revision: str
    doc: Doc


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 4096  # uzun satırlar kırılmasın (gidiş-dönüş farkı)
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def _fsync_dir(path: Path) -> None:
    if is_windows():  # dizin tanıtıcısı açılamaz; NTFS günlüğü yeniden adlandırmayı kalıcılaştırır
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes, *, mode: int = _FILE_MODE) -> None:
    """Geçici dosya (aynı dizin) → ``fsync`` → ``os.replace`` → dizin ``fsync``. Yarıda kesilirse
    hedef dosya eski hâlinde kalır, geçici dosya silinir."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fchmod_private(fh.fileno(), mode)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    _fsync_dir(path.parent)


# --- ruamel biçim koruma kancası ----------------------------------------------------------------


def _is_model_ref(value: object) -> bool:
    return isinstance(value, dict) and set(cast("dict[str, object]", value)) == {
        "provider",
        "model",
    }


def _scalar_or_ref(value: object) -> bool:
    if isinstance(value, list):
        return False
    return not isinstance(value, dict) or _is_model_ref(cast("dict[str, object]", value))


def _quote_like(old: object | None, new: str) -> object:
    if isinstance(old, DoubleQuotedScalarString):
        return DoubleQuotedScalarString(new)
    if isinstance(old, SingleQuotedScalarString):
        return SingleQuotedScalarString(new)
    if old is None:  # yeni değer: şablonun biçimi (çift tırnak)
        return DoubleQuotedScalarString(new)
    return new


def _flow(node: object) -> bool:
    if isinstance(node, CommentedMap | CommentedSeq):
        style = cast(object, node.fa.flow_style())  # pyright: ignore[reportUnknownMemberType]
        return bool(style)
    return False


def to_node(old: object | None, new: object) -> object:
    """Düz yeni değeri, eski düğümün biçimini (akış/blok, tırnak) koruyarak ruamel düğümüne
    çevirir. ``ModelRef`` biçimli eşlemeler şablondaki gibi akış biçiminde yazılır."""
    old_obj: object = old
    old_flow = _flow(old)
    if isinstance(new, str):
        return _quote_like(old_obj, new)
    if isinstance(new, list):
        items: list[object] = list(cast("list[object]", new))
        old_items: list[object] = (
            list(cast("list[object]", old_obj)) if isinstance(old_obj, list) else []
        )
        sample = old_items[0] if old_items else None
        seq = CommentedSeq([to_node(sample, v) for v in items])
        scalars = all(_scalar_or_ref(v) for v in items)
        if old_flow or (old_obj is None and scalars):
            seq.fa.set_flow_style()  # pyright: ignore[reportUnknownMemberType]
        return seq
    if isinstance(new, dict):
        data: dict[str, object] = dict(cast("dict[str, object]", new))
        old_map: dict[str, object] = (
            dict(cast("dict[str, object]", old_obj)) if isinstance(old_obj, dict) else {}
        )
        cmap = CommentedMap()
        for k, v in data.items():
            cmap[k] = to_node(old_map.get(k), v)
        if old_flow or (old_obj is None and _is_model_ref(data)):
            cmap.fa.set_flow_style()  # pyright: ignore[reportUnknownMemberType]
        return cmap
    return new


_BRACKET_SPACE = re.compile(r"\s*([{}\[\],])\s*")


def _norm_line(line: str) -> str:
    body = line.lstrip(" ")
    return line[: len(line) - len(body)] + _BRACKET_SPACE.sub(r"\1", body)


def restore_unchanged_lines(original: str, dumped: str) -> str:
    """ruamel akış eşlemelerinde ``{ a: b }`` iç boşluklarını korumaz (``{a: b}`` yazar). Girintisi
    aynı olup yalnız parantez/virgül çevresindeki boşlukla ayrışan satırlar özgün hâline döner;
    PyYAML ile okunan değer ``dumped``'dan farklı çıkarsa (ör. tırnak içi ``", "``) ``dumped``
    aynen döner."""
    a = original.splitlines(keepends=True)
    b = dumped.splitlines(keepends=True)
    out: list[str] = []
    sm = difflib.SequenceMatcher(
        None, [_norm_line(x) for x in a], [_norm_line(x) for x in b], autojunk=False
    )
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        out.extend(a[i1:i2] if tag == "equal" else b[j1:j2])
    merged = "".join(out)
    try:
        same = cast(object, yaml.safe_load(merged)) == cast(object, yaml.safe_load(dumped))
    except yaml.YAMLError:
        same = False
    return merged if same else dumped


def _leaf_diff(old: object, new: object, prefix: str, out: list[str]) -> None:
    """Yaprak düzeyi değişen yollar (eşlemeler özyinelenir; liste ve skaler yapraktır; yalnız bir
    tarafta olan alt ağacın yaprakları tek tek eklenir)."""
    if isinstance(old, dict) and isinstance(new, dict):
        o = cast("dict[object, object]", old)
        n = cast("dict[object, object]", new)
        for key in [*o, *(k for k in n if k not in o)]:
            path = f"{prefix}.{key}" if prefix else str(key)
            _leaf_diff(o.get(key, _MISSING), n.get(key, _MISSING), path, out)
        return
    if isinstance(old, dict) and new is _MISSING:
        for key, v in cast("dict[object, object]", old).items():
            _leaf_diff(v, _MISSING, f"{prefix}.{key}" if prefix else str(key), out)
        return
    if isinstance(new, dict) and old is _MISSING:
        for key, v in cast("dict[object, object]", new).items():
            _leaf_diff(_MISSING, v, f"{prefix}.{key}" if prefix else str(key), out)
        return
    o_leaf, n_leaf = cast(object, old), cast(object, new)
    if not policy_patch.same_value(o_leaf, n_leaf):  # diff_docs ile aynı tür-duyarlı kural
        out.append(prefix)


_MISSING = object()


# --- yönetici ------------------------------------------------------------------------------------


class PolicyManager:
    """``routing_policy.yaml`` için tek yazıcı. İşlemler süreç içi kilitle sıralanır."""

    def __init__(
        self,
        *,
        policy_path: Path,
        history_dir: Path,
        run_store: RunStore,
        app_config: AppConfig | Callable[[], AppConfig],
        load_report: Callable[[str], AdvisorReport | None] | None = None,
        on_applied: Callable[[RoutingPolicy, PolicyRevision], None] | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._path = policy_path
        self._history = history_dir
        self._store = run_store
        self._app_config = app_config
        self._load_report = load_report
        self._on_applied = on_applied
        self._now = now
        self._lock = threading.Lock()

    # --- okuma -------------------------------------------------------------------------------

    def _app(self) -> AppConfig:
        return self._app_config() if callable(self._app_config) else self._app_config

    def _read(self) -> _Current:
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError as exc:
            raise PolicyNotFoundError(f"{self._path}: policy file not found") from exc
        doc = self._parse(raw, str(self._path))
        rev = doc.get("policy_revision")
        return _Current(raw=raw, sha256=_sha256(raw), revision=str(rev or ""), doc=doc)

    @staticmethod
    def _parse(raw: bytes, where: str) -> Doc:
        try:
            doc: object = _yaml().load(raw.decode("utf-8"))  # pyright: ignore[reportUnknownMemberType]
        except Exception as exc:  # ruamel ayrıştırma hataları ortak taban sınıfı taşımaz
            raise PolicyValidationError(f"{where}: invalid YAML: {exc}") from exc
        if not isinstance(doc, CommentedMap):
            raise PolicyValidationError(f"{where}: the root element must be a mapping")
        return cast(Doc, doc)

    def current(self) -> PolicyDocument:
        """``GET /api/lab/policy``: mevcut dosya (salt okunur)."""
        cur = self._read()
        return PolicyDocument(
            revision=cur.revision, sha256=cur.sha256, text=cur.raw.decode("utf-8")
        )

    def revisions(self) -> list[PolicyRevision]:
        return self._store.list_policy_revisions()

    # --- uygulama ----------------------------------------------------------------------------

    def apply(self, req: PolicyApplyRequest, report: AdvisorReport | None = None) -> ApplyResult:
        """Danışman önerisini (tek mutasyon ya da tek grup) açık onayla uygular (D10.1–6)."""
        if report is None:
            report = self._load_report(req.report_id) if self._load_report else None
        if report is None:
            raise PolicyNotFoundError(f"report not found: {req.report_id}")
        if report.report_id != req.report_id:
            raise PolicyValidationError("report id does not match the request")
        mutations = self._select(report, req)
        with self._lock:
            cur = self._read()
            self._check_base(cur, req.base_revision, req.base_sha256)
            diff = self._patch(cur.doc, mutations, scope="advisor")
            summary = "; ".join(
                f"{m.rule_id} {m.yaml_path}: {m.old_value} → {m.new_value}" for m in mutations
            )
            return self._commit(
                cur,
                source="advisor",
                report_id=report.report_id,
                diff=diff,
                summary=summary,
                allowed_paths=[m.yaml_path for m in mutations],
            )

    @staticmethod
    def _select(report: AdvisorReport, req: PolicyApplyRequest) -> list[PolicyMutation]:
        """İstek kimliklerinin rapordaki tek mutasyon/tek grupla birebir eşleşmesi (D10.1)."""
        by_id = {m.mutation_id: m for m in report.mutations}
        unknown = [i for i in req.mutation_ids if i not in by_id]
        if unknown:
            raise PolicyValidationError(f"raporda olmayan mutasyon: {', '.join(unknown)}")
        if req.group_id is None:
            m = by_id[req.mutation_ids[0]]
            if m.group_id is not None:
                raise PolicyValidationError(
                    f"{m.mutation_id} is part of group '{m.group_id}'; the group must be applied "
                    "as a whole (provide group_id)"
                )
            return [m]
        members = [m for m in report.mutations if m.group_id == req.group_id]
        if not members:
            raise PolicyValidationError(f"group '{req.group_id}' is not in the report")
        want = {m.mutation_id for m in members}
        got = set(req.mutation_ids)
        if got != want:
            missing, extra = sorted(want - got), sorted(got - want)
            raise PolicyValidationError(
                f"group '{req.group_id}' must be applied exactly "
                f"(missing: {missing}, extra: {extra})"
            )
        return members

    def rollback(
        self,
        revision: str,
        *,
        base_revision: str,
        base_sha256: str,
    ) -> ApplyResult:
        """``revision``'ın içeriğini yeni revizyon olarak geri yazar (D10.8; geçmiş silinmez).
        İyimser kilit zorunludur: kilitsiz geri alma elle yapılmış düzenlemeyi ezebilir."""
        with self._lock:
            cur = self._read()
            self._check_base(cur, base_revision, base_sha256)
            if revision == cur.revision:
                raise PolicyValidationError(f"'{revision}' is already the current revision")
            backup = self._backup_of(revision)
            backup_raw = backup.read_bytes()
            restored = self._parse(backup_raw, str(backup))
            diff = [
                d
                for d in policy_patch.diff_docs(cur.doc, restored)
                if d.yaml_path != "policy_revision"
            ]
            return self._commit(
                cur,
                source="rollback",
                report_id=None,
                diff=diff,
                summary=f"rollback to revision {revision}",
                new_doc=restored,
                reference=backup_raw,
                allowed_paths=[d.yaml_path for d in diff],
            )

    def _backup_of(self, revision: str) -> Path:
        """``revision`` içeriği: ondan sonra uygulanan revizyonun yedeği (en yenisi)."""
        for row in self._store.list_policy_revisions():  # en yeni önce
            if row.parent_revision != revision or row.backup_path is None:
                continue
            path = Path(row.backup_path)
            if not path.is_file():
                continue
            raw = path.read_bytes()
            doc = self._parse(raw, str(path))
            if str(doc.get("policy_revision")) != revision:
                continue
            return path
        raise PolicyNotFoundError(f"backup of revision '{revision}' not found")

    def toggle_shadow(self, req: ShadowToggleRequest) -> ApplyResult:
        """UI "Gölge deneyleri" anahtarı (D10.9, ``source="manual_toggle"``): yalnız
        ``lab_experiments.{shadow_enabled, shadow_sample_rate, shadow_max_per_day}``."""
        wanted: dict[str, object] = {"shadow_enabled": req.enabled}
        if req.sample_rate is not None:
            wanted["shadow_sample_rate"] = req.sample_rate
        if req.max_per_day is not None:
            wanted["shadow_max_per_day"] = req.max_per_day
        with self._lock:
            cur = self._read()
            self._check_base(cur, req.base_revision, req.base_sha256)
            plain = cast("dict[str, object]", policy_patch.to_plain(cur.doc))
            changes: list[PolicyChange] = []
            for key, value in wanted.items():
                path = f"lab_experiments.{key}"
                found, old = policy_patch.get_value(plain, path)
                if found and old == value:
                    continue
                if not found and "lab_experiments" not in cur.doc:
                    cur.doc["lab_experiments"] = CommentedMap()
                changes.append(
                    PolicyChange(
                        yaml_path=path,
                        old_value=policy_patch.dump_value(old) if found else None,
                        new_value=policy_patch.dump_value(value),
                    )
                )
            if not changes:
                raise PolicyValidationError(
                    "no changes (shadow settings already have the requested values)"
                )
            diff = self._patch(cur.doc, changes, scope="manual_toggle")
            summary = ", ".join(f"{d.yaml_path}={d.new_value}" for d in diff)
            return self._commit(
                cur,
                source="manual_toggle",
                report_id=None,
                diff=diff,
                summary=summary,
                allowed_paths=[c.yaml_path for c in changes],
            )

    # --- iç adımlar --------------------------------------------------------------------------

    @staticmethod
    def _check_base(cur: _Current, base_revision: str | None, base_sha256: str | None) -> None:
        if base_sha256 != cur.sha256 or base_revision != cur.revision:
            raise PolicyConflictError(
                "the policy file has changed (manual edit or another apply); "
                f"current revision {cur.revision}, sha256 {cur.sha256[:8]}"
            )

    @staticmethod
    def _patch(
        doc: Doc,
        changes: Sequence[policy_patch.ChangeLike],
        *,
        scope: policy_patch.PatchScope,
    ) -> list[PolicyDiffEntry]:
        try:
            return policy_patch.apply_in_place(doc, changes, scope=scope, convert=to_node)
        except PolicyPatchError as exc:
            if exc.code == "stale_value":
                raise PolicyConflictError(str(exc), errors=exc.errors) from exc
            raise PolicyValidationError(str(exc), errors=exc.errors) from exc

    def _next_revision(self, cur: _Current) -> str:
        n = self._store.max_lab_revision_number()
        if m := _LAB_REVISION_RE.fullmatch(cur.revision):
            n = max(n, int(m.group(1)))
        return f"{LAB_REVISION_PREFIX}{n + 1}"

    def _validate(self, doc: Doc, text: str) -> RoutingPolicy:
        app = self._app()

        def cross(p: RoutingPolicy) -> list[str]:
            return validate_cross(app, p)

        try:
            policy = policy_patch.validate(doc, cross_check=cross)
        except PolicyPatchError as exc:
            raise PolicyValidationError(str(exc), errors=exc.errors) from exc
        # Okuma yolu PyYAML safe_load'dur (config/loader): yazılan metin aynı değeri vermeli.
        try:
            reread: object = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise PolicyValidationError(f"could not read the generated YAML: {exc}") from exc
        if reread != policy_patch.to_plain(doc):
            raise PolicyValidationError(
                "the generated YAML reads differently with PyYAML; not written"
            )
        return policy

    @staticmethod
    def _check_scope(before_raw: bytes, after_text: str, allowed: Sequence[str]) -> None:
        """Gerçek fark (PyYAML okuması; ``policy_revision`` hariç) onaylanan yollarla sınırlı mı?
        Anchor/alias ya da merge-key paylaşımı bir mutasyonu başka yollara taşırsa → 422."""
        try:
            before: object = yaml.safe_load(before_raw.decode("utf-8"))
            after: object = yaml.safe_load(after_text)
        except yaml.YAMLError as exc:
            raise PolicyValidationError(f"could not read YAML for the scope check: {exc}") from exc
        changed: list[str] = []
        _leaf_diff(before, after, "", changed)
        prefixes = tuple(f"{p}." for p in allowed)
        extra = [
            p
            for p in changed
            if p != "policy_revision" and p not in allowed and not p.startswith(prefixes)
        ]
        if extra:
            raise PolicyValidationError(
                "the change also affects unapproved paths (YAML anchor/alias or merge-key "
                f"sharing?): {', '.join(extra)}; not written",
                errors=[f"unapproved change: {p}" for p in extra],
            )

    def _write_backup(self, cur: _Current) -> Path:
        if self._history.is_symlink():
            raise PolicyValidationError(
                f"{self._history}: the backup directory is a symlink; "
                "rejected (provide the real directory)"
            )
        self._history.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
        chmod_private(self._history, _DIR_MODE)
        rev = _FILENAME_UNSAFE.sub("_", cur.revision)[:80] or "unknown"
        path = self._history / f"{self._path.stem}.{rev}.{cur.sha256[:8]}{self._path.suffix}"
        fd = os.open(
            path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), _FILE_MODE
        )
        with os.fdopen(fd, "wb") as fh:
            fchmod_private(fh.fileno(), _FILE_MODE)
            fh.write(cur.raw)
            fh.flush()
            os.fsync(fh.fileno())
        _fsync_dir(self._history)
        return path

    def _commit(
        self,
        cur: _Current,
        *,
        source: PolicySource,
        report_id: str | None,
        diff: list[PolicyDiffEntry],
        summary: str,
        new_doc: Doc | None = None,
        reference: bytes | None = None,
        allowed_paths: Sequence[str],
    ) -> ApplyResult:
        doc = new_doc if new_doc is not None else cur.doc
        ref_text = (reference if reference is not None else cur.raw).decode("utf-8")
        new_rev = self._next_revision(cur)
        old_rev_node = doc.get("policy_revision")
        doc["policy_revision"] = _quote_like(old_rev_node, new_rev)
        buf = io.StringIO()
        _yaml().dump(doc, buf)  # pyright: ignore[reportUnknownMemberType]
        text = restore_unchanged_lines(ref_text, buf.getvalue())
        self._check_scope(cur.raw, text, allowed_paths)
        policy = self._validate(doc, text)
        data = text.encode("utf-8")
        backup = self._write_backup(cur)
        # Bağ ise gerçek dosyaya yaz: os.replace bağın kendisini düz dosyayla değiştirmesin.
        target = self._path.resolve()
        mode = target.stat().st_mode & 0o777
        atomic_write(target, data, mode=mode)
        rev = PolicyRevision(
            revision=new_rev,
            parent_revision=cur.revision or None,
            applied_at=self._now(),
            source=source,
            report_id=report_id,
            diff=diff,
            file_sha256=_sha256(data),
            backup_path=str(backup),
            summary=summary,
        )
        try:
            self._store.add_policy_revision(rev)
        except BaseException:
            # Kayıt yoksa dosya da eski hâline döner (geçmiş ile disk ayrışmasın).
            atomic_write(target, cur.raw, mode=mode)
            raise
        if self._on_applied is not None:
            try:
                self._on_applied(policy, rev)
            except Exception:  # dosya yazıldı; geri çağırma hatası yazımı geri almaz
                log.exception("policy callback failed (revision %s)", new_rev)
        return ApplyResult(revision=rev, policy=policy, sha256=rev.file_sha256, text=text)
