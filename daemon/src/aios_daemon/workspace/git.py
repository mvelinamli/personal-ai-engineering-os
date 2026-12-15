"""İnce git sarmalayıcı."""

from pathlib import Path

from aios_daemon.osutil.proc import ProcResult, run

# Çekirdeğin kendi commit'leri kullanıcının git kimliğine ve imzalama ayarına bağlı olmaz.
AIOS_IDENTITY = (
    "-c",
    "user.name=aios",
    "-c",
    "user.email=aios@localhost",
    "-c",
    "commit.gpgsign=false",
)


class GitError(RuntimeError):
    def __init__(self, result: ProcResult) -> None:
        self.result = result
        cmd = " ".join(result.args)
        super().__init__(f"{cmd} → exit {result.exit_code}: {result.stderr.strip()[:500]}")


async def git(
    cwd: Path,
    *args: str,
    check: bool = True,
    timeout: float = 120.0,
    stdin: bytes | None = None,
) -> ProcResult:
    res = await run(("git", *AIOS_IDENTITY, *args), cwd=cwd, timeout=timeout, stdin=stdin)
    if check and not res.ok:
        raise GitError(res)
    return res


async def git_out(cwd: Path, *args: str) -> str:
    return (await git(cwd, *args)).stdout.strip()
