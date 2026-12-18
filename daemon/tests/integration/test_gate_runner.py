import asyncio
import os
import sys
from collections.abc import Awaitable, Sequence
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.contracts.config import GateSpec, ProjectConfig
from aios_daemon.core import gate_runner
from aios_daemon.core.gate_runner import (
    BaselineCache,
    BaselineTreeError,
    GateBaseline,
    compute_baseline,
    run_autofix,
    run_gates,
)
from aios_daemon.osutil.winargv import quote_arg
from aios_daemon.workspace.worktree import (
    BASELINE_TASK_ID,
    WorktreeManager,
    baseline_tree_problem,
)


def _run[T](coro: Awaitable[T]) -> T:
    async def wrap() -> T:
        return await coro

    return asyncio.run(wrap())


def _cmd(code: str) -> str:
    return f"{sys.executable} -c {_q(code)}"


def _q(s: str) -> str:
    return quote_arg(s)


def _gate(name: str, code: str, **kw: object) -> GateSpec:
    return GateSpec.model_validate({"name": name, "command": _cmd(code), **kw})


RUFF_ERR = "print('src/a.py:1:1: F401 `os` imported but unused'); raise SystemExit(1)"


def test_fail_fast_order(tmp_path: Path) -> None:
    marker = tmp_path / "test_ran"
    gates = [
        _gate("test", f"open({str(marker)!r}, 'w').write('x')"),
        _gate("lint", RUFF_ERR),
    ]
    out = _run(run_gates(tmp_path, gates))
    assert not out.passed
    assert out.failed_gate == "lint"
    assert [r.name for r in out.results] == ["lint"]
    assert not marker.exists()
    assert out.digest is not None and out.digest.source == "gate"
    assert out.digest.focus_files == ["src/a.py"]
    assert not out.infra


def test_all_pass(tmp_path: Path) -> None:
    out = _run(run_gates(tmp_path, [_gate("lint", "pass"), _gate("test", "pass")]))
    assert out.passed and out.digest is None and len(out.results) == 2


def test_stdout_stderr_separate(tmp_path: Path) -> None:
    g = _gate("lint", "import sys; print('o'); print('e', file=sys.stderr)")
    out = _run(run_gates(tmp_path, [g]))
    assert out.results[0].stdout.strip() == "o"
    assert out.results[0].stderr.strip() == "e"


def test_baseline_subtracts_existing_errors(tmp_path: Path) -> None:
    gates = [_gate("lint", RUFF_ERR)]
    base = _run(compute_baseline(tmp_path, gates))
    assert base.keys_for("lint")
    out = _run(run_gates(tmp_path, gates, baseline=base))
    assert out.passed

    new_err = (
        "print('src/a.py:1:1: F401 `os` imported but unused');"
        "print('src/b.py:2:1: E501 line too long'); raise SystemExit(1)"
    )
    out2 = _run(run_gates(tmp_path, [_gate("lint", new_err)], baseline=base))
    assert not out2.passed
    assert out2.digest is not None
    assert out2.digest.focus_files == ["src/b.py"]


def test_empty_baseline_does_not_hide(tmp_path: Path) -> None:
    out = _run(run_gates(tmp_path, [_gate("lint", RUFF_ERR)], baseline=GateBaseline()))
    assert not out.passed


def test_infra_missing_command(tmp_path: Path) -> None:
    g = GateSpec(name="build", command="definitely-not-a-real-binary-xyz --x")
    out = _run(run_gates(tmp_path, [g]))
    assert not out.passed and out.infra
    assert out.digest is not None and out.digest.source == "infra"


def test_timeout_is_infra(tmp_path: Path) -> None:
    g = _gate("test", "import time; time.sleep(30)", timeout_sec=1)
    out = _run(run_gates(tmp_path, [g]))
    assert not out.passed and out.infra
    assert out.results[0].exit_code is None


def test_timeout_param_caps_spec(tmp_path: Path) -> None:
    g = _gate("test", "import time; time.sleep(30)")
    out = _run(run_gates(tmp_path, [g], timeout=0.5))
    assert out.infra


