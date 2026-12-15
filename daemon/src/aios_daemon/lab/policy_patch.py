"""Politika yaması (ADR-007 D9 izin listesi, D10.3): mutasyonları bellekteki YAML belgesine uygular
ve sonucu ``RoutingPolicy`` + (enjekte edilen) çapraz denetimle doğrular.

Saf modül (ADR-007 D12): I/O, saat, rastgelelik, asyncio yok; yalnız ``contracts/`` + izinli
stdlib. ``config/loader.validate_cross`` buradan import edilemez; çağıran (``lab/policy_manager``)
``cross_check`` olarak enjekte eder.

**Değer biçimi:** ``PolicyMutation.old_value``/``new_value`` YAML metnidir; danışman bunları
YAML'ın JSON alt kümesiyle (akış biçimi: ``"coder_standard"``, ``40``, ``["docs", "chore"]``,
``{"provider": "claude_cli", "model": "opus"}``) yazar, bu modül de yalnız bu biçimi okur
(``json``; saf modülde YAML ayrıştırıcısı yok). ``old_value is None`` → yol henüz yok (yeni profil).

**İzin listesi** (``scope="advisor"``, D9): ``routing_rules.by_category.<kategori>``,
``profiles.<var olan ad>.{primary,fallback}``, yeni ``profiles.lab_*`` (tüm profil) ve
``verification.{skip_max_changed_lines, light_max_changed_lines, skip_categories,
light_categories, max_findings, diff_char_budget}``. Asla: ``verification.max_attempts``
(ADR-001 sert tavan), ``require_cross_family``, ``block_on_severities``, ``lab_experiments.*``.
``scope="manual_toggle"`` (D10.9, kullanıcının kendi anahtarı) yalnız
``lab_experiments.{shadow_enabled, shadow_sample_rate, shadow_max_per_day}`` yazabilir.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, cast, get_args

from aios_daemon.contracts.blackboard import TaskCategory
from aios_daemon.contracts.config import RoutingPolicy
from aios_daemon.contracts.lab import PolicyDiffEntry

PatchScope = Literal["advisor", "manual_toggle"]
PatchErrorCode = Literal[
    "forbidden_path",  # izin listesi dışı (D9) → 422
    "bad_path",  # yol biçimi/varlığı geçersiz → 422
    "stale_value",  # old_value güncel değerle eşleşmiyor (D10.2) → 409
    "invalid_value",  # değer metni ayrıştırılamadı → 422
    "invalid_policy",  # RoutingPolicy / validate_cross reddetti (D10.3) → 422
]

ADVISOR_VERIFICATION_KEYS: frozenset[str] = frozenset(
    {
        "skip_max_changed_lines",
        "light_max_changed_lines",
        "skip_categories",
        "light_categories",
        "max_findings",
        "diff_char_budget",
    }
)
ADVISOR_PROFILE_KEYS: frozenset[str] = frozenset({"primary", "fallback"})
MANUAL_TOGGLE_KEYS: frozenset[str] = frozenset(
    {"shadow_enabled", "shadow_sample_rate", "shadow_max_per_day"}
)
# Danışmanın asla dokunamadığı yollar (hata iletisini açık tutmak için ayrıca adlandırılır).
NEVER_MUTATED: tuple[str, ...] = (
    "verification.max_attempts",
    "verification.require_cross_family",
    "verification.block_on_severities",
    "lab_experiments",
    # ADR-008 D5/D13: oturum limitleri ve oturum profilleri insan onayıyla (REST) değişir.
    "sessions",
    "profiles.ask_default",
    "profiles.design_default",
    "profiles.design_critic",
    "profiles.ledger_compressor",
)
LAB_PROFILE_PREFIX = "lab_"
LAB_PROFILE_RE = re.compile(r"lab_[a-z0-9_]{1,60}")
_SEGMENT_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")
TASK_CATEGORIES: frozenset[str] = frozenset(get_args(TaskCategory))


class PolicyPatchError(ValueError):
    """Yama reddedildi; ``code`` REST eşlemesini belirler (stale_value → 409, diğerleri → 422)."""

    def __init__(self, code: PatchErrorCode, message: str, *, errors: Sequence[str] = ()) -> None:
        self.code: PatchErrorCode = code
        self.errors: list[str] = list(errors) or [message]
        super().__init__(message)


class ChangeLike(Protocol):
    """``PolicyMutation`` ve ``PolicyChange`` ortak yüzü (yalnız okunur)."""

    @property
    def yaml_path(self) -> str: ...
    @property
    def old_value(self) -> str | None: ...
    @property
    def new_value(self) -> str: ...


@dataclass(frozen=True)
class PolicyChange:
    """Danışman dışı tek değişiklik (ör. gölge anahtarı, D10.9); değerler JSON/YAML akış metni."""

    yaml_path: str
    old_value: str | None
    new_value: str


# Çağıranın (policy_manager) yeni değeri belge düğümüne çevirmesi için kanca: (eski düğüm ya da
# None, yeni düz değer) → saklanacak nesne. Ör. ruamel akış biçimini korumak için.
Convert = Callable[[object | None, object], object]


# --- değer ve yol yardımcıları ------------------------------------------------------------------


def dump_value(value: object) -> str:
    """Düz değeri YAML-uyumlu JSON akış metnine çevirir (deterministik, anahtar sırası korunur)."""
    return json.dumps(to_plain(value), ensure_ascii=False)


def parse_value(text: str) -> object:
    try:
        return cast(object, json.loads(text))
    except ValueError as exc:
        raise PolicyPatchError(
            "invalid_value", f"value is not YAML flow (JSON) text: {text!r}"
        ) from exc


def to_plain(value: object) -> object:
    """Belge düğümünü (ör. ruamel ``CommentedMap``/``ScalarFloat``) düz Python değerine çevirir."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        # ruamel, çapalı bool'u ``ScalarBoolean`` (int alt sınıfı) yükler; import etmeden adıyla.
        if type(value).__name__ == "ScalarBoolean":
            return bool(value)
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, Mapping):
        items = cast("Mapping[object, object]", value).items()
        return {str(k): to_plain(v) for k, v in items}
    if isinstance(value, list | tuple):
        return [to_plain(v) for v in cast("Sequence[object]", value)]
    raise PolicyPatchError("invalid_value", f"unsupported value type: {type(value).__name__}")


