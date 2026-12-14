import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.database import OfficeDB
from app.db.schemas import (
    AgentEventOut,
    DebugTriageRequest,
    LeadFeedbackCreate,
    LogCompressRequest,
    ProjectCreate,
    ProjectOut,
    RouterCompleteRequest,
    RouterSettingsUpdate,
    TaskCreate,
    TaskOut,
    TaskStatus,
    TaskUpdate,
)
from app.engine.scanner import scaffold_project_docs, scan_project
from app.engine.worktree import (
    WorktreeError,
    create_task_worktree,
    get_worktree_diff,
    remove_task_worktree,
)
from app.router.compressor import compress_log
from app.router.debugger import triage_incident
from app.router.providers import (
    BudgetExceededError,
    MultiProviderRouter,
    NoAvailableProviderError,
)


class EventHub:
    """Broadcasts live office events to all connected WebSocket dashboards."""

    def __init__(self) -> None:
        self.connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.connections.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.connections:
            self.connections.remove(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in self.connections:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


hub = EventHub()
db: Optional[OfficeDB] = None
router_instance: Optional[MultiProviderRouter] = None


def get_db() -> OfficeDB:
    global db
    if db is None:
        db = OfficeDB(settings.resolved_db_path())
    return db


def get_router() -> MultiProviderRouter:
    global router_instance
    current_db = get_db()
    if router_instance is None or router_instance.db is not current_db:
        router_instance = MultiProviderRouter(current_db, settings)
    return router_instance


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_db()
    get_router()
    yield


app = FastAPI(
    title="CRaSS Virtual AI Engineering Office",
    version="0.2.0-phase2",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, Any]:
    rt = get_router().get_runtime_settings()
    return {
        "status": "ok",
        "phase": 2,
        "hardware_profile": settings.hardware_profile,
        "google_one_pro_enabled": rt["enable_google_one_pro"],
        "database": str(get_db().db_path),
    }


@app.get("/api/system/status")
async def system_status() -> dict[str, Any]:
    """Reports local tool availability, active hardware profile, Ollama status, and provider pool."""
    tools = {
        name: shutil.which(name) is not None
        for name in ("git", "docker", "python", "node", "npm", "ollama", "code")
    }
    ollama_reachable = False
    ollama_models: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=1.0) as client:
            resp = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            if resp.status_code == 200:
                ollama_reachable = True
                ollama_models = [m["name"] for m in resp.json().get("models", [])]
    except Exception:
        pass

    provider_status = get_router().list_provider_status()
    return {
        "hardware_profile": settings.hardware_profile,
        "tools": tools,
        "ollama": {
            "base_url": settings.ollama_base_url,
            "reachable": ollama_reachable,
            "models": ollama_models,
        },
        "router": provider_status,
    }


# ------------------------------------------------------------------------------
# Phase 2: Multi-Provider Router, Live Google One Pro Toggle & Guardrails
# ------------------------------------------------------------------------------


@app.get("/api/router/settings")
async def get_router_settings() -> dict[str, Any]:
    return get_router().get_runtime_settings()