def test_optional_gate_does_not_stop(tmp_path: Path) -> None:
    gates = [_gate("lint", RUFF_ERR, required=False), _gate("test", "pass")]
    out = _run(run_gates(tmp_path, gates))
    assert out.passed and len(out.results) == 2 and not out.results[0].passed


def test_autofix_detects_change(tmp_path: Path) -> None:
    code = "open('f.txt','w').write('hi')"
    project = ProjectConfig(
        project_name="p", primary_language="python", autofix=[_cmd(code), _cmd("pass")]
    )
    res = _run(run_autofix(tmp_path, project))
    assert res.changed and len(res.commands_run) == 2 and not res.failed_commands
    res2 = _run(run_autofix(tmp_path, project.model_copy(update={"autofix": [_cmd("pass")]})))
    assert not res2.changed


def test_autofix_failure_recorded(tmp_path: Path) -> None:
    project = ProjectConfig(
        project_name="p",
        primary_language="python",
        autofix=["no-such-binary-xyz", _cmd("raise SystemExit(2)")],
    )
    res = _run(run_autofix(tmp_path, project))
    assert len(res.failed_commands) == 2 and not res.changed


def test_baseline_cache(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    sha = _head(repo)
    gates = [_gate("lint", RUFF_ERR)]
    cache = BaselineCache()
    assert cache.get(sha, gates) is None
    b1 = _run(cache.get_or_compute(sha, repo, gates))
    assert b1.keys_for("lint")
    assert cache.get(sha, gates) is b1
    assert cache.get("def", gates) is None
    assert cache.get(sha, [_gate("lint", "pass")]) is None


# --- baseline değişmezi (ADR-001 K2, ADR-002 §10) ---------------------------------------------


def _head(repo: Path) -> str:
    import subprocess

    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


def _spy_compute(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []
    real = gate_runner.compute_baseline

    async def spy(workdir: Path, gates: Sequence[GateSpec], **kw: Any) -> GateBaseline:
        calls.append(workdir)
        return await real(workdir, gates, **kw)

    monkeypatch.setattr(gate_runner, "compute_baseline", spy)
    return calls


def _make_dirty(repo: Path, kind: str) -> str:
    import subprocess

    base = _head(repo)
    if kind == "tracked":
        (repo / "src" / "a.py").write_text("A = 2\n", encoding="utf-8")
    elif kind == "untracked":
        (repo / "src" / "new.py").write_text("B = 1\n", encoding="utf-8")
    else:  # head: temiz ama HEAD taban commit'te değil
        (repo / "src" / "a.py").write_text("A = 3\n", encoding="utf-8")
        for args in (["add", "-A"], ["commit", "-q", "-m", "ileri"]):
            subprocess.run(["git", *_IDENT, *args], cwd=repo, check=True, capture_output=True)
    return base


@pytest.mark.parametrize("kind", ["tracked", "untracked", "head"])
def test_baseline_refused_on_ineligible_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Kirli ağaç ya da HEAD≠base_sha: hesaplanmaz, açık hata; önbelleğe hiçbir şey yazılmaz."""
    repo = _git_repo(tmp_path / "r")
    base = _make_dirty(repo, kind)
    calls = _spy_compute(monkeypatch)
    gates = [_gate("lint", RUFF_ERR)]
    cache = BaselineCache()
    with pytest.raises(BaselineTreeError):
        _run(cache.get_or_compute(base, repo, gates))
    assert calls == [] and cache.get(base, gates) is None


def test_baseline_refused_without_tree(tmp_path: Path) -> None:
    with pytest.raises(BaselineTreeError):
        _run(BaselineCache().get_or_compute("abc", None, [_gate("lint", "pass")]))


def test_gitignored_files_do_not_make_tree_dirty(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    (repo / "build.log").write_text("l", encoding="utf-8")  # gitignore'lu
    assert _run(baseline_tree_problem(repo, _head(repo))) is None


def _mgr(tmp_path: Path, repo: Path) -> WorktreeManager:
    return WorktreeManager(repo, tmp_path / "aios-worktrees", "demo")


def _worktrees(repo: Path) -> list[str]:
    import subprocess

    out = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    return [ln[9:] for ln in out.splitlines() if ln.startswith("worktree ")]


@pytest.mark.parametrize("kind", ["tracked", "head"])
def test_baseline_isolated_tree_used_and_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Uygun olmayan ağaçta önbellek ıskası → base'ten geçici temiz worktree; sonra kaldırılır.

    Anahtar dosya içeriğinden türer; `test_A1` yalnız taban (`A = 1`) içeriğinden çıkar:
    kirli/ileri ağaçta hesaplansaydı anahtar farklı olurdu."""
    repo = _git_repo(tmp_path / "r")
    base = _make_dirty(repo, kind)
    mgr = _mgr(tmp_path, repo)
    calls = _spy_compute(monkeypatch)
    code = (
        "import pathlib, sys; t = pathlib.Path('src/a.py').read_text().strip().replace(' = ', '');"
        "print(f'FAILED tests/test_a.py::test_{t} - AssertionError: x'); sys.exit(1)"
    )
    gates = [_gate("test", code)]
    cache = BaselineCache()
    bl = _run(
        cache.get_or_compute(
            base, repo, gates, isolated=lambda: mgr.temporary("r1", BASELINE_TASK_ID, base)
        )
    )
    assert len(calls) == 1 and calls[0] != repo
    assert calls[0] == mgr.root / "r1" / BASELINE_TASK_ID
    assert any("test_A1" in k for k in bl.keys_for("test"))
    assert not calls[0].exists() and str(calls[0]) not in _worktrees(repo)
    assert "aios/r1/_baseline" not in _branches(repo)
    assert cache.get(base, gates) is bl


def _branches(repo: Path) -> str:
    import subprocess

    return subprocess.run(
        ["git", "branch", "--list"],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


def test_baseline_isolated_tree_removed_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    mgr = _mgr(tmp_path, repo)
    seen: list[Path] = []

    async def boom(workdir: Path, gates: Sequence[GateSpec], **kw: Any) -> GateBaseline:
        seen.append(workdir)
        raise RuntimeError("kapı çöktü")

    monkeypatch.setattr(gate_runner, "compute_baseline", boom)
    cache = BaselineCache()
    with pytest.raises(RuntimeError, match="kapı çöktü"):
        _run(
            cache.get_or_compute(
                base,
                None,
                [_gate("lint", "pass")],
                isolated=lambda: mgr.temporary("r1", BASELINE_TASK_ID, base),
            )
        )
    assert len(seen) == 1 and not seen[0].exists()
    assert str(seen[0]) not in _worktrees(repo)
    assert "aios/r1/_baseline" not in _branches(repo)
    assert cache.get(base, [_gate("lint", "pass")]) is None


def test_baseline_isolated_tree_removed_when_gate_edits_tracked_file(tmp_path: Path) -> None:
    """Kapı izlenen dosyayı değiştirirse `--force`'suz kaldırma reddedilir; geçici ağaç yine
    kaldırılır (yalnız bu daemon ağacı için --force)."""
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    mgr = _mgr(tmp_path, repo)
    gates = [_gate("build", "import pathlib; pathlib.Path('src/a.py').write_text('A = 9\\n')")]
    _run(
        BaselineCache().get_or_compute(
            base, None, gates, isolated=lambda: mgr.temporary("r1", BASELINE_TASK_ID, base)
        )
    )
    assert not (mgr.root / "r1" / BASELINE_TASK_ID).exists()
    assert "aios/r1/_baseline" not in _branches(repo)


def test_baseline_same_key_computed_once_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    calls = _spy_compute(monkeypatch)
    gates = [_gate("lint", "import time; time.sleep(0.2)")]
    cache = BaselineCache()

    async def both() -> list[GateBaseline]:
        return list(
            await asyncio.gather(
                cache.get_or_compute(base, repo, gates), cache.get_or_compute(base, repo, gates)
            )
        )

    a, b = _run(both())
    assert len(calls) == 1 and a is b


def test_dirty_tree_problem_lists_paths(tmp_path: Path) -> None:
    """Kullanıcı ağacı hangi dosyanın (ör. post-checkout kancası ürünü) kirlettiğini görür."""
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    for i in range(7):
        (repo / f"junk{i}.txt").write_text("x", encoding="utf-8")
    why = _run(baseline_tree_problem(repo, base))
    assert why is not None and "junk0.txt" in why and "junk4.txt" in why
    assert "junk5.txt" not in why and "+2 more" in why
    with pytest.raises(BaselineTreeError, match=r"junk0\.txt"):
        _run(BaselineCache().get_or_compute(base, repo, [_gate("lint", "pass")]))


def test_dirty_tree_problem_keeps_first_char_of_modified_path(tmp_path: Path) -> None:
    """Porcelain'in ilk satırı ` M src/a.py` (baştaki boşluk) olsa da yol kesilmez."""
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    (repo / "src" / "a.py").write_text("A = 9\n", encoding="utf-8")
    why = _run(baseline_tree_problem(repo, base))
    assert why is not None and "src/a.py" in why
    assert ": rc/a.py" not in why


def _install_post_checkout_hook(repo: Path) -> None:
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho kanca > hooked.txt\n", encoding="utf-8")
    hook.chmod(0o755)


def test_baseline_temporary_tree_skips_repo_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """post-checkout kancası geçici baseline ağacını kirletemez (kanca hiç çalışmaz)."""
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    _install_post_checkout_hook(repo)
    mgr = _mgr(tmp_path, repo)
    # Akıl sağlığı: olağan create() kancayı çalıştırır (görev worktree'leri değişmedi).
    task_wt = _run(mgr.create("r0", "T1", base))
    assert (Path(task_wt.path) / "hooked.txt").exists()
    calls = _spy_compute(monkeypatch)
    _run(
        BaselineCache().get_or_compute(
            base,
            None,
            [_gate("lint", "pass")],
            isolated=lambda: mgr.temporary("r1", BASELINE_TASK_ID, base),
        )
    )
    assert len(calls) == 1 and calls[0] == mgr.root / "r1" / BASELINE_TASK_ID
    assert not calls[0].exists()


def test_baseline_temporary_tree_removed_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _git_repo(tmp_path / "r")
    base = _head(repo)
    mgr = _mgr(tmp_path, repo)
    seen: list[Path] = []

    async def hang(workdir: Path, gates: Sequence[GateSpec], **kw: Any) -> GateBaseline:
        seen.append(workdir)
        await asyncio.Event().wait()
        raise AssertionError("ulaşılmaz")

    monkeypatch.setattr(gate_runner, "compute_baseline", hang)
    cache = BaselineCache()
    gates = [_gate("lint", "pass")]

    async def scenario() -> None:
        task = asyncio.create_task(
            cache.get_or_compute(
                base, None, gates, isolated=lambda: mgr.temporary("r1", BASELINE_TASK_ID, base)
            )
        )
        while not seen:
            await asyncio.sleep(0.01)
        assert seen[0].exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(scenario())
    assert len(seen) == 1 and not seen[0].exists()
    resolved = {Path(p).resolve() for p in _worktrees(repo)}
    assert seen[0].resolve() not in resolved
    assert "aios/r1/_baseline" not in _branches(repo)
    assert cache.get(base, gates) is None


# --- yan ürün yalıtımı (Faz 5: gitignore'suz depoda compileall .pyc) ----------------------------

_IDENT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
_PYC = "src/__pycache__/a.cpython-312.pyc"


def _git_repo(root: Path) -> Path:
    import subprocess

    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (root / ".gitignore").write_text("*.log\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", *_IDENT, *args], cwd=root, check=True, capture_output=True)
    return root


# Kapı: yeni izlenmeyen dosyalar (iç içe dizinli .pyc + kök dosya) + gitignore'lu dosya üretir
# ve izlenen dosyayı değiştirmez.
_ARTIFACT_CODE = (
    "import pathlib; p = pathlib.Path('src/__pycache__'); p.mkdir(exist_ok=True);"
    "(p / 'a.cpython-312.pyc').write_bytes(b'\\0pyc');"
    "pathlib.Path('gen/x').mkdir(parents=True, exist_ok=True);"
    "pathlib.Path('gen/x/out.txt').write_text('o'); pathlib.Path('build.log').write_text('l')"
)


def _assert_artifacts_gone(repo: Path) -> None:
    assert not (repo / _PYC).exists() and not (repo / "src/__pycache__").exists()
    assert not (repo / "gen").exists()  # boşalan dizinler de kalkar
    assert (repo / "build.log").exists()  # gitignore'lu: dokunulmaz (git onu zaten görmez)


def test_gate_artifacts_discarded_worker_files_kept(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    (repo / "src" / "a.py").write_text("A = 2\n", encoding="utf-8")  # işçinin izlenen değişikliği
    (repo / "src" / "new.py").write_text(
        "B = 1\n", encoding="utf-8"
    )  # işçinin izlenmeyen yeni dosyası
    (repo / "notes.txt").write_text("n", encoding="utf-8")  # önceden var olan izlenmeyen dosya
    out = _run(run_gates(repo, [_gate("build", _ARTIFACT_CODE), _gate("test", "pass")]))
    assert out.passed
    _assert_artifacts_gone(repo)
    assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "A = 2\n"
    assert (repo / "src" / "new.py").exists() and (repo / "notes.txt").exists()


def test_gate_artifacts_shared_between_gates_then_discarded(tmp_path: Path) -> None:
    """build'in ürettiği dosya sonraki kapıda (test) hâlâ vardır; silme çağrı sonundadır."""
    repo = _git_repo(tmp_path / "r")
    check = f"import pathlib, sys; sys.exit(0 if pathlib.Path({_PYC!r}).exists() else 1)"
    out = _run(run_gates(repo, [_gate("build", _ARTIFACT_CODE), _gate("test", check)]))
    assert out.passed
    _assert_artifacts_gone(repo)


def test_failed_gate_artifacts_discarded(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    out = _run(run_gates(repo, [_gate("build", _ARTIFACT_CODE + "; raise SystemExit(1)")]))
    assert not out.passed
    _assert_artifacts_gone(repo)


def test_baseline_artifacts_discarded(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    _run(compute_baseline(repo, [_gate("build", _ARTIFACT_CODE)]))
    _assert_artifacts_gone(repo)


def test_autofix_keeps_tracked_edits_discards_new_files(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    fmt = "import pathlib; pathlib.Path('src/a.py').write_text('A = 3\\n');" + _ARTIFACT_CODE
    project = ProjectConfig(project_name="p", primary_language="python", autofix=[_cmd(fmt)])
    res = _run(run_autofix(repo, project))
    assert res.changed
    assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "A = 3\n"
    _assert_artifacts_gone(repo)


def test_artifact_discard_never_touches_enclosing_repo(tmp_path: Path) -> None:
    """workdir bir git kökü değilse (üst dizindeki depo) hiçbir şey silinmez."""
    repo = _git_repo(tmp_path / "r")
    sub = repo / "src"
    code = "import pathlib; pathlib.Path('made.txt').write_text('m')"
    _run(run_gates(sub, [_gate("build", code)]))
    assert (sub / "made.txt").exists()


def _failing_run(fail_from_call: int) -> tuple[list[int], object]:
    """worktree'nin `run`'ını sarar: `fail_from_call`. çağrıdan itibaren ValueError fırlatır
    (ör. `proc.run` satır sınırı aşımı)."""
    from aios_daemon.workspace import worktree

    real = worktree.run
    calls = [0]

    async def fake(*args: object, **kw: object) -> object:
        calls[0] += 1
        if calls[0] >= fail_from_call:
            raise ValueError("Separator is not found, and chunk exceed the limit")
        return await real(*args, **kw)  # type: ignore[arg-type]

    return calls, fake


def test_snapshot_failure_keeps_gate_outcome_and_deletes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.workspace import worktree

    repo = _git_repo(tmp_path / "r")
    calls, fake = _failing_run(1)
    monkeypatch.setattr(worktree, "run", fake)
    out = _run(run_gates(repo, [_gate("build", _ARTIFACT_CODE), _gate("test", "pass")]))
    assert out.passed and [r.name for r in out.results] == ["build", "test"]
    assert calls[0] == 1  # anlık görüntü alınamadı → silme denenmedi
    assert (repo / _PYC).exists() and (repo / "gen/x/out.txt").exists()


def test_discard_failure_keeps_failed_gate_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anlık görüntü alınır (rev-parse + ls-files), silme aşamasındaki git çağrısı patlar."""
    from aios_daemon.workspace import worktree

    repo = _git_repo(tmp_path / "r")
    _, fake = _failing_run(3)
    monkeypatch.setattr(worktree, "run", fake)
    out = _run(run_gates(repo, [_gate("build", _ARTIFACT_CODE + "; raise SystemExit(1)")]))
    assert not out.passed and out.failed_gate == "build"
    assert (repo / _PYC).exists()  # hiçbir şey silinmedi


def test_autofix_snapshot_failure_keeps_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aios_daemon.workspace import worktree

    repo = _git_repo(tmp_path / "r")
    _, fake = _failing_run(1)
    monkeypatch.setattr(worktree, "run", fake)
    project = ProjectConfig(
        project_name="p", primary_language="python", autofix=[_cmd(_ARTIFACT_CODE)]
    )
    res = _run(run_autofix(repo, project))
    assert res.changed and not res.failed_commands
    assert (repo / _PYC).exists()


def test_non_ascii_artifact_names_discarded(tmp_path: Path) -> None:
    """quotePath kaçışlı (ASCII dışı, boşluk/tırnak içeren) adlar doğru dosyaya çözülür."""
    repo = _git_repo(tmp_path / "r")
    keep = repo / "işçi notu.txt"
    keep.write_text("k", encoding="utf-8")  # önceden var olan → korunur
    code = (
        "import pathlib; pathlib.Path('çıktı é.txt').write_text('x');"
        "pathlib.Path('q\"uote\\\\s.txt').write_text('x')"
    )
    _run(run_gates(repo, [_gate("build", code)]))
    assert sorted(p.name for p in repo.iterdir() if p.is_file()) == [
        ".gitignore",
        "işçi notu.txt",
    ]


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows dosya sistemi UTF-8 dışı bayt adlarını taşımaz"
)
def test_non_utf8_artifact_name_discarded(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "r")
    raw = os.fsencode(repo) + b"/bad-\xff\xfe.bin"
    try:
        fd = os.open(raw, os.O_CREAT | os.O_WRONLY, 0o644)
    except OSError as exc:  # macOS APFS UTF-8 dışı adları reddeder (EILSEQ)
        pytest.skip(f"dosya sistemi UTF-8 dışı adı reddetti: {exc.strerror}")
    os.close(fd)
    os.unlink(raw)  # önce dosyayı kapı içinde yaratmak için sil
    code = f"import os; os.close(os.open({raw!r}, os.O_CREAT | os.O_WRONLY, 0o644))"
    _run(run_gates(repo, [_gate("build", code)]))
    assert not os.path.lexists(raw)


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows dosya sistemi UTF-8 dışı bayt adlarını taşımaz"
)
def test_unquote_git_path_bytes() -> None:
    from aios_daemon.workspace.worktree import _unquote_git_path  # pyright: ignore[reportPrivateUsage]

    assert _unquote_git_path("plain/a.txt") == "plain/a.txt"
    assert _unquote_git_path('"\\303\\251 \\"q\\\\.txt"') == 'é "q\\.txt'
    assert _unquote_git_path('"a\\tb\\n"') == "a\tb\n"
    bad = _unquote_git_path('"bad-\\377.bin"')
    assert os.fsencode(bad) == b"bad-\xff.bin"


def test_argv_windows_keeps_backslashes_and_double_quotes() -> None:
    argv = gate_runner._argv(r'C:\py\python.exe -c "print(1)" --x="a b"', windows=True)  # pyright: ignore[reportPrivateUsage]
    assert argv == [r"C:\py\python.exe", "-c", "print(1)", "--x=a b"]
