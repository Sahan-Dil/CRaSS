import os
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import REPO_ROOT, settings
from app.db.database import OfficeDB
from app.db.schemas import (
    AgentEventOut,
    DebugTriageRequest,
    GitHubIssueCreateRequest,
    GitHubPRCreateRequest,
    GitHubPRMergeRequest,
    GitHubPRReviewRequest,
    LeadFeedbackCreate,
    LogCompressRequest,
    MCPServerAddRequest,
    ProjectChatRequest,
    ProjectCreate,
    ProjectOut,
    ProjectRenameRequest,
    ProjectSkillGenerateRequest,
    QuickChatCreateRequest,
    RouterCompleteRequest,
    RouterSettingsUpdate,
    SkillAppendRequest,
    TaskApproveRequest,
    TaskCommitRequest,
    TaskCreate,
    TaskOut,
    TaskRunRequest,
    TaskStatus,
    TaskUpdate,
    WorkflowDeployTestRequest,
    WorkflowExecuteRequest,
    WorkflowOpenPRRequest,
    WorkflowPlanRequest,
    WorkspaceProjectCreateRequest,
    WorkspaceSelectRequest,
)
from app.engine.chatbot import handle_project_chat
from app.engine.extensions import (
    add_cli_mcp_server,
    generate_project_skills_with_ai,
    get_extensions_overview,
    list_project_skills,
    remove_cli_mcp_server,
)
from app.engine.gates import run_quality_gates
from app.engine.github_ops import (
    GitHubOpsError,
    create_github_issue,
    create_github_pr,
    list_github_issues,
    list_github_prs,
    list_project_git_repos,
    merge_github_pr,
    resolve_repo_path,
    review_github_pr_with_tech_lead,
)
from app.engine.indexer import index_workspace_codebase
from app.engine.pipeline import approve_task_and_update_handbook, run_task_pipeline
from app.engine.pro_orchestrator import cancel_active_runs, get_live_models_and_quota
from app.engine.rollback import rewind_chat_to_message, rollback_task_changes
from app.engine.scanner import scaffold_project_docs, scan_project
from app.engine.skills import append_learned_skill, list_skills, read_skill
from app.engine.workflow_engine import (
    deploy_workflow_to_test,
    execute_dynamic_workflow,
    open_workflow_pr_to_prod,
    plan_dynamic_workflow,
)
from app.engine.workspace import (
    MEDIA_EXTENSIONS,
    allocate_managed_workspace,
    create_project_in_workspace,
    discover_workspace_directories,
    extract_media_entries,
    slugify_folder_name,
)
from app.engine.worktree import (
    WorktreeError,
    commit_worktree_changes,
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
    version="0.4.0-phase4",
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
        "phase": 4,
        "hardware_profile": settings.hardware_profile,
        "claude_code_pro_enabled": rt["enable_claude_code_pro"],
        "google_one_pro_enabled": rt["enable_google_one_pro"],
        "workspace_root": rt["workspace_root"],
        "database": str(get_db().db_path),
    }


