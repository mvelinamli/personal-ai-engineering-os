"""examples/*.example.yaml: geçerli ve paket şablonlarıyla anlamsal olarak aynı (drift testi)."""

from pathlib import Path

import pytest
import yaml

from aios_daemon.config.loader import load_app_config, load_routing_policy, validate_cross

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "examples"
TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"
APP_EXAMPLE = EXAMPLES / "config.example.yaml"
MOCK_EXAMPLE = EXAMPLES / "config.mock.example.yaml"
ROUTING_EXAMPLE = EXAMPLES / "routing_policy.example.yaml"


def _load(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_examples_load_and_cross_validate() -> None:
    app = load_app_config(APP_EXAMPLE)
    routing = load_routing_policy(ROUTING_EXAMPLE)
    assert validate_cross(app, routing) == []


@pytest.mark.parametrize(
    ("example", "template"),
    [
        (APP_EXAMPLE, TEMPLATES / "app.yaml"),
        (ROUTING_EXAMPLE, TEMPLATES / "routing.yaml"),
    ],
)
def test_example_matches_package_template(example: Path, template: Path) -> None:
    # Yorumlar yaml yüklemesinde düşer; yalnız anahtar/değer yapısı karşılaştırılır.
    assert _load(example) == _load(template)


def test_mock_example_loads_and_cross_validates_with_routing_example() -> None:
    app = load_app_config(MOCK_EXAMPLE)
    assert {p.driver for p in app.providers.values()} == {"mock"}
    assert validate_cross(app, load_routing_policy(ROUTING_EXAMPLE)) == []