@app.patch("/api/router/settings")
async def update_router_settings(payload: RouterSettingsUpdate) -> dict[str, Any]:
    updated = get_router().update_runtime_settings(payload.model_dump(exclude_none=True))
    event = get_db().record_event(
        role="tech_lead",
        status="config_updated",
        message=(
            f"Updated router toggles: Google One Pro={'ON' if updated['enable_google_one_pro'] else 'OFF'}, "
            f"Prefer Free={'ON' if updated['prefer_free_tier'] else 'OFF'}, "
            f"Daily Cap=${updated['max_daily_cloud_cost_usd']:.2f}"
        ),
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return updated


@app.get("/api/router/providers")
async def get_router_providers() -> dict[str, Any]:
    return get_router().list_provider_status()


@app.post("/api/router/complete")
async def router_complete(payload: RouterCompleteRequest) -> dict[str, Any]:
    try:
        result = await get_router().complete(
            role=payload.role,
            prompt=payload.prompt,
            system_prompt=payload.system_prompt,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
            project_id=payload.project_id,
            task_id=payload.task_id,
            require_private=payload.require_private,
        )
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    event = get_db().record_event(
        role=payload.role.value,
        status="completed_llm",
        message=f"Completed via {result['provider']} ({result['model']})",
        project_id=payload.project_id,
        task_id=payload.task_id,
        model_tier=result["tier"],
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return result


@app.post("/api/router/compress-log")
async def router_compress_log(payload: LogCompressRequest) -> dict[str, Any]:
    return await compress_log(
        raw_log=payload.raw_log,
        router=get_router() if payload.use_llm else None,
        use_llm=payload.use_llm,
        project_id=payload.project_id,
        task_id=payload.task_id,
    )


# ------------------------------------------------------------------------------
# Phase 2: Live Incident & DB-Sync Debugger Triage
# ------------------------------------------------------------------------------


@app.post("/api/debug/triage")
async def debug_triage(payload: DebugTriageRequest) -> dict[str, Any]:
    if payload.project_id is not None and not get_db().get_project(payload.project_id):
        raise HTTPException(status_code=404, detail="Project not found")

    result = await triage_incident(
        db=get_db(),
        router=get_router(),
        symptom=payload.symptom,
        raw_logs=payload.raw_logs,
        environment=payload.environment,
        issue_kind=payload.issue_kind,
        project_id=payload.project_id,
        project_path=payload.project_path,
        use_llm_diagnosis=payload.use_llm_diagnosis,
        create_task=payload.create_task,
        require_private=payload.require_private,
    )
    await hub.broadcast({"type": "agent_event", "event": result["event"]})
    return result


# ------------------------------------------------------------------------------
# Projects API (Point CRaSS at ANY project directory)
# ------------------------------------------------------------------------------


@app.post("/api/projects", response_model=ProjectOut)
async def register_project(payload: ProjectCreate) -> dict[str, Any]:
    project_path = Path(payload.path).resolve()
    if not project_path.exists() or not project_path.is_dir():
        raise HTTPException(status_code=400, detail=f"Directory not found: {project_path}")

    scan = scan_project(project_path, settings.resolved_templates_dir())
    project_name = payload.name or project_path.name

    if payload.scaffold_docs:
        scaffold_project_docs(project_path, project_name, scan, settings.resolved_templates_dir())

    project = get_db().upsert_project(
        name=project_name,
        path=str(project_path),
        primary_stack=scan["primary_stack"],
        detected_tools=scan["detected_tools"],
        package_manager=scan["package_manager"],
        gates=scan["gates"],
        default_branch=scan["default_branch"],
    )
    event = get_db().record_event(
        role="sse",
        status="onboarded",
        message=f"Registered project '{project['name']}' ({project['primary_stack']})",
        project_id=project["id"],
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return project


@app.get("/api/projects", response_model=list[ProjectOut])
async def list_projects() -> list[dict[str, Any]]:
    return get_db().list_projects()


@app.get("/api/projects/{project_id}", response_model=ProjectOut)
async def get_project(project_id: int) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@app.post("/api/projects/{project_id}/scaffold")
async def scaffold_docs(project_id: int, force: bool = False) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    project_path = Path(project["path"])
    scan = scan_project(project_path, settings.resolved_templates_dir())
    created = scaffold_project_docs(
        project_path, project["name"], scan, settings.resolved_templates_dir(), force=force
    )
    return {"project_id": project_id, "created": created}


@app.delete("/api/projects/{project_id}")
async def delete_project(project_id: int) -> dict[str, Any]:
    deleted = get_db().delete_project(project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"deleted": True, "project_id": project_id}


# ------------------------------------------------------------------------------
# Persistent Multi-Project Tasks & Isolated Worktrees API
# ------------------------------------------------------------------------------


@app.post("/api/tasks", response_model=TaskOut)
async def create_task(payload: TaskCreate) -> dict[str, Any]:
    project = get_db().get_project(payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    task = get_db().create_task(
        project_id=payload.project_id,
        parent_task_id=payload.parent_task_id,
        title=payload.title,
        description=payload.description,
        acceptance_criteria=payload.acceptance_criteria,
        task_type=payload.task_type.value,
        priority=payload.priority,
        assigned_role=payload.assigned_role.value,
    )

    if payload.create_worktree:
        try:
            wt = create_task_worktree(
                Path(project["path"]),
                task["id"],
                task["title"],
                base_branch=project["default_branch"],
            )
            task = get_db().update_task(
                task["id"],
                branch_name=wt["branch_name"],
                worktree_path=wt["worktree_path"],
            )
        except WorktreeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = get_db().record_event(
        role=task["assigned_role"],
        status="queued",
        message=f"Task #{task['id']} ({task['task_type']}) queued: {task['title']}",
        project_id=task["project_id"],
        task_id=task["id"],
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return task


@app.get("/api/tasks", response_model=list[TaskOut])
async def list_tasks(
    project_id: Optional[int] = Query(default=None),
    status: Optional[TaskStatus] = Query(default=None),
) -> list[dict[str, Any]]:
    return get_db().list_tasks(
        project_id=project_id, status=status.value if status else None
    )


@app.get("/api/tasks/{task_id}", response_model=TaskOut)
async def get_task(task_id: int) -> dict[str, Any]:
    task = get_db().get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.patch("/api/tasks/{task_id}", response_model=TaskOut)
async def update_task(task_id: int, payload: TaskUpdate) -> dict[str, Any]:
    task = get_db().update_task(task_id, **payload.model_dump(exclude_none=True))
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    event = get_db().record_event(
        role=task["assigned_role"],
        status=task["status"],
        message=f"Task #{task['id']} moved to {task['status']}",
        project_id=task["project_id"],
        task_id=task["id"],
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return task


@app.post("/api/tasks/{task_id}/worktree", response_model=TaskOut)
async def ensure_task_worktree(task_id: int) -> dict[str, Any]:
    task = get_db().get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    project = get_db().get_project(task["project_id"])
    assert project is not None
    try:
        wt = create_task_worktree(
            Path(project["path"]),
            task["id"],
            task["title"],
            base_branch=project["default_branch"],
        )
    except WorktreeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    updated = get_db().update_task(
        task_id, branch_name=wt["branch_name"], worktree_path=wt["worktree_path"]
    )
    assert updated is not None
    return updated


@app.get("/api/tasks/{task_id}/diff")
async def task_diff(task_id: int) -> dict[str, Any]:
    task = get_db().get_task(task_id)
    if not task or not task["worktree_path"]:
        raise HTTPException(status_code=404, detail="Task worktree not found")
    try:
        return get_worktree_diff(Path(task["worktree_path"]))
    except WorktreeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/tasks/{task_id}/worktree")
async def cleanup_task_worktree(task_id: int) -> dict[str, Any]:
    task = get_db().get_task(task_id)
    if not task or not task["worktree_path"]:
        raise HTTPException(status_code=404, detail="Task worktree not found")
    project = get_db().get_project(task["project_id"])
    assert project is not None
    try:
        remove_task_worktree(Path(project["path"]), Path(task["worktree_path"]))
    except WorktreeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"removed": True, "task_id": task_id}


# ------------------------------------------------------------------------------
# Tech Lead Feedback & Live Office Events API
# ------------------------------------------------------------------------------


@app.post("/api/projects/{project_id}/lead-feedback")
async def send_lead_feedback(project_id: int, payload: LeadFeedbackCreate) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    msg = get_db().add_lead_message(
        project_id=project_id,
        task_id=payload.task_id,
        sender="human",
        content=payload.content,
    )
    if payload.task_id:
        get_db().update_task(
            payload.task_id,
            status=TaskStatus.CHANGES_REQUESTED,
            assigned_role="tech_lead",
        )
    event = get_db().record_event(
        role="tech_lead",
        status="reviewing_feedback",
        message=f"Received owner feedback: {payload.content[:120]}",
        project_id=project_id,
        task_id=payload.task_id,
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return msg


@app.get("/api/projects/{project_id}/lead-feedback")
async def list_lead_feedback(project_id: int) -> list[dict[str, Any]]:
    return get_db().list_lead_messages(project_id)


@app.get("/api/events", response_model=list[AgentEventOut])
async def list_events(
    limit: int = Query(default=50, ge=1, le=200),
    project_id: Optional[int] = Query(default=None),
) -> list[dict[str, Any]]:
    return get_db().list_events(limit=limit, project_id=project_id)


@app.websocket("/ws/events")
async def websocket_events(ws: WebSocket) -> None:
    await hub.connect(ws)
    try:
        await ws.send_json({"type": "snapshot", "events": get_db().list_events(limit=30)})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(ws)
