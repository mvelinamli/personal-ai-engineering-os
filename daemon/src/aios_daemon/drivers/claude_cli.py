"""Claude Code CLI sürücüsü (``claude -p --output-format stream-json``)."""

import contextlib
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from aios_daemon.contracts.drivers import (
    AdapterCapabilities,
    ErrorKind,
    InvokeMode,
    InvokeRequest,
    InvokeResult,
    NormalizedEvent,
)
from aios_daemon.drivers.base import (
    EventCallback,
    ProviderAdapter,
    apply_schema_check,
    classify_error_text,
    extract_json,
)
from aios_daemon.osutil import proc

_LIMIT_RE = re.compile(r"hit your limit|limit reached|usage limit|rate limit", re.IGNORECASE)
_FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
_MODE_FLAGS: dict[InvokeMode, tuple[str, ...]] = {
    "text_only": ("--tools", ""),
    "read_only": ("--tools", "Read,Grep,Glob", "--permission-mode", "dontAsk"),
    "workspace_write": (
        "--tools",
        "Read,Grep,Glob,Edit,Write",
        "--permission-mode",
        "acceptEdits",
    ),
}


def build_command(binary: str, model_id: str, req: InvokeRequest) -> list[str]:
    """``claude`` komut satırı (prompt stdin'den gider; ``--bare`` bilerek yok)."""
    cmd = [
        binary,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        model_id,
        "--no-session-persistence",
        "--strict-mcp-config",
        "--restricted",
        *_MODE_FLAGS[req.mode],
    ]
    if req.system_prompt:
        cmd += ["--append-system-prompt", req.system_prompt]
    if req.output_schema is not None:
        cmd += ["--json-schema", json.dumps(req.output_schema, ensure_ascii=False)]
    if req.stream_text:
        cmd.append("--include-partial-messages")
    if req.deny_read_globs:
        # Değişken uzunluklu seçenek (<tools...>): her kural ayrı argüman; prompt stdin'den
        # gittiği için sonrasında konumsal argüman yok, yine de en sona konur (ADR-008 K2).
        cmd += ["--disallowedTools", *req.deny_read_globs]
    return cmd


