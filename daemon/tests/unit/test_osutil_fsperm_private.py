import errno
import multiprocessing as mp
import os
import stat
from pathlib import Path

import pytest

from aios_daemon.osutil import fsperm
from aios_daemon.osutil.fsperm import ensure_private_dir, write_private_new


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_ensure_private_dir_creates_0700(tmp_path: Path) -> None:
    d = tmp_path / "a" / "b"
    assert ensure_private_dir(d) is None
    assert mode(d) == 0o700


def test_ensure_private_dir_tightens_loose(tmp_path: Path) -> None:
    d = tmp_path / "x"
    d.mkdir(mode=0o755)
    d.chmod(0o755)
    assert ensure_private_dir(d) is None
    assert mode(d) == 0o700


def test_ensure_private_dir_rejects_symlink_and_file(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir(mode=0o755)
    real.chmod(0o755)
    link = tmp_path / "link"
    link.symlink_to(real)
    assert ensure_private_dir(link) is not None
    assert mode(real) == 0o755  # hedef değişmedi
    f = tmp_path / "f"
    f.write_text("x", encoding="utf-8")
    assert ensure_private_dir(f) is not None


def test_write_private_new_creates_0600_and_cleans_tmp(tmp_path: Path) -> None:
    p = tmp_path / "c.yaml"
    assert write_private_new(p, b"one") is True
    assert write_private_new(p, b"two") is False
    assert p.read_bytes() == b"one" and mode(p) == 0o600
    assert [x.name for x in tmp_path.iterdir()] == ["c.yaml"]


def test_write_private_new_custom_mode(tmp_path: Path) -> None:
    p = tmp_path / "c"
    assert write_private_new(p, b"x", mode=0o644)
    assert mode(p) == 0o644


@pytest.mark.parametrize("err", [errno.EPERM, errno.ENOTSUP, errno.EXDEV])
def test_link_failure_falls_back_to_excl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err: int
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise OSError(err, "no link")

    monkeypatch.setattr(os, "link", boom)
    p = tmp_path / "c"
    assert write_private_new(p, b"data") is True
    assert write_private_new(p, b"other") is False
    assert p.read_bytes() == b"data" and mode(p) == 0o600
    assert [x.name for x in tmp_path.iterdir()] == ["c"]


def test_other_link_error_propagates_and_cleans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise OSError(errno.EIO, "io")

    monkeypatch.setattr(os, "link", boom)
    with pytest.raises(OSError):
        write_private_new(tmp_path / "c", b"d")
    assert list(tmp_path.iterdir()) == []


def _worker(path: str, payload: bytes, q: "mp.Queue[bool]") -> None:
    q.put(fsperm.write_private_new(Path(path), payload))


def test_two_processes_exactly_one_writer(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    q: mp.Queue[bool] = ctx.Queue()
    target = tmp_path / "shared"
    procs = [
        ctx.Process(target=_worker, args=(str(target), bytes([65 + i]) * 5000, q)) for i in range(2)
    ]
    for p in procs:
        p.start()
    results = [q.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=60)
    assert sorted(results) == [False, True]
    data = target.read_bytes()
    assert len(data) == 5000 and len(set(data)) == 1
    assert [x.name for x in tmp_path.iterdir()] == ["shared"]


def test_threads_exactly_one_writer(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    target = tmp_path / "t"
    with ThreadPoolExecutor(8) as ex:
        res = [
            f.result()
            for f in [ex.submit(write_private_new, target, bytes([65 + i]) * 100) for i in range(8)]
        ]
    assert res.count(True) == 1
    assert len(set(target.read_bytes())) == 1


@pytest.mark.parametrize("umask", [0o000, 0o022, 0o077])
def test_write_private_new_mode_independent_of_umask(tmp_path: Path, umask: int) -> None:
    old = os.umask(umask)
    try:
        write_private_new(tmp_path / "a", b"x")
        write_private_new(tmp_path / "b", b"x", 0o640)
    finally:
        os.umask(old)
    assert mode(tmp_path / "a") == 0o600
    # umask 0o077 olsa bile istenen mod (0640 değil 0600'e kırpılmış hali) beklenir: chmod uygulanır
    assert mode(tmp_path / "b") == 0o640


def test_excl_fallback_mode_independent_of_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_link(*a: object, **k: object) -> None:
        raise OSError(errno.EPERM, "yok")

    monkeypatch.setattr(os, "link", no_link)
    old = os.umask(0o077)
    try:
        write_private_new(tmp_path / "c", b"x", 0o640)
    finally:
        os.umask(old)
    assert mode(tmp_path / "c") == 0o640
