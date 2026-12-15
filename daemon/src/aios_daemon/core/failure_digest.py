"""Kontrol döngüsü K3: kapı hatalarını 0 tokenla sıkıştırır ve parmak izi üretir.

Sıra: (1) deterministik ayrıştırıcı → (2) ayrışmazsa son satırlar (`compressor="tail"`).
`needs_llm_compression()` True dönerse orkestratör özeti yerel modele yeniden yazdırabilir;
parmak izi değişmez. Bu modül I/O ve LLM çağrısı yapmaz.
"""

import hashlib
import re
from collections.abc import Set
from dataclasses import dataclass

from aios_daemon.contracts.control import FailureDigest, FailureSource

MAX_SUMMARY_LINES = 15
TAIL_LINES = 40
_SUMMARY_CHARS = 1500
_INFRA_EXIT_CODES = frozenset({126, 127})
_INFRA_MARKERS = ("command not found", "No such file or directory", "Permission denied")


@dataclass(frozen=True)
class ParsedError:
    file: str
    key: str  # satır numarasız kimlik: baseline karşılaştırması ve parmak izi için
    display: str


_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # ruff çıktısı → src/a.py:12:5: F401 `os` imported but unused
    ("ruff", re.compile(r"^(?P<file>[^\s:]+\.\w+):\d+:\d+: (?P<code>[A-Z]+\d+) (?P<msg>.+)$")),
    # pyright çıktısı → /abs/src/a.py:12:5 - error: Type "int" is not assignable ...
    ("pyright", re.compile(r"^\s*(?P<file>\S+\.\w+):\d+:\d+ - error: (?P<msg>.+)$")),
    # tsc çıktısı → src/a.ts(12,5): error TS2322: Type 'x' is not assignable ...
    ("tsc", re.compile(r"^(?P<file>\S+\.\w+)\(\d+,\d+\): error (?P<code>TS\d+): (?P<msg>.+)$")),
    # pytest -rA / -q kısa özeti çıktısı → FAILED tests/test_a.py::test_x - AssertionError: ...
    (
        "pytest",
        re.compile(r"^(?:FAILED|ERROR) (?P<file>[^\s:]+)::(?P<test>\S+)(?: - (?P<msg>.+))?$"),
    ),
]

_VOLATILE = re.compile(r"\d+|0x[0-9a-f]+|'[^']*'|\"[^\"]*\"")


def _normalize(msg: str) -> str:
    return _VOLATILE.sub("_", msg.strip().lower())[:120]


def parse_errors(log: str) -> list[ParsedError]:
    seen: set[str] = set()
    errors: list[ParsedError] = []
    for line in log.splitlines():
        for tool, rx in _PATTERNS:
            m = rx.match(line)
            if not m:
                continue
            g = m.groupdict()
            if tool == "pytest":
                key = f"pytest:{g['file']}::{g['test']}"
            elif g.get("code"):
                key = f"{tool}:{g['file']}:{g['code']}:{_normalize(g['msg'])}"
            else:
                key = f"{tool}:{g['file']}:{_normalize(g['msg'])}"
            if key not in seen:
                seen.add(key)
                errors.append(ParsedError(g["file"], key, line.strip()[:200]))
            break
    return errors


def fingerprint(source: FailureSource, keys: Set[str] | list[str]) -> str:
    h = hashlib.sha1(source.encode())
    for k in sorted(keys):
        h.update(b"\n" + k.encode())
    return h.hexdigest()[:16]


def is_infra_failure(exit_code: int | None, log: str) -> bool:
    """Komut bulunamadı / zaman aşımı (exit_code=None): model hatası değil."""
    if exit_code is None or exit_code in _INFRA_EXIT_CODES:
        return True
    head = log[:2000]
    return exit_code != 0 and not parse_errors(log) and any(m in head for m in _INFRA_MARKERS)


def digest_gate_failure(
    check_name: str,
    log: str,
    exit_code: int | None,
    baseline_keys: Set[str] = frozenset(),
) -> FailureDigest | None:
    """Başarısız kapı çıktısını özetler.

    `None` dönerse tüm hatalar taban (baseline) commit'te zaten vardı: kapı geçti sayılır.
    """
    if is_infra_failure(exit_code, log):
        tail = "\n".join(log.strip().splitlines()[-MAX_SUMMARY_LINES:])
        return FailureDigest(
            source="infra",
            fingerprint=fingerprint("infra", [check_name, str(exit_code)]),
            summary=f"[{check_name}] infrastructure error (exit={exit_code})\n{tail}"[
                -_SUMMARY_CHARS:
            ],
            compressor="tail",
        )

    errors = parse_errors(log)
    if errors:
        new = [e for e in errors if e.key not in baseline_keys]
        if not new:
            return None
        shown = new[: MAX_SUMMARY_LINES - 1]
        lines = [f"[{check_name}] {len(new)} new error(s)"] + [e.display for e in shown]
        if len(new) > len(shown):
            lines.append(f"... (+{len(new) - len(shown)} more error(s))")
        return FailureDigest(
            source="gate",
            fingerprint=fingerprint("gate", {e.key for e in new}),
            summary="\n".join(lines)[:_SUMMARY_CHARS],
            focus_files=sorted({e.file for e in new}),
            compressor="deterministic",
        )

    tail_lines = log.strip().splitlines()[-TAIL_LINES:]
    return FailureDigest(
        source="gate",
        fingerprint=fingerprint("gate", [check_name, *(_normalize(x) for x in tail_lines[-5:])]),
        summary=(f"[{check_name}] unparseable output (last lines)\n" + "\n".join(tail_lines))[
            -_SUMMARY_CHARS:
        ],
        compressor="tail",
    )


def needs_llm_compression(digest: FailureDigest) -> bool:
    return digest.source == "gate" and digest.compressor == "tail"