def parse_path(yaml_path: str) -> tuple[str, ...]:
    parts = tuple(yaml_path.split("."))
    if not parts or any(not _SEGMENT_RE.fullmatch(p) for p in parts):
        raise PolicyPatchError("bad_path", f"invalid path: {yaml_path!r}")
    return parts


def _child(node: object, key: str) -> tuple[bool, object | None]:
    if not isinstance(node, Mapping):
        return False, None
    m = cast("Mapping[str, object]", node)
    return (True, m[key]) if key in m else (False, None)


def _lookup(doc: Mapping[str, object], parts: Sequence[str]) -> tuple[bool, object | None]:
    node: object | None = doc
    for part in parts:
        found, node = _child(node, part)
        if not found:
            return False, None
    return True, node


def get_value(doc: Mapping[str, object], yaml_path: str) -> tuple[bool, object | None]:
    """(yol var mı, düz değer)."""
    found, node = _lookup(doc, parse_path(yaml_path))
    return found, (to_plain(node) if found else None)


def check_allowed(
    doc: Mapping[str, object], yaml_path: str, *, scope: PatchScope = "advisor"
) -> tuple[str, ...]:
    """Yolu izin listesine göre denetler; geçerse parçalarını döndürür (D9)."""
    parts = parse_path(yaml_path)
    if scope == "manual_toggle":
        if len(parts) == 2 and parts[0] == "lab_experiments" and parts[1] in MANUAL_TOGGLE_KEYS:
            return parts
        raise PolicyPatchError(
            "forbidden_path",
            f"{yaml_path}: shadow key can only write lab_experiments."
            f"{{{', '.join(sorted(MANUAL_TOGGLE_KEYS))}}}",
        )
    for never in NEVER_MUTATED:
        if yaml_path == never or yaml_path.startswith(never + "."):
            raise PolicyPatchError(
                "forbidden_path",
                f"{yaml_path}: the advisor can never change this field (ADR-007 D9)",
            )
    head = parts[0]
    if head == "routing_rules":
        if len(parts) == 3 and parts[1] == "by_category" and parts[2] in TASK_CATEGORIES:
            return parts
    elif head == "verification":
        if len(parts) == 2 and parts[1] in ADVISOR_VERIFICATION_KEYS:
            return parts
    elif head == "profiles" and len(parts) >= 2:
        name = parts[1]
        profile_exists, _ = _lookup(doc, ("profiles", name))
        if len(parts) == 2:
            if not LAB_PROFILE_RE.fullmatch(name):
                raise PolicyPatchError(
                    "forbidden_path",
                    f"{yaml_path}: only a new 'lab_*' profile can be added, as a whole",
                )
            if profile_exists:
                raise PolicyPatchError("bad_path", f"{yaml_path}: profile already exists")
            return parts
        if len(parts) == 3 and parts[2] in ADVISOR_PROFILE_KEYS:
            if not profile_exists:
                raise PolicyPatchError("bad_path", f"{yaml_path}: profile '{name}' does not exist")
            return parts
    raise PolicyPatchError("forbidden_path", f"{yaml_path}: not in the allow list (ADR-007 D9)")


