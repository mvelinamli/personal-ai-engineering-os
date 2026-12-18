import asyncio
import json
import multiprocessing as mp
import os
import subprocess
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from aios_daemon.config.loader import load_project_config
from aios_daemon.contracts.system import ProjectInitRequest, ProjectInitResult
from aios_daemon.system.initializer import InitError, init_project


def run_git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    p = tmp_path / "proj"
    p.mkdir()
    run_git(p, "init", "-q", "-b", "main")
    return p


def do(path: Path, home: Path, **kw: bool) -> ProjectInitResult:
    return init_project(ProjectInitRequest(project_path=str(path), **kw), home=home)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX izin bitleri; Windows'ta gizlilik profil ACL'inden gelir (ADR-014 D6)",
)
def test_python_uv(proj: Path, home: Path) -> None:
    (proj / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (proj / "uv.lock").write_text("", encoding="utf-8")
    r = do(proj, home)
    assert r.detected_language == "python" and r.detected_gates[0] == "uv run ruff check ."
    assert set(r.created_files) == {".aios/project.yaml", ".aios/context.md", ".gitignore"}
    cfg = load_project_config(proj / ".aios/project.yaml")
    assert cfg.project_name == "proj" and [g.name for g in cfg.gates] == [
        "lint",
        "typecheck",
        "test",
    ]
    assert r.registered is False and any("initial commit" in h for h in r.hints)
    assert "proj" in (proj / ".aios/context.md").read_text(encoding="utf-8")
    assert (proj / ".aios/project.yaml").stat().st_mode & 0o777 == 0o644


def test_node_ts(proj: Path, home: Path) -> None:
    (proj / "package.json").write_text(
        json.dumps({"scripts": {"lint": "x", "typecheck": "y", "test": "z"}}), encoding="utf-8"
    )
    (proj / "tsconfig.json").write_text("{}", encoding="utf-8")
    r = do(proj, home)
    assert r.detected_language == "typescript"
    assert r.detected_gates == ["npm run lint", "npm run typecheck", "npm test"]


def test_rust_go_empty(proj: Path, home: Path, tmp_path: Path) -> None:
    (proj / "Cargo.toml").write_text("", encoding="utf-8")
    assert do(proj, home).detected_language == "rust"
    g = tmp_path / "g"
    g.mkdir()
    run_git(g, "init", "-q", "-b", "main")
    (g / "go.mod").write_text("module x", encoding="utf-8")
    assert do(g, home).detected_language == "go"
    e = tmp_path / "e"
    e.mkdir()
    run_git(e, "init", "-q", "-b", "main")
    r = do(e, home)
    assert r.detected_language == "unknown" and r.detected_gates == []
    assert any("gate commands" in h for h in r.hints)
    assert yaml.safe_load((e / ".aios/project.yaml").read_text(encoding="utf-8"))["gates"] == []


def test_overwrite_false_skips_true_replaces(proj: Path, home: Path) -> None:
    do(proj, home)
    (proj / ".aios/project.yaml").write_text(
        "project_name: custom\nprimary_language: x\n", encoding="utf-8"
    )
    (proj / ".aios/context.md").write_text("notes", encoding="utf-8")
    r = do(proj, home)
    assert r.created_files == []
    assert set(r.skipped_files) == {".aios/project.yaml", ".aios/context.md", ".gitignore"}
    assert (proj / ".aios/context.md").read_text(encoding="utf-8") == "notes"
    r2 = do(proj, home, overwrite=True)
    assert set(r2.created_files) == {".aios/project.yaml", ".aios/context.md"}
    assert load_project_config(proj / ".aios/project.yaml").project_name == "proj"
    assert [p.name for p in (proj / ".aios").iterdir() if p.name.endswith(".tmp")] == []


def test_gitignore_idempotent_and_newline(proj: Path, home: Path) -> None:
    (proj / ".gitignore").write_text("node_modules", encoding="utf-8")  # satır sonu yok
    do(proj, home)
    do(proj, home)
    assert (proj / ".gitignore").read_text(encoding="utf-8") == "node_modules\n.aios/runs/\n"


def test_gitignore_created_when_missing(proj: Path, home: Path) -> None:
    do(proj, home)
    assert (proj / ".gitignore").read_text(encoding="utf-8") == ".aios/runs/\n"


def test_gitignore_existing_line_untouched(proj: Path, home: Path) -> None:
    (proj / ".gitignore").write_bytes(b"/.aios/runs\r\n")
    r = do(proj, home)
    assert (proj / ".gitignore").read_bytes() == b"/.aios/runs\r\n"
    assert ".gitignore" in r.skipped_files


def test_no_commit_made(proj: Path, home: Path) -> None:
    do(proj, home)
    head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=proj, capture_output=True)
    assert head.returncode != 0


