"""Faz 7.5 S4: Promote iki aşama (ADR-008 D12; K3, K4) geçici dizinde, gerçek git, sahte portlar."""

import asyncio
import subprocess
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aios_daemon.config.loader import load_project_config
from aios_daemon.contracts.session import (
    PROMOTE_REQUEST_MAX_CHARS,
    DecisionLedger,
    PromoteConfirmRequest,
    PromotePrepareRequest,
    Session,
)
from aios_daemon.session.promoter import PromoteError, Promoter
from aios_daemon.workspace.integrator import merge_into_base

from .conftest import sh_git

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SID = "0123456789ab"


class FakeStarter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        # Deterministik kapı: ``gate`` verilirse start() ``entered``'i set edip ``gate``'i bekler.
        self.gate: asyncio.Event | None = None
        self.entered: asyncio.Event | None = None

    async def start(self, project_id: str, request: str) -> str:
        self.calls.append((project_id, request))
        if self.gate is not None and self.entered is not None:
            self.entered.set()
            await self.gate.wait()
        return "run-1"


class FakeRegistrar:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def register(self, path: str, name: str) -> str:
        self.calls.append((path, name))
        return "proj-1"


class FixedClock:
    def __init__(self) -> None:
        self.t = NOW

    def now(self) -> datetime:
        return self.t


class Env:
    def __init__(self, tmp: Path) -> None:
        self.home = tmp / "home"
        self.aios = self.home / ".aios"
        self.aios.mkdir(parents=True)
        self.work = tmp / "work"
        self.work.mkdir()
        self.starter = FakeStarter()
        self.registrar = FakeRegistrar()
        self.clock = FixedClock()
        self.promoter = Promoter(
            forbidden_roots=[self.aios],
            home=self.home,
            run_starter=self.starter,
            registrar=self.registrar,
            clock=self.clock,
        )

    def snapshot(self) -> set[str]:
        return {str(p.relative_to(self.work)) for p in self.work.rglob("*")}


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def session(promoted: str | None = None, mode: str = "design") -> Session:
    return Session.model_validate(
        {
            "session_id": SID,
            "mode": mode,
            "active_provider": "p",
            "active_model": "m",
            "promoted_run_id": promoted,
            "created_at": NOW,
            "updated_at": NOW,
            "project_id": "x" if mode == "ask" else None,
        }
    )


def ledger(spec: str = "# Tasarım\n\nmain.py yaz\n") -> DecisionLedger:
    return DecisionLedger(
        revision=2, updated_at=NOW, decided_items=["Karar 1"], active_spec_markdown=spec
    )


def req(path: Path, name: str = "tasarim.md", **kw: bool) -> PromotePrepareRequest:
    return PromotePrepareRequest(target_project_path=str(path), spec_filename=name, **kw)


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def make_repo(path: Path) -> None:
    path.mkdir(parents=True)
    (path / "a.py").write_text("x = 1\n", encoding="utf-8")
    sh_git(path, "init", "-q", "-b", "main")
    sh_git(path, "add", "-A")
    sh_git(path, "commit", "-q", "-m", "init")


def test_prepare_writes_nothing(env: Env) -> None:
    target = env.work / "yeni"
    before = env.snapshot()
    plan = run(
        env.promoter.prepare(
            session(), ledger(), req(target, init_git_if_missing=True, register_project=True)
        )
    )
    assert env.snapshot() == before and not target.exists()
    assert plan.will_init_git and plan.will_register_project and plan.will_write_project_yaml
    assert plan.spec_path == ".aios/specs/tasarim.md" and not plan.spec_truncated
    assert plan.request_chars <= PROMOTE_REQUEST_MAX_CHARS
    assert any("No gates" in w for w in plan.warnings)
    assert env.registrar.calls == [] and env.starter.calls == []

    # mevcut repoda da yazmaz
    repo = env.work / "repo"
    make_repo(repo)
    before = env.snapshot()
    plan2 = run(env.promoter.prepare(session(), ledger(), req(repo)))
    assert env.snapshot() == before and not plan2.will_init_git
    assert any("COMMIT" in w or "commit" in w for w in plan2.warnings)


