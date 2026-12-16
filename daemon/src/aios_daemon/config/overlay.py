"""Daemon'un yönettiği sağlayıcı katmanı: ``providers.local.yaml`` (ADR-011 D1).

Kullanıcının elle yorumlayıp düzenlediği ``config.yaml`` ASLA yeniden yazılmaz. Arayüzden eklenen
sağlayıcılar ``config.yaml`` ile aynı dizindeki ``providers.local.yaml``'a yazılır ve
``config.loader.load_app_config`` tarafından birleştirilir; ad çakışmasında ``config.yaml`` kazanır.
Yazım atomiktir (``osutil.fsperm.write_private_atomic``, 0600) ve her girdi ``ProviderConfig`` ile
doğrulandıktan sonra yazılır. Bozuk bir girdi daemon açılışını düşürmez: atlanır ve ``errors``
listesinde görünür (``GET /api/system/providers``).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import ValidationError

from aios_daemon.contracts.config import ProviderConfig
from aios_daemon.osutil.fsperm import write_private_atomic

OVERLAY_NAME = "providers.local.yaml"
OVERLAY_VERSION = 1
_HEADER = (
    "# Managed by aios (Settings > Connections). Safe to delete.\n"
    "# Entries in config.yaml win on name conflicts. Comments added here are not preserved.\n"
    "# Restart the daemon after changes.\n"
)


def overlay_path_for(config_path: Path | str) -> Path:
    return Path(config_path).expanduser().with_name(OVERLAY_NAME)


@dataclass
class OverlayLoad:
    providers: dict[str, ProviderConfig] = field(default_factory=dict[str, ProviderConfig])
    errors: list[str] = field(default_factory=list[str])


def load_overlay(path: Path) -> OverlayLoad:
    """Katmanı okur. Dosya yoksa boş; geçersiz girdi atlanır (``errors``'a yazılır)."""
    out = OverlayLoad()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return out
    except (OSError, UnicodeError, ValueError) as exc:
        reason = (exc.strerror if isinstance(exc, OSError) else None) or type(exc).__name__
        out.errors.append(f"{path.name}: unreadable: {reason}")
        return out
    try:
        data: Any = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError, ValueError):
        out.errors.append(f"{path.name}: invalid YAML")
        return out
    if data is None:
        return out
    if not isinstance(data, dict):
        out.errors.append(f"{path.name}: root element must be a mapping")
        return out
    raw: Any = cast("dict[str, Any]", data).get("providers") or {}
    if not isinstance(raw, dict):
        out.errors.append(f"{path.name}: providers must be a mapping")
        return out
    for name, entry in cast("dict[Any, Any]", raw).items():
        try:
            out.providers[str(name)] = ProviderConfig.model_validate(entry)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(x) for x in first["loc"]) or "<root>"
            out.errors.append(f"{path.name}: providers.{name}.{where}: {first['msg']}")
    return out


def write_overlay(path: Path, providers: dict[str, ProviderConfig]) -> None:
    """Katmanı atomik yazar. ``providers`` zaten doğrulanmış ``ProviderConfig``'lerdir."""
    body: dict[str, Any] = {
        "version": OVERLAY_VERSION,
        "providers": {
            name: cfg.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
            | {"driver": cfg.driver, "models": dict(cfg.models)}
            for name, cfg in sorted(providers.items())
        },
    }
    dumped: str = yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
        body, sort_keys=False, allow_unicode=True
    )
    text = _HEADER + dumped
    write_private_atomic(path, text.encode("utf-8"))
