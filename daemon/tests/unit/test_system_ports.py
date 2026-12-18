import asyncio
import os
import sys
from pathlib import Path

import httpx
import pytest

from aios_daemon.system.ports import (
    HTTP_BODY_MAX_BYTES,
    CommandResult,
    HttpxProbe,
    ProbeError,
    ShutilWhich,
    SubprocessRunner,
)


def _run(argv: list[str], timeout: float = 10.0) -> CommandResult:
    return asyncio.run(SubprocessRunner().run(argv, timeout=timeout))


def test_runner_separates_streams_and_rc() -> None:
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    res = _run([sys.executable, "-c", code])
    assert res.returncode == 3 and not res.ok and not res.timed_out
    assert res.stdout.strip() == "out"
    assert res.stderr.strip() == "err"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="os.kill(pid, 0) Windows'ta CTRL_C_EVENT gönderir (ADR-014 D8)",
)
def test_runner_timeout_kills_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    code = f"import os,time; open({str(pidfile)!r},'w').write(str(os.getpid())); time.sleep(30)"
    res = _run([sys.executable, "-c", code], timeout=1.0)
    assert res.timed_out and res.returncode is None
    pid = int(pidfile.read_text(encoding="utf-8"))
    import os

    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_runner_missing_binary_is_127_not_exception() -> None:
    res = _run(["/nonexistent/aios-yok-ikili"])
    assert res.returncode == 127 and not res.ok


def _probe(handler: httpx.MockTransport) -> HttpxProbe:
    return HttpxProbe(transport=handler)


def test_http_get_ok_and_headers() -> None:
    seen: dict[str, str] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["x"] = req.headers.get("x-test", "")
        return httpx.Response(200, json={"a": 1})

    res = asyncio.run(
        _probe(httpx.MockTransport(handler)).get(
            "http://127.0.0.1:1/x", timeout=1, headers={"x-test": "v"}
        )
    )
    assert res.status == 200 and '"a"' in res.body and seen["x"] == "v"


def test_http_non_200_and_no_redirect_follow() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://evil/"})

    res = asyncio.run(_probe(httpx.MockTransport(handler)).get("http://127.0.0.1:1/", timeout=1))
    assert res.status == 302


def test_http_body_truncated() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (HTTP_BODY_MAX_BYTES * 3))

    res = asyncio.run(_probe(httpx.MockTransport(handler)).get("http://127.0.0.1:1/", timeout=1))
    assert len(res.body) == HTTP_BODY_MAX_BYTES


def test_http_errors_become_probe_error() -> None:
    def refuse(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret-detail")

    with pytest.raises(ProbeError) as ei:
        asyncio.run(_probe(httpx.MockTransport(refuse)).get("http://127.0.0.1:1/", timeout=1))
    assert str(ei.value) == "ConnectError"

    def slow(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("t")

    with pytest.raises(ProbeError):
        asyncio.run(_probe(httpx.MockTransport(slow)).get("http://127.0.0.1:1/", timeout=1))


def test_which_uses_given_path(tmp_path: Path) -> None:
    # Windows'ta `which` PATHEXT uzantılı dosya arar (uzantısız dosya çalıştırılabilir sayılmaz).
    exe = tmp_path / ("tool-x.cmd" if sys.platform == "win32" else "tool-x")
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    which = ShutilWhich()
    found = which("tool-x", str(tmp_path))
    assert found is not None and os.path.normcase(found) == os.path.normcase(str(exe))
    assert which("tool-x", "/nonexistent-dir") is None


def test_http_client_ignores_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    seen: dict[str, object] = {}
    real = httpx.AsyncClient

    def spy(*args: object, **kwargs: object) -> httpx.AsyncClient:
        seen.update(kwargs)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "AsyncClient", spy)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="ok")

    res = asyncio.run(_probe(httpx.MockTransport(handler)).get("http://127.0.0.1:1/", timeout=1))
    assert res.status == 200 and seen["trust_env"] is False