def test_new_repo_full_flow(env: Env) -> None:
    target = env.work / "yeni"
    plan = run(
        env.promoter.prepare(
            session(), ledger(), req(target, init_git_if_missing=True, register_project=True)
        )
    )
    res = run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert res.created_repo and res.run_id == "run-1" and res.project_id == "proj-1"
    assert (target / ".git").is_dir()
    assert sh_git(target, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert sh_git(target, "rev-list", "--count", "HEAD") == "1"  # ilk commit
    assert sh_git(target, "status", "--porcelain") == ""
    tracked = set(sh_git(target, "ls-files").splitlines())
    assert tracked == {".aios/project.yaml", ".aios/specs/tasarim.md"}
    cfg = load_project_config(target / ".aios" / "project.yaml")
    assert cfg.project_name == "yeni" and cfg.primary_language == "python" and cfg.gates == []
    assert cfg.base_branch == "main"
    spec = (target / ".aios/specs/tasarim.md").read_text(encoding="utf-8")
    assert "# Tasarım" in spec and "Karar 1" in spec
    (pid, request) = env.starter.calls[0]
    assert pid == "proj-1" and request.startswith(
        "Şu tasarımı uygula (kaynak: .aios/specs/tasarim.md;"
    )
    assert "salt okunur referanstır" in request and "oluşturma/yazma" in request
    assert ".aios/specs/**" in cfg.protected_paths and ".env*" in cfg.protected_paths
    assert "# Tasarım" in request
    assert env.registrar.calls == [(str(target), "yeni")]
    # tek kullanımlık plan
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert ei.value.code == "plan_not_found"


def test_empty_existing_dir_is_initialised(env: Env) -> None:
    target = env.work / "bos"
    target.mkdir()
    plan = run(env.promoter.prepare(session(), ledger(), req(target, init_git_if_missing=True)))
    res = run(
        env.promoter.confirm(
            session(), PromoteConfirmRequest(plan_id=plan.plan_id, start_build=False)
        )
    )
    assert res.created_repo and res.run_id is None and res.project_id == ""
    assert sh_git(target, "rev-list", "--count", "HEAD") == "1"


def test_existing_dirty_repo_no_commit_no_tracked_change(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    (repo / "a.py").write_text("x = 2  # kirli\n", encoding="utf-8")  # izlenen dosya kirli
    head = sh_git(repo, "rev-parse", "HEAD")
    diff_before = sh_git(repo, "diff")
    plan = run(env.promoter.prepare(session(), ledger(), req(repo, register_project=True)))
    res = run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert not res.created_repo and res.run_id == "run-1"
    assert sh_git(repo, "rev-parse", "HEAD") == head  # commit YOK
    assert sh_git(repo, "diff") == diff_before  # izlenen dosya değişmedi
    assert sh_git(repo, "diff", "--cached") == ""
    untracked = set(sh_git(repo, "ls-files", "--others", "--exclude-standard").splitlines())
    assert untracked == {".aios/project.yaml", ".aios/specs/tasarim.md"}
    load_project_config(repo / ".aios" / "project.yaml")


def test_existing_project_yaml_untouched(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    (repo / ".aios").mkdir()
    yml = "project_name: benim\nprimary_language: rust\n"
    (repo / ".aios/project.yaml").write_text(yml, encoding="utf-8")
    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "yaml")
    plan = run(env.promoter.prepare(session(), ledger(), req(repo, register_project=True)))
    assert not plan.will_write_project_yaml
    run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert (repo / ".aios/project.yaml").read_text(encoding="utf-8") == yml


def test_tracked_spec_never_modified(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    (repo / ".aios/specs").mkdir(parents=True)
    (repo / ".aios/specs/tasarim.md").write_text("elle yazılmış\n", encoding="utf-8")
    sh_git(repo, "add", "-A")
    sh_git(repo, "commit", "-q", "-m", "spec")
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(), ledger(), req(repo)))
    assert ei.value.code == "spec_tracked"
    assert (repo / ".aios/specs/tasarim.md").read_text(encoding="utf-8") == "elle yazılmış\n"


def test_nonempty_non_git_dir_rejected_nothing_written(env: Env) -> None:
    target = env.work / "dolu"
    target.mkdir()
    (target / "notlar.txt").write_text("kullanıcı verisi", encoding="utf-8")
    before = env.snapshot()
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(), ledger(), req(target, init_git_if_missing=True)))
    assert ei.value.code == "dir_not_empty"
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(), ledger(), req(target)))
    assert ei.value.code == "not_git_repo"
    assert env.snapshot() == before and not (target / ".git").exists()


