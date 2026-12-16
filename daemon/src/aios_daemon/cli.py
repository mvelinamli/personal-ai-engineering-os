"""``aios`` komut satırı (ADR-009 D2/D7): ``doctor``, ``init``, ``bootstrap``, ``serve``.

En üst giriş katmanıdır: ``system/``, ``config/``, ``contracts/``, ``osutil/`` import eder;
``api/``, ``core/``, ``session/`` import ETMEZ ve hiçbir modül bunu import etmez.
``aios serve`` daemon'u
``os.execv(sys.executable, [sys.executable, "-m", "aios_daemon.api", ...])`` ile başlatır
(``runpy`` yok, ``api`` import edilmez). Hiçbir komut LLM çağırmaz (0 token).

Çıkış kodları: ``doctor`` 0 ready / 1 degraded / 2 blocked; ``init``/``bootstrap`` başarı 0,
doğrulama/izin hatası 2; kullanım hatası 2 (argparse).
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import TextIO

from aios_daemon.contracts.system import (
    BootstrapResult,
    DoctorReport,
    ProjectInitRequest,
    ProjectInitResult,
)
from aios_daemon.system.bootstrap import bootstrap as run_bootstrap
from aios_daemon.system.doctor import run_doctor
from aios_daemon.system.initializer import InitError, init_project
from aios_daemon.system.ports import HttpxProbe, ShutilWhich, SubprocessRunner
from aios_daemon.system.providers import detect_default_providers, make_probe
from aios_daemon.system.report import exit_code

EXIT_OK = 0
EXIT_ERROR = 2

DoctorFn = Callable[[], Awaitable[DoctorReport]]
InitFn = Callable[[ProjectInitRequest], ProjectInitResult]
BootstrapFn = Callable[[], BootstrapResult]
ExecFn = Callable[[str, list[str]], object]

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_COLORS = {"pass": "\x1b[32m", "warn": "\x1b[33m", "fail": "\x1b[31m"}
_LABELS = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}
_OVERALL_COLORS = {"ready": "\x1b[32m", "degraded": "\x1b[33m", "blocked": "\x1b[31m"}


def color_enabled(stream: TextIO, env: Mapping[str, str]) -> bool:
    """Renk yalnız tty'de ve ``NO_COLOR`` (boş olmayan) yokken, ``TERM=dumb`` değilken."""
    if env.get("NO_COLOR"):
        return False
    if env.get("TERM") == "dumb":
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty()) if callable(isatty) else False


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{_RESET}" if color else text


def render_report(report: DoctorReport, *, color: bool) -> str:
    """Doctor raporunu tablo olarak biçimler: durum, kimlik, ayrıntı; ipucu bir alt satırda."""
    width = max((len(c.id) for c in report.checks), default=0)
    lines: list[str] = []
    for c in report.checks:
        tag = _paint(f"[{_LABELS[c.status]}]", _COLORS[c.status], color)
        detail = c.detail.replace("\n", " ")
        lines.append(f"{tag} {c.id.ljust(width)}  {detail}")
        if c.fix_hint:
            hint = _paint(f"fix: {c.fix_hint}", _DIM, color)
            lines.append(f"{' ' * 7}{' ' * width}  {hint}")
    overall = _paint(report.overall_status, _BOLD + _OVERALL_COLORS[report.overall_status], color)
    lines.append("")
    lines.append(f"Overall status: {overall} (exit code {exit_code(report)})")
    return "\n".join(lines)


async def _default_doctor() -> DoctorReport:
    return await run_doctor(
        home=Path.home(),
        env=dict(os.environ),
        runner=SubprocessRunner(),
        http=HttpxProbe(),
        which=ShutilWhich(),
    )


DOCTOR_TIMEOUT_SEC = 30.0  # API'deki gibi toplam üst sınır (takılan sonda/ağ kontrolü)


def _cmd_doctor(args: argparse.Namespace, doctor: DoctorFn | None) -> int:
    run = doctor or _default_doctor

    async def go() -> DoctorReport:
        return await asyncio.wait_for(run(), DOCTOR_TIMEOUT_SEC)

    try:
        report = asyncio.run(go())
    except TimeoutError:
        print(
            f"aios doctor: diagnosis did not finish within {DOCTOR_TIMEOUT_SEC:g} s (timeout)",
            file=sys.stderr,
        )
        return 2
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(render_report(report, color=color_enabled(sys.stdout, os.environ)))
    return exit_code(report)


