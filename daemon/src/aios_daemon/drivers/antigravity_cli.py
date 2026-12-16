"""Google Antigravity CLI (``agy``) sürücüsü (ADR-011 D2).

Gemini CLI kişisel Google hesaplarına hizmet vermeyi bıraktı (2026-06-18); halefi Antigravity
CLI'dır.
Bu sürücü ``google_cli.py``'nin yerine geçmez: ücretli API anahtarı kullanan ``google_gemini_cli``
aynen çalışır.

Güvenlik modeli. ``agy``'nin BELGELENMİŞ katı salt-okunur kipi ve cwd bayrağı yoktur; başsız ``-p``
kipinde onaylanmayan eylemler "yumuşak reddedilir" (çıkış kodu 0, stderr'de bildirim). Bu yüzden
sürücü:

* yalnız okuma rollerinde (planner/verifier/architect/triage/oturumlar) çalışır; ``workspace_write``
  reddedilir (``can_edit_files=False``);
* ``text_only``: süreç cwd'si her çağrıda TAZE BOŞ bir geçici dizindir (okunacak/yazılacak repo
  dosyası yok);
* ``read_only``: çalışma ağacında çalışır; çağrıdan ÖNCE ve SONRA anlık görüntü (``git status`` +
  ``git diff HEAD`` + izlenmeyen dosyaların boyut/mtime'ı) alınır; fark varsa çağrı politika ihlali
  (``crash``, ayrıntı ``policy violation``) olarak başarısız sayılır. SINIRLAR: git'in yok saydığı
  dosyalardaki değişiklikler yalnız üst düzey girdi boyut/mtime'ı (``--ignored=matching``) kadar
  görülür; çalışma ağacı DIŞINA yazmalar algılanmaz; kullanıcının çağrı sürerken yaptığı eşzamanlı
  düzenleme yanlış ihlal tetikleyebilir; git başarısız/zaman aşımı olursa anlık görüntü güvenilmez
  sayılır ve ihlal bildirilmez (uyarı günlüğü + ``error_detail`` notu);
* ``--dangerously-skip-permissions`` ya da "her zaman ilerle" kipini ASLA geçirmez: komut şablonu
  yalnız ``-m/--model``, ``-o/--output-format``, ``-p/--prompt`` yuvalarına izin verir
  (``contracts.config.command_template_errors``);
* ``google_cli``'nin çalışma alanı tehlike denetimini (``workspace_hazards``) ve ortam
  temizliğini (``GEMINI_STRIPPED_ENV``) yeniden kullanır; ``GEMINI_API_KEY`` korunur.

İSTEM TESLİMİ (agy 1.5.32 gerçek sınaması, ADR-011 değişikliği 2026-12-16): ``agy -p`` stdin'i YOK
SAYAR; istemin tamamı ``-p`` değeri olarak argv'ye girer (``{prompt}``), stdin kullanılmaz.
``MAX_PROMPT_ARG_BYTES`` aşılırsa çağrı açık iletiyle ``crash`` olur (sessiz kesme yok).

DOĞRULANMADI (hepsi ``command_template``/``parser_mode`` ile geçersiz kılınabilir):
JSON zarfı alanları (``conversation_id``, ``status``, ``response``, ``error``,
``duration_seconds``, ``num_turns``, ``usage``); stream-json olayları (``init``, ``step_update``,
``result``); hata metinleri ve çıkış kodları; yetkisiz modelde çıkış 1. Ayrıştırıcılar bilinmeyen
olay/alanları atlar.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from aios_daemon.contracts.config import (
    ANTIGRAVITY_DEFAULT_COMMAND_TEMPLATE,
    GOOGLE_MODEL_ID_RE,
    ParserMode,
    command_template_errors,
)
from aios_daemon.contracts.drivers import (
    PROMPT_TOO_LARGE_PREFIX,
    AdapterCapabilities,
    ErrorKind,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
    QuotaScope,
)
from aios_daemon.drivers.base import (
    EventCallback,
    ProviderAdapter,
    apply_schema_check,
    extract_json,
)
from aios_daemon.drivers.google_cli import (
    GEMINI_PATH_ENV,
    GEMINI_STRIPPED_ENV,
    HEALTH_CHECK_CWD,
    WORKSPACE_HAZARD_NAMES,
    Usage,
    classify_error,
    keep_path_env,
    parse_json,
    retry_delay_seconds,
    usage_from_stats,
    workspace_hazards,
)
from aios_daemon.osutil import proc

OUTPUT_FORMATS: dict[ParserMode, str] = {
    "stream_json": "stream-json",
    "json": "json",
    "text": "text",
}
# DOĞRULANMADI: agy'nin cwd'den yükleyebileceği proje ayar dizinleri (gemini listesine ek).
AGY_EXTRA_HAZARD_NAMES: tuple[str, ...] = (".antigravity", ".agy")
FORCED_ENV: dict[str, str] = {"NO_COLOR": "1"}
LOGIN_HINT = "run `agy login` (or `agy login --no-browser`) in a terminal"
_DETAIL_MAX = 2000
log = logging.getLogger(__name__)
_WALK_LIMIT = 50_000
_GIT_OUT_CAP = 16 * 1024 * 1024
_GIT_TIMEOUT = 30.0
_IGNORED_CHILD_LIMIT = 200

_AGY_AUTH_RE = re.compile(
    r"not (?:signed|logged)[ -]?in|sign[ -]?in required|login required|unauthenticated|"
    r"agy login|please (?:sign|log) ?in|credentials? (?:expired|missing|invalid)",
    re.IGNORECASE,
)
_UNKNOWN_MODEL_RE = re.compile(
    r"unknown model|invalid model|unsupported model|no such model|"
    r"model [\"'`]?[\w./:-]+[\"'`]? (?:was )?(?:not found|is not available|not supported)",
    re.IGNORECASE,
)


# agy istemi argv'den alır (stdin'i yok sayar; agy 1.5.32 sınaması). Linux tek argüman sınırı
# (MAX_ARG_STRLEN) 128 KiB'dir; bunun altında kalmak için bayt üst sınırı. Aşan istem SESSİZCE
# kesilmez: `crash` + açık ileti (yönlendirme yedeğe geçer).
MAX_PROMPT_ARG_BYTES = 100_000


def build_command(
    binary: str,
    model: str,
    parser_mode: ParserMode,
    template: Sequence[str] | None = None,
    prompt: str = "",
) -> list[str]:
    """Şablonu biçimler (saf). Sürücü ek güvenlik bayrağı eklemez: onay kipi agy varsayılanıdır
    ve şablon dilbilgisi başka bayrağa izin vermez."""
    tpl = list(template) if template is not None else list(ANTIGRAVITY_DEFAULT_COMMAND_TEMPLATE)
    # `{prompt}` ayrı biçimlenir: istem metnindeki süslü parantezler biçimleyiciyi bozmasın.
    values = {"binary": binary, "model": model, "output_format": OUTPUT_FORMATS[parser_mode]}
    return [prompt if part == "{prompt}" else part.format(**values) for part in tpl]


def classify_agy_error(
    text: str, exit_code: int | None = None
) -> tuple[ErrorKind, QuotaScope | None, str]:
    """(tür, kota kapsamı, kullanıcıya ipucu). Kota > kimlik > bilinmeyen model > crash."""
    kind, scope = classify_error(text, exit_code)
    if kind == "quota_limit":
        return kind, scope, ""
    if kind == "auth_error" or _AGY_AUTH_RE.search(text):
        return "auth_error", None, LOGIN_HINT
    if _UNKNOWN_MODEL_RE.search(text):
        return "crash", None, "unknown model; list the valid ones with `agy models`"
    return "crash", None, ""


def _as_dict(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _error_text(err: Any) -> str:
    if isinstance(err, dict):
        e = _as_dict(err)
        parts = [e.get("type"), e.get("code"), e.get("message")]
        return " ".join(str(p) for p in parts if p not in (None, ""))
    return "" if err is None else str(err)


def _result_text(obj: dict[str, Any]) -> str | None:
    for key in ("response", "result", "text", "output"):
        v = obj.get(key)
        if isinstance(v, str):
            return v
    return None


def _stream_result(stdout: str) -> tuple[dict[str, Any] | None, str]:
    """stream-json: (son ``result`` olayı, birikmiş ``step_update`` metni). Bozuk satır atlanır."""
    result: dict[str, Any] | None = None
    steps: list[str] = []
    for line in stdout.splitlines():
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            raw: Any = json.loads(text)
        except ValueError:
            continue
        obj = _as_dict(raw)
        etype = obj.get("type")
        if etype == "result":
            result = obj
        elif etype == "step_update":
            piece = obj.get("text") or obj.get("content") or obj.get("message")
            if isinstance(piece, str) and piece:
                steps.append(piece)
    return result, "".join(steps)


# --- çalışma ağacı anlık görüntüsü (read_only doğrulaması) ----------------------------------------


async def _git_stream(workdir: Path, *args: str, hasher: Any = None) -> tuple[int | None, bytes]:
    """git çıktısını akışla okur: ``hasher`` verilirse bayt bayt özetlenir (bellekte tutulmaz),
    yoksa en çok ``_GIT_OUT_CAP`` bayt tutulur. Zaman aşımı → ``(None, b"")``."""
    proc_ = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=workdir,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    assert proc_.stdout is not None
    kept = bytearray()

    async def pump() -> None:
        assert proc_.stdout is not None
        while chunk := await proc_.stdout.read(65536):
            if hasher is not None:
                hasher.update(chunk)
            elif len(kept) < _GIT_OUT_CAP:
                kept.extend(chunk[: _GIT_OUT_CAP - len(kept)])

    try:
        await asyncio.wait_for(pump(), timeout=_GIT_TIMEOUT)
        code = await asyncio.wait_for(proc_.wait(), timeout=_GIT_TIMEOUT)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc_.pid, 9)
        with contextlib.suppress(Exception):
            await proc_.wait()
        return None, b""
    return code, bytes(kept)


def _stat_sig(path: Path) -> str:
    try:
        st = os.lstat(path)
    except OSError:
        return "missing"
    return f"{st.st_size}:{st.st_mtime_ns}"


def _dir_children_sig(path: Path) -> str:
    """Yok sayılan dizinin doğrudan çocuklarının boyut/mtime'ı (sınırlı)."""
    try:
        names = sorted(os.listdir(path))[:_IGNORED_CHILD_LIMIT]
    except OSError:
        return ""
    return "".join(f"{n}:{_stat_sig(path / n)}\n" for n in names)


