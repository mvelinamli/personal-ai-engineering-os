import asyncio
import hashlib
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import ProviderConfig, SessionLimits
from aios_daemon.contracts.drivers import InvokeRequest, InvokeResult
from aios_daemon.contracts.session import Session, secret_read_deny_rules
from aios_daemon.drivers.base import ProviderAdapter
from aios_daemon.drivers.mock import MockAdapter, mock_result
from aios_daemon.drivers.pool import ProviderPool
from aios_daemon.session.ask_runner import AskInputError, run_ask
from aios_daemon.session.ports import ProjectRef

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
NOW = "2026-12-15T00:00:00+00:00"
SECRET = "SUPER_SECRET_TOKEN_VALUE"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *IDENT, *args],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "config").mkdir()
    (r / "src" / "engine.py").write_text(
        "class Engine:\n    def start(self) -> int:\n        return 1\n", encoding="utf-8"
    )
    (r / "src" / "util.py").write_text("def helper_fn() -> int:\n    return 2\n", encoding="utf-8")
    (r / "src" / "secrets.py").write_text(f"TOKEN = '{SECRET}'\n", encoding="utf-8")
    (r / "config" / "prod.yaml").write_text(f"key: {SECRET}_PROD\n", encoding="utf-8")
    (r / ".env").write_text(f"API={SECRET}_ENV\n", encoding="utf-8")
    (r / "deploy.pem").write_text(f"{SECRET}_PEM\n", encoding="utf-8")
    (r / "ignored.py").write_text(f"IGN = '{SECRET}_IGN'\n", encoding="utf-8")
    (r / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    (r / "README.md").write_text("# demo\n", encoding="utf-8")
    (r / ".aios").mkdir()
    (r / ".aios" / "context.md").write_text("Proje bağlamı notu\n", encoding="utf-8")
    _git(r, "init", "-q", "-b", "main")
    _git(r, "add", "-A", "-f")  # ignored.py de izlenir: yine de süzülmeli
    _git(r, "commit", "-q", "-m", "init")
    return r


def _project(repo: Path) -> ProjectRef:
    return ProjectRef(
        project_id="demo",
        path=str(repo),
        protected_paths=("config/prod.yaml",),
        context_file=".aios/context.md",
    )


def _session(**kw: Any) -> Session:
    base: dict[str, Any] = {
        "session_id": "0123456789ab",
        "mode": "ask",
        "project_id": "demo",
        "active_provider": "mock",
        "active_model": "m",
        "created_at": NOW,
        "updated_at": NOW,
    }
    base.update(kw)
    return Session.model_validate(base)


def _pool(adapter: ProviderAdapter) -> ProviderPool:
    cfg = ProviderConfig(driver="mock", models={"m": "concrete"})
    return ProviderPool({adapter.name: adapter}, {adapter.name: cfg})


def _tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if ".git" in p.relative_to(root).parts or not p.is_file():
            continue
        h.update(str(p.relative_to(root)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


async def _ask(repo: Path, tmp_path: Path, adapter: MockAdapter, question: str, **kw: Any) -> Any:
    limits = kw.pop("limits", SessionLimits())
    return await run_ask(
        _pool(adapter),
        session=kw.pop("session", _session()),
        project=_project(repo),
        question=question,
        limits=limits,
        neutral_dir=tmp_path / "neutral",
        context_cache_dir=tmp_path / "cache",
        **kw,
    )


async def _test_read_only_tools_and_deny_globs(repo: Path, tmp_path: Path) -> None:
    ad = MockAdapter("mock", "local", script=[{"ok": 1}])
    before_wt = _git(repo, "worktree", "list")
    before_hash = _tree_hash(repo)
    res = await _ask(repo, tmp_path, ad, "Engine nasıl başlar? src/engine.py")
    req: InvokeRequest = ad.calls[0]
    assert req.mode == "read_only"
    assert req.workdir == repo
    assert req.deny_read_globs == secret_read_deny_rules()
    assert req.stream_text is True
    assert res.error_kind == "none" and res.tools_enabled
    assert "src/engine.py" in res.context_files
    assert "src/engine.py" in res.referenced_files
    # worktree açılmadı, dosya değişmedi
    assert _git(repo, "worktree", "list") == before_wt
    assert not (tmp_path / "neutral").exists()
    assert _tree_hash(repo) == before_hash


async def _test_secrets_excluded_from_slice_and_prompt(repo: Path, tmp_path: Path) -> None:
    ad = MockAdapter("mock", "local", script=[{"ok": 1}])
    q = "secrets.py, .env, deploy.pem, config/prod.yaml ve ignored.py içinde ne var?"
    res = await _ask(repo, tmp_path, ad, q, prior_referenced=[".env", "ignored.py"])
    prompt = ad.calls[0].prompt
    assert SECRET not in prompt
    for banned in (".env", "deploy.pem", "secrets.py", "config/prod.yaml", "ignored.py"):
        assert banned not in res.referenced_files
        assert banned not in res.context_files
    # dilim bağlamında (soru başlığından önce) gizli dosya adı bile yok
    ctx = prompt.split("## Soru")[0]
    for banned in ("deploy.pem", "secrets.py", "prod.yaml", "ignored.py", "API="):
        assert banned not in ctx
    assert "src/engine.py" in ctx


async def _test_ask_tools_false_is_text_only_neutral(repo: Path, tmp_path: Path) -> None:
    ad = MockAdapter("mock", "local", script=[{"ok": 1}])
    res = await _ask(repo, tmp_path, ad, "util?", session=_session(ask_tools=False))
    req = ad.calls[0]
    assert req.mode == "text_only"
    assert req.workdir == tmp_path / "neutral" and req.workdir.is_dir()
    assert req.deny_read_globs == ()
    assert not res.tools_enabled
    assert "helper_fn" in req.prompt  # AST bağlamı yine verilir


async def _test_slice_budget_not_exceeded(repo: Path, tmp_path: Path) -> None:
    for i in range(30):
        (repo / "src" / f"mod{i}.py").write_text(
            f"def f{i}():\n    return {i}\n" * 20, encoding="utf-8"
        )
    ad = MockAdapter("mock", "local", script=[{"ok": 1}])
    limits = SessionLimits(ask_context_chars=1_000)
    res = await _ask(repo, tmp_path, ad, "mod3.py", limits=limits)
    assert res.slice_chars <= 1_000
    ctx = ad.calls[0].prompt.split("## Soru")[0].removeprefix("## Depo bağlamı\n")
    body = "\n".join(ln for ln in ctx.strip().splitlines() if not ln.startswith("<<<AIOS-"))
    assert len(body.strip()) <= 1_000


async def _test_context_md_fallback_when_no_match(repo: Path, tmp_path: Path) -> None:
    ad = MockAdapter("mock", "local", script=[{"ok": 1}])
    res = await _ask(repo, tmp_path, ad, "Bu proje ne yapıyor?")
    assert res.context_files == [".aios/context.md"]
    assert "Proje bağlamı notu" in ad.calls[0].prompt


class _RefusingAdapter(MockAdapter):
    def workspace_refusal(self, workdir: Path) -> str | None:
        return "workspace .gemini/.env içeriyor"


async def _test_workspace_refusal_not_silent(repo: Path, tmp_path: Path) -> None:
    ad = _RefusingAdapter("mock", "google", script=[{"ok": 1}])
    res = await _ask(repo, tmp_path, ad, "Engine?")
    assert res.error_kind == "workspace_refusal"
    assert not res.result.ok
    assert ad.calls == []  # sağlayıcı çağrılmadı, başka sağlayıcıya sessiz düşüş yok


async def _test_quota_error_passes_through(repo: Path, tmp_path: Path) -> None:
    bad: InvokeResult = mock_result("mock", None, error_kind="quota_limit")
    ad = MockAdapter("mock", "local", script=[bad])
    res = await _ask(repo, tmp_path, ad, "Engine?")
    assert res.error_kind == "quota_limit"


async def _test_input_validation(repo: Path, tmp_path: Path) -> None:
    ad = MockAdapter("mock", "local")
    with pytest.raises(AskInputError):
        await _ask(repo, tmp_path, ad, "x", session=_session(project_id="baska"))
    missing = ProjectRef("demo", str(tmp_path / "yok"), (), ".aios/context.md")
    with pytest.raises(AskInputError):
        await run_ask(
            _pool(ad),
            session=_session(),
            project=missing,
            question="x",
            limits=SessionLimits(),
            neutral_dir=tmp_path / "n",
        )
    assert ad.calls == []


async def _test_non_git_dir_falls_back_to_discovery(tmp_path: Path) -> None:
    d = tmp_path / "plain"
    d.mkdir()
    (d / "a.py").write_text("def only_fn():\n    return 1\n", encoding="utf-8")
    (d / ".env").write_text(SECRET, encoding="utf-8")
    ad = MockAdapter("mock", "local", script=[{"ok": 1}])
    await run_ask(
        _pool(ad),
        session=_session(),
        project=ProjectRef("demo", str(d), (), ".aios/context.md"),
        question="only_fn?",
        limits=SessionLimits(),
        neutral_dir=tmp_path / "n",
    )
    assert "only_fn" in ad.calls[0].prompt and SECRET not in ad.calls[0].prompt


def test_read_only_tools_and_deny_globs(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_read_only_tools_and_deny_globs(repo, tmp_path))


def test_secrets_excluded_from_slice_and_prompt(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_secrets_excluded_from_slice_and_prompt(repo, tmp_path))


def test_ask_tools_false_is_text_only_neutral(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_ask_tools_false_is_text_only_neutral(repo, tmp_path))


def test_slice_budget_not_exceeded(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_slice_budget_not_exceeded(repo, tmp_path))


def test_context_md_fallback_when_no_match(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_context_md_fallback_when_no_match(repo, tmp_path))


def test_workspace_refusal_not_silent(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_workspace_refusal_not_silent(repo, tmp_path))


def test_quota_error_passes_through(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_quota_error_passes_through(repo, tmp_path))


def test_input_validation(repo: Path, tmp_path: Path) -> None:
    asyncio.run(_test_input_validation(repo, tmp_path))


def test_non_git_dir_falls_back_to_discovery(tmp_path: Path) -> None:
    asyncio.run(_test_non_git_dir_falls_back_to_discovery(tmp_path))
