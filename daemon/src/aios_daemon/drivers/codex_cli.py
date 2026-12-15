"""OpenAI Codex CLI sürücüsü (`codex exec --json`).

DOĞRULANMADI: codex bu makinede kurulu değil; bayraklar ve JSONL olay şekli dokümana
dayanır. Doğrulanmamış her varsayım "DOĞRULANMADI" ile işaretlidir.
"""

import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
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

# DOĞRULANMADI: OpenAI strict yapılandırılmış çıktının desteklemediği anahtarlar.
_UNSUPPORTED_KEYS = frozenset(
    {
        "default",
        "title",
        "examples",
        "maxLength",
        "minLength",
        "pattern",
        "format",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minItems",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
    }
)
_MAP_KEYS = ("properties", "$defs", "definitions")
_LIST_KEYS = ("anyOf", "oneOf", "allOf", "prefixItems")

# DOĞRULANMADI: `-s` değerleri. danger-full-access bilinçli olarak YOK.
_SANDBOX: dict[InvokeMode, str] = {
    "read_only": "read-only",
    "text_only": "read-only",
    "workspace_write": "workspace-write",
}

_ITEM_KIND = {
    "agent_message": "message",
    "reasoning": "thinking",
    "command_execution": "tool_call",
    "file_change": "file_change",
}


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """JSON Schema'yı OpenAI strict moduna uyarlar (saf; girdiyi değiştirmez)."""
    return _strict_node(schema)


