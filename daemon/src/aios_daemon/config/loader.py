"""YAML yapılandırma yükleyicileri: yaml.safe_load + Pydantic doğrulama + çapraz denetim."""

from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import BaseModel, ValidationError

from aios_daemon.config.overlay import load_overlay, overlay_path_for
from aios_daemon.contracts.config import (
    AppConfig,
    DriverName,
    ModelRef,
    ProjectConfig,
    RoutingPolicy,
)


class ConfigError(Exception):
    """Okunabilir yapılandırma hatası; ``errors`` her satırda dosya+alan içerir."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("\n".join(errors))


def _load[M: BaseModel](path: Path | str, model: type[M]) -> M:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError([f"{p}: file unreadable: {exc.strerror or exc}"]) from exc
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError([f"{p}: invalid YAML: {exc}"]) from exc
    if not isinstance(data, dict):
        raise ConfigError([f"{p}: root element must be a mapping"])
    try:
        return model.model_validate(cast("dict[str, Any]", data))
    except ValidationError as exc:
        raise ConfigError(
            [
                f"{p}: {'.'.join(str(x) for x in e['loc']) or '<root>'}: {e['msg']}"
                for e in exc.errors()
            ]
        ) from exc


def load_app_config(path: Path | str, *, with_overlay: bool = True) -> AppConfig:
    """``config.yaml`` + (varsa) ``providers.local.yaml`` katmanı (ADR-011 D1).

    Ad çakışmasında ``config.yaml`` kazanır; katmanın geçersiz girdileri atlanır (``load_overlay``).
    """
    app = _load(path, AppConfig)
    if with_overlay:
        overlay = load_overlay(overlay_path_for(path))
        for name, cfg in overlay.providers.items():
            app.providers.setdefault(name, cfg)
    return app


def load_routing_policy(path: Path | str) -> RoutingPolicy:
    return _load(path, RoutingPolicy)


def load_project_config(path: Path | str) -> ProjectConfig:
    return _load(path, ProjectConfig)


# Registry'yi import etmemek için sürücü → dosya düzenleyebilir mi (codex/local düzenleyemez;
# google_gemini_cli yalnız okuma kiplerinde çalışır, ADR-006 D1/K1).
_DRIVER_CAN_EDIT: dict[DriverName, bool] = {
    "claude_code_cli": True,
    "openai_codex_cli": False,
    "openai_compatible_http": False,
    "google_gemini_cli": False,
    "google_antigravity_cli": False,
    "mock": True,
}


def _check_ref(app: AppConfig, ref: ModelRef, where: str) -> str | None:
    provider = app.providers.get(ref.provider)
    if provider is None:
        return f"{where}: unknown provider '{ref.provider}'"
    if ref.model not in provider.models:
        return f"{where}: '{ref.provider}' provider has no alias '{ref.model}'"
    return None


def validate_cross(
    app: AppConfig, routing: RoutingPolicy, *, raise_on_error: bool = False
) -> list[str]:
    """Profillerdeki her ModelRef AppConfig'te çözülüyor mu; by_category profilleri var mı."""
    errors: list[str] = []
    for pname, profile in routing.profiles.items():
        refs: list[tuple[str, ModelRef]] = []
        if profile.primary is not None:
            refs.append((f"profiles.{pname}.primary", profile.primary))
        refs += [(f"profiles.{pname}.fallback[{i}]", r) for i, r in enumerate(profile.fallback)]
        refs += [(f"profiles.{pname}.candidates[{i}]", r) for i, r in enumerate(profile.candidates)]
        if not refs:
            errors.append(f"profiles.{pname}: empty profile (no primary/candidates)")
        for where, ref in refs:
            err = _check_ref(app, ref, where)
            if err:
                errors.append(err)
    seen: set[tuple[str, str]] = set()
    for i, ref in enumerate(routing.lab_experiments.candidates):
        where = f"lab_experiments.candidates[{i}]"
        err = _check_ref(app, ref, where)
        if err:
            errors.append(err)
            continue
        # Gölge deney yalnız işçiyi karşılaştırır (ADR-007 D1): aday dosya düzenleyebilmeli.
        if not _DRIVER_CAN_EDIT.get(app.providers[ref.provider].driver):
            errors.append(
                f"{where}: '{ref.provider}' provider cannot edit files; "
                "cannot be a shadow worker candidate (ADR-007 D1)"
            )
        if (ref.provider, ref.model) in seen:
            errors.append(f"{where}: yinelenen aday '{ref.provider}/{ref.model}'")
        seen.add((ref.provider, ref.model))
    for category, profile_name in routing.routing_rules.by_category.items():
        if profile_name not in routing.profiles:
            errors.append(
                f"routing_rules.by_category.{category}: bilinmeyen profil '{profile_name}'"
            )
    for category, profile_name in routing.routing_rules.by_category.items():
        profile = routing.profiles.get(profile_name)
        if profile is None:
            continue
        can_edit = any(
            (p := app.providers.get(r.provider)) is not None and _DRIVER_CAN_EDIT.get(p.driver)
            for r in profile.chain()
        )
        if not can_edit:
            errors.append(
                f"routing_rules.by_category.{category}: profile '{profile_name}' chain "
                "has no provider that can edit files (claude_code_cli)"
            )
    if errors and raise_on_error:
        raise ConfigError(errors)
    return errors