def test_missing_dir_without_init_flag_rejected(env: Env) -> None:
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(), ledger(), req(env.work / "yok")))
    assert ei.value.code == "not_git_repo"


def test_nested_inside_other_repo_rejected(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    (repo / "alt").mkdir()
    for sub in (repo / "alt", repo / "yeni"):
        with pytest.raises(PromoteError) as ei:
            run(env.promoter.prepare(session(), ledger(), req(sub, init_git_if_missing=True)))
        assert ei.value.code == "not_repo_root"


def test_symlink_and_forbidden_paths_rejected_at_prepare(env: Env) -> None:
    real = env.work / "real"
    make_repo(real)
    link = env.work / "link"
    link.symlink_to(real)
    for target, code in ((link, "symlink_not_allowed"), (env.aios / "x", "forbidden_path")):
        with pytest.raises(PromoteError) as ei:
            run(env.promoter.prepare(session(), ledger(), req(target, init_git_if_missing=True)))
        assert ei.value.code == code
    assert not (real / ".aios").exists() and not (env.aios / "x").exists()


def test_revalidates_at_confirm(env: Env) -> None:
    target = env.work / "yeni"
    plan = run(env.promoter.prepare(session(), ledger(), req(target, init_git_if_missing=True)))
    target.mkdir()
    (target / "araya-giren.txt").write_text(
        "x", encoding="utf-8"
    )  # prepare ile confirm arası değişiklik
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert ei.value.code == "dir_not_empty"
    assert not (target / ".git").exists() and not (target / ".aios").exists()


def test_already_promoted_and_force(env: Env) -> None:
    target = env.work / "yeni"
    plan = run(env.promoter.prepare(session("r0"), ledger(), req(target, init_git_if_missing=True)))
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session("r0"), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert ei.value.status == 409 and ei.value.code == "already_promoted"
    plan = run(env.promoter.prepare(session("r0"), ledger(), req(target, init_git_if_missing=True)))
    res = run(
        env.promoter.confirm(
            session("r0"),
            PromoteConfirmRequest(plan_id=plan.plan_id, force=True, start_build=False),
        )
    )
    assert res.created_repo


def test_start_build_requires_registration(env: Env) -> None:
    target = env.work / "yeni"
    plan = run(env.promoter.prepare(session(), ledger(), req(target, init_git_if_missing=True)))
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert ei.value.code == "project_not_registered" and not target.exists()


def test_rejects_wrong_mode_empty_spec_foreign_plan_and_expiry(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(mode="ask"), ledger(), req(repo)))
    assert ei.value.code == "not_design_session"
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(), ledger("  \n"), req(repo)))
    assert ei.value.code == "empty_spec"
    plan = run(env.promoter.prepare(session(), ledger(), req(repo, register_project=True)))
    other = session().model_copy(update={"session_id": "ffffffffffff"})
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(other, PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert ei.value.code == "plan_not_found"
    plan = run(env.promoter.prepare(session(), ledger(), req(repo, register_project=True)))
    env.clock.t = datetime(2026, 1, 2, tzinfo=UTC)
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert ei.value.code == "plan_not_found"
    assert not (repo / ".aios").exists()


def test_large_spec_truncated_not_rejected(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    big = DecisionLedger(
        revision=1,
        updated_at=NOW,
        decided_items=[("karar " * 60).strip() for _ in range(60)],
        rejected_ideas=[("red " * 90).strip() for _ in range(60)],
        active_spec_markdown="\n".join(f"satır {i} " + "z" * 80 for i in range(150)),
    )
    plan = run(env.promoter.prepare(session(), big, req(repo, register_project=True)))
    assert plan.spec_truncated and plan.spec_chars > PROMOTE_REQUEST_MAX_CHARS
    assert plan.request_chars <= PROMOTE_REQUEST_MAX_CHARS
    res = run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    assert res.spec_truncated
    request = env.starter.calls[0][1]
    assert len(request) <= PROMOTE_REQUEST_MAX_CHARS and "kırpıldı" in request
    full = (repo / ".aios/specs/tasarim.md").read_text(encoding="utf-8")
    assert len(full) == plan.spec_chars  # dosyada tam metin


def test_untracked_spec_does_not_block_later_merge(env: Env, tmp_path: Path) -> None:
    """ADR dikkat notu: untracked .aios/specs/ BUILD'in ff-merge'ünü engeller mi?"""
    repo = env.work / "repo"
    make_repo(repo)
    plan = run(env.promoter.prepare(session(), ledger(), req(repo, register_project=True)))
    run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    base = sh_git(repo, "rev-parse", "HEAD")
    wt = tmp_path / "wt"
    sh_git(repo, "worktree", "add", "-q", "-b", "aios/task", str(wt), base)
    (wt / "b.py").write_text("y = 1\n", encoding="utf-8")
    sh_git(wt, "add", "-A")
    sh_git(wt, "commit", "-q", "-m", "iş")
    new_head = sh_git(wt, "rev-parse", "HEAD")
    res = asyncio.run(merge_into_base(repo, "main", base, new_head))
    assert res.status == "merged"
    assert (repo / ".aios/specs/tasarim.md").exists()  # untracked spec yerinde


def test_untracked_spec_collision_blocks_merge_finding(env: Env, tmp_path: Path) -> None:
    """Ajan aynı yolu worktree'de commit'lerse ff-merge untracked dosya yüzünden reddedilir."""
    repo = env.work / "repo"
    make_repo(repo)
    plan = run(env.promoter.prepare(session(), ledger(), req(repo, register_project=True)))
    run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=plan.plan_id)))
    base = sh_git(repo, "rev-parse", "HEAD")
    wt = tmp_path / "wt"
    sh_git(repo, "worktree", "add", "-q", "-b", "aios/task", str(wt), base)
    (wt / ".aios/specs").mkdir(parents=True)
    (wt / ".aios/specs/tasarim.md").write_text("ajan kopyası\n", encoding="utf-8")
    sh_git(wt, "add", "-A")
    sh_git(wt, "commit", "-q", "-m", "iş")
    new_head = sh_git(wt, "rev-parse", "HEAD")
    res = asyncio.run(merge_into_base(repo, "main", base, new_head))
    assert res.status == "worktree_dirty"
    assert "tasarim.md" in (res.detail or "")
    subprocess.run(["git", "worktree", "prune"], cwd=repo, check=False)