def _strict_node(node: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in _UNSUPPORTED_KEYS:
            continue
        if key in _MAP_KEYS and isinstance(value, dict):
            out[key] = {
                k: _strict_node(cast("dict[str, Any]", v)) if isinstance(v, dict) else v
                for k, v in cast("dict[str, Any]", value).items()
            }
        elif key in _LIST_KEYS and isinstance(value, list):
            out[key] = [
                _strict_node(cast("dict[str, Any]", v)) if isinstance(v, dict) else v
                for v in cast("list[Any]", value)
            ]
        elif key in ("items", "not") and isinstance(value, dict):
            out[key] = _strict_node(cast("dict[str, Any]", value))
        else:
            out[key] = value
    props = out.get("properties")
    if out.get("type") == "object" or isinstance(props, dict):
        out["additionalProperties"] = False
        out["required"] = list(cast("dict[str, Any]", props or {}))
        out.setdefault("properties", {})
    return out


def build_command(
    binary: str,
    req: InvokeRequest,
    model: str,
    *,
    schema_path: Path | None,
    last_message_path: Path,
) -> list[str]:
    cmd = [
        binary,
        "exec",
        "--json",
        "--ephemeral",
        "--skip-git-repo-check",
        "-C",
        str(req.workdir),
    ]
    if model:
        cmd += ["-m", model]
    cmd += ["-s", _SANDBOX[req.mode]]
    if schema_path is not None:
        cmd += ["--output-schema", str(schema_path)]
    cmd += ["-o", str(last_message_path), "-"]  # DOĞRULANMADI: "-" = prompt stdin'den
    return cmd


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


@dataclass
class StreamState:
    """JSONL akışının biriken durumu."""

    last_message: str = ""
    error: str = ""
    completed: bool = False
    failed: bool = False
    tokens_in: int = 0
    cached: int = 0
    tokens_out: int = 0
    events: list[NormalizedEvent] = field(default_factory=list[NormalizedEvent])
    stream_text: bool = False
    _offset: int = 0

    def feed(self, line: str) -> list[NormalizedEvent]:
        """Bir satırı işler; yeni NormalizedEvent'leri döner. Bozuk/bilinmeyen → atla."""
        try:
            raw: Any = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(raw, dict):
            return []
        obj = cast("dict[str, Any]", raw)
        etype = obj.get("type")
        new: list[NormalizedEvent] = []
        if etype == "turn.completed":
            self.completed = True
            usage = obj.get("usage")
            if isinstance(usage, dict):
                u = cast("dict[str, Any]", usage)
                self.tokens_in += _int(u.get("input_tokens"))
                self.cached += _int(u.get("cached_input_tokens"))
                self.tokens_out += _int(u.get("output_tokens")) + _int(
                    u.get("reasoning_output_tokens")
                )
        elif etype == "turn.failed":
            self.failed = True
            err = obj.get("error")
            msg = cast("dict[str, Any]", err).get("message") if isinstance(err, dict) else None
            self.error = str(msg or "turn.failed")
        elif etype == "error":
            self.error = str(obj.get("message") or "error")
            new.append(NormalizedEvent(kind="warning", summary=self.error[:200]))
        elif etype == "item.completed":
            item = obj.get("item")
            if isinstance(item, dict):
                it = cast("dict[str, Any]", item)
                kind = _ITEM_KIND.get(str(it.get("type")))
                if kind is not None:
                    text = str(it.get("text") or it.get("command") or it.get("type"))
                    if kind == "message":
                        self.last_message = str(it.get("text") or "")
                        if self.stream_text and self.last_message:
                            # Token delta yok (ADR-008 D10): tam mesaj tek delta (degrade).
                            new.append(
                                NormalizedEvent(
                                    kind="message_delta",
                                    summary=self.last_message,
                                    raw_meta={"offset": self._offset},
                                )
                            )
                            self._offset += len(self.last_message)
                    new.append(
                        NormalizedEvent(kind=cast("Any", kind), summary=text[:200], raw_meta=it)
                    )
        self.events.extend(new)
        return new


def parse_stream(text: str, *, stream_text: bool = False) -> StreamState:
    state = StreamState(stream_text=stream_text)
    for line in text.splitlines():
        state.feed(line)
    return state


class CodexCliAdapter(ProviderAdapter):
    def __init__(
        self,
        name: str,
        *,
        binary: str = "codex",
        models: dict[str, str],
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.name = name
        self._binary = binary
        self._models = dict(models)
        self._env = dict(env) if env is not None else None
        self.capabilities = AdapterCapabilities(
            can_edit_files=False,  # workspace-write kabuk çalıştırabilir; doğrulanana dek kapalı,
            supports_readonly_sandbox=True,
            supports_json_schema=True,
            reports_exact_tokens=True,
            model_family="openai",
        )

    def _environ(self) -> dict[str, str]:
        return {**os.environ, **(self._env or {})}

    async def health_check(self) -> bool:
        try:
            res = await proc.run(
                [self._binary, "--version"], Path.cwd(), timeout=15.0, env=self._environ()
            )
        except (FileNotFoundError, PermissionError, OSError):
            return False
        return res.ok

    async def invoke(
        self, req: InvokeRequest, on_event: EventCallback | None = None
    ) -> InvokeResult:
        model = self._models.get(req.model, req.model)
        if req.mode == "workspace_write":
            # Devre açmaz (crash ∉ yedek türleri); havuz zaten can_edit=False adayı atlar.
            return self._result(
                req,
                model,
                None,
                0,
                "crash",
                "Codex cannot be used in workspace_write mode: the sandbox can "
                "run shell commands (read_only/text_only only until a shell-less mode is verified)",
            )
        tmp = Path(tempfile.mkdtemp(prefix="aios-codex-"))
        try:
            return await self._invoke(req, model, tmp, on_event)
        except Exception as exc:  # sözleşme: invoke asla raise etmez
            return self._result(req, model, None, 0, "crash", f"{type(exc).__name__}: {exc}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _result(
        self,
        req: InvokeRequest,
        model: str,
        exit_code: int | None,
        duration_ms: int,
        kind: ErrorKind,
        detail: str = "",
        raw: str = "",
        state: StreamState | None = None,
    ) -> InvokeResult:
        return InvokeResult(
            provider=self.name,
            model=model or req.model,
            raw_output=raw,
            parsed_json=extract_json(raw) if kind == "none" else None,
            exit_code=exit_code,
            duration_ms=duration_ms,
            tokens_in=state.tokens_in if state and state.completed else None,
            tokens_out=state.tokens_out if state and state.completed else None,
            cached_tokens=state.cached if state and state.completed else None,
            error_kind=kind,
            error_detail=detail[:2000],
        )

    async def _invoke(
        self, req: InvokeRequest, model: str, tmp: Path, on_event: EventCallback | None
    ) -> InvokeResult:
        schema_path: Path | None = None
        if req.output_schema is not None:
            schema_path = tmp / "schema.json"
            schema_path.write_text(json.dumps(strict_schema(req.output_schema)), encoding="utf-8")
        last_path = tmp / "last_message.txt"
        cmd = build_command(
            self._binary, req, model, schema_path=schema_path, last_message_path=last_path
        )
        prompt = f"{req.system_prompt}\n\n{req.prompt}" if req.system_prompt else req.prompt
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
                stdin=prompt.encode("utf-8"),
                on_stdout_line=on_line,
            )
        except (FileNotFoundError, PermissionError) as exc:
            return self._result(req, model, None, 0, "unavailable", f"could not start codex: {exc}")

        raw = state.last_message
        if last_path.is_file():  # DOĞRULANMADI: -o dosyası son mesajın tek doğru kaynağı
            raw = last_path.read_text(encoding="utf-8", errors="replace").strip() or raw

        def fail(kind: ErrorKind, detail: str) -> InvokeResult:
            return self._result(
                req, model, res.exit_code, res.duration_ms, kind, detail, raw, state
            )

        if res.timed_out:
            return fail("timeout", f"did not finish within {req.timeout_sec}s")
        if state.failed or (state.error and not state.completed):
            kind = classify_error_text(state.error) or "crash"
            return fail(kind, state.error)
        if not state.completed:
            detail = res.stderr.strip() or "no successful turn"
            if res.exit_code != 0:
                return fail(classify_error_text(detail) or "crash", detail)
            return fail("crash", detail)
        ok = self._result(req, model, res.exit_code, res.duration_ms, "none", raw=raw, state=state)
        return apply_schema_check(ok, req)