def _walk_snapshot(workdir: Path) -> str:
    h = hashlib.sha256()
    count = 0
    for root, dirs, files in os.walk(workdir):
        dirs[:] = sorted(d for d in dirs if d != ".git")
        for name in sorted(files):
            count += 1
            if count > _WALK_LIMIT:
                h.update(b"truncated")
                return h.hexdigest()
            p = Path(root) / name
            h.update(f"{p.relative_to(workdir)}:{_stat_sig(p)}\n".encode())
    return h.hexdigest()


async def snapshot_worktree(workdir: Path) -> str | None:
    """Çalışma ağacının içerik özeti: git deposunda ``status`` + ``diff HEAD`` (akışla özetlenir) +
    izlenmeyen ve ``--ignored=matching`` üst düzey girdilerin boyut/mtime'ı; git deposu değilse
    dosya ağacı yürüyüşü. Git zaman aşımına uğrar ya da çıktı sınırı aşılırsa ``None`` (GÜVENİLMEZ
    anlık görüntü; çağıran sahte ihlal bildirmez).

    Sınırlar: git'in yok saydığı dosyalardaki değişiklikler yalnız üst düzey girdi boyut/mtime'ı
    kadar görülür; çalışma ağacı dışına yazmalar ve kullanıcının eşzamanlı düzenlemeleri
    (yanlış ihlal tetikleyebilir) ayırt edilemez."""
    try:
        code, status = await _git_stream(
            workdir, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching"
        )
    except OSError:
        code, status = 128, b""  # git yok → dosya ağacı yürüyüşü
    if code is None or len(status) >= _GIT_OUT_CAP:
        return None
    if code != 0:
        return await asyncio.to_thread(_walk_snapshot, workdir)
    h = hashlib.sha256(status)
    try:
        dcode, _ = await _git_stream(workdir, "diff", "HEAD", "--binary", hasher=h)
        if dcode is None:
            return None
        if dcode != 0:  # HEAD yok (ilk commit öncesi): dizin farkı
            h = hashlib.sha256(status)
            dcode, _ = await _git_stream(workdir, "diff", "--binary", hasher=h)
            if dcode != 0:
                return None
    except OSError:
        return None
    for entry in status.split(b"\0"):
        if entry.startswith((b"?? ", b"!! ")):
            rel = entry[3:].decode(errors="replace").rstrip("/")
            h.update(f"{rel}:{_stat_sig(workdir / rel)}\n".encode())
            if entry.startswith(b"!! "):
                h.update(_dir_children_sig(workdir / rel).encode())
    return h.hexdigest()