def _plan(env: Env, target: Path, name: str = "tasarim.md", **kw: bool) -> str:
    kw.setdefault("init_git_if_missing", True)
    kw.setdefault("register_project", True)
    return run(env.promoter.prepare(session(), ledger(), req(target, name, **kw))).plan_id


def test_concurrent_confirm_same_target_keeps_first_git(env: Env) -> None:
    """Kilit kanıtı: ilk confirm kilit altında kapıda (Event) beklerken ikincisi İLERLEYEMEZ.
    Kilit kaldırılırsa ikinci confirm kapı açılmadan biter (``t2.done()``) ve test kırılır."""
    target = env.work / "yeni"
    other = session().model_copy(update={"session_id": "ba9876543210"})  # oturum kilidi devre dışı
    p1 = _plan(env, target)
    p2 = run(env.promoter.prepare(other, ledger(), req(target, init_git_if_missing=True))).plan_id

    async def scenario() -> tuple[Any, BaseException | None]:
        env.starter.gate, env.starter.entered = asyncio.Event(), asyncio.Event()
        t1 = asyncio.create_task(
            env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=p1, force=True))
        )
        await env.starter.entered.wait()  # t1 yazdı, kilit altında start()'ta bekliyor
        t2 = asyncio.create_task(
            env.promoter.confirm(other, PromoteConfirmRequest(plan_id=p2, force=True))
        )
        await asyncio.wait({t2}, timeout=1.0)  # kilitsizse t2 (git alt süreci) bu sürede biter
        assert not t2.done(), "ikinci confirm kilidi aşmış"
        assert len(env.starter.calls) == 1
        env.starter.gate.set()
        r1 = await t1
        exc: BaseException | None = None
        try:
            await t2
        except BaseException as e:
            exc = e
        return r1, exc

    r1, exc = run(scenario())
    assert r1.run_id == "run-1"
    assert isinstance(exc, PromoteError) and exc.status == 409
    assert exc.code in {"spec_exists", "spec_tracked", "target_changed"}
    assert (target / ".git").is_dir()
    assert sh_git(target, "rev-list", "--count", "HEAD") == "1"
    assert env.promoter._locks == {}  # pyright: ignore[reportPrivateUsage]
    assert env.promoter._session_locks == {}  # pyright: ignore[reportPrivateUsage]