def _as_dict(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return cast("list[Any]", value) if isinstance(value, list) else []


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


@dataclass
class StreamState:
    """Akış ayrıştırıcısının biriktirdiği durum."""

    result: dict[str, Any] | None = None
    rate_status: str = "allowed"
    resets_at: datetime | None = None
    texts: list[str] = field(default_factory=list[str])
    stream_text: bool = False
    # message_delta durumu (ADR-008 D10): toplam ofset (hiç sıfırlanmaz, geri gitmez); akmış metin
    # mesaj kimliği -> blok indeksi -> metin. Kimlik bilinmiyorsa "" kullanılır. Mesaj bitince
    # (yeni message_start / result) temizlenir: bellek ve tarama maliyeti sınırlı.
    _offset: int = 0
    _msg_id: str = ""
    _streamed: dict[str, dict[int, str]] = field(default_factory=dict[str, dict[int, str]])
    _consumed: dict[str, set[int]] = field(default_factory=dict[str, set[int]])

    def feed(self, line: str) -> list[NormalizedEvent]:
        """Bir JSONL satırını işler; üretilen olayları döner. Bozuk satır atlanır."""
        text = line.strip()
        if not text:
            return []
        try:
            raw: Any = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(raw, dict):
            return []
        obj = cast("dict[str, Any]", raw)
        kind = obj.get("type")
        if kind == "result":
            self.result = obj
            self._reset_blocks()
            return []
        if kind == "rate_limit_event":
            return self._rate_limit(_as_dict(obj.get("rate_limit_info")))
        if kind == "assistant":
            return self._assistant(
                _as_dict(obj.get("message")), subagent=obj.get("parent_tool_use_id") is not None
            )
        if kind == "stream_event" and self.stream_text and obj.get("parent_tool_use_id") is None:
            return self._stream_event(_as_dict(obj.get("event")), obj.get("api_message_id"))
        return []

    def _reset_blocks(self) -> None:
        self._streamed.clear()
        self._consumed.clear()

    def _stream_event(self, event: dict[str, Any], api_message_id: Any) -> list[NormalizedEvent]:
        etype = event.get("type")
        if etype == "message_start":
            self._reset_blocks()  # yeni mesaj: öncekinin artıkları (bayat anahtarlar) atılır
            self._msg_id = str(_as_dict(event.get("message")).get("id") or "")
            return []
        if etype == "message_stop":
            # Sıfırlama YOK: ``assistant`` satırı message_stop'tan sonra gelebilir; durum yalnız
            # sonraki message_start / result'ta temizlenir (aksi halde metin çift yayılırdı).
            return []
        if etype != "content_block_delta":
            return []
        delta = _as_dict(event.get("delta"))
        if delta.get("type") != "text_delta":
            return []
        chunk = delta.get("text")
        if not isinstance(chunk, str) or not chunk:
            return []
        # Kimlik önceliği: satırın ``api_message_id``'si (message_start düşse/atlansa bile doğru
        # mesaja bağlar), yoksa son message_start, yoksa "" (bilinmiyor).
        if isinstance(api_message_id, str) and api_message_id:
            self._msg_id = api_message_id
        blocks = self._streamed.setdefault(self._msg_id, {})
        index = _int(event.get("index"))
        blocks[index] = blocks.get(index, "") + chunk
        return [self._delta(chunk)]

    def _tail_delta(self, msg_id: str, body: str) -> list[NormalizedEvent]:
        """Tam metin bloğu için eksik kuyruğu delta yapar (akmamışsa tamamı); çift/kayıp yok.

        Aday bloklar: aynı mesaj kimliği; kimliksiz (``""``: ne message_start ne
        ``api_message_id`` görülmüş) bloklar da aday sayılır. İlk tüketilmemiş ve ``body``'nin
        öneki olan blok eşleşir. Önek eşleşmesi yoksa ama tüketilmemiş akmış blok varsa metin akışla
        ÇELİŞİYOR demektir: o blok tüketilir ve HİÇ delta yayılmaz (ofset sözleşmesi: ofset geri
        gitmez, daha önce yayılmış metin geri alınamaz; çelişen tam metin ``message`` olayında ve
        tur sonu ``turn_completed`` yükünde kalır)."""
        if not body:
            return []
        candidates = [
            (mid, i) for mid in dict.fromkeys((msg_id, "")) for i in self._streamed.get(mid, {})
        ]
        pending = [(mid, i) for mid, i in candidates if i not in self._consumed.get(mid, set())]
        pending.sort(key=lambda k: (k[0] != msg_id, k[1]))
        for mid, i in pending:
            streamed = self._streamed[mid][i]
            if body.startswith(streamed):
                self._consumed.setdefault(mid, set()).add(i)
                tail = body[len(streamed) :]
                return [self._delta(tail)] if tail else []
        if pending:
            mid, i = pending[0]
            self._consumed.setdefault(mid, set()).add(i)
            return []
        return [self._delta(body)]

    def _delta(self, chunk: str) -> NormalizedEvent:
        ev = NormalizedEvent(kind="message_delta", summary=chunk, raw_meta={"offset": self._offset})
        self._offset += len(chunk)
        return ev

    def _rate_limit(self, info: dict[str, Any]) -> list[NormalizedEvent]:
        status = str(info.get("status", "allowed"))
        resets = info.get("resetsAt")
        if isinstance(resets, int | float) and not isinstance(resets, bool):
            with contextlib.suppress(OverflowError, OSError, ValueError):
                self.resets_at = datetime.fromtimestamp(resets, UTC)
        if status == "allowed":
            return []
        self.rate_status = status
        return [
            NormalizedEvent(
                kind="warning",
                summary=f"rate limit: {status}",
                raw_meta={"rate_limit_info": info},
            )
        ]

    def _assistant(
        self, message: dict[str, Any], *, subagent: bool = False
    ) -> list[NormalizedEvent]:
        msg_id = str(message.get("id") or self._msg_id)
        events: list[NormalizedEvent] = []
        for item in _as_list(message.get("content")):
            block = _as_dict(item)
            btype = block.get("type")
            if btype == "thinking":
                events.append(
                    NormalizedEvent(kind="thinking", summary=_clip(block.get("thinking")))
                )
            elif btype == "text":
                body = str(block.get("text", ""))
                self.texts.append(body)
                if self.stream_text and not subagent:
                    # Degrade: akmamış blok tam metinle, kısmen akmışsa yalnız kuyrukla tamamlanır.
                    events.extend(self._tail_delta(msg_id, body))
                events.append(NormalizedEvent(kind="message", summary=_clip(body)))
            elif btype == "tool_use":
                name = str(block.get("name", ""))
                tool_input = _as_dict(block.get("input"))
                ev_kind = "file_change" if name in _FILE_TOOLS else "tool_call"
                target = tool_input.get("file_path") or tool_input.get("pattern") or ""
                events.append(
                    NormalizedEvent(
                        kind=ev_kind,
                        summary=f"{name} {target}".strip(),
                        raw_meta={"tool": name, "input": tool_input},
                    )
                )
        return events


def _clip(value: Any, limit: int = 200) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…"


def parse_stream(
    lines: Iterable[str], *, stream_text: bool = False
) -> tuple[StreamState, list[NormalizedEvent]]:
    """Saf yardımcı: tüm satırları işler (testler ve toplu ayrıştırma için)."""
    state = StreamState(stream_text=stream_text)
    events: list[NormalizedEvent] = []
    for line in lines:
        events.extend(state.feed(line))
    return state, events


def _tokens(usage: dict[str, Any]) -> tuple[int, int, int]:
    cache_read = _int(usage.get("cache_read_input_tokens"))
    tokens_in = _int(usage.get("input_tokens")) + _int(usage.get("cache_creation_input_tokens"))
    return tokens_in + cache_read, _int(usage.get("output_tokens")), cache_read


class ClaudeCliAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        *,
        binary: str = "claude",
        models: dict[str, str] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.binary = binary
        self.models = dict(models or {})
        self.env = env
        self.capabilities = AdapterCapabilities(
            can_edit_files=True,
            supports_readonly_sandbox=True,
            supports_json_schema=True,
            reports_exact_tokens=True,
            model_family="anthropic",
        )

    def _environ(self) -> dict[str, str] | None:
        return {**os.environ, **self.env} if self.env is not None else None

    def _model_id(self, req: InvokeRequest) -> str:
        return self.models.get(req.model, req.model)

    async def health_check(self) -> bool:
        try:
            res = await proc.run(
                [self.binary, "--version"], Path.cwd(), timeout=10.0, env=self._environ()
            )
        except OSError:
            return False
        return res.ok

    def _fail(
        self, req: InvokeRequest, kind: ErrorKind, detail: str, exit_code: int | None, ms: int
    ) -> InvokeResult:
        return InvokeResult(
            provider=self.name,
            model=req.model,
            raw_output="",
            exit_code=exit_code,
            duration_ms=ms,
            error_kind=kind,
            error_detail=detail,
        )

    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult:
        try:
            return await self._invoke(req, on_event)
        except Exception as exc:  # sözleşme: invoke asla raise etmez
            return self._fail(req, "crash", f"{type(exc).__name__}: {exc}", None, 0)

    async def _invoke(self, req: InvokeRequest, on_event: EventCallback | None) -> InvokeResult:
        cmd = build_command(self.binary, self._model_id(req), req)
        state = StreamState(stream_text=req.stream_text)

        def on_line(line: str) -> None:
            for ev in state.feed(line):
                if on_event is not None:
                    on_event(ev)

        try:
            res = await proc.run(
                cmd,
                req.workdir,
                timeout=float(req.timeout_sec),
                env=self._environ(),
                stdin=req.prompt.encode("utf-8"),
                on_stdout_line=on_line,
            )
        except (FileNotFoundError, PermissionError) as exc:
            return self._fail(req, "unavailable", f"{type(exc).__name__}: {exc}", None, 0)

        if res.timed_out:
            return self._fail(
                req, "timeout", f"did not finish within {req.timeout_sec}s", None, res.duration_ms
            )
        result = state.result
        stderr = res.stderr.strip()
        if result is None:
            kind = classify_error_text(stderr) or "crash"
            detail = stderr or f"no result event (exit={res.exit_code})"
            return self._fail(req, kind, _clip(detail, 2000), res.exit_code, res.duration_ms)

        text = str(result.get("result") or "")
        tin, tout, cached = _tokens(_as_dict(result.get("usage")))
        base = InvokeResult(
            provider=self.name,
            model=req.model,
            raw_output=text,
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            tokens_in=tin,
            tokens_out=tout,
            cached_tokens=cached,
        )
        is_error = bool(result.get("is_error")) or result.get("subtype") != "success"
        rejected = state.rate_status == "rejected"
        if is_error or rejected:
            kind = self._error_kind(result, text, stderr, rejected)
            resets_at = state.resets_at if kind == "quota_limit" else None
            return base.model_copy(
                update={
                    "error_kind": kind,
                    "error_detail": _clip(text or stderr or str(result.get("subtype")), 2000),
                    "quota_resets_at": resets_at,
                    # ADR-006 D3: sıfırlanma anı bildirildiyse abonelik penceresi, yoksa belirsiz.
                    "quota_scope": "window" if resets_at is not None else None,
                }
            )
        if res.exit_code != 0:
            return base.model_copy(
                update={"error_kind": "crash", "error_detail": _clip(stderr, 2000)}
            )
        structured = result.get("structured_output")
        parsed = _as_dict(structured) if isinstance(structured, dict) else extract_json(text)
        if isinstance(structured, dict) and not text:
            base = base.model_copy(
                update={"raw_output": json.dumps(structured, ensure_ascii=False)}
            )
        return apply_schema_check(base.model_copy(update={"parsed_json": parsed}), req)

    @staticmethod
    def _error_kind(result: dict[str, Any], text: str, stderr: str, rejected: bool) -> ErrorKind:
        if rejected or result.get("api_error_status") == 429 or _LIMIT_RE.search(text):
            return "quota_limit"
        status = result.get("api_error_status")
        if status in (401, 403):
            return "auth_error"
        return classify_error_text(f"{text}\n{stderr}") or "crash"


__all__ = ["ClaudeCliAdapter", "StreamState", "build_command", "parse_stream"]
