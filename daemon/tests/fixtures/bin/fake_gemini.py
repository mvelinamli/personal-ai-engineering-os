"""Sahte ``gemini`` ikilisi (ADR-006 "Test stratejisi"); ağa çıkmaz, gerçek CLI'yi çağırmaz.

DOĞRULANMADI: ``tests/fixtures/gemini_*`` dosyalarındaki olay/alan şekilleri, hata metinleri ve
çıkış kodları gerçek gemini (0.73.0) çıktısından alınmadı; ADR-006 D2/D4 varsayımlarıdır ve G
adımındaki ``AIOS_LIVE=1`` canlı smoke testiyle sabitlenir.

Testte ``tmp_path``'e ``#!<sys.executable>`` satırıyla yürütülebilir bir sarmalayıcı yazılır ve
bu dosya ``runpy`` ile çalıştırılır. Ortam değişkenleri:

- ``FAKE_GEMINI_SCENARIO``: aşağıdaki ``SCENARIOS`` adlarından biri (varsayılan stream_success).
- ``FAKE_GEMINI_RECORD``: verilirse argv (``sys.argv[1:]``), stdin, cwd ve ortamın ``GEMINI_``
  ile başlayan değişkenleri + ``NO_COLOR``/``SANDBOX``/``SEATBELT_PROFILE``/``FAKE_GEMINI_*`` bu
  dosyaya JSON olarak yazılır (sürücünün ortam yalıtımını doğrulamak için).
- ``FAKE_GEMINI_PIDFILE``: ``sleep`` senaryosunda açılan torun sürecin PID'i bu dosyaya yazılır
  (zaman aşımında süreç grubunun öldürüldüğünü doğrulamak için).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent

# senaryo → (stdout fikstürü | None, stderr fikstürü | None, çıkış kodu)
SCENARIOS: dict[str, tuple[str | None, str | None, int]] = {
    "stream_success": ("gemini_stream_success.jsonl", "gemini_stderr_noise.txt", 0),
    "stream_delta": ("gemini_stream_delta.jsonl", None, 0),
    "stream_quota_rpm": ("gemini_stream_quota_rpm.jsonl", None, 1),
    "stream_quota_daily": ("gemini_stream_quota_daily.jsonl", None, 1),
    "stream_auth": ("gemini_stream_auth.jsonl", None, 41),
    "stream_model_downgrade": ("gemini_stream_model_downgrade.jsonl", None, 0),
    "stream_noise": ("gemini_stream_noise.jsonl", "gemini_stderr_noise.txt", 0),
    "json_success": ("gemini_json_success.json", None, 0),
    "json_error": ("gemini_json_error.json", None, 1),
    "json_model_downgrade": ("gemini_json_model_downgrade.json", None, 0),
    "text_success": ("gemini_text_success.txt", None, 0),
    "stderr_quota": (None, "gemini_stderr_quota.txt", 1),
    "stderr_auth": (None, "gemini_stderr_auth.txt", 41),
    "stderr_forbidden": (None, "gemini_stderr_forbidden.txt", 1),
    "stderr_json": (None, "gemini_stderr_json.txt", 0),
    "exit_42": (None, None, 42),
    "empty_ok": (None, None, 0),
}


def _record(stdin: str) -> None:
    path = os.environ.get("FAKE_GEMINI_RECORD")
    if not path:
        return
    extra = ("NO_COLOR", "SANDBOX", "SEATBELT_PROFILE")
    data = {
        "argv": sys.argv[1:],
        "stdin": stdin,
        "cwd": os.getcwd(),
        "env": {
            k: v
            for k, v in os.environ.items()
            if k.startswith(("GEMINI_", "FAKE_GEMINI_")) or k in extra
        },
    }
    Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _sleep_forever() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pidfile = os.environ.get("FAKE_GEMINI_PIDFILE")
    if pidfile:
        Path(pidfile).write_text(str(child.pid), encoding="utf-8")
    time.sleep(120)


def main() -> int:
    # Windows/cp1252 yerelinde bile UTF-8: ajan istemi ve fikstür çıktıları baytça aynı kalır.
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8", newline="\n")  # type: ignore[union-attr]
    if sys.argv[1:] == ["--version"]:
        print("0.73.0")
        return 0
    stdin = sys.stdin.buffer.read().decode("utf-8")
    _record(stdin)
    scenario = os.environ.get("FAKE_GEMINI_SCENARIO", "stream_success")
    if scenario == "sleep":
        _sleep_forever()
        return 0
    out, err, code = SCENARIOS[scenario]
    if out is not None:
        sys.stdout.write((FIXTURES / out).read_text(encoding="utf-8"))
        sys.stdout.flush()
    if err is not None:
        sys.stderr.write((FIXTURES / err).read_text(encoding="utf-8"))
        sys.stderr.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