# --- sürücü --------------------------------------------------------------------------------------


class AntigravityCliAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        *,
        binary: str = "agy",
        models: dict[str, str] | None = None,
        env: Mapping[str, str] | None = None,
        command_template: Sequence[str] | None = None,
        parser_mode: ParserMode = "json",
        now: Callable[[], datetime] | None = None,
        home: Path | None = None,
    ) -> None:
        if command_template is not None:
            errors = command_template_errors(list(command_template), parser_mode, prompt_arg=True)
            if errors:
                raise ValueError(f"provider '{name}': " + "; ".join(errors))
        self.name = name
        self.binary = binary
        self.models = dict(models or {})
        self.env = dict(env) if env is not None else None
        self.command_template = list(command_template) if command_template is not None else None
        self.parser_mode: ParserMode = parser_mode
        self._now = now or (lambda: datetime.now(UTC))
        self._home = home
        self.capabilities = AdapterCapabilities(
            can_edit_files=False,
            # Sandbox'ı sürücü sağlar (boş cwd / sonradan doğrulama), agy değil; oturumlar
            # (ADR-008 D5) read_only/text_only kullanabilsin diye True.
            supports_readonly_sandbox=True,
            supports_json_schema=False,
            reports_exact_tokens=parser_mode != "text",
            model_family="google",
        )

    def _environ(self) -> dict[str, str]:
        env = {**os.environ, **(self.env or {})}
        for key in GEMINI_STRIPPED_ENV:
            env.pop(key, None)
        for key in GEMINI_PATH_ENV:
            if key in env and not keep_path_env(key, env[key]):
                del env[key]
        env.update(FORCED_ENV)
        return env

    def _model_id(self, req: InvokeRequest) -> str:
        return self.models.get(req.model, req.model)

    async def health_check(self) -> bool:
        for flag in ("--version", "--help"):  # DOĞRULANMADI: --version
            try:
                res = await proc.run(
                    [self.binary, flag], HEALTH_CHECK_CWD, timeout=15.0, env=self._environ()
                )
            except OSError:
                return False
            if res.ok:
                return True
        return False

    def workspace_refusal(self, workdir: Path) -> str | None:
        try:
            hazards = workspace_hazards(workdir, self._home)
            hazards += [workdir / n for n in AGY_EXTRA_HAZARD_NAMES if os.path.lexists(workdir / n)]
        except OSError as exc:
            return f"Antigravity rejected: could not inspect the workspace: {exc}"
        if not hazards:
            return None
        listed = ", ".join(str(p) for p in hazards[:5])
        return (
            "Antigravity rejected: the workspace contains project settings/env files the CLI "
            f"could load ({listed}); known names: "
            f"{', '.join((*WORKSPACE_HAZARD_NAMES, *AGY_EXTRA_HAZARD_NAMES))}"
        )

    def _result(
        self,
        model: str,
        kind: ErrorKind,
        detail: str = "",
        *,
        exit_code: int | None = None,
        duration_ms: int = 0,
        raw: str = "",
        usage: Usage | None = None,
        scope: QuotaScope | None = None,
        resets_at: datetime | None = None,
    ) -> InvokeResult:
        u = usage or Usage()
        quota = kind == "quota_limit"
        return InvokeResult(
            provider=self.name,
            model=u.model or model,
            raw_output=raw,
            parsed_json=extract_json(raw) if kind == "none" and raw else None,
            exit_code=exit_code,
            duration_ms=duration_ms,
            tokens_in=u.tokens_in,
            tokens_out=u.tokens_out,
            cached_tokens=u.cached,
            error_kind=kind,
            error_detail=detail[:_DETAIL_MAX],
            quota_scope=scope if quota else None,
            quota_resets_at=resets_at if quota else None,
        )

    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult:
        model = self._model_id(req)
        if req.mode == "workspace_write":
            return self._result(
                model,
                "crash",
                "Antigravity cannot be used in workspace_write mode: it has no documented "
                "read-only/approval guarantee (ADR-011 D2); only read_only/text_only are supported",
            )
        if not GOOGLE_MODEL_ID_RE.fullmatch(model):
            return self._result(model, "crash", f"invalid Antigravity model id: '{model}'")
        try:
            if req.mode == "text_only":
                return await self._text_only(req, model, on_event)
            return await self._read_only(req, model, on_event)
        except Exception as exc:  # sözleşme: invoke asla raise etmez
            return self._result(model, "crash", f"{type(exc).__name__}: {exc}")

    async def _text_only(
        self, req: InvokeRequest, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        scratch = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="aios-agy-"))
        try:
            return await self._run(req, model, scratch, on_event)
        finally:
            await asyncio.to_thread(shutil.rmtree, scratch, True)

    async def _read_only(
        self, req: InvokeRequest, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        if not req.workdir.is_dir():
            return self._result(model, "crash", f"working directory does not exist: {req.workdir}")
        refusal = self.workspace_refusal(req.workdir)
        if refusal is not None:
            return self._result(model, "crash", refusal)
        before = await snapshot_worktree(req.workdir)
        result = await self._run(req, model, req.workdir, on_event)
        after = await snapshot_worktree(req.workdir)
        if before is None or after is None:
            log.warning(
                "antigravity read_only snapshot unreliable (git failed/timed out); "
                "violation check skipped"
            )
            if result.error_kind == "none":
                return result.model_copy(
                    update={
                        "error_detail": "note: read_only worktree snapshot was unreliable; "
                        "violation check skipped"
                    }
                )
            return result
        if before != after:
            return self._result(
                model,
                "crash",
                "policy violation: Antigravity changed the worktree in read_only mode "
                "(the call is rejected; inspect the worktree)",
                exit_code=result.exit_code,
                duration_ms=result.duration_ms,
            )
        return result

    async def _run(
        self, req: InvokeRequest, model: str, cwd: Path, on_event: EventCallback | None
    ) -> InvokeResult:
        prompt = f"{req.system_prompt}\n\n{req.prompt}" if req.system_prompt else req.prompt
        size = len(prompt.encode("utf-8"))
        if size > MAX_PROMPT_ARG_BYTES:
            return self._result(
                model,
                "crash",
                f"{PROMPT_TOO_LARGE_PREFIX}: {size} bytes > {MAX_PROMPT_ARG_BYTES} "
                "(agy takes the prompt as a command-line argument and ignores stdin; "
                "reduce the context or let routing fall back to another provider)",
            )
        if "\x00" in prompt:
            prompt = prompt.replace("\x00", "")  # argv NUL taşıyamaz
        if prompt.startswith("-"):
            prompt = f"\n{prompt}"  # ayrı argv öğesi bayrak sanılmasın
        cmd = build_command(self.binary, model, self.parser_mode, self.command_template, prompt)
        try:
            res = await proc.run(
                cmd,
                cwd,
                timeout=float(req.timeout_sec),
                env=self._environ(),
            )
        except (FileNotFoundError, PermissionError) as exc:
            return self._result(model, "unavailable", f"could not start agy: {exc}")
        if res.timed_out:
            return self._result(
                model,
                "timeout",
                f"did not finish within {req.timeout_sec}s",
                duration_ms=res.duration_ms,
            )
        if self.parser_mode == "stream_json":
            result = self._from_stream(res, model, on_event)
        elif self.parser_mode == "json":
            result = self._from_json(res, model)
        else:
            result = self._from_text(res, model)
        return apply_schema_check(result, req)

    def _failure(
        self,
        res: proc.ProcResult,
        model: str,
        error_text: str,
        *,
        raw: str = "",
        usage: Usage | None = None,
    ) -> InvokeResult:
        stderr = res.stderr.strip()
        search = f"{error_text}\n{stderr}".strip()
        kind, scope, hint = classify_agy_error(search, res.exit_code)
        resets_at: datetime | None = None
        if kind == "quota_limit":
            delay = retry_delay_seconds(search)
            if delay is not None:
                resets_at = self._now() + timedelta(seconds=delay)
        detail = error_text.strip() or stderr or f"exit code {res.exit_code}"
        if hint:
            detail = f"{detail} ({hint})"
        return self._result(
            model,
            kind,
            detail,
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=raw,
            usage=usage,
            scope=scope,
            resets_at=resets_at,
        )

    def _finish(
        self,
        res: proc.ProcResult,
        model: str,
        obj: dict[str, Any],
        text: str | None,
        fallback_text: str = "",
    ) -> InvokeResult:
        usage = usage_from_stats(obj.get("usage") or obj.get("stats"), model)
        status = str(obj.get("status") or "")
        err = obj.get("error")
        body = text if text is not None else fallback_text
        if err or (status and status.lower() not in ("success", "ok", "completed", "done")):
            msg = _error_text(err) or f"status={status}"
            return self._failure(res, model, msg, raw=body, usage=usage)
        if res.exit_code != 0:
            return self._failure(res, model, "", raw=body, usage=usage)
        if text is None and not fallback_text:
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "no response in output",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                usage=usage,
            )
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=body.strip(),
            usage=usage,
        )

    def _from_json(self, res: proc.ProcResult, model: str) -> InvokeResult:
        obj = parse_json(res.stdout)
        if obj is None:
            if res.exit_code != 0:
                return self._failure(res, model, "")
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "no JSON output",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
            )
        return self._finish(res, model, obj, _result_text(obj))

    def _from_stream(
        self, res: proc.ProcResult, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        result, steps = _stream_result(res.stdout)
        if on_event is not None and steps:
            with contextlib.suppress(Exception):
                on_event(NormalizedEvent(kind="message", summary=steps[:200]))
        if result is None:
            if res.exit_code != 0:
                return self._failure(res, model, "")
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "no result event",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
            )
        return self._finish(res, model, result, _result_text(result), steps)

    def _from_text(self, res: proc.ProcResult, model: str) -> InvokeResult:
        if res.exit_code != 0:
            return self._failure(res, model, "")
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=res.stdout.strip(),
        )


__all__ = [
    "AGY_EXTRA_HAZARD_NAMES",
    "LOGIN_HINT",
    "AntigravityCliAdapter",
    "build_command",
    "classify_agy_error",
    "snapshot_worktree",
]