def test_same_session_different_specs_race_one_promote(env: Env) -> None:
    """S4-F 8: aynı oturum farklı spec adı/hedefle yarışsa da ``already_promoted`` kilit içindedir.
    İlk confirm start()'ta beklerken ikincisi oturum kilidinde bekler; sonra 409 alır."""
    pa = _plan(env, env.work / "a", "bir.md")
    pb = _plan(env, env.work / "b", "iki.md")

    async def scenario() -> BaseException | None:
        env.starter.gate, env.starter.entered = asyncio.Event(), asyncio.Event()
        t1 = asyncio.create_task(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=pa)))
        await env.starter.entered.wait()
        t2 = asyncio.create_task(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=pb)))
        await asyncio.wait({t2}, timeout=1.0)  # kilitsizse t2 (git alt süreci) bu sürede biter
        assert not t2.done()
        env.starter.gate.set()
        await t1
        try:
            await t2
        except PromoteError as e:
            return e
        return None

    exc = run(scenario())
    assert isinstance(exc, PromoteError) and exc.code == "already_promoted"
    assert len(env.starter.calls) == 1
    assert not (env.work / "b").exists()  # ikinci hedefe hiçbir şey yazılmadı
    # force ile bilinçli yeniden promote serbest
    pc = _plan(env, env.work / "b", "iki.md")
    res = run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=pc, force=True)))
    assert res.run_id == "run-1"


def test_rollback_never_removes_foreign_git(env: Env) -> None:
    from aios_daemon.session.promoter import _Created, _write_new_repo  # pyright: ignore

    target = env.work / "yeni"
    target.mkdir()
    sh_git(target, "init", "-q", "-b", "main")
    created = _Created()
    tgt: Any = type("T", (), {"path": target})()
    with pytest.raises(PromoteError):
        run(_write_new_repo(tgt, "x", created))
    created.rollback()
    assert (target / ".git").is_dir()


