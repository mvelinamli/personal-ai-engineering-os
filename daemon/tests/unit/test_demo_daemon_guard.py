"""`scripts/demo_daemon.py`: sahte havuz kurulamazsa gerçek havuza sessizce düşülmez."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from aios_daemon.api import __main__ as api_main
from aios_daemon.api import app as api_app
from aios_daemon.api.app import PoolWiring
from aios_daemon.contracts.config import AppConfig

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo_daemon.py"


@pytest.fixture
def demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("demo_daemon_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fail_main(argv: list[str] | None = None) -> int:
    raise AssertionError(f"daemon açılmamalıydı: {argv}")


def test_missing_default_pool_exits_with_error(
    demo: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delattr(api_app, "_default_pool")
    monkeypatch.setattr(api_main, "main", _fail_main)
    rc = demo.main(["--aios-home", str(tmp_path / "home"), "--port", "7399"])
    assert rc == 2
    assert "_default_pool" in capsys.readouterr().err


def test_non_callable_default_pool_exits_with_error(
    demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_app, "_default_pool", None)
    monkeypatch.setattr(api_main, "main", _fail_main)
    assert demo.main(["--aios-home", str(tmp_path / "home"), "--port", "7399"]) == 2


def test_install_replaces_hook_and_rejects_real_drivers(
    demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = api_app._default_pool  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(api_app, "_default_pool", original)  # teardown'da geri yüklenir
    demo.install_mock_pool(demo.make_pool_factory("auto", 0.0))
    hook = api_app._default_pool  # pyright: ignore[reportPrivateUsage]
    assert hook is not original

    mock_cfg = AppConfig.model_validate(
        {
            "version": 1,
            "providers": {n: {"driver": "mock", "models": {"m": "mock"}} for n in demo._FAMILIES},
        }
    )
    pool = hook(mock_cfg, {}, PoolWiring())
    assert pool.family_of("claude") == "anthropic"

    real_cfg = AppConfig.model_validate(
        {"version": 1, "providers": {"claude": {"driver": "claude_code_cli", "models": {"m": "x"}}}}
    )
    with pytest.raises(demo.MockPoolError, match="claude"):
        hook(real_cfg, {}, PoolWiring())
