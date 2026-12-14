"""Google Gemini CLI sürücüsü (ADR-006 D1, D2, D4).

argv = [biçimlenmiş şablon[0] (ikili), *GOOGLE_ENFORCED_ARGS, *biçimlenmiş şablon[1:]]; istem ve
sistem istemi yalnız stdin'den gider. Çıktı biçimi ``parser_mode`` ile seçilir (stream_json | json |
text).

DOĞRULANMADI: gemini (0.73.0) olay/alan şekilleri, hata metinleri, çıkış kodları (41/42/53) ve
sessiz model düşürme canlı doğrulanmadı (ADR-006 "Riskler"; G'deki ``AIOS_LIVE=1`` smoke testinde
sabitlenir). Ayrıştırıcılar bilinmeyen olay türlerini/alanları ve JSON olmayan satırları atlar.
"""

import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from aios_daemon.contracts.config import (
    GOOGLE_DEFAULT_COMMAND_TEMPLATE,
    GOOGLE_ENFORCED_ARGS,
    GOOGLE_MODEL_ID_RE,
    ParserMode,
    command_template_errors,
)
from aios_daemon.contracts.drivers import (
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
from aios_daemon.osutil import proc

OUTPUT_FORMATS: dict[ParserMode, str] = {
    "stream_json": "stream-json",
    "json": "json",
    "text": "text",
}

# DOĞRULANMADI: dosya yazan gemini araç adları → NormalizedEvent(file_change).
_FILE_TOOLS = frozenset({"write_file", "replace", "edit", "smart_edit", "write_todos_file"})

# --- D4 hata sınıflandırma tablosu (DOĞRULANMADI; sıra önemlidir) ------------------------------
# Kota sinyali (tür ne olursa olsun).
_QUOTA_RE = re.compile(
    r"\b429\b|RESOURCE_EXHAUSTED|quota|rate[\s_-]?limit|too many requests|usage limit"
    r"|limit reached",
    re.IGNORECASE,
)
# Kısa vadeli hız sınırı (RPM/TPM) → rate.
_RATE_RE = re.compile(
    r"per[\s_-]?minute|\bRPM\b|\bTPM\b|rateLimitExceeded",
    re.IGNORECASE,
)
# Günlük / abonelik penceresi → window.
_WINDOW_RE = re.compile(r"per[\s_-]?day|daily|usage limit|\bRPD\b", re.IGNORECASE)
_AUTH_RE = re.compile(
    r"GEMINI_API_KEY|set an auth method|\blogin\b|\blog in\b|not logged in|\b401\b"
    r"|UNAUTHENTICATED|unauthori[sz]ed|invalid api key|authentication",
    re.IGNORECASE,
)
_FORBIDDEN_RE = re.compile(r"\b403\b|PERMISSION_DENIED", re.IGNORECASE)
# "retryDelay": "23s" / retryDelay: 23.5s / "Please retry in 23.4s" / "retry in 500ms".
_RETRY_RE = re.compile(
    r"retry[_ ]?delay\W{0,4}(\d+(?:\.\d+)?)\s*(ms|s)?\b|retry in\s+(\d+(?:\.\d+)?)\s*(ms|s)?\b",
    re.IGNORECASE,
)
# DOĞRULANMADI: gemini FatalAuthenticationError çıkış kodu. Metin sinyali yoksa yedek olarak.
_AUTH_EXIT_CODES = frozenset({41})
_DETAIL_MAX = 2000


def _as_dict(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _first_int(obj: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        v = _opt_int(obj.get(key))
        if v is not None:
            return v
    return None


def _clip(value: Any, limit: int = 200) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…"


def _norm_model(model: str) -> str:
    return model.removeprefix("models/")


# --- komut ---------------------------------------------------------------------------------------


def build_command(
    binary: str,
    model: str,
    parser_mode: ParserMode,
    template: Sequence[str] | None = None,
) -> list[str]:
    """Şablonu biçimler ve güvenlik argümanlarını ikiliden hemen sonra ekler (saf).

    Şablonun ``command_template_errors`` ile geçerli olduğu varsayılır (yalnız ``{binary}``,
    ``{model}``, ``{output_format}`` yuva değerleri; istem metninde ``{{``/``}}`` düz parantez).
    """
    tpl = list(template) if template is not None else list(GOOGLE_DEFAULT_COMMAND_TEMPLATE)
    values = {"binary": binary, "model": model, "output_format": OUTPUT_FORMATS[parser_mode]}
    formatted = [part.format(**values) for part in tpl]
    return [formatted[0], *GOOGLE_ENFORCED_ARGS, *formatted[1:]]


# --- D4 sınıflandırma ----------------------------------------------------------------------------


def classify_error(text: str, exit_code: int | None = None) -> tuple[ErrorKind, QuotaScope | None]:
    """Hata metnini (hata nesnesi + stderr) ve çıkış kodunu D4 tablosuna göre sınıflandırır.

    Sinyal yoksa ``("crash", None)``. Saf fonksiyon.
    """
    if _QUOTA_RE.search(text):
        if _RATE_RE.search(text):
            return "quota_limit", "rate"
        if _WINDOW_RE.search(text):
            return "quota_limit", "window"
        return "quota_limit", None
    if _AUTH_RE.search(text) or _FORBIDDEN_RE.search(text):
        return "auth_error", None
    if exit_code in _AUTH_EXIT_CODES:
        return "auth_error", None
    return "crash", None


def retry_delay_seconds(text: str) -> float | None:
    """``retryDelay``/"retry in N s" ifadesinden saniye (saf); yoksa None."""
    m = _RETRY_RE.search(text)
    if m is None:
        return None
    number = m.group(1) or m.group(3)
    unit = (m.group(2) or m.group(4) or "s").lower()
    try:
        seconds = float(number)
    except ValueError:
        return None
    return seconds / 1000.0 if unit == "ms" else seconds


def _error_text(err: Any) -> str:
    """``error{type, message, code}`` nesnesini (ya da düz metni) arama metnine çevirir."""
    if isinstance(err, dict):
        e = cast("dict[str, Any]", err)
        parts = [e.get("type"), e.get("status"), e.get("code"), e.get("message"), e.get("details")]
        return " ".join(
            json.dumps(p, ensure_ascii=False) if isinstance(p, dict | list) else str(p)
            for p in parts
            if p not in (None, "")
        )
    return "" if err is None else str(err)


# --- ayrıştırıcılar (D2) -------------------------------------------------------------------------


@dataclass
class Usage:
    tokens_in: int | None = None
    tokens_out: int | None = None
    cached: int | None = None
    model: str | None = None  # istatistiklerden okunan gerçek model (varsa)


def _usage_from_models(models: dict[str, Any], requested: str) -> Usage:
    """``stats.models{<id>{tokens{prompt, candidates, cached, thoughts}}}`` → toplam kullanım.

    Birden çok model (ör. CLI'nin iç yönlendirme modeli) varsa token'lar toplanır; gerçek model,
    istenen model listede varsa odur, yoksa en çok token harcayan modeldir.
    """
    tin = tout = cached = None
    best: tuple[int, str] | None = None
    names: list[str] = []
    for name, entry in models.items():
        tokens = _as_dict(_as_dict(entry).get("tokens"))
        if not tokens:
            continue
        names.append(name)
        prompt = _opt_int(tokens.get("prompt"))
        cand = _opt_int(tokens.get("candidates"))
        thoughts = _opt_int(tokens.get("thoughts"))
        cache = _opt_int(tokens.get("cached"))
        if prompt is not None:
            tin = (tin or 0) + prompt
        if cand is not None or thoughts is not None:
            tout = (tout or 0) + (cand or 0) + (thoughts or 0)
        if cache is not None:
            cached = (cached or 0) + cache
        total = _opt_int(tokens.get("total")) or (prompt or 0) + (cand or 0) + (thoughts or 0)
        if best is None or total > best[0]:
            best = (total, name)
    model: str | None = None
    if requested and any(_norm_model(n) == _norm_model(requested) for n in names):
        model = requested
    elif best is not None:
        model = best[1]
    return Usage(tin, tout, cached, model)


def usage_from_stats(stats: Any, requested: str) -> Usage:
    """Akış ``result.stats`` (düz alanlar) ya da JSON ``stats.models`` biçiminden kullanım."""
    s = _as_dict(stats)
    if not s:
        return Usage()
    flat = Usage(
        tokens_in=_first_int(s, "input_tokens", "input", "prompt_tokens"),
        tokens_out=_first_int(s, "output_tokens", "output", "candidates_tokens"),
        cached=_first_int(s, "cached", "cached_tokens", "cached_input_tokens"),
        model=str(s["model"]) if isinstance(s.get("model"), str) and s.get("model") else None,
    )
    models = _as_dict(s.get("models"))
    if not models:
        return flat
    nested = _usage_from_models(models, requested)
    return Usage(
        tokens_in=flat.tokens_in if flat.tokens_in is not None else nested.tokens_in,
        tokens_out=flat.tokens_out if flat.tokens_out is not None else nested.tokens_out,
        cached=flat.cached if flat.cached is not None else nested.cached,
        model=flat.model or nested.model,
    )


def downgrade_warning(requested: str, actual: str) -> NormalizedEvent:
    return NormalizedEvent(
        kind="warning",
        summary=f"model düşürüldü: {requested} → {actual}",
        raw_meta={"requested_model": requested, "actual_model": actual},
    )


@dataclass
class StreamState:
    """``stream-json`` (JSONL) akışının biriken durumu. Bozuk/bilinmeyen satır atlanır."""

    requested_model: str = ""
    model: str | None = None  # init/stats'tan gerçek model
    result: dict[str, Any] | None = None
    # Asistan metin parçaları: art arda gelen delta parçaları tek parçada birleşir; araç çağrısı
    # ya da tam (delta olmayan) mesaj yeni parça başlatır.
    segments: list[str] = field(default_factory=list[str])
    errors: list[str] = field(default_factory=list[str])
    downgrade_reported: bool = False
    delta_open: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.segments)

    def feed(self, line: str) -> list[NormalizedEvent]:
        text = line.strip()
        if not text.startswith("{"):
            return []
        try:
            raw: Any = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(raw, dict):
            return []
        obj = cast("dict[str, Any]", raw)
        etype = obj.get("type")
        if etype == "init":
            model = obj.get("model")
            return self._set_model(model) if isinstance(model, str) and model else []
        if etype == "message":
            return self._message(obj)
        if etype == "tool_use":
            return [*self._flush_delta(), self._tool_use(obj)]
        if etype == "error":
            msg = _error_text(obj.get("message") or obj.get("error") or "error")
            self.errors.append(msg)
            return [NormalizedEvent(kind="warning", summary=_clip(msg), raw_meta=obj)]
        if etype == "result":
            self.result = obj
            stats_model = usage_from_stats(obj.get("stats"), self.requested_model).model
            new = self._flush_delta()
            if stats_model:
                new += self._set_model(stats_model)
            return new
        return []  # tool_result ve bilinmeyen türler: ilerleme olayı yok

    def _set_model(self, model: str) -> list[NormalizedEvent]:
        self.model = model
        if (
            self.requested_model
            and not self.downgrade_reported
            and _norm_model(model) != _norm_model(self.requested_model)
        ):
            self.downgrade_reported = True
            return [downgrade_warning(self.requested_model, model)]
        return []

    def _message(self, obj: dict[str, Any]) -> list[NormalizedEvent]:
        if obj.get("role") != "assistant":
            return []
        content = obj.get("content")
        if not isinstance(content, str):
            return []
        if obj.get("delta") is True:
            if self.delta_open:
                self.segments[-1] += content
            else:
                self.segments.append(content)
                self.delta_open = True
            return []
        new = self._flush_delta()
        self.segments.append(content)
        return [*new, NormalizedEvent(kind="message", summary=_clip(content))]

    def _flush_delta(self) -> list[NormalizedEvent]:
        """Biriken delta parçasını tek bir ``message`` olayı olarak yayınlar."""
        if not self.delta_open:
            return []
        self.delta_open = False
        return [NormalizedEvent(kind="message", summary=_clip(self.segments[-1]))]

    def _tool_use(self, obj: dict[str, Any]) -> NormalizedEvent:
        name = str(obj.get("tool_name") or obj.get("name") or "")
        params = _as_dict(obj.get("parameters") or obj.get("args") or obj.get("input"))
        target = params.get("file_path") or params.get("path") or params.get("pattern") or ""
        return NormalizedEvent(
            kind="file_change" if name in _FILE_TOOLS else "tool_call",
            summary=f"{name} {target}".strip(),
            raw_meta={"tool": name, "input": params},
        )


def parse_stream(
    lines: Sequence[str], requested_model: str = ""
) -> tuple[StreamState, list[NormalizedEvent]]:
    """Saf yardımcı: tüm satırları işler (testler ve toplu ayrıştırma için)."""
    state = StreamState(requested_model=requested_model)
    events: list[NormalizedEvent] = []
    for line in lines:
        events.extend(state.feed(line))
    return state, events


def parse_json(text: str) -> dict[str, Any] | None:
    """``json`` kipi stdout'u: önce tüm metin, olmazsa son ``{`` ile başlayan satırdan sona kadar,
    olmazsa ``extract_json`` (saf)."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        whole: Any = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        whole = None
    if isinstance(whole, dict):
        return cast("dict[str, Any]", whole)
    lines = stripped.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("{"):
            try:
                tail: Any = json.loads("\n".join(lines[i:]))
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(tail, dict):
                return cast("dict[str, Any]", tail)
    return extract_json(stripped)


def parse_text(text: str) -> str:
    return text.strip()


# --- sürücü --------------------------------------------------------------------------------------


class GoogleCliAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        *,
        binary: str = "gemini",
        models: dict[str, str] | None = None,
        env: Mapping[str, str] | None = None,
        command_template: Sequence[str] | None = None,
        parser_mode: ParserMode = "stream_json",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if command_template is not None:
            errors = command_template_errors(list(command_template), parser_mode)
            if errors:
                raise ValueError(f"sağlayıcı '{name}': " + "; ".join(errors))
        self.name = name
        self.binary = binary
        self.models = dict(models or {})
        self.env = dict(env) if env is not None else None
        self.command_template = list(command_template) if command_template is not None else None
        self.parser_mode: ParserMode = parser_mode
        self._now = now or (lambda: datetime.now(UTC))
        self.capabilities = AdapterCapabilities(
            # K1 (a): plan kipi; kabuk aracının kapatılması canlı doğrulanmadı.
            can_edit_files=False,
            supports_readonly_sandbox=True,
            supports_json_schema=False,  # CLI'de yapılandırılmış çıktı bayrağı yok (D2)
            reports_exact_tokens=parser_mode != "text",
            model_family="google",
        )

    def _environ(self) -> dict[str, str]:
        return {**os.environ, **(self.env or {}), "NO_COLOR": "1"}

    def _model_id(self, req: InvokeRequest) -> str:
        return self.models.get(req.model, req.model)

    async def health_check(self) -> bool:
        try:
            res = await proc.run(
                [self.binary, "--version"], Path.cwd(), timeout=15.0, env=self._environ()
            )
        except OSError:
            return False
        return res.ok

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
            # K1 (a): devre açmaz (crash ∉ yedek türleri); havuz zaten can_edit=False adayı atlar.
            return self._result(
                model,
                "crash",
                "Gemini workspace_write modunda kullanılamaz: yalnız --approval-mode plan "
                "(read_only/text_only) desteklenir; kabuk aracının kapatılması doğrulanmadı",
            )
        if not GOOGLE_MODEL_ID_RE.fullmatch(model):
            return self._result(model, "crash", f"geçersiz Gemini model kimliği: '{model}'")
        if not req.workdir.is_dir():
            # Eksik cwd de FileNotFoundError verir; ikili yok (unavailable) sanılıp devre açılmasın.
            return self._result(model, "crash", f"çalışma dizini yok: {req.workdir}")
        try:
            return await self._invoke(req, model, on_event)
        except Exception as exc:  # sözleşme: invoke asla raise etmez
            return self._result(model, "crash", f"{type(exc).__name__}: {exc}")

    async def _invoke(
        self, req: InvokeRequest, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        cmd = build_command(self.binary, model, self.parser_mode, self.command_template)
        prompt = f"{req.system_prompt}\n\n{req.prompt}" if req.system_prompt else req.prompt
        state = StreamState(requested_model=model)
        streaming = self.parser_mode == "stream_json"

        def on_line(line: str) -> None:
            if not streaming:
                return
            for ev in state.feed(line):
                if on_event is not None:
                    on_event(ev)

        try:
            res = await proc.run(
                cmd,
                req.workdir,
                timeout=float(req.timeout_sec),
                env=self._environ(),
                stdin=prompt.encode("utf-8"),
                on_stdout_line=on_line,
            )
        except (FileNotFoundError, PermissionError) as exc:
            return self._result(model, "unavailable", f"gemini başlatılamadı: {exc}")

        if res.timed_out:
            return self._result(
                model,
                "timeout",
                f"{req.timeout_sec}s içinde bitmedi",
                duration_ms=res.duration_ms,
                usage=Usage(model=state.model),
            )
        if self.parser_mode == "stream_json":
            result = self._from_stream(res, model, state)
        elif self.parser_mode == "json":
            result = self._from_json(res, model, on_event)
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
        warnings: Sequence[str] = (),
    ) -> InvokeResult:
        """Hata metni (hata nesnesi + stderr; yalnız arama için birleşir) → D4 sonucu.

        Akıştaki ara ``error`` olayları (``warnings``, ör. yeniden denenmiş bir 429) yalnız asıl
        hata + stderr sinyal vermezse aramaya katılır; asıl nedeni gölgelemesinler.
        """
        stderr = res.stderr.strip()
        search = f"{error_text}\n{stderr}".strip()
        kind, scope = classify_error(search, res.exit_code)
        if kind == "crash" and warnings:
            search = "\n".join([search, *warnings]).strip()
            kind, scope = classify_error(search, res.exit_code)
        resets_at: datetime | None = None
        if kind == "quota_limit":
            delay = retry_delay_seconds(search)
            if delay is not None:
                resets_at = self._now() + timedelta(seconds=delay)
        detail = error_text.strip() or stderr or f"çıkış kodu {res.exit_code}"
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

    def _from_stream(self, res: proc.ProcResult, model: str, state: StreamState) -> InvokeResult:
        result = state.result
        if result is None:
            if res.exit_code != 0:
                return self._failure(res, model, "", warnings=state.errors)
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "result olayı yok",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                usage=Usage(model=state.model),
            )
        usage = usage_from_stats(result.get("stats"), model)
        usage.model = state.model or usage.model
        status = str(result.get("status") or "")
        err = result.get("error")
        if (status and status != "success") or err:
            text = _error_text(err) or f"result.status={status}"
            return self._failure(
                res, model, text, raw=state.text, usage=usage, warnings=state.errors
            )
        if res.exit_code != 0:
            return self._result(
                model,
                "crash",
                res.stderr.strip() or f"çıkış kodu {res.exit_code}",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                raw=state.text,
                usage=usage,
            )
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=state.text.strip(),
            usage=usage,
        )

    def _from_json(
        self, res: proc.ProcResult, model: str, on_event: EventCallback | None
    ) -> InvokeResult:
        obj = parse_json(res.stdout)
        if obj is None:
            if res.exit_code != 0:
                return self._failure(res, model, "")
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "JSON çıktı yok",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
            )
        usage = usage_from_stats(obj.get("stats"), model)
        if usage.model and _norm_model(usage.model) != _norm_model(model) and on_event is not None:
            on_event(downgrade_warning(model, usage.model))
        response = obj.get("response")
        raw = response if isinstance(response, str) else ""
        err = obj.get("error")
        if err:
            return self._failure(res, model, _error_text(err), raw=raw, usage=usage)
        if not isinstance(response, str):
            if res.exit_code != 0:
                return self._failure(res, model, "", usage=usage)
            return self._result(
                model,
                "crash",
                res.stderr.strip() or "response alanı yok",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                usage=usage,
            )
        if res.exit_code != 0:
            return self._result(
                model,
                "crash",
                res.stderr.strip() or f"çıkış kodu {res.exit_code}",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                raw=raw,
                usage=usage,
            )
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=raw.strip(),
            usage=usage,
        )

    def _from_text(self, res: proc.ProcResult, model: str) -> InvokeResult:
        if res.exit_code != 0:
            return self._failure(res, model, "")
        return self._result(
            model,
            "none",
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            raw=parse_text(res.stdout),
        )


__all__ = [
    "OUTPUT_FORMATS",
    "GoogleCliAdapter",
    "StreamState",
    "Usage",
    "build_command",
    "classify_error",
    "parse_json",
    "parse_stream",
    "parse_text",
    "retry_delay_seconds",
    "usage_from_stats",
]