def test_plan_not_consumed_by_other_session(env: Env) -> None:
    pid = _plan(env, env.work / "yeni")
    other = session().model_copy(update={"session_id": "ba9876543210"})
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(other, PromoteConfirmRequest(plan_id=pid)))
    assert ei.value.code == "plan_not_found"
    res = run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=pid)))
    assert res.created_repo


@pytest.mark.parametrize("which", [".aios", ".aios/specs"])
def test_aios_file_instead_of_dir_is_422(env: Env, which: str) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    p = repo / which
    if which == ".aios/specs":
        (repo / ".aios").mkdir()
    p.write_text("dosya", encoding="utf-8")
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.prepare(session(), ledger(), req(repo)))
    assert ei.value.status == 422 and ei.value.code == "invalid_path"


def test_force_overwrite_restored_on_failure(env: Env) -> None:
    repo = env.work / "repo"
    make_repo(repo)
    (repo / ".aios/specs").mkdir(parents=True)
    spec = repo / ".aios/specs/tasarim.md"
    spec.write_text("ESKİ", encoding="utf-8")
    pid = _plan(env, repo, register_project=False)
    import aios_daemon.session.promoter as pm

    orig = pm.render_project_yaml

    def boom(_cfg: Any) -> str:
        raise OSError("disk dolu")

    pm.render_project_yaml = boom
    try:
        with pytest.raises(PromoteError) as ei:
            run(
                env.promoter.confirm(
                    session(), PromoteConfirmRequest(plan_id=pid, force=True, start_build=False)
                )
            )
    finally:
        pm.render_project_yaml = orig
    assert ei.value.code == "promote_write_failed" and spec.read_text(encoding="utf-8") == "ESKİ"
    # başarılı force: üzerine yazar
    pid2 = _plan(env, repo, register_project=False)
    run(
        env.promoter.confirm(
            session(), PromoteConfirmRequest(plan_id=pid2, force=True, start_build=False)
        )
    )
    assert "# Tasarım" in spec.read_text(encoding="utf-8")


def test_register_and_start_failures_wrapped_files_kept(env: Env) -> None:
    class BadReg:
        async def register(self, path: str, name: str) -> str:
            raise RuntimeError("kayıt patladı")

    env.promoter.registrar = BadReg()
    target = env.work / "a"
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=_plan(env, target))))
    assert ei.value.status == 502 and ei.value.code == "register_failed"
    assert (target / ".aios/specs/tasarim.md").exists()

    class BadStart:
        async def start(self, project_id: str, request: str) -> str:
            raise RuntimeError("başlamadı")

    env.promoter.registrar = FakeRegistrar()
    env.promoter.run_starter = BadStart()
    target2 = env.work / "b"
    with pytest.raises(PromoteError) as ei:
        run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=_plan(env, target2))))
    assert ei.value.status == 502 and ei.value.code == "build_start_failed"
    assert (target2 / ".aios/specs/tasarim.md").exists()


def test_new_repo_ignores_global_hooks_and_excludes(env: Env, tmp_path: Path) -> None:
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    ex = tmp_path / "gignore"
    ex.write_text(".aios\n", encoding="utf-8")
    cfg = tmp_path / "gitconfig"
    cfg.write_text(
        f"[core]\n\thooksPath = {hooks.as_posix()}\n\texcludesFile = {ex.as_posix()}\n",
        encoding="utf-8",
    )
    import os

    old = os.environ.get("GIT_CONFIG_GLOBAL")
    os.environ["GIT_CONFIG_GLOBAL"] = str(cfg)
    try:
        target = env.work / "yeni"
        res = run(
            env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=_plan(env, target)))
        )
    finally:
        if old is None:
            del os.environ["GIT_CONFIG_GLOBAL"]
        else:
            os.environ["GIT_CONFIG_GLOBAL"] = old
    assert res.created_repo
    assert ".aios/specs/tasarim.md" in sh_git(target, "ls-files").splitlines()


