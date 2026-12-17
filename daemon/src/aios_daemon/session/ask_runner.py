"""ASK turu (ADR-008 D6): AST dilimi + salt okunur dosya araçları (worktree yok, dosya değişmez).

G/Ç modülü (``ask_hints``'in aksine): ``git ls-files`` okur, dosyaları dizinler, havuzu çağırır.
Gizli dosyalar (``SECRET_FILE_GLOBS``, ``protected_paths``, ``.gitignore``) dilimleyiciye hiç
verilmez; claude çağrısına ``deny_read_globs`` eklenir. Gemini ``workspace_refusal`` sessizce
düşmez: ``AskResult.error_kind == "workspace_refusal"``.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from aios_daemon.context.ast_indexer import AstIndexer, IndexCache
from aios_daemon.context.slicer import (
    compute_slice,
    discover_files,
    read_text_file,
)
from aios_daemon.contracts.config import ModelRef, Profile, SessionLimits
from aios_daemon.contracts.context import FileIndex, RepoMapSlice
from aios_daemon.contracts.drivers import InvokeMode, InvokeRequest, InvokeResult
from aios_daemon.contracts.session import (
    ChatTurn,
    Session,
    filter_secret_paths,
    secret_read_deny_rules,
)
from aios_daemon.drivers.base import EventCallback
from aios_daemon.drivers.pool import PoolEvent, PoolEventCallback, ProviderPool
from aios_daemon.session.ask_hints import (
    ASK_SYSTEM_PROMPT,
    compose_prompt,
    filter_protected,
    select_context_files,
)
from aios_daemon.session.ports import ProjectRef
from aios_daemon.workspace.git import GitError, git

logger = logging.getLogger(__name__)

DEFAULT_SLICE_TIMEOUT_SEC = 30.0
DEFAULT_ASK_TIMEOUT_SEC = 300
GIT_LIST_TIMEOUT_SEC = 15.0


class AskInputError(ValueError):
    """Oturum/proje uyumsuz ya da proje dizini yok (servis 404/409'a çevirir)."""


@dataclass(frozen=True)
class AskResult:
    result: InvokeResult
    # Başarısızlık türü: "none" | ErrorKind | "workspace_refusal" (sessiz düşüş yok).
    error_kind: str
    referenced_files: list[str]  # dilimin full_files ∪ signature_map anahtarları (sıralı)
    context_files: list[str]  # ipucu dosyaları
    slice_chars: int
    tools_enabled: bool


async def _list_files(root: Path) -> list[str]:
    """Aday dosyalar: izlenen + izlenmeyen-ignore-olmayan; ignore'a girenler çıkar."""
    try:
        out = (
            await git(
                root,
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                timeout=GIT_LIST_TIMEOUT_SEC,
            )
        ).stdout
        ign = (
            await git(
                root,
                "ls-files",
                "-z",
                "--cached",
                "--ignored",
                "--exclude-standard",
                timeout=GIT_LIST_TIMEOUT_SEC,
            )
        ).stdout
    except (GitError, OSError) as exc:
        logger.info("git ls-files failed, falling back to file discovery: %s", exc)
        return await asyncio.to_thread(discover_files, root)
    ignored = {f for f in ign.split("\0") if f}
    return sorted({f for f in out.split("\0") if f} - ignored)


def _build_slice(
    root: Path,
    files: Sequence[str],
    question: str,
    prior: Sequence[str],
    context_file: str,
    budget: int,
    cache_dir: Path | None,
) -> tuple[RepoMapSlice, list[str]]:
    indexer = AstIndexer(IndexCache(cache_dir) if cache_dir is not None else None)
    real_root = root.resolve()
    sources: dict[str, str] = {}
    indexes: dict[str, FileIndex] = {}
    for rel in files:
        text = read_text_file(root / rel, root=real_root)
        if text is None:
            continue
        sources[rel] = text
        idx = indexer.index(rel, text)
        if idx is not None:
            indexes[rel] = idx
    symbols = {p: [s.name for s in i.signatures] for p, i in indexes.items()}
    hints = select_context_files(
        question,
        sorted(sources),
        symbols,
        prior_referenced=prior,
        fallback_file=context_file,
    )
    sliced = compute_slice(
        sources, indexes, allowed_paths=[], context_files=hints, max_context_chars=budget
    )
    return sliced, hints


async def run_ask(
    pool: ProviderPool,
    *,
    session: Session,
    project: ProjectRef,
    question: str,
    limits: SessionLimits,
    neutral_dir: Path,
    history: Sequence[ChatTurn] = (),
    prior_referenced: Sequence[str] = (),
    context_cache_dir: Path | None = None,
    slice_timeout_sec: float = DEFAULT_SLICE_TIMEOUT_SEC,
    timeout_sec: int = DEFAULT_ASK_TIMEOUT_SEC,
    on_pool_event: PoolEventCallback | None = None,
    on_adapter_event: EventCallback | None = None,
    system_prompt: str = ASK_SYSTEM_PROMPT,
    compose: Callable[[str], str] | None = None,
    file_tools: bool | None = None,
) -> AskResult:
    """Tek ASK turu. ``neutral_dir`` dosya araçları kapalıyken çalışma dizinidir.

    Çağrı ``lane="primary"``; yedek zincir yok (oturumun seçili modeli; kota → ``error_kind``).

    CHAT (ADR-012 D3) aynı akışı kullanır: ``system_prompt`` sohbet istemi, ``compose`` render
    edilmiş AST diliminden kullanıcı istemini kurar (varsayılan ``compose_prompt``), ``file_tools``
    sürücü salt okunur dosya aracı sunmuyorsa False (yalnız dilim, ``text_only`` + nötr dizin).
    ``None`` → ``session.ask_tools``."""
    if session.mode not in ("ask", "chat") or session.project_id != project.project_id:
        raise AskInputError("session is not an ASK/CHAT session of this project")
    root = Path(project.path)
    if not root.is_dir():
        raise AskInputError(f"project directory missing: {project.path}")

    files = await _list_files(root)
    files = filter_secret_paths(filter_protected(files, project.protected_paths))
    prior = filter_secret_paths(filter_protected(prior_referenced, project.protected_paths))
    try:
        sliced, hints = await asyncio.wait_for(
            asyncio.to_thread(
                _build_slice,
                root,
                files,
                question,
                prior,
                project.context_file,
                limits.ask_context_chars,
                context_cache_dir,
            ),
            timeout=slice_timeout_sec,
        )
    except Exception as exc:  # dilim en iyi çaba: bağlamsız sürer, araçlar yine var
        logger.warning("could not build ASK slice", exc_info=exc)
        sliced, hints = None, []

    rendered = sliced.rendered if sliced is not None else ""
    if compose is not None:
        prompt = compose(rendered)
    else:
        prompt = compose_prompt(
            question,
            rendered,
            [(t.role, t.content) for t in history if t.status == "complete"],
        )
    tools = session.ask_tools if file_tools is None else file_tools
    mode: InvokeMode
    if tools:
        workdir, mode = root, "read_only"
        deny = secret_read_deny_rules()
    else:
        neutral_dir.mkdir(parents=True, exist_ok=True)
        workdir, mode = neutral_dir, "text_only"
        deny = ()
    req = InvokeRequest(
        prompt=prompt,
        system_prompt=system_prompt,
        workdir=workdir,
        mode=mode,
        timeout_sec=timeout_sec,
        deny_read_globs=deny,
        stream_text=True,
    )
    profile = Profile(
        primary=ModelRef(provider=session.active_provider, model=session.active_model)
    )
    refusal = False

    def _on_event(ev: PoolEvent) -> None:
        nonlocal refusal
        if ev.get("reason") == "workspace_refusal":
            refusal = True
        if on_pool_event is not None:
            on_pool_event(ev)

    result = await pool.invoke(profile, req, on_event=_on_event, on_adapter_event=on_adapter_event)
    kind: str = result.error_kind
    if refusal and not result.ok:
        kind = "workspace_refusal"
    referenced = sorted({*sliced.full_files, *sliced.signature_map}) if sliced is not None else []
    return AskResult(
        result=result,
        error_kind=kind,
        referenced_files=referenced,
        context_files=hints,
        slice_chars=sliced.estimated_chars if sliced is not None else 0,
        tools_enabled=tools,
    )


__all__ = ["AskInputError", "AskResult", "run_ask"]