def test_no_hint_when_commit_exists(proj: Path, home: Path) -> None:
    run_git(proj, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--allow-empty", "-m", "i")
    assert not any("initial commit" in h for h in do(proj, home).hints)


def test_symlinked_aios_rejected(proj: Path, home: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (proj / ".aios").symlink_to(target)
    with pytest.raises(InitError) as ei:
        do(proj, home)
    assert ei.value.code == "unsafe_target"
    assert list(target.iterdir()) == []


def test_git_init_path(tmp_path: Path, home: Path) -> None:
    p = tmp_path / "plain"
    p.mkdir()
    with pytest.raises(InitError) as ei:
        do(p, home)
    assert ei.value.code == "not_git_repo" and not (p / ".git").exists()
    r = do(p, home, init_git_if_missing=True)
    assert r.git_initialized and (p / ".git").is_dir()
    assert any("initial commit" in h for h in r.hints)


def test_base_branch_follows_repo_branch(tmp_path: Path, home: Path) -> None:
    p = tmp_path / "masterrepo"
    p.mkdir()
    run_git(p, "init", "-q", "-b", "master")  # henüz commit yok
    do(p, home)
    assert load_project_config(p / ".aios" / "project.yaml").base_branch == "master"
    assert "Base branch: master" in (p / ".aios" / "context.md").read_text(encoding="utf-8")


def test_base_branch_detached_falls_back_to_main(tmp_path: Path, home: Path) -> None:
    p = tmp_path / "detached"
    p.mkdir()
    run_git(p, "init", "-q", "-b", "dev")
    (p / "f").write_text("x", encoding="utf-8")
    run_git(p, "add", "-A")
    run_git(p, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "i")
    run_git(p, "checkout", "-q", "--detach")
    do(p, home)
    assert load_project_config(p / ".aios" / "project.yaml").base_branch == "main"


def test_subdir_of_repo_rejected(proj: Path, home: Path) -> None:
    sub = proj / "sub"
    sub.mkdir()
    with pytest.raises(InitError) as ei:
        do(sub, home, init_git_if_missing=True)
    assert ei.value.code == "not_git_repo"


def test_path_validation(tmp_path: Path, home: Path) -> None:
    def code(raw: str) -> str:
        with pytest.raises(InitError) as ei:
            init_project(ProjectInitRequest(project_path=raw), home=home)
        return ei.value.code

    assert code("relative/dir") == "invalid_project"
    assert code(str(tmp_path / "nope")) == "invalid_project"
    f = tmp_path / "f"
    f.write_text("x", encoding="utf-8")
    assert code(str(f)) == "invalid_project"
    assert code("a\x00b") == "invalid_project"
    assert code(tmp_path.anchor) == "forbidden_path"  # Windows: "/" sürücüsüz = göreli
    assert code(str(home)) == "forbidden_path"
    (home / ".aios" / "worktrees").mkdir(parents=True)
    assert code(str(home / ".aios")) == "forbidden_path"
    assert code(str(home / ".aios" / "worktrees")) == "forbidden_path"


def test_unreadable_marker_size_limit(proj: Path, home: Path) -> None:
    (proj / "pyproject.toml").write_text("#" * (1024 * 1024), encoding="utf-8")
    assert do(proj, home).detected_language == "python"


def test_threads_single_creator(proj: Path, home: Path) -> None:
    with ThreadPoolExecutor(4) as ex:
        results = [f.result() for f in [ex.submit(do, proj, home) for _ in range(4)]]
    for f in (".aios/project.yaml", ".aios/context.md", ".gitignore"):
        assert sum(f in r.created_files for r in results) == 1
        assert sum(f in r.skipped_files for r in results) == 3
    assert (proj / ".gitignore").read_text(encoding="utf-8").count(".aios/runs/") == 1


def _proc(path: str, home: str, q: "mp.Queue[str]") -> None:
    r = init_project(ProjectInitRequest(project_path=path), home=Path(home))
    q.put(r.model_dump_json())


def test_two_processes_single_creator(proj: Path, home: Path) -> None:
    ctx = mp.get_context("spawn")
    q: mp.Queue[str] = ctx.Queue()
    procs = [ctx.Process(target=_proc, args=(str(proj), str(home), q)) for _ in range(2)]
    for p in procs:
        p.start()
    results = [ProjectInitResult.model_validate_json(q.get(timeout=120)) for _ in procs]
    for p in procs:
        p.join(timeout=60)
    for f in (".aios/project.yaml", ".aios/context.md"):
        assert sum(f in r.created_files for r in results) == 1
        assert sum(f in r.skipped_files for r in results) == 1
    load_project_config(proj / ".aios/project.yaml")


def _case_insensitive(tmp_path: Path) -> bool:
    probe = tmp_path / "CaseProbe"
    probe.mkdir()
    return (tmp_path / "caseprobe").exists()


def test_case_variant_home_forbidden_no_side_effects(tmp_path: Path) -> None:
    if not _case_insensitive(tmp_path):
        pytest.skip("büyük/küçük harf duyarlı dosya sistemi")
    h = tmp_path / "MyHome"
    h.mkdir()
    variant = tmp_path / "myhome"
    with pytest.raises(InitError) as ei:
        init_project(
            ProjectInitRequest(project_path=str(variant), init_git_if_missing=True), home=h
        )
    assert ei.value.code == "forbidden_path"
    assert not (h / ".git").exists() and not (h / ".aios").exists()


def test_case_variant_aios_home_forbidden(tmp_path: Path) -> None:
    if not _case_insensitive(tmp_path):
        pytest.skip("büyük/küçük harf duyarlı dosya sistemi")
    h = tmp_path / "home"
    (h / ".aios" / "Sub").mkdir(parents=True)
    for raw in (h / ".AIOS", h / ".aios" / "sub"):
        with pytest.raises(InitError) as ei:
            do(raw, h, init_git_if_missing=True)
        assert ei.value.code == "forbidden_path"
    assert not (h / ".aios" / "Sub" / ".git").exists()


def test_symlink_to_home_forbidden(tmp_path: Path, home: Path) -> None:
    link = tmp_path / "lnk"
    link.symlink_to(home)
    with pytest.raises(InitError) as ei:
        do(link, home, init_git_if_missing=True)
    assert ei.value.code == "forbidden_path"
    assert not (home / ".git").exists() and not (home / ".aios").exists()


def test_parent_of_home_and_nonexistent_aios_home_forbidden(tmp_path: Path, home: Path) -> None:
    # home yok sayılan aios_home ile: ev dizininin üst dizini de yasak (aios_home onun altında)
    with pytest.raises(InitError) as ei:
        do(tmp_path, home)
    assert ei.value.code == "forbidden_path"


def test_rejections_leave_no_side_effects(tmp_path: Path, home: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / ".aios").write_text("file", encoding="utf-8")
    with pytest.raises(InitError) as ei:
        do(plain, home, init_git_if_missing=True)
    assert ei.value.code == "unsafe_target" and not (plain / ".git").exists()
    other = tmp_path / "other"
    other.mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    (other / ".aios").symlink_to(target)
    with pytest.raises(InitError):
        do(other, home, init_git_if_missing=True)
    assert not (other / ".git").exists() and list(target.iterdir()) == []
    with pytest.raises(InitError):
        do(tmp_path / "missing", home, init_git_if_missing=True)
    assert not (tmp_path / "missing").exists()


def test_running_loop_gives_clear_error(proj: Path, home: Path) -> None:
    async def inner() -> InitError:
        with pytest.raises(InitError) as ei:
            do(proj, home)
        return ei.value

    err = asyncio.run(inner())
    assert err.code == "init_failed" and "asyncio.to_thread" in err.message
    assert not (proj / ".aios").exists()


def test_running_loop_no_unawaited_warning(proj: Path, home: Path) -> None:
    async def inner() -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            with pytest.raises(InitError):
                do(proj, home)

    asyncio.run(inner())


def test_to_thread_works_from_loop(proj: Path, home: Path) -> None:
    async def inner() -> ProjectInitResult:
        return await asyncio.to_thread(do, proj, home)

    assert ".aios/project.yaml" in asyncio.run(inner()).created_files


def test_gitignore_symlink_untouched(proj: Path, home: Path, tmp_path: Path) -> None:
    real = tmp_path / "real_ignore"
    real.write_text("node_modules\n", encoding="utf-8")
    (proj / ".gitignore").symlink_to(real)
    r = do(proj, home)
    assert real.read_text(encoding="utf-8") == "node_modules\n"
    assert (proj / ".gitignore").is_symlink()
    assert ".gitignore" in r.skipped_files and ".gitignore" not in r.created_files
    assert any(".gitignore" in h for h in r.hints)
    assert os.path.islink(proj / ".gitignore")


def test_subdir_rejected_writes_nothing(proj: Path, home: Path) -> None:
    sub = proj / "sub"
    sub.mkdir()
    with pytest.raises(InitError) as ei:
        do(sub, home, init_git_if_missing=True)
    assert ei.value.code == "not_git_repo" and "root" in ei.value.message
    assert list(sub.iterdir()) == []  # ne .aios ne .git
    assert not (proj / ".aios").exists() and not (proj / ".gitignore").exists()


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("kind", ["gitdir", "hooks", "bare"])
def test_git_dir_and_bare_rejected_writes_nothing(
    proj: Path, home: Path, tmp_path: Path, kind: str, flag: bool
) -> None:
    if kind == "bare":
        target = tmp_path / "bare.git"
        target.mkdir()
        run_git(target, "init", "-q", "--bare")
    else:
        target = proj / ".git" if kind == "gitdir" else proj / ".git" / "hooks"
    before = sorted(p.name for p in target.iterdir())
    with pytest.raises(InitError) as ei:
        do(target, home, init_git_if_missing=flag)
    assert ei.value.code == "not_git_repo" and "worktree root" in ei.value.message
    assert sorted(p.name for p in target.iterdir()) == before  # ne .aios ne iç içe .git
    assert not (target / ".git").exists() and not (target / ".aios").exists()