# --- uygulama ------------------------------------------------------------------------------------


def apply_in_place(
    doc: MutableMapping[str, object],
    changes: Sequence[ChangeLike],
    *,
    scope: PatchScope = "advisor",
    convert: Convert | None = None,
) -> list[PolicyDiffEntry]:
    """Değişiklikleri ``doc`` üzerinde yerinde uygular; önce hepsi denetlenir (izin listesi, aynı
    yol iki kez yok, ``old_value`` güncel değerle eşleşir), sonra yazılır. Hata → ``doc``'a
    dokunulmamıştır. Dönüş: uygulanan değişikliklerin diff kaydı (``policy_revisions.diff``).
    """
    planned: list[tuple[tuple[str, ...], object]] = []
    seen: set[str] = set()
    for ch in changes:
        if ch.yaml_path in seen:
            raise PolicyPatchError(
                "bad_path", f"{ch.yaml_path}: the same path appears twice in one patch"
            )
        seen.add(ch.yaml_path)
        parts = check_allowed(doc, ch.yaml_path, scope=scope)
        found, current = _lookup(doc, parts)
        if ch.old_value is None:
            if found:
                raise PolicyPatchError(
                    "stale_value", f"{ch.yaml_path}: path was expected not to exist but now does"
                )
        else:
            expected = parse_value(ch.old_value)
            if not found or to_plain(current) != expected:
                raise PolicyPatchError(
                    "stale_value",
                    f"{ch.yaml_path}: the current value differs from the one the "
                    "suggestion was based on "
                    "(file changed; re-run the analysis)",
                )
        parent_found, parent = _lookup(doc, parts[:-1])
        if not parent_found or not isinstance(parent, MutableMapping):
            raise PolicyPatchError("bad_path", f"{ch.yaml_path}: parent node is not a mapping")
        planned.append((parts, parse_value(ch.new_value)))
    diff: list[PolicyDiffEntry] = []
    for (parts, new), ch in zip(planned, changes, strict=True):
        _, parent = _lookup(doc, parts[:-1])
        target = cast("MutableMapping[str, object]", parent)
        old_node = target.get(parts[-1])
        target[parts[-1]] = convert(old_node, new) if convert is not None else new
        diff.append(
            PolicyDiffEntry(
                yaml_path=ch.yaml_path, old_value=ch.old_value, new_value=dump_value(new)
            )
        )
    return diff


