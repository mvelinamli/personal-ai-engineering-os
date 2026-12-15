from pathlib import Path

import pytest

from aios_daemon.config.loader import load_app_config, load_routing_policy, validate_cross
from aios_daemon.system.bootstrap import TEMPLATE_FILES, read_template

CONFIG_TEMPLATES = Path(__file__).resolve().parents[2] / "config_templates"
PAIRS = {"config.yaml": "app.yaml", "routing_policy.yaml": "routing.yaml"}


def test_template_file_names_match_pairs() -> None:
    assert {t for t, _ in TEMPLATE_FILES} == set(PAIRS)


@pytest.mark.parametrize(("packaged", "reference"), PAIRS.items())
def test_packaged_templates_equal_config_templates(packaged: str, reference: str) -> None:
    assert read_template(packaged) == (CONFIG_TEMPLATES / reference).read_bytes()


def test_templates_are_valid_and_cross_consistent(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_bytes(read_template("config.yaml"))
    (tmp_path / "routing_policy.yaml").write_bytes(read_template("routing_policy.yaml"))
    app = load_app_config(tmp_path / "config.yaml")
    routing = load_routing_policy(tmp_path / "routing_policy.yaml")
    assert validate_cross(app, routing) == []


def test_template_host_port_pinned() -> None:
    app = load_app_config(CONFIG_TEMPLATES / "app.yaml")
    assert (app.daemon.host, app.daemon.port) == ("127.0.0.1", 7337)
    packaged = load_app_config(CONFIG_TEMPLATES / "app.yaml").daemon
    assert packaged.host == "127.0.0.1" and packaged.port == 7337
