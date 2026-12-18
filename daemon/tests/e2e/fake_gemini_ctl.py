"""Uçtan uca testler için denetlenebilir sahte ``gemini`` (ADR-006 "Test stratejisi").

``tests/fixtures/bin/fake_gemini.py``'yi saran yürütülebilir bir betik yazar: her çağrı sıradaki
adımı (``queue.json``) uygular ve argv/stdin/cwd'yi ``rec-NNN.json``'a kaydeder. Adım ya bir
``fake_gemini`` senaryosudur (``{"scenario": "stream_quota_daily"}``; fikstürler DOĞRULANMADI)
ya da özel çıktıdır (``{"stdout": …, "stderr": …, "exit": 0}``); ``delay`` saniye bekletir.
Kuyrukta tek adım kalınca o adım tekrarlanır. ``--version`` her zaman başarılıdır.

Ağa çıkılmaz, gerçek gemini çağrılmaz, kullanıcının ``~/.gemini``'sine dokunulmaz (testler
sürücünün ev dizinini ``tmp_path``'e sabitler).
"""

import json
import stat
import sys
from pathlib import Path
from typing import Any

from aios_daemon.drivers.google_cli import GoogleCliAdapter
from aios_daemon.drivers.pool import ProviderPool

FAKE = Path(__file__).resolve().parents[1] / "fixtures" / "bin" / "fake_gemini.py"
PRO = "gemini-2.5-pro"

_WRAPPER = """\
#!{python}
import json, os, runpy, sys, time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", newline="\\n")
sys.stderr.reconfigure(encoding="utf-8", newline="\\n")
CTL = Path({ctl!r})
FAKE = {fake!r}
if sys.argv[1:] == ["--version"]:
    runpy.run_path(FAKE, run_name="__main__")
q_path = CTL / "queue.json"
queue = json.loads(q_path.read_text(encoding="utf-8"))
step = queue.pop(0) if len(queue) > 1 else queue[0]
q_path.write_text(json.dumps(queue), encoding="utf-8")
rec = CTL / "rec-{{:03d}}.json".format(len(list(CTL.glob("rec-*.json"))))
rec.write_text("{{}}", encoding="utf-8")  # sırayı hemen ayır (gecikmeli adımda sayaç kaymasın)
time.sleep(step.get("delay", 0))
if "scenario" in step:
    os.environ["FAKE_GEMINI_SCENARIO"] = step["scenario"]
    os.environ["FAKE_GEMINI_RECORD"] = str(rec)
    runpy.run_path(FAKE, run_name="__main__")
stdin = sys.stdin.buffer.read().decode("utf-8")
data = {{"argv": sys.argv[1:], "stdin": stdin, "cwd": os.getcwd()}}
rec.write_text(json.dumps(data), encoding="utf-8")
sys.stdout.write(step.get("stdout", ""))
sys.stderr.write(step.get("stderr", ""))
sys.exit(step.get("exit", 0))
"""


class FakeGemini:
    def __init__(self, root: Path) -> None:
        self.dir = root / "fake-gemini"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.binary = self.dir / "gemini"
        self.binary.write_text(
            _WRAPPER.format(python=sys.executable, ctl=str(self.dir), fake=str(FAKE)),
            encoding="utf-8",
        )
        self.binary.chmod(self.binary.stat().st_mode | stat.S_IEXEC)
        self.queue({"scenario": "stream_success"})

    def queue(self, *steps: dict[str, Any]) -> None:
        (self.dir / "queue.json").write_text(json.dumps(list(steps)), encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        return [
            json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.dir.glob("rec-*.json"))
        ]


def stream_ok(text: str, model: str = PRO) -> dict[str, Any]:
    """``stream-json`` başarı çıktısı: asistan mesajı ``text`` (DOĞRULANMADI olay şekli, D2)."""
    lines = [
        {"type": "init", "session_id": "s-e2e", "model": model},
        {"type": "message", "role": "assistant", "content": text},
        {
            "type": "result",
            "status": "success",
            "stats": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        },
    ]
    return {"stdout": "".join(json.dumps(x) + "\n" for x in lines), "exit": 0}


def stream_quota(message: str) -> dict[str, Any]:
    """``stream-json`` kota hatası; tür ve ``retry in`` metinden sınıflandırılır (D4)."""
    lines = [
        {"type": "init", "session_id": "s-e2e", "model": PRO},
        {
            "type": "result",
            "status": "error",
            "error": {"type": "FatalApiError", "message": message},
        },
    ]
    return {"stdout": "".join(json.dumps(x) + "\n" for x in lines), "exit": 1}


def pin_home(pool: ProviderPool, provider: str, home: Path) -> GoogleCliAdapter:
    """Kayıt defterinin kurduğu Google bağdaştırıcısının ev dizinini ``home``'a sabitler: yalıtım
    yürüyüşü orada durur, kullanıcı ``~/.gemini``'si hiç okunmaz (yalnız test)."""
    ad = pool._adapters[provider]  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ad, GoogleCliAdapter)
    ad._home = home  # pyright: ignore[reportPrivateUsage]
    return ad