def apply(
    doc: Mapping[str, object], changes: Sequence[ChangeLike], *, scope: PatchScope = "advisor"
) -> dict[str, object]:
    """Saf sürüm: ``doc``'un düz kopyasına uygular ve yeni belgeyi döndürür (girdi değişmez)."""
    copy = cast("dict[str, object]", to_plain(doc))
    apply_in_place(copy, changes, scope=scope)
    return copy


def validate(
    doc: Mapping[str, object],
    *,
    cross_check: Callable[[RoutingPolicy], list[str]] | None = None,
) -> RoutingPolicy:
    """``RoutingPolicy.model_validate`` + (verildiyse) çapraz denetim; hata → ``invalid_policy``."""
    plain = to_plain(doc)
    try:
        policy = RoutingPolicy.model_validate(plain)
    except ValueError as exc:  # pydantic.ValidationError, ValueError alt sınıfıdır
        raise PolicyPatchError(
            "invalid_policy", "policy does not match the schema", errors=str(exc).splitlines()
        ) from exc
    if cross_check is not None:
        errors = cross_check(policy)
        if errors:
            raise PolicyPatchError("invalid_policy", "policy failed the cross-check", errors=errors)
    return policy


def same_value(a: object, b: object) -> bool:
    """Tür-duyarlı derin eşitlik: ``1`` ile ``1.0`` ya da ``True`` ile ``1`` FARKLI sayılır (bir
    YAML değerinin türünün değişmesi gerçek değişikliktir). Hem ``diff_docs`` hem yöneticinin kapsam
    denetimi bu tek kuralı kullanır; aksi hâlde yalnız tür farkı olan bir geri alma, izinli
    yollarda görünmeyip kapsam denetiminde 422 alırdı."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        da = cast("dict[object, object]", a)
        db = cast("dict[object, object]", b)
        return da.keys() == db.keys() and all(same_value(da[k], db[k]) for k in da)
    if isinstance(a, list):
        la = cast("list[object]", a)
        lb = cast("list[object]", b)
        return len(la) == len(lb) and all(same_value(x, y) for x, y in zip(la, lb, strict=True))
    return a == b


def diff_docs(old: Mapping[str, object], new: Mapping[str, object]) -> list[PolicyDiffEntry]:
    """İki belgenin yaprak düzeyi farkı (listeler yaprak sayılır; karşılaştırma ``same_value`` ile
    tür-duyarlıdır); ``policy_revision`` dahildir.
    Sıra: eski belgenin anahtar sırası, ardından yalnız yenide olanlar (deterministik)."""
    out: list[PolicyDiffEntry] = []
    _diff_into(cast("Mapping[str, object]", to_plain(old)), to_plain(new), "", out)
    return out


def _diff_into(old: object, new: object, prefix: str, out: list[PolicyDiffEntry]) -> None:
    if isinstance(old, dict) and isinstance(new, dict):
        o = cast("dict[str, object]", old)
        n = cast("dict[str, object]", new)
        for key in [*o, *(k for k in n if k not in o)]:
            path = f"{prefix}.{key}" if prefix else key
            if key not in n:
                out.append(PolicyDiffEntry(yaml_path=path, old_value=dump_value(o[key])))
            elif key not in o:
                out.append(PolicyDiffEntry(yaml_path=path, new_value=dump_value(n[key])))
            else:
                _diff_into(o[key], n[key], path, out)
        return
    o_leaf, n_leaf = cast(object, old), new
    if not same_value(o_leaf, n_leaf):
        out.append(
            PolicyDiffEntry(
                yaml_path=prefix, old_value=dump_value(o_leaf), new_value=dump_value(n_leaf)
            )
        )
