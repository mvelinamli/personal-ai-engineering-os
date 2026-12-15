"""Koşu uçları (ARCHITECTURE.md §7): başlat, listele, snapshot, kararlar, diff.

Kararlar asenkron işlenir: uç kararı kuyruğa koyar ve 202 döner; durum WS/snapshot'tan izlenir.
"""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends

from aios_daemon.api.deps import get_hub, get_projects, get_run_store
from aios_daemon.api.errors import ApiException
from aios_daemon.api.hub import OrchestratorHub
from aios_daemon.api.projects import ProjectRegistry
from aios_daemon.contracts.api import (
    PlanApproveBody,
    PlanReviseBody,
    RunActionResponse,
    RunSummary,
    StartRunRequest,
    StartRunResponse,
    TaskDiffResponse,
    TaskFileStat,
    TaskResolveBody,
)
from aios_daemon.contracts.errors import TaskNotFound
from aios_daemon.contracts.run import ResolveAction, ResolveRequest, RunSnapshot, RunState
from aios_daemon.contracts.workspace import WorktreeInfo
from aios_daemon.lab.run_store import RunStore
from aios_daemon.workspace.git import GitError

MAX_DIFF_BYTES = 2 * 1024 * 1024

router = APIRouter(prefix="/api", tags=["runs"])

Hub = Annotated[OrchestratorHub, Depends(get_hub)]
Registry = Annotated[ProjectRegistry, Depends(get_projects)]
Store = Annotated[RunStore, Depends(get_run_store)]


@router.post("/runs", status_code=201)
async def start_run(body: StartRunRequest, hub: Hub, projects: Registry) -> StartRunResponse:
    projects.get(body.project_id)  # kayıtsız → 404
    return StartRunResponse(run_id=await hub.start_run(body.project_id, body.request))


@router.get("/runs")
async def list_runs(
    store: Store,
    project_id: str | None = None,
    state: RunState | None = None,
) -> list[RunSummary]:
    snaps = store.list_runs({state} if state is not None else None)
    if project_id is not None:
        wanted = set(store.runs_of_project(project_id))
        snaps = [s for s in snaps if s.run_id in wanted]
    snaps.sort(key=lambda s: (s.created_at, s.run_id), reverse=True)
    return [
        RunSummary(
            run_id=s.run_id,
            project_id=store.project_of_run(s.run_id),
            state=s.state,
            request=s.request,
            escalation_reason=s.escalation_reason,
            task_count=len(store.load_tasks(s.run_id)),
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in snaps
    ]


@router.get("/runs/{run_id}/snapshot")
async def get_snapshot(run_id: str, hub: Hub) -> RunSnapshot:
    return hub.snapshot(run_id)


async def _decide(hub: OrchestratorHub, run_id: str, req: ResolveRequest) -> RunActionResponse:
    await hub.resolve(run_id, req)
    return RunActionResponse(run_id=run_id, action=req.action)


@router.post("/runs/{run_id}/plan/approve", status_code=202)
async def approve_plan(
    run_id: str, hub: Hub, body: PlanApproveBody | None = None
) -> RunActionResponse:
    override = body.profile_override if body else None
    req = ResolveRequest(action=ResolveAction.APPROVE_PLAN, profile_override=override)
    return await _decide(hub, run_id, req)


@router.post("/runs/{run_id}/plan/revise", status_code=202)
async def revise_plan(run_id: str, body: PlanReviseBody, hub: Hub) -> RunActionResponse:
    req = ResolveRequest(action=ResolveAction.REVISE_PLAN, feedback=body.feedback)
    return await _decide(hub, run_id, req)


@router.post("/runs/{run_id}/plan/reject", status_code=202)
async def reject_plan(run_id: str, hub: Hub) -> RunActionResponse:
    return await _decide(hub, run_id, ResolveRequest(action=ResolveAction.REJECT_PLAN))


@router.post("/runs/{run_id}/tasks/{task_id}/resolve", status_code=202)
async def resolve_task(
    run_id: str, task_id: str, body: TaskResolveBody, hub: Hub
) -> RunActionResponse:
    req = ResolveRequest(
        action=body.action, task_id=task_id, profile_override=body.profile_override
    )
    return await _decide(hub, run_id, req)


@router.post("/runs/{run_id}/merge", status_code=202)
async def approve_merge(run_id: str, hub: Hub) -> RunActionResponse:
    return await _decide(hub, run_id, ResolveRequest(action=ResolveAction.APPROVE_MERGE))


@router.post("/runs/{run_id}/abort", status_code=202)
async def abort_run(run_id: str, hub: Hub) -> RunActionResponse:
    return await _decide(hub, run_id, ResolveRequest(action=ResolveAction.ABORT))


@router.get("/runs/{run_id}/tasks/{task_id}/diff")
async def task_diff(run_id: str, task_id: str, hub: Hub, store: Store) -> TaskDiffResponse:
    snap = hub.snapshot(run_id)
    record = next((t for t in snap.tasks if t.task_id == task_id), None)
    if record is None:
        raise TaskNotFound(task_id)
    project_id = store.project_of_run(run_id)
    if project_id is None or not record.worktree_path or not Path(record.worktree_path).is_dir():
        raise ApiException(404, "worktree_not_found", f"no worktree for task: {task_id}")
    info = WorktreeInfo(
        run_id=run_id,
        task_id=task_id,
        path=record.worktree_path,
        branch=record.branch or "",
        # ADR-005 D2: görev staging HEAD'inden açılır; diff yalnız kendi işi (eski kayıt: koşu).
        base_commit=record.base_commit or snap.base_commit,
    )
    wt = hub.worktrees(project_id)
    try:
        # Salt okunur: görev WORKING iken bile çekirdeğin indeksine/index.lock'una dokunmaz.
        diff = await wt.read_only_diff(info, MAX_DIFF_BYTES)
    except (GitError, OSError) as exc:  # worktree temizlenirken yarışırsa
        raise ApiException(404, "worktree_not_found", f"worktree unreadable: {task_id}") from exc
    return TaskDiffResponse(
        diff=diff.text,
        files=[TaskFileStat(path=f.path, added=f.added, deleted=f.deleted) for f in diff.files],
        truncated=diff.truncated,
    )