def test_case_variant_forbidden_root_rejected_in_prepare(env: Env) -> None:
    for variant in (".AIOS/x", ".Aios/worktrees/y"):
        with pytest.raises(PromoteError) as ei:
            run(
                env.promoter.prepare(
                    session(), ledger(), req(env.home / variant, init_git_if_missing=True)
                )
            )
        assert ei.value.code == "forbidden_path"


def test_rollback_on_cancel_and_base_exception(env: Env) -> None:
    import aios_daemon.session.promoter as pm

    orig = pm.render_project_yaml
    for exc_type in (asyncio.CancelledError, KeyboardInterrupt):

        def boom(_cfg: Any, _t: type[BaseException] = exc_type) -> str:
            raise _t()

        target = env.work / f"yeni-{exc_type.__name__}"
        pid = _plan(env, target)
        pm.render_project_yaml = boom
        try:
            with pytest.raises(exc_type):
                run(env.promoter.confirm(session(), PromoteConfirmRequest(plan_id=pid)))
        finally:
            pm.render_project_yaml = orig
        assert not (target / ".git").exists()  # rollback: kendi git init'i silindi
        assert not target.exists()
        assert env.starter.calls == []
    assert env.promoter._locks == {}  # pyright: ignore[reportPrivateUsage]


def test_force_backup_preserves_mode_and_restores_atomically(env: Env) -> None:
    import os
    import stat as st
    import sys

    import aios_daemon.session.promoter as pm

    repo = env.work / "repo"
    make_repo(repo)
    (repo / ".aios/specs").mkdir(parents=True)
    spec = repo / ".aios/specs/tasarim.md"
    spec.write_text("ESKİ", encoding="utf-8")
    os.chmod(spec, 0o600)
    pid = _plan(env, repo, register_project=False)
    # project.yaml önce yazılır; spec yazıldıktan sonra hata için yaml'ı spec'ten sonra patlat
    calls: list[str] = []
    real_atomic = pm.atomic_write

    def flaky(path: Path, text: str, created: Any = None) -> None:
        real_atomic(path, text, created)
        calls.append(path.name)
        if path.name == "tasarim.md":
            raise OSError("spec sonrası hata")

    pm.atomic_write = flaky
    try:
        with pytest.raises(PromoteError) as ei:
            run(
                env.promoter.confirm(
                    session(), PromoteConfirmRequest(plan_id=pid, force=True, start_build=False)
                )
            )
    finally:
        pm.atomic_write = real_atomic
    assert ei.value.code == "promote_write_failed"
    assert spec.read_text(encoding="utf-8") == "ESKİ"
    if sys.platform != "win32":  # Windows: POSIX mod bitleri yok (ADR-014 D6)
        assert st.S_IMODE(spec.stat().st_mode) == 0o600  # mod korundu
    assert not [p for p in spec.parent.iterdir() if p.name.startswith(".tasarim")]  # tmp artığı yok


def test_force_overwrite_too_large_backup_refused(env: Env) -> None:
    import aios_daemon.session.promoter as pm

    repo = env.work / "repo"
    make_repo(repo)
    (repo / ".aios/specs").mkdir(parents=True)
    spec = repo / ".aios/specs/tasarim.md"
    big = "x" * (pm.MAX_BACKUP_BYTES + 1)
    spec.write_text(big, encoding="utf-8")
    pid = _plan(env, repo, register_project=False)
    with pytest.raises(PromoteError) as ei:
        run(
            env.promoter.confirm(
                session(), PromoteConfirmRequest(plan_id=pid, force=True, start_build=False)
            )
        )
    assert ei.value.code == "backup_too_large"
    assert spec.read_text(encoding="utf-8") == big  # dokunulmadı
    assert not (repo / ".aios/project.yaml").exists()  # önce yazılanlar geri alındı