@app.get("/api/system/status")
async def system_status() -> dict[str, Any]:
    """Reports local tool availability, active hardware profile, Ollama status, and provider pool."""
    tools = {
        name: shutil.which(name) is not None
        for name in ("git", "docker", "python", "node", "npm", "ollama", "code", "claude")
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
# Workspace Root & Multi-Project Creator API
# ------------------------------------------------------------------------------


@app.get("/api/workspace")
async def get_workspace() -> dict[str, Any]:
    rt = get_router().get_runtime_settings()
    root_path = Path(rt["workspace_root"])
    discovered = discover_workspace_directories(root_path)
    # Always guarantee the Default Master Project exists and points to current workspace root
    if root_path.exists() and root_path.is_dir():
        get_db().ensure_default_project(
            workspace_root=str(root_path.resolve()),
            primary_stack="multi-repo" if len(discovered) > 1 else "workspace",
            detected_tools=[f"{len(discovered)} repos"] if discovered else ["Unified Workspace"],
        )
    registered = get_db().list_projects()
    return {
        "workspace_root": str(root_path),
        "exists": root_path.exists() and root_path.is_dir(),
        "directories": discovered,
        "registered_projects": registered,
    }


@app.post("/api/workspace/select")
async def select_workspace(payload: WorkspaceSelectRequest) -> dict[str, Any]:
    target = Path(payload.workspace_root).resolve()
    target.mkdir(parents=True, exist_ok=True)
    updated = get_router().update_runtime_settings({"workspace_root": str(target)})
    discovered = discover_workspace_directories(target)
    get_db().ensure_default_project(
        workspace_root=str(target),
        primary_stack="multi-repo" if len(discovered) > 1 else "workspace",
        detected_tools=[f"{len(discovered)} repos"] if discovered else ["Unified Workspace"],
    )
    return {
        "workspace_root": updated["workspace_root"],
        "directories": discovered,
    }


@app.post("/api/workspace/index")
async def index_workspace() -> dict[str, Any]:
    """Deep-scans all repos inside the Workspace Root and builds persistent knowledge & skills."""
    rt = get_router().get_runtime_settings()
    ws_root = Path(rt["workspace_root"]).resolve()
    if not ws_root.exists() or not ws_root.is_dir():
        raise HTTPException(status_code=400, detail=f"Workspace root not found: {ws_root}")

    result = index_workspace_codebase(
        workspace_root=ws_root,
        templates_dir=settings.resolved_templates_dir(),
        knowledge_dir=settings.resolved_knowledge_dir(),
        skills_dir=settings.resolved_skills_dir(),
    )
    all_tools: list[str] = []
    for r in result["repos"]:
        for t in r["tools"]:
            if t not in all_tools:
                all_tools.append(t)
    default_proj = get_db().ensure_default_project(
        workspace_root=str(ws_root),
        primary_stack="multi-repo" if result["repos_count"] > 1 else "workspace",
        detected_tools=all_tools[:8] or ["Unified Workspace"],
    )
    event = get_db().record_event(
        role="sse",
        status="indexed_workspace",
        message=f"Indexed {result['repos_count']} repos and saved workspace knowledge & skills",
        project_id=default_proj["id"],
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return result


@app.post("/api/workspace/create-project", response_model=ProjectOut)
async def workspace_create_project(payload: WorkspaceProjectCreateRequest) -> dict[str, Any]:
    rt = get_router().get_runtime_settings()
    ws_root = Path(rt["workspace_root"])
    try:
        created = create_project_in_workspace(
            workspace_root=ws_root,
            name=payload.name,
            templates_dir=settings.resolved_templates_dir(),
            project_path=payload.path,
            description=payload.description,
            scaffold_docs=payload.scaffold_docs,
            auto_create_folder=payload.auto_create_folder,
            managed_root=settings.resolved_workspaces_dir(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    scan = created["scan"]
    is_managed = bool(created.get("is_managed_workspace"))
    project = get_db().upsert_project(
        name=created["name"],
        path=created["path"],
        primary_stack="creative" if is_managed else scan["primary_stack"],
        detected_tools=["Auto Storage"] if is_managed else scan["detected_tools"],
        package_manager=scan["package_manager"],
        gates=scan["gates"],
        default_branch=scan["default_branch"],
        is_default=False,
        description=created["description"],
        kind="project",
        is_managed_workspace=is_managed,
    )
    if not is_managed:
        try:
            index_workspace_codebase(
                workspace_root=Path(project["path"]),
                templates_dir=settings.resolved_templates_dir(),
                knowledge_dir=settings.resolved_knowledge_dir(),
                skills_dir=settings.resolved_skills_dir(),
            )
        except Exception:
            pass
    event = get_db().record_event(
        role="sse",
        status="project_created",
        message=f"Created project '{project['name']}' at {project['path']}",
        project_id=project["id"],
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return project


@app.post("/api/chats/new", response_model=ProjectOut)
async def create_quick_chat(payload: QuickChatCreateRequest = QuickChatCreateRequest()) -> dict[str, Any]:
    """Creates a zero-setup Quick Chat with an auto-managed scratch folder for images, videos, scripts, or brainstorming."""
    existing_chats = [p for p in get_db().list_projects() if p.get("kind") == "quick_chat"]
    title = (payload.title or "").strip() or f"Quick Chat #{len(existing_chats) + 1}"
    chat_dir = allocate_managed_workspace(
        settings.resolved_workspaces_dir(),
        f"chat-{title}",
        unique_suffix=True,
    )
    chat_proj = get_db().upsert_project(
        name=title,
        path=str(chat_dir),
        primary_stack="quick_chat",
        detected_tools=["Scratch Storage"],
        package_manager="none",
        gates=[],
        default_branch="main",
        is_default=False,
        description=payload.description.strip() or "Quick chat & media/script scratchpad",
        kind="quick_chat",
        is_managed_workspace=True,
    )
    event = get_db().record_event(
        role="human",
        status="quick_chat_created",
        message=f"Started '{chat_proj['name']}'",
        project_id=chat_proj["id"],
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return chat_proj


# ------------------------------------------------------------------------------
# Central Shared CRaSS Skills API (Updated Inside Main Repo)
# ------------------------------------------------------------------------------


@app.get("/api/skills")
async def api_list_skills() -> list[dict[str, Any]]:
    return list_skills(settings.resolved_skills_dir())


@app.get("/api/skills/{name}")
async def api_get_skill(name: str) -> dict[str, Any]:
    try:
        content = read_skill(settings.resolved_skills_dir(), name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"name": Path(name).stem, "content": content}


@app.post("/api/skills/learn")
async def api_learn_skill(payload: SkillAppendRequest) -> dict[str, Any]:
    return append_learned_skill(
        skills_dir=settings.resolved_skills_dir(),
        title=payload.title,
        lesson=payload.lesson,
        project_name=payload.project_name,
        stack=payload.stack,
        skill_file=payload.skill_file,
    )


# ------------------------------------------------------------------------------
# Multi-Provider Router, Live Pro Toggles & Guardrails API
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
            f"Updated router toggles: Claude Pro={'ON' if updated['enable_claude_code_pro'] else 'OFF'}, "
            f"Google One Pro={'ON' if updated['enable_google_one_pro'] else 'OFF'}, "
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
# Live Incident & DB-Sync Debugger Triage API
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
# Projects & Context Chatbot API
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


@app.post("/api/projects/{project_id}/index")
async def index_project_root(project_id: int) -> dict[str, Any]:
    """Deep-scans the selected project's root folder and saves persistent knowledge for that root."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root_path = Path(project["path"]).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise HTTPException(status_code=400, detail=f"Project root folder not found: {root_path}")

    result = index_workspace_codebase(
        workspace_root=root_path,
        templates_dir=settings.resolved_templates_dir(),
        knowledge_dir=settings.resolved_knowledge_dir(),
        skills_dir=settings.resolved_skills_dir(),
    )
    all_tools: list[str] = []
    for r in result["repos"]:
        for t in r["tools"]:
            if t not in all_tools:
                all_tools.append(t)
    get_db().upsert_project(
        name=project["name"],
        path=str(root_path),
        primary_stack="multi-repo" if result["repos_count"] > 1 else project["primary_stack"],
        detected_tools=all_tools[:8] or project["detected_tools"],
        package_manager=project["package_manager"],
        gates=project["gates"],
        default_branch=project["default_branch"],
        is_default=bool(project.get("is_default")),
        description=project.get("description") or "",
    )
    event = get_db().record_event(
        role="sse",
        status="indexed_workspace",
        message=f"Indexed {result['repos_count']} repos under '{project['name']}' root",
        project_id=project_id,
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return result


@app.delete("/api/projects/{project_id}")
async def delete_project(
    project_id: int,
    delete_managed_files: bool = Query(default=False),
) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.get("is_default"):
        raise HTTPException(status_code=400, detail="Default master project cannot be deleted.")

    removed_folder = False
    if delete_managed_files and project.get("is_managed_workspace"):
        managed_root = settings.resolved_workspaces_dir().resolve()
        target_dir = Path(project["path"]).resolve()
        # Strict safety check: ONLY ever delete folders strictly inside CRaSS/workspaces/
        try:
            target_dir.relative_to(managed_root)
            if target_dir != managed_root and target_dir.exists() and target_dir.is_dir():
                shutil.rmtree(target_dir, ignore_errors=True)
                removed_folder = True
        except ValueError:
            removed_folder = False

    deleted = get_db().delete_project(project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found")
    return {
        "deleted": True,
        "project_id": project_id,
        "kind": project.get("kind", "project"),
        "removed_managed_folder": removed_folder,
    }


@app.delete("/api/projects/{project_id}/chat")
async def clear_project_chat_history(project_id: int) -> dict[str, Any]:
    """Clears all chat messages in a project or quick chat without deleting the project."""
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    cleared = get_db().clear_project_chat(project_id)
    return {"cleared": True, "project_id": project_id, "deleted_messages": cleared}


@app.get("/api/projects/{project_id}/files/{file_path:path}")
async def serve_project_file(project_id: int, file_path: str):
    """Securely serves generated media or output files strictly from inside the project's folder."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    cleaned = file_path.strip().lstrip("/\\")
    if not cleaned or ".." in Path(cleaned).parts:
        raise HTTPException(status_code=400, detail="Invalid file path")
    target = (root / cleaned).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access outside project root denied") from exc
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(target))


@app.get("/api/projects/{project_id}/media")
async def list_project_media(project_id: int) -> list[dict[str, Any]]:
    """Lists generated images, videos, and audio files inside a project's workspace folder."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    if not root.exists():
        return []
    rel_paths: list[str] = []
    skip = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist"}
    for item in root.rglob("*"):
        if len(rel_paths) >= 200:
            break
        if any(p in skip for p in item.parts):
            continue
        if item.is_file():
            rel_paths.append(str(item.relative_to(root)).replace("\\", "/"))
    return extract_media_entries(root, rel_paths)


@app.post("/api/projects/{project_id}/open-folder")
async def open_project_folder(project_id: int) -> dict[str, Any]:
    """Opens the project's root or auto-managed output folder in the local OS file explorer."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(root))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(root)])
        else:
            subprocess.Popen(["xdg-open", str(root)])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not open folder: {exc}") from exc
    return {"opened": True, "path": str(root)}


@app.get("/api/projects/{project_id}/chat")
async def get_project_chat(project_id: int, limit: int = Query(default=60, ge=1, le=200)) -> list[dict[str, Any]]:
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return get_db().list_chat_messages(project_id, limit=limit)


@app.post("/api/projects/{project_id}/chat")
async def post_project_chat(project_id: int, payload: ProjectChatRequest) -> dict[str, Any]:
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        return await handle_project_chat(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            project_id=project_id,
            message=payload.message,
            mode=payload.mode,
            raw_logs=payload.raw_logs,
            require_private=payload.require_private,
            emit_cb=hub.broadcast,
            attachments=payload.attachments,
            model_override=payload.model_override,
        )
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.patch("/api/projects/{project_id}", response_model=ProjectOut)
async def rename_project_api(project_id: int, payload: ProjectRenameRequest) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.get("is_default"):
        raise HTTPException(status_code=400, detail="Default master project cannot be renamed.")
    updated = get_db().rename_project(project_id, payload.name)
    assert updated is not None
    return updated


@app.post("/api/projects/{project_id}/upload")
async def upload_project_file(project_id: int, file: UploadFile = File(...)) -> dict[str, Any]:
    """
    Uploads images, videos, audio, PDFs, spreadsheets, or code files directly into
    `<project_root>/_uploads/` so Pro CLIs (`agy`/`claude`) & workflows can inspect and process them.
    """
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    uploads_dir = root / "_uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    orig_name = Path(file.filename or "upload.bin").name
    stem = slugify_folder_name(Path(orig_name).stem)
    ext = Path(orig_name).suffix.lower()[:16]
    candidate = uploads_dir / f"{stem}{ext}"
    idx = 2
    while candidate.exists():
        candidate = uploads_dir / f"{stem}-{idx}{ext}"
        idx += 1

    data = await file.read()
    max_bytes = 50 * 1024 * 1024  # 50 MB ceiling
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="File exceeds 50 MB upload limit.")
    candidate.write_bytes(data)

    rel_path = str(candidate.relative_to(root)).replace("\\", "/")
    media_type = MEDIA_EXTENSIONS.get(ext, "file")
    return {
        "rel_path": rel_path,
        "abs_path": str(candidate),
        "filename": candidate.name,
        "original_name": orig_name,
        "content_type": file.content_type or "application/octet-stream",
        "media_type": media_type,
        "size_bytes": len(data),
    }


@app.post("/api/projects/{project_id}/stop")
async def stop_project_agent(project_id: int) -> dict[str, Any]:
    """Immediately kills any running `agy`/`claude` agent subprocess for this project."""
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    res = cancel_active_runs(project_id)
    ev = get_db().record_event(
        role="human",
        status="stopped_agent",
        message=f"User stopped active agent run ({res['killed_processes']} process(es) terminated).",
        project_id=project_id,
        model_tier="control",
    )
    await hub.broadcast({"type": "agent_event", "event": ev})
    return res


@app.get("/api/projects/{project_id}/tree")
async def list_project_files_tree(
    project_id: int,
    subpath: str = Query(default=""),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    """Lists workspace/output/upload files & artifacts for the Files Browser tab."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    target = (root / subpath.strip().lstrip("/\\")).resolve() if subpath.strip() else root
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path outside project root") from exc
    if not target.exists():
        return {"root": str(root), "files": []}

    skip = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", ".next", ".pytest_cache"}
    text_exts = {".txt", ".md", ".json", ".csv", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".sql", ".yml", ".yaml", ".xml", ".sh", ".ps1", ".bat", ".log"}
    items: list[dict[str, Any]] = []
    for p in sorted(target.rglob("*"), key=lambda x: (not x.is_file(), str(x).lower())):
        if len(items) >= limit:
            break
        if any(part in skip for part in p.parts):
            continue
        if not p.is_file():
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        ext = p.suffix.lower()
        st = p.stat()
        items.append(
            {
                "rel_path": rel,
                "filename": p.name,
                "folder": str(Path(rel).parent).replace("\\", "/"),
                "ext": ext,
                "media_type": MEDIA_EXTENSIONS.get(ext, "text" if ext in text_exts else "file"),
                "size_bytes": st.st_size,
                "modified_ts": st.st_mtime,
            }
        )
    # Sort newest generated/uploaded files first!
    items.sort(key=lambda x: x["modified_ts"], reverse=True)
    return {"root": str(root), "files": items}


@app.get("/api/projects/{project_id}/file-text")
async def read_project_file_text(project_id: int, path: str = Query(...)) -> dict[str, Any]:
    """Reads text/code/markdown artifact preview safely inside project root."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    cleaned = path.strip().lstrip("/\\")
    if not cleaned or ".." in Path(cleaned).parts:
        raise HTTPException(status_code=400, detail="Invalid path")
    target = (root / cleaned).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access denied") from exc
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    content = target.read_text(encoding="utf-8", errors="replace")[:40000]
    return {"rel_path": cleaned, "filename": target.name, "content": content, "truncated": target.stat().st_size > 40000}


@app.delete("/api/projects/{project_id}/files/{file_path:path}")
async def delete_project_artifact_file(project_id: int, file_path: str) -> dict[str, Any]:
    """Safely deletes a file inside `_uploads/`, `outputs/`, or any CRaSS-managed workspace."""
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["path"]).resolve()
    cleaned = file_path.strip().lstrip("/\\")
    if not cleaned or ".." in Path(cleaned).parts:
        raise HTTPException(status_code=400, detail="Invalid path")
    target = (root / cleaned).resolve()
    try:
        rel = target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access denied") from exc

    allowed_prefix = rel.parts[0].lower() in ("_uploads", "outputs", "prompts") if rel.parts else False
    if not project.get("is_managed_workspace") and not allowed_prefix:
        raise HTTPException(
            status_code=403,
            detail="For safety, only files in _uploads/, outputs/, or managed chats can be deleted from the UI.",
        )
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    target.unlink()
    return {"deleted": True, "rel_path": cleaned}


@app.get("/api/pro/models")
async def api_pro_models_and_quota() -> dict[str, Any]:
    """Returns live models & quota dynamically filtered by the currently active Pro/Free toggles."""
    return get_live_models_and_quota(settings, get_router())


# ------------------------------------------------------------------------------
# Persistent Multi-Project Tasks, Pipeline Execution, Approval & Explicit Commit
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


@app.post("/api/tasks/{task_id}/run")
async def run_task(task_id: int, payload: TaskRunRequest = TaskRunRequest()) -> dict[str, Any]:
    if not get_db().get_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    try:
        return await run_task_pipeline(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            task_id=task_id,
            require_private=payload.require_private,
            run_gates=payload.run_gates,
            emit_cb=hub.broadcast,
        )
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/tasks/{task_id}/gates")
async def run_task_gates(task_id: int) -> dict[str, Any]:
    task = get_db().get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    project = get_db().get_project(task["project_id"])
    assert project is not None
    target = Path(task["worktree_path"]) if task["worktree_path"] else Path(project["path"])
    return run_quality_gates(target, project["gates"])


@app.post("/api/tasks/{task_id}/approve")
async def approve_task(task_id: int, payload: TaskApproveRequest = TaskApproveRequest()) -> dict[str, Any]:
    if not get_db().get_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    return approve_task_and_update_handbook(
        db=get_db(),
        cfg=settings,
        task_id=task_id,
        short_summary=payload.short_summary,
        dependencies=payload.dependencies,
        migrations=payload.migrations,
        permissions=payload.permissions,
        learned_lesson=payload.learned_lesson,
    )


@app.post("/api/tasks/{task_id}/commit")
async def commit_task(task_id: int, payload: TaskCommitRequest) -> dict[str, Any]:
    """Explicit owner-triggered commit on the task branch. Never invoked automatically."""
    task = get_db().get_task(task_id)
    if not task or not task["worktree_path"]:
        raise HTTPException(status_code=404, detail="Task worktree not found")
    try:
        committed = commit_worktree_changes(Path(task["worktree_path"]), payload.message)
    except WorktreeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = get_db().record_event(
        role="human",
        status="committed",
        message=f"Owner committed {committed['commit_hash']} on {committed['branch']}: {committed['message']}",
        project_id=task["project_id"],
        task_id=task_id,
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return committed


@app.get("/api/tasks/{task_id}/snapshots")
async def get_task_snapshots(task_id: int) -> list[dict[str, Any]]:
    if not get_db().get_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    return [
        {
            "id": s["id"],
            "repo_name": s["repo_name"],
            "rel_path": s["rel_path"],
            "existed_before": bool(s["existed_before"]),
            "rolled_back": bool(s["rolled_back"]),
            "created_at": s["created_at"],
        }
        for s in get_db().list_task_snapshots(task_id)
    ]


@app.post("/api/tasks/{task_id}/rollback")
async def rollback_task(task_id: int) -> dict[str, Any]:
    """Surgically undoes ONLY files created or edited by this task across all child repos."""
    if not get_db().get_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    result = rollback_task_changes(get_db(), task_id)
    if result.get("event"):
        await hub.broadcast({"type": "agent_event", "event": result["event"]})
    return result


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

    if payload.auto_rework and payload.task_id:
        rework = await run_task_pipeline(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            task_id=payload.task_id,
            run_gates=True,
            emit_cb=hub.broadcast,
        )
        return {"message": msg, "rework": rework}
    return msg


@app.get("/api/projects/{project_id}/lead-feedback")
async def list_lead_feedback(project_id: int) -> list[dict[str, Any]]:
    return get_db().list_lead_messages(project_id)


# ------------------------------------------------------------------------------
# Phase 7: Multi-Repo Git & GitHub Cards/Issues, PR Create, AI PR Review & Merge
# ------------------------------------------------------------------------------


@app.get("/api/projects/{project_id}/git/repos")
async def api_git_repos(project_id: int) -> list[dict[str, Any]]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return list_project_git_repos(Path(project["path"]))


@app.get("/api/projects/{project_id}/git/issues")
async def api_git_list_issues(
    project_id: int,
    repo: str = Query(default=""),
    state: str = Query(default="open"),
) -> list[dict[str, Any]]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        repo_path = resolve_repo_path(Path(project["path"]), repo)
        return list_github_issues(repo_path, state=state)
    except GitHubOpsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/git/issues")
async def api_git_create_issue(
    project_id: int, payload: GitHubIssueCreateRequest
) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        repo_path = resolve_repo_path(Path(project["path"]), payload.repo)
        issue = create_github_issue(
            repo_path=repo_path,
            title=payload.title,
            body=payload.body,
            labels=payload.labels,
            project_board=payload.project_board,
        )
    except GitHubOpsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = get_db().record_event(
        role="sse",
        status="issue_created",
        message=f"Created GitHub card/issue #{issue.get('number') or ''} ({repo_path.name}): {issue['title']}",
        project_id=project_id,
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return issue


@app.get("/api/projects/{project_id}/git/prs")
async def api_git_list_prs(
    project_id: int,
    repo: str = Query(default=""),
    state: str = Query(default="open"),
) -> list[dict[str, Any]]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        repo_path = resolve_repo_path(Path(project["path"]), repo)
        return list_github_prs(repo_path, state=state)
    except GitHubOpsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/git/prs")
async def api_git_create_pr(
    project_id: int, payload: GitHubPRCreateRequest
) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        repo_path = resolve_repo_path(Path(project["path"]), payload.repo)
        pr = create_github_pr(
            repo_path=repo_path,
            title=payload.title,
            body=payload.body,
            base_branch=payload.base_branch,
            draft=payload.draft,
            push_branch_first=payload.push_branch_first,
        )
    except GitHubOpsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = get_db().record_event(
        role="human",
        status="pr_created",
        message=f"Created PR #{pr.get('number') or ''} ({repo_path.name}): {pr['title']}",
        project_id=project_id,
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return pr


@app.post("/api/projects/{project_id}/git/prs/{pr_number}/review")
async def api_git_review_pr(
    project_id: int, pr_number: int, payload: GitHubPRReviewRequest = GitHubPRReviewRequest()
) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        repo_path = resolve_repo_path(Path(project["path"]), payload.repo)
        result = await review_github_pr_with_tech_lead(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            project_id=project_id,
            repo_path=repo_path,
            pr_number=pr_number,
            post_to_github=payload.post_to_github,
            require_private=payload.require_private,
        )
    except GitHubOpsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    await hub.broadcast({"type": "agent_event", "event": result["event"]})
    return result


@app.post("/api/projects/{project_id}/git/prs/{pr_number}/merge")
async def api_git_merge_pr(
    project_id: int, pr_number: int, payload: GitHubPRMergeRequest = GitHubPRMergeRequest()
) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        repo_path = resolve_repo_path(Path(project["path"]), payload.repo)
        merged = merge_github_pr(
            repo_path=repo_path,
            pr_number=pr_number,
            method=payload.method,
            delete_branch=payload.delete_branch,
        )
    except GitHubOpsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = get_db().record_event(
        role="human",
        status="pr_merged",
        message=f"Owner merged PR #{pr_number} ({repo_path.name}) via {merged['method']}",
        project_id=project_id,
        model_tier="deterministic",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return merged


# ------------------------------------------------------------------------------
# Phase 9: Time-Travel Chat Rewind, Dynamic AI Workflows, Pro Orchestrator & Extensions
# ------------------------------------------------------------------------------


@app.post("/api/projects/{project_id}/chat/{message_id}/rewind")
async def api_rewind_chat(project_id: int, message_id: int) -> dict[str, Any]:
    """
    Time-Travel Undo / Rollback:
    Rolls back all multi-repo file edits from this turn onward, clears subsequent chat messages,
    and returns the user's exact previous typed message so the UI restores it into the composer.
    """
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        res = rewind_chat_to_message(get_db(), project_id=project_id, message_id=message_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if res.get("event"):
        await hub.broadcast({"type": "agent_event", "event": res["event"]})
    return res


@app.get("/api/projects/{project_id}/workflows")
async def api_list_workflows(project_id: int) -> list[dict[str, Any]]:
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return get_db().list_workflows(project_id)


@app.get("/api/workflows/{workflow_id}")
async def api_get_workflow(workflow_id: int) -> dict[str, Any]:
    wf = get_db().get_workflow(workflow_id)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return wf


@app.post("/api/projects/{project_id}/workflows/plan")
async def api_plan_workflow(
    project_id: int, payload: WorkflowPlanRequest
) -> dict[str, Any]:
    if not get_db().get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        return await plan_dynamic_workflow(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            project_id=project_id,
            goal=payload.goal,
            preferred_engine=payload.preferred_engine,
            require_private=payload.require_private,
            emit_cb=hub.broadcast,
        )
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/workflows/{workflow_id}/execute")
async def api_execute_workflow(
    workflow_id: int, payload: WorkflowExecuteRequest = WorkflowExecuteRequest()
) -> dict[str, Any]:
    try:
        return await execute_dynamic_workflow(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            workflow_id=workflow_id,
            options=payload.model_dump(),
            emit_cb=hub.broadcast,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/workflows/{workflow_id}/deploy-test")
async def api_deploy_workflow_test(
    workflow_id: int, payload: WorkflowDeployTestRequest = WorkflowDeployTestRequest()
) -> dict[str, Any]:
    try:
        res = deploy_workflow_to_test(
            db=get_db(),
            workflow_id=workflow_id,
            test_branch=payload.test_branch,
            push=payload.push,
        )
    except (ValueError, GitHubOpsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    wf = get_db().get_workflow(workflow_id)
    event = get_db().record_event(
        role="human",
        status="deployed_to_test",
        message=f"Deployed workflow #{workflow_id} ({res['source_branch']}) -> {res['test_branch']}",
        project_id=wf["project_id"] if wf else None,
        model_tier="git",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    if wf:
        await hub.broadcast({"type": "workflow_update", "workflow": wf})
    return res


@app.post("/api/workflows/{workflow_id}/open-pr")
async def api_open_workflow_pr(
    workflow_id: int, payload: WorkflowOpenPRRequest = WorkflowOpenPRRequest()
) -> dict[str, Any]:
    try:
        pr = open_workflow_pr_to_prod(
            db=get_db(),
            workflow_id=workflow_id,
            base_branch=payload.base_branch,
            title=payload.title,
            body=payload.body,
            draft=payload.draft,
            push_branch_first=payload.push_branch_first,
        )
    except (ValueError, GitHubOpsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    wf = get_db().get_workflow(workflow_id)
    event = get_db().record_event(
        role="human",
        status="pr_created",
        message=f"Opened PR #{pr.get('number') or ''} for workflow #{workflow_id} -> {payload.base_branch}",
        project_id=wf["project_id"] if wf else None,
        model_tier="git",
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    if wf:
        await hub.broadcast({"type": "workflow_update", "workflow": wf})
    return pr


@app.get("/api/extensions")
async def api_extensions_overview() -> dict[str, Any]:
    return get_extensions_overview(settings)


@app.post("/api/extensions/mcp")
async def api_add_mcp_server(payload: MCPServerAddRequest) -> dict[str, Any]:
    try:
        return add_cli_mcp_server(
            cfg=settings,
            target_cli=payload.target_cli,
            name=payload.name,
            command_or_url=payload.command_or_url,
            args=payload.args,
            transport=payload.transport,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/extensions/mcp/{target_cli}/{name}")
async def api_remove_mcp_server(target_cli: str, name: str) -> dict[str, Any]:
    if target_cli not in ("agy", "claude"):
        raise HTTPException(status_code=400, detail="target_cli must be 'agy' or 'claude'")
    try:
        return remove_cli_mcp_server(cfg=settings, target_cli=target_cli, name=name)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/projects/{project_id}/skills")
async def api_list_project_skills(project_id: int) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return {
        "project_skills": list_project_skills(settings, project),
        "shared_skills": list_skills(settings.resolved_skills_dir()),
    }


@app.post("/api/projects/{project_id}/skills/generate")
async def api_generate_project_skill(
    project_id: int, payload: ProjectSkillGenerateRequest = ProjectSkillGenerateRequest()
) -> dict[str, Any]:
    project = get_db().get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        res = await generate_project_skills_with_ai(
            db=get_db(),
            router=get_router(),
            cfg=settings,
            project=project,
            topic=payload.topic,
            require_private=payload.require_private,
        )
    except BudgetExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except NoAvailableProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    event = get_db().record_event(
        role="tech_lead",
        status="skill_generated",
        message=f"AI generated project skill '{res['skill']['filename']}' for {project['name']}",
        project_id=project_id,
        model_tier=res["provider"],
    )
    await hub.broadcast({"type": "agent_event", "event": event})
    return res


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


# ------------------------------------------------------------------------------
# Single-Process Local SPA Serving (Serves built frontend/dist at /)
# ------------------------------------------------------------------------------
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/", include_in_schema=False)
async def serve_spa_root():
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {
        "message": "CRaSS Backend is running. Build frontend with 'cd frontend && npm install && npm run build' or run Vite on port 3100.",
        "docs": "/docs",
    }