def _print_list(title: str, items: Sequence[str]) -> None:
    if items:
        print(f"{title}:")
        for item in items:
            print(f"  - {item}")


def _cmd_init(args: argparse.Namespace, init: InitFn | None) -> int:
    path = os.path.abspath(os.path.expanduser(args.path))
    req = ProjectInitRequest(
        project_path=path, init_git_if_missing=args.git, overwrite=args.overwrite
    )
    try:
        result = (init or init_project)(req)
    except InitError as exc:
        print(f"aios init failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return EXIT_ERROR
    if args.json:
        print(result.model_dump_json(indent=2))
        return EXIT_OK
    print(f"Proje: {result.project_name} ({result.detected_language})")
    if result.git_initialized:
        print("git repository initialized (no commit made)")
    _print_list("Written", result.created_files)
    _print_list("Skipped (already exists)", result.skipped_files)
    _print_list("Gates", result.detected_gates)
    for hint in result.hints:
        print(f"hint: {hint}")
    return EXIT_OK


def _bootstrap_detected() -> BootstrapResult:
    """Makinedeki codex/agy'yi (0 token) bulup varsayılan zinciri onlarla üretir."""

    async def detect() -> list[str]:
        probe = await make_probe(
            home=Path.home(),
            env=dict(os.environ),
            runner=SubprocessRunner(),
            http=HttpxProbe(),
            which=ShutilWhich(),
        )
        return await asyncio.wait_for(detect_default_providers(probe), 60.0)

    try:
        found = asyncio.run(detect())
    except Exception:  # tespit kurulumu engellemez
        found = []
    return run_bootstrap(providers=found)


def _cmd_bootstrap(args: argparse.Namespace, boot: BootstrapFn | None) -> int:
    result = (boot or _bootstrap_detected)()
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        _print_list("Written", result.created_files)
        _print_list("Skipped (already exists)", result.skipped_files)
        for hint in result.hints:
            print(f"hint: {hint}")
        if not result.created_files and not result.blocked:
            print("setup complete: no missing files")
    return EXIT_ERROR if result.blocked else EXIT_OK


def _cmd_serve(args: argparse.Namespace, execv: ExecFn | None) -> int:
    argv = [sys.executable, "-m", "aios_daemon.api", *args.daemon_args]
    try:
        (execv or os.execv)(sys.executable, argv)
    except OSError as exc:
        print(f"daemon failed to start: {exc.strerror or exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK  # gerçek execv dönmez; yalnız sahte (test) çağrıda ulaşılır


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aios", description="aios — diagnosis and startup")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser(
        "doctor", help="system diagnosis (exit 0 ready / 1 degraded / 2 blocked)"
    )
    doctor.add_argument("--json", action="store_true", help="DoctorReport JSON output")
    init = sub.add_parser("init", help="prepare a git repository as an aios project")
    init.add_argument("path", nargs="?", default=".", help="project directory (default: .)")
    init.add_argument("--git", action="store_true", help="git deposu yoksa `git init` yap")
    init.add_argument("--overwrite", action="store_true", help="project.yaml/context.md ez")
    init.add_argument("--json", action="store_true", help="ProjectInitResult JSON output")
    boot = sub.add_parser("bootstrap", help="create the missing ~/.aios layout and config")
    boot.add_argument("--json", action="store_true", help="BootstrapResult JSON output")
    serve = sub.add_parser("serve", help="start the daemon (python -m aios_daemon.api)")
    serve.add_argument(
        "daemon_args", nargs=argparse.REMAINDER, help="arguments passed to the daemon"
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    doctor: DoctorFn | None = None,
    init: InitFn | None = None,
    bootstrap: BootstrapFn | None = None,
    execv: ExecFn | None = None,
) -> int:
    """Giriş noktası. Keyword argümanlar yalnız testler içindir (sahte portlar/yürütücüler)."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["serve"]:  # argparse REMAINDER `--seçenek` ile başlayan argümanları yutmaz
        return _cmd_serve(argparse.Namespace(daemon_args=raw[1:]), execv)
    args = _parser().parse_args(raw)
    if args.command == "doctor":
        return _cmd_doctor(args, doctor)
    if args.command == "init":
        return _cmd_init(args, init)
    if args.command == "bootstrap":
        return _cmd_bootstrap(args, bootstrap)
    return _cmd_serve(args, execv)


if __name__ == "__main__":
    raise SystemExit(main())
