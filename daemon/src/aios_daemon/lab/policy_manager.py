"""Politika yöneticisi (ADR-007 D10): insan onaylı, yedekli, atomik ``routing_policy.yaml`` yazımı.

I/O modülüdür (``LAB_IO_MODULES``); ``api/`` çağırır, ``core/`` import etmez (D12). Akış (D10):

1. **Tek birim onay (K5 a):** ``PolicyApplyRequest`` tek mutasyon ya da tek ``group_id`` grubu;
   kimliklerin rapordaki o grubun üyeleriyle **birebir** eşleşmesi burada denetlenir (422).
2. **İyimser kilit:** diskteki dosyanın sha256'sı ve ``policy_revision``'ı istekle eşleşmeli;
   her mutasyonun ``old_value``'su güncel değerle eşleşmeli → aksi ``PolicyConflictError`` (409).
3. **Bellekte uygula + doğrula:** saf ``policy_patch`` (izin listesi) → ``RoutingPolicy`` →
   ``validate_cross`` → yazılacak metin PyYAML ``safe_load`` ile yeniden okunup aynı değeri
   verdiği doğrulanır. Hata → ``PolicyValidationError`` (422), diske dokunulmaz.
4. **Yedek:** mevcut dosya ``<history>/routing_policy.<eski_revizyon>.<sha8>.yaml`` (dosya
   ``0600``, dizin ``0700``).
5. **Yazma:** yeni revizyon ``lab-v<n>``; geçici dosya → ``fsync`` → ``os.replace`` → dizin
   ``fsync``. Yorumlar/anahtar sırası ``ruamel.yaml`` gidiş-dönüşüyle korunur (K7 a).
6. **Kayıt:** runs.db ``policy_revisions`` (``RunStore.add_policy_revision``); kayıt başarısızsa
   eski dosya geri yazılır.
7. **Etkinleşme** D adımında: dönüş değeri (``ApplyResult.policy``) ve isteğe bağlı
   ``on_applied`` geri çağırması ``hub.set_policy``'ye bağlanır.
8. **Geri alma:** seçilen revizyonun içeriği (o revizyondan sonraki uygulamanın yedeği) aynı
   3–6 adımlarından **yeni** revizyon olarak yazılır (``source="rollback"``); yedek yok → 404.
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
            os.fchmod(fh.fileno(), mode)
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
            raise PolicyNotFoundError(f"{self._path}: politika dosyası yok") from exc
        doc = self._parse(raw, str(self._path))
        rev = doc.get("policy_revision")
        return _Current(raw=raw, sha256=_sha256(raw), revision=str(rev or ""), doc=doc)

    @staticmethod
    def _parse(raw: bytes, where: str) -> Doc:
        try:
            doc: object = _yaml().load(raw.decode("utf-8"))  # pyright: ignore[reportUnknownMemberType]
        except Exception as exc:  # ruamel ayrıştırma hataları ortak taban sınıfı taşımaz
            raise PolicyValidationError(f"{where}: geçersiz YAML: {exc}") from exc
        if not isinstance(doc, CommentedMap):
            raise PolicyValidationError(f"{where}: kök öğe bir eşleme (mapping) olmalı")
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
            raise PolicyNotFoundError(f"rapor bulunamadı: {req.report_id}")
        if report.report_id != req.report_id:
            raise PolicyValidationError("rapor kimliği istekle eşleşmiyor")
        mutations = self._select(report, req)
        with self._lock:
            cur = self._read()
            self._check_base(cur, req.base_revision, req.base_sha256)
            diff = self._patch(cur.doc, mutations, scope="advisor")
            summary = "; ".join(
                f"{m.rule_id} {m.yaml_path}: {m.old_value} → {m.new_value}" for m in mutations
            )
            return self._commit(
                cur, source="advisor", report_id=report.report_id, diff=diff, summary=summary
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
                    f"{m.mutation_id} '{m.group_id}' grubunun parçası; grup bütün olarak "
                    "uygulanır (group_id verin)"
                )
            return [m]
        members = [m for m in report.mutations if m.group_id == req.group_id]
        if not members:
            raise PolicyValidationError(f"raporda '{req.group_id}' grubu yok")
        want = {m.mutation_id for m in members}
        got = set(req.mutation_ids)
        if got != want:
            missing, extra = sorted(want - got), sorted(got - want)
            raise PolicyValidationError(
                f"'{req.group_id}' grubu birebir uygulanmalı (eksik: {missing}, fazla: {extra})"
            )
        return members

    def rollback(
        self,
        revision: str,
        *,
        base_revision: str | None = None,
        base_sha256: str | None = None,
    ) -> ApplyResult:
        """``revision``'ın içeriğini yeni revizyon olarak geri yazar (D10.8; geçmiş silinmez)."""
        with self._lock:
            cur = self._read()
            if base_revision is not None or base_sha256 is not None:
                self._check_base(cur, base_revision, base_sha256)
            if revision == cur.revision:
                raise PolicyValidationError(f"'{revision}' zaten güncel revizyon")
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
                summary=f"{revision} revizyonuna geri dönüş",
                new_doc=restored,
                reference=backup_raw,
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
        raise PolicyNotFoundError(f"'{revision}' revizyonunun yedeği bulunamadı")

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
                raise PolicyValidationError("değişiklik yok (gölge ayarları zaten istenen değerde)")
            diff = self._patch(cur.doc, changes, scope="manual_toggle")
            summary = ", ".join(f"{d.yaml_path}={d.new_value}" for d in diff)
            return self._commit(
                cur, source="manual_toggle", report_id=None, diff=diff, summary=summary
            )

    # --- iç adımlar --------------------------------------------------------------------------

    @staticmethod
    def _check_base(cur: _Current, base_revision: str | None, base_sha256: str | None) -> None:
        if base_sha256 != cur.sha256 or base_revision != cur.revision:
            raise PolicyConflictError(
                "politika dosyası değişmiş (elle düzenleme ya da başka bir uygulama); "
                f"güncel revizyon {cur.revision}, sha256 {cur.sha256[:8]}"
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
            raise PolicyValidationError(f"üretilen YAML okunamadı: {exc}") from exc
        if reread != policy_patch.to_plain(doc):
            raise PolicyValidationError("üretilen YAML PyYAML ile farklı okunuyor; yazılmadı")
        return policy

    def _write_backup(self, cur: _Current) -> Path:
        self._history.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
        os.chmod(self._history, _DIR_MODE)
        rev = _FILENAME_UNSAFE.sub("_", cur.revision)[:80] or "unknown"
        path = self._history / f"{self._path.stem}.{rev}.{cur.sha256[:8]}{self._path.suffix}"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, _FILE_MODE)
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), _FILE_MODE)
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
    ) -> ApplyResult:
        doc = new_doc if new_doc is not None else cur.doc
        ref_text = (reference if reference is not None else cur.raw).decode("utf-8")
        new_rev = self._next_revision(cur)
        old_rev_node = doc.get("policy_revision")
        doc["policy_revision"] = _quote_like(old_rev_node, new_rev)
        buf = io.StringIO()
        _yaml().dump(doc, buf)  # pyright: ignore[reportUnknownMemberType]
        text = restore_unchanged_lines(ref_text, buf.getvalue())
        policy = self._validate(doc, text)
        data = text.encode("utf-8")
        backup = self._write_backup(cur)
        mode = self._path.stat().st_mode & 0o777
        atomic_write(self._path, data, mode=mode)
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
            atomic_write(self._path, cur.raw, mode=mode)
            raise
        if self._on_applied is not None:
            try:
                self._on_applied(policy, rev)
            except Exception:  # dosya yazıldı; geri çağırma hatası yazımı geri almaz
                log.exception("politika geri çağırması başarısız (revizyon %s)", new_rev)
        return ApplyResult(revision=rev, policy=policy, sha256=rev.file_sha256, text=text)
